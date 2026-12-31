"""
API路由定义
定义所有API端点
支持异步处理：先返回任务ID，后台处理
"""

from collections import deque
from fastapi import APIRouter, UploadFile, File, HTTPException, Depends, BackgroundTasks, Body, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel
from typing import Optional, List, Dict, Any
import os
from pathlib import Path
import uuid
import json
from datetime import datetime
import asyncio
import logging
import threading

from models.schemas import (
    GenerateReportRequest, ModifyReportRequest, AskQuestionRequest,
    SearchRequest, AnalyzeDocumentRequest,
    APIResponse, ReportResponse, SearchResponse,
    HistoryResponse, FileUploadResponse, ReportMode, ReportFormat
)
from models.schemas import (
    AgentLoopRunRequest, AgentLoopRunResponse, AskUserReply, AgentLoopTrace, ToolInfo,
    PaperFetchRequest, VerifyCitationsRequest,
)
from core.auth import (
    UserCreate, UserLogin, UserResponse, TokenResponse,
    register_user, login_user, get_current_user, get_admin_user,
    log_audit_event, resolve_user_role,
    user_db
)
from services.report_service import ReportService
from services.file_service import FileService
from services.report_storage import report_storage
from utils.path_security import resolve_within_any, safe_resolve_under, sanitize_filename, validate_safe_id
from utils.helpers import (
    now_shanghai,
    now_shanghai_iso,
    parse_iso_to_epoch,
    sanitize_log_line,
    sanitize_output_references,
)

# 配置日志
logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["multi-agent"])

_PROJECT_ROOT = Path(__file__).parent.parent.parent

# 任务存储（内存中）与持久化锁
tasks = {}
_tasks_lock = threading.Lock()
_qa_history_lock = threading.Lock()


def _user_upload_dirs(user_id: str) -> List[Path]:
    safe_uid = validate_safe_id(user_id, "user_id")
    return [
        Path("./data/uploads") / safe_uid,
        _PROJECT_ROOT / "data" / "uploads" / safe_uid,
    ]


def _user_export_dir(user_id: str) -> Path:
    safe_uid = validate_safe_id(user_id, "user_id")
    d = Path("./data/exports") / safe_uid
    d.mkdir(parents=True, exist_ok=True)
    return d


def _user_qa_history_file(user_id: str) -> str:
    safe_uid = validate_safe_id(user_id, "user_id")
    os.makedirs("./data/qa_history", exist_ok=True)
    return os.path.join("./data/qa_history", f"{safe_uid}.json")


def _load_user_qa_history(user_id: str) -> List[Dict[str, Any]]:
    qa_file = _user_qa_history_file(user_id)
    if not os.path.exists(qa_file):
        return []
    try:
        with open(qa_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_user_qa_history(user_id: str, qa_history: List[Dict[str, Any]]) -> None:
    qa_file = _user_qa_history_file(user_id)
    _atomic_write_json(qa_file, qa_history[-50:], _qa_history_lock)


def _assert_task_owner(task_id: str, current_user: UserResponse) -> Dict[str, Any]:
    task = tasks.get(task_id)
    if not task or task.get("user_id") != current_user.id:
        raise HTTPException(status_code=404, detail="任务不存在")
    return task


def _atomic_write_json(file_path: str, data, lock: threading.Lock):
    """线程安全的原子 JSON 写入（UUID 独立临时文件 + os.replace）"""
    with lock:
        os.makedirs(os.path.dirname(file_path) or ".", exist_ok=True)
        tmp_file = f"{file_path}.{uuid.uuid4().hex}.tmp"
        try:
            with open(tmp_file, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp_file, file_path)
        finally:
            if os.path.exists(tmp_file):
                try:
                    os.remove(tmp_file)
                except OSError:
                    pass


def load_tasks():
    """恢复任务状态（从持久化存储加载，并将重启前未完成任务标记为失败）"""
    global tasks
    tasks_file = "./data/tasks.json"
    try:
        if os.path.exists(tasks_file):
            with open(tasks_file, 'r', encoding='utf-8') as f:
                saved_tasks = json.load(f)
            recovered = 0
            for tid, tdata in saved_tasks.items():
                if isinstance(tdata, dict) and tdata.get("status") in ("processing", "running"):
                    tdata["status"] = "failed"
                    tdata["error"] = "服务重启导致任务中断"
                    recovered += 1
            tasks.update(saved_tasks)
            logger.info(f"[Router] 从 tasks.json 恢复了 {len(saved_tasks)} 个任务（中断回收: {recovered}）")
            if recovered > 0:
                save_tasks()
        else:
            logger.info("[Router] tasks.json 不存在，任务状态为空")
    except Exception as e:
        logger.error(f"[Router] 恢复任务状态失败: {e}")


def save_tasks():
    """保存任务状态到文件（线程安全原子写入）"""
    global tasks
    tasks_file = "./data/tasks.json"
    try:
        _atomic_write_json(tasks_file, tasks, _tasks_lock)
    except Exception as e:
        logger.error(f"[Router] 保存任务状态失败: {e}")


def log_task_input(task_id: str, task_type: str, input_data: dict):
    """记录任务输入（完整输出，不截断）"""
    logger.info(f"[{task_type}任务 {task_id[:8]}] ========== 任务开始 ==========")
    logger.info(f"[{task_type}任务 {task_id[:8]}] 用户输入:")
    for key, value in input_data.items():
        logger.info(f"[{task_type}任务 {task_id[:8]}]   {key}: {value}")


def log_task_output(task_id: str, task_type: str, output_data: dict):
    """记录任务输出（完整输出，不截断）"""
    logger.info(f"[{task_type}任务 {task_id[:8]}] 大模型返回:")
    for key, value in output_data.items():
        if isinstance(value, str):
            # 多行内容逐行输出，便于阅读
            logger.info(f"[{task_type}任务 {task_id[:8]}]   {key}:")
            for line in value.split("\n"):
                logger.info(f"[{task_type}任务 {task_id[:8]}]     {line}")
        else:
            logger.info(f"[{task_type}任务 {task_id[:8]}]   {key}: {value}")
    logger.info(f"[{task_type}任务 {task_id[:8]}] ========== 任务结束 ==========")

# 服务实例
report_service = ReportService()
file_service = FileService()


def init_task(task_id: str, user_id: Optional[str] = None):
    """初始化任务状态"""
    tasks[task_id] = {
        "user_id": user_id,
        "status": "processing",
        "result": None,
        "error": None,
        "created_at": now_shanghai_iso(),
        "logged": False  # 标记是否已打印过状态
    }


def log_task_if_needed(task_id: str, task_type: str):
    """只在任务完成或失败时打印一次日志"""
    task = tasks.get(task_id)
    if not task or task.get("logged"):
        return

    if task["status"] in ["completed", "failed"]:
        task["logged"] = True
        if task["status"] == "completed":
            logger.info(f"[{task_type}任务 {task_id[:8]}] ✅ 任务完成")
        else:
            logger.error(f"[{task_type}任务 {task_id[:8]}] ❌ 任务失败: {task.get('error', '未知错误')}")


# 认证相关接口
@router.post("/auth/register", response_model=APIResponse)
async def register(user_data: UserCreate):
    """用户注册"""
    try:
        result = register_user(user_data)
        return APIResponse(
            success=True,
            data=result.dict(),
            message="注册成功"
        )
    except HTTPException as e:
        raise e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/auth/login", response_model=APIResponse)
async def login(login_data: UserLogin):
    """用户登录"""
    try:
        result = login_user(login_data)
        return APIResponse(
            success=True,
            data=result.dict(),
            message="登录成功"
        )
    except HTTPException as e:
        raise e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/auth/me", response_model=APIResponse)
async def get_me(current_user: UserResponse = Depends(get_current_user)):
    """获取当前用户信息"""
    return APIResponse(
        success=True,
        data=current_user.dict(),
        message="获取成功"
    )


@router.get("/auth/users", response_model=APIResponse)
async def list_users(current_user: UserResponse = Depends(get_admin_user)):
    """列出所有用户（仅管理员）"""
    try:
        users = []
        for username, user_data in user_db.users.items():
            users.append({
                "id": user_data.get("id", username),
                "username": user_data["username"],
                "email": user_data.get("email"),
                "nickname": user_data.get("nickname"),
                "role": resolve_user_role(user_data),
                "created_at": user_data.get("created_at"),
                "is_active": user_data.get("is_active", True)
            })

        return APIResponse(
            success=True,
            data=users,
            message="获取成功"
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# 报告相关接口
@router.post("/reports/generate", response_model=APIResponse)
async def generate_report(
    request: GenerateReportRequest,
    background_tasks: BackgroundTasks,
    current_user: UserResponse = Depends(get_current_user),
):
    """生成报告（异步：先返回任务ID，后台处理）"""
    if request.file_path:
        if resolve_within_any(request.file_path, _user_upload_dirs(current_user.id), deny_sensitive=True) is None:
            raise HTTPException(status_code=400, detail="仅允许访问当前用户上传目录内的文件")
    task_id = str(uuid.uuid4())

    # 初始化任务状态
    init_task(task_id, user_id=current_user.id)

    # 定义后台任务（async：直接 await，不创建新事件循环）
    async def process_task(task_id: str, request_data: dict):
        start_time = now_shanghai()
        log_task_input(task_id, "报告生成", request_data)

        try:
            result = await _run_legacy_request(request_data)

            if result["success"]:
                report_data = result["report"]
                tasks[task_id]["status"] = "completed"
                tasks[task_id]["result"] = {
                    "topic": request_data["topic"],
                    "mode": request_data["mode"],
                    "format": request_data["format"],
                    "content": sanitize_output_references(report_data["content"]),
                    "sections": report_data.get("sections", []),
                    "generated_at": now_shanghai_iso()
                }
            else:
                tasks[task_id]["status"] = "failed"
                tasks[task_id]["error"] = "报告生成失败"
                logger.error(f"[报告生成任务 {task_id[:8]}] 报告生成失败")

        except Exception as e:
            tasks[task_id]["status"] = "failed"
            tasks[task_id]["error"] = str(e)
            logger.error(f"[报告生成任务 {task_id[:8]}] 报告生成异常: {str(e)}")

        end_time = now_shanghai()
        duration = (end_time - start_time).total_seconds()
        logger.info(f"[任务 {task_id[:8]}] 处理完成，耗时: {duration:.1f}秒")
        save_tasks()

    # 添加后台任务
    request_data = {
        "action": "generate_report",
        "mode": request.mode.value,
        "topic": request.topic,
        "format": request.format.value,
        "file_path": request.file_path,
        "include_search": request.include_search,
        "additional_requirements": request.additional_requirements,
        "user_id": current_user.id,
    }
    if request.date_range:
        request_data["date_range"] = {
            "start": request.date_range.start,
            "end": request.date_range.end,
        }
    background_tasks.add_task(process_task, task_id, request_data)

    logger.info(f"[任务 {task_id[:8]}] 任务已提交")
    # 立即返回任务ID
    return APIResponse(
        success=True,
        data={"task_id": task_id},
        message="任务已提交，正在处理中"
    )


@router.post("/reports/generate/stream")
async def generate_report_stream(
    request: GenerateReportRequest,
    current_user: UserResponse = Depends(get_current_user),
):
    """流式生成报告（SSE）— 已迁移到 Agent Loop 引擎"""
    import json as _json

    if request.file_path:
        if resolve_within_any(request.file_path, _user_upload_dirs(current_user.id), deny_sensitive=True) is None:
            raise HTTPException(status_code=400, detail="仅允许访问当前用户上传目录内的文件")

    async def event_generator():
        import time as _time
        t_start = _time.time()
        engine = _get_agent_loop_engine()
        mode = request.mode.value
        topic = request.topic
        logger.info(f"[报告流式] 开始生成 | 主题: {topic} | 模式: {mode}")

        # 构建 Agent Loop 目标
        goal = f"Generate a research report on '{topic}'. Mode: {mode}."
        if request.file_path:
            goal += f" Read file: {request.file_path}"
        if request.additional_requirements:
            goal += f" Requirements: {request.additional_requirements}"

        yield f"data: {_json.dumps({'type': 'status', 'content': 'Agent Loop '}, ensure_ascii=False)}\n\n"

        import uuid
        task_id = str(uuid.uuid4())[:8]
        full_content = ""

        try:
            async for event in engine.run(goal=goal, task_id=task_id, tool_group="report", user_id=current_user.id):
                if event.type == "think_chunk" and event.content:
                    full_content += event.content
                    yield f"data: {_json.dumps({'type': 'chunk', 'content': event.content}, ensure_ascii=False)}\n\n"
                elif event.type == "tool_call":
                    yield f"data: {_json.dumps({'type': 'status', 'content': f'{event.tool}...'}, ensure_ascii=False)}\n\n"

            elapsed = round(_time.time() - t_start, 2)
            logger.info(f"[报告流式] 生成完成 | 总字符: {len(full_content)} | 耗时: {elapsed}s")
            yield f"data: {_json.dumps({'type': 'done'}, ensure_ascii=False)}\n\n"
        except Exception as e:
            elapsed = round(_time.time() - t_start, 2)
            logger.error(f"[报告流式] 生成失败 | 耗时: {elapsed}s | 错误: {e}")
            yield f"data: {_json.dumps({'type': 'error', 'content': str(e)}, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        }
    )


@router.get("/reports/task/{task_id}", response_model=APIResponse)
async def get_task_status(task_id: str, current_user: UserResponse = Depends(get_current_user)):
    """查询任务状态（不打印日志，减少轮询噪音）"""
    task = _assert_task_owner(task_id, current_user)

    if task["status"] == "completed":
        return APIResponse(
            success=True,
            data={
                "status": "completed",
                "result": task["result"]
            },
            message="任务已完成"
        )
    elif task["status"] == "failed":
        return APIResponse(
            success=False,
            data={"status": "failed"},
            error=task["error"],
            message="任务失败"
        )
    else:
        return APIResponse(
            success=True,
            data={"status": "processing"},
            message="任务处理中"
        )


@router.post("/reports/modify", response_model=APIResponse)
async def modify_report(
    request: ModifyReportRequest,
    background_tasks: BackgroundTasks,
    current_user: UserResponse = Depends(get_current_user),
):
    """修改报告（异步：先返回任务ID，后台处理）"""
    task_id = str(uuid.uuid4())

    # 初始化任务状态
    init_task(task_id, user_id=current_user.id)

    # 定义后台任务（async：直接 await，不创建新事件循环）
    async def process_modify_task(task_id: str, request_data: dict):
        start_time = now_shanghai()
        log_task_input(task_id, "修改", request_data)

        try:
            result = await _run_legacy_request(request_data)

            if result["success"]:
                report_data = result["report"]
                tasks[task_id]["status"] = "completed"
                tasks[task_id]["result"] = {
                    "content": sanitize_output_references(report_data["content"]),
                    "sections": report_data.get("sections", [])
                }
            else:
                tasks[task_id]["status"] = "failed"
                tasks[task_id]["error"] = "报告修改失败"
                logger.error(f"[修改任务 {task_id[:8]}] 报告修改失败")

        except Exception as e:
            tasks[task_id]["status"] = "failed"
            tasks[task_id]["error"] = str(e)
            logger.error(f"[修改任务 {task_id[:8]}] 报告修改异常: {str(e)}")

        end_time = now_shanghai()
        duration = (end_time - start_time).total_seconds()
        logger.info(f"[修改任务 {task_id[:8]}] 处理完成，耗时: {duration:.1f}秒")
        save_tasks()

    # 添加后台任务
    background_tasks.add_task(
        process_modify_task,
        task_id,
        {
            "action": "modify_report",
            "report": request.report,
            "modifications": request.modifications,
            "format": request.format.value,
            "search_context": request.search_context,
            "user_id": current_user.id,
        }
    )

    logger.info(f"[修改任务 {task_id[:8]}] 任务已提交")
    return APIResponse(
        success=True,
        data={"task_id": task_id},
        message="报告修改任务已提交，正在处理中"
    )


@router.get("/reports/modify/task/{task_id}", response_model=APIResponse)
async def get_modify_task_status(task_id: str, current_user: UserResponse = Depends(get_current_user)):
    """查询报告修改任务状态"""
    task = _assert_task_owner(task_id, current_user)

    if task["status"] == "completed":
        return APIResponse(
            success=True,
            data={
                "status": "completed",
                "result": task["result"]
            },
            message="报告修改任务已完成"
        )
    elif task["status"] == "failed":
        return APIResponse(
            success=False,
            data={"status": "failed"},
            error=task["error"],
            message="报告修改任务失败"
        )
    else:
        return APIResponse(
            success=True,
            data={"status": "processing"},
            message="报告修改任务处理中"
        )


@router.post("/reports/ask", response_model=APIResponse)
async def ask_question(
    request: AskQuestionRequest,
    background_tasks: BackgroundTasks,
    current_user: UserResponse = Depends(get_current_user),
):
    """基于报告提问（异步：先返回任务ID，后台处理）"""
    task_id = str(uuid.uuid4())

    # 初始化任务状态
    init_task(task_id, user_id=current_user.id)

    # 定义后台任务（async：直接 await，不创建新事件循环）
    async def process_ask_task(task_id: str, request_data: dict):
        start_time = now_shanghai()
        log_task_input(task_id, "问答", request_data)

        try:
            result = await _run_legacy_request(request_data)

            if result["success"]:
                uid = request_data["user_id"]
                clean_answer = sanitize_output_references(result["answer"])
                qa_history = _load_user_qa_history(uid)
                session_id = request_data.get("session_id", "")

                existing = None
                for item in qa_history:
                    if item.get("session_id") == session_id and session_id:
                        existing = item
                        break

                now_iso = now_shanghai_iso()
                if existing:
                    existing["messages"].append({"role": "user", "content": result["question"]})
                    existing["messages"].append({"role": "assistant", "content": clean_answer})
                    existing["timestamp"] = now_iso
                else:
                    report_content = request_data.get("report", "")
                    qa_history.append({
                        "id": str(uuid.uuid4()),
                        "user_id": uid,
                        "session_id": session_id or str(uuid.uuid4()),
                        "report_topic": report_content[:100] if report_content else None,
                        "report_content": report_content,
                        "messages": [
                            {"role": "user", "content": result["question"]},
                            {"role": "assistant", "content": clean_answer}
                        ],
                        "timestamp": now_iso,
                    })

                _save_user_qa_history(uid, qa_history)

                tasks[task_id]["status"] = "completed"
                tasks[task_id]["result"] = {
                    "question": result["question"],
                    "answer": clean_answer,
                }
            else:
                tasks[task_id]["status"] = "failed"
                tasks[task_id]["error"] = "回答生成失败"
                logger.error(f"[问答任务 {task_id[:8]}] 回答生成失败")

        except Exception as e:
            tasks[task_id]["status"] = "failed"
            tasks[task_id]["error"] = str(e)
            logger.error(f"[问答任务 {task_id[:8]}] 回答生成异常: {str(e)}")

        end_time = now_shanghai()
        duration = (end_time - start_time).total_seconds()
        logger.info(f"[问答任务 {task_id[:8]}] 处理完成，耗时: {duration:.1f}秒")
        save_tasks()

    # 添加后台任务
    background_tasks.add_task(
        process_ask_task,
        task_id,
        {
            "action": "ask_question",
            "question": request.question,
            "report": request.report,
            "session_id": request.session_id or "",
            "messages": request.messages or [],
            "user_id": current_user.id,
        }
    )

    logger.info(f"[问答任务 {task_id[:8]}] 任务已提交")
    return APIResponse(
        success=True,
        data={"task_id": task_id},
        message="问答任务已提交，正在处理中"
    )


@router.get("/reports/ask/task/{task_id}", response_model=APIResponse)
async def get_ask_task_status(task_id: str, current_user: UserResponse = Depends(get_current_user)):
    """查询问答任务状态"""
    task = _assert_task_owner(task_id, current_user)

    if task["status"] == "completed":
        return APIResponse(
            success=True,
            data={
                "status": "completed",
                "result": task["result"]
            },
            message="问答任务已完成"
        )
    elif task["status"] == "failed":
        return APIResponse(
            success=False,
            data={"status": "failed"},
            error=task["error"],
            message="问答任务失败"
        )
    else:
        return APIResponse(
            success=True,
            data={"status": "processing"},
            message="问答任务处理中"
        )


@router.post("/reports/ask/stream")
async def ask_question_stream(
    request: AskQuestionRequest,
    current_user: UserResponse = Depends(get_current_user),
):
    """流式问答（SSE）"""
    import json as _json

    async def event_generator():
        import time as _time
        t_start = _time.time()
        llm = _get_default_llm()
        full_answer = ""  # ?????????????????????


        question = request.question
        report = request.report or ""
        messages_history = request.messages or []
        logger.info(f"[QA流式] 开始 | 问题: {question[:50]}")

        # 多轮上下文
        history_text = ""
        if messages_history:
            recent = messages_history[-6:]
            history_text = "\n".join([
                f"{'用户' if m.get('role') == 'user' else 'AI'}：{m.get('content', '')}"
                for m in recent
            ])
            history_text = f"\n\n对话历史：\n{history_text}\n"

        # ========== 优化：分类与搜索并行执行 ==========
        import asyncio

        # 分类 prompt（完整报告，不截断）
        classify_prompt = f"""你是智能问答助手。请判断以下报告内容是否足以完整回答用户的问题。

判断规则：
1. 如果报告内容包含了回答问题所需的所有信息 → 回答"能"
2. 如果问题涉及报告中没有提到的实体、话题或领域 → 回答"不能"
3. 如果问题部分与报告相关，但需要补充报告之外的信息才能完整回答 → 回答"不能"

报告内容：
{report}

用户问题：{question}

请只回答"能"或"不能"，不要解释。"""

        # 并行启动分类和搜索，搜索提前开始以隐藏延迟
        async def _do_search():
            search_queries = await _generate_search_queries(question)
            return await _multi_search(search_queries, num_results=3)

        search_task = asyncio.create_task(_do_search())
        classify_answer = await llm.generate_text_fast(classify_prompt)
        need_search = "不能" in classify_answer[:10]
        logger.info(f"[QA流式] 分类结果: {classify_answer[:20].strip()} | 需要搜索: {need_search}")

        # 准备报告回答的 prompt
        report_prompt = f"""你是智能问答助手。请基于以下报告内容回答用户的问题。

重要规则：
- 如果报告内容足以回答问题，直接回答即可，不需要标注任何来源
- 如果报告内容不足以完整回答问题，请在回答中明确说明"报告中未涉及以下内容"；若用户询问不存在或虚构的论文，请直接说明无法提供，严禁编造任何内容或输出 `[论文标题]`、`DOI: [若有]` 等占位式参考文献行
{history_text}
报告内容：
{report}

用户问题：{question}

请回答："""

        def _persist_qa_history(final_answer: str):
            try:
                clean_answer = sanitize_output_references(final_answer)
                qa_history = _load_user_qa_history(current_user.id)
                session_id = request.session_id or ""
                existing = None
                for item in qa_history:
                    if item.get("session_id") == session_id and session_id:
                        existing = item
                        break

                now_iso = now_shanghai_iso()
                if existing:
                    existing["messages"].append({"role": "user", "content": question})
                    existing["messages"].append({"role": "assistant", "content": clean_answer})
                    existing["timestamp"] = now_iso
                else:
                    qa_history.append({
                        "id": str(uuid.uuid4()),
                        "user_id": current_user.id,
                        "session_id": session_id or str(uuid.uuid4()),
                        "report_topic": report[:100] if report else None,
                        "report_content": report,
                        "messages": [
                            {"role": "user", "content": question},
                            {"role": "assistant", "content": clean_answer}
                        ],
                        "timestamp": now_iso,
                    })
                _save_user_qa_history(current_user.id, qa_history)
            except Exception as e:
                logger.warning(f"[QA流式] 保存历史失败: {e}")

        if not need_search:
            search_task.cancel()
            # 报告足够，直接流式输出（不搜索，最快）
            logger.info(f"[QA流式] 基于报告回答 | 问题: {question[:30]}")
            chunk_count = 0
            full_answer = ""
            async for chunk in llm.generate_text_fast_stream(report_prompt):
                chunk_count += 1
                full_answer += chunk
                yield f"data: {_json.dumps({'type': 'chunk', 'content': chunk}, ensure_ascii=False)}\n\n"
            elapsed = round(_time.time() - t_start, 2)
            logger.info(f"[QA流式] 回答完成 | chunks: {chunk_count} | 耗时: {elapsed}s | 来源: 报告")
            logger.info(f"[QA流式] 回答内容:\n{full_answer}")
            _persist_qa_history(full_answer)
            yield f"data: {_json.dumps({'type': 'done', 'sources': ['报告']}, ensure_ascii=False)}\n\n"
            return

        # 报告不足，等待搜索结果（已在后台运行）
        logger.info(f"[QA流式] 报告不足，等待搜索结果 | 问题: {question[:30]}")
        yield f"data: {_json.dumps({'type': 'status', 'content': '🔍 报告内容不足，正在搜索补充...'}, ensure_ascii=False)}\n\n"

        search_results = []
        try:
            search_results = await search_task
            # 过滤：空内容 + 与问题关键词相关性
            import re as _re
            # 提取中文词（2字以上）和英文词作为关键词
            chinese_words = _re.findall(r'[一-鿿]{2,}', question)
            english_words = _re.findall(r'[a-zA-Z]{2,}', question)
            question_words = set(chinese_words + english_words)
            filtered_results = []
            for r in search_results:
                if not r.get("snippet", "").strip() or not r.get("url", "").strip():
                    continue
                if not question_words:
                    # 无法提取关键词，不过滤
                    filtered_results.append(r)
                    continue
                text = (r.get("title", "") + r.get("snippet", "")).lower()
                if any(w.lower() in text for w in question_words):
                    filtered_results.append(r)
            search_results = filtered_results[:3]
            logger.info(f"[QA流式] 搜索完成 | 结果: {len(search_results)} 条 | 来源: {[r.get('source') for r in search_results]}")
        except Exception as e:
            logger.warning(f"[QA流式] 搜索失败: {e}")

        # 有搜索结果 → 综合回答；无结果 → 仅基于报告回答
        if search_results:
            sources = list(set(r.get("source", "") for r in search_results))
            search_context = "\n\n".join([
                f"【{r.get('source', '')}】{r.get('title', '')}\n链接: {r.get('url', '')}\n{r.get('snippet', '')}"
                for r in search_results
            ])

            combined_prompt = f"""你是智能问答助手。请综合以下信息回答用户的问题。

重要规则：
- 只回答用户的问题，不要回答用户没问的内容
- 正文中不要标注 [来源：xxx]，直接给出回答内容即可
- 仅当你实际参考了有效搜索结果时，在回答末尾添加"## 参考来源"章节，格式为：
  1. **标题** — [查看原文](链接地址)
  2. **标题** — [查看原文](链接地址)
  注意：只使用搜索结果中提供的真实 http/https 原始链接，严禁编造任何 URL、严禁输出 `#` 假链接、无证据时严禁输出占位式参考文献行。每个链接只出现一次
- 如果报告和搜索结果有冲突，以搜索结果为准
- 回答要简洁、直接，不要添加无关的延伸内容
- 如果搜索结果与问题无关，忽略它们，直接基于报告和你的知识回答
- 使用清晰的排版：要点用列表，对比用表格，避免大段文字

报告内容：
{report if report else '无'}

网络搜索结果（可能部分与问题无关，请自行筛选）：
{search_context}

用户问题：{question}

请综合以上信息，给出简洁、准确的回答："""

            # 流式输出搜索补充的回答
            logger.info(f"[QA流式] 流式输出搜索补充回答 | 来源: {sources}")
            chunk_count = 0
            full_answer = ""
            async for chunk in llm.generate_text_fast_stream(combined_prompt):
                chunk_count += 1
                full_answer += chunk
                yield f"data: {_json.dumps({'type': 'chunk', 'content': chunk}, ensure_ascii=False)}\n\n"
            elapsed = round(_time.time() - t_start, 2)
            logger.info(f"[QA流式] 回答完成 | chunks: {chunk_count} | 耗时: {elapsed}s | 来源: {sources}")
            logger.info(f"[QA流式] 回答内容:\n{full_answer}")
            yield f"data: {_json.dumps({'type': 'done', 'sources': sources}, ensure_ascii=False)}\n\n"
        else:
            # 搜索无结果，流式输出原始回答
            logger.info(f"[QA流式] 搜索无结果，基于报告回答")
            chunk_count = 0
            full_answer = ""
            async for chunk in llm.generate_text_fast_stream(report_prompt):
                chunk_count += 1
                full_answer += chunk
                yield f"data: {_json.dumps({'type': 'chunk', 'content': chunk}, ensure_ascii=False)}\n\n"
            elapsed = round(_time.time() - t_start, 2)
            logger.info(f"[QA流式] 回答完成 | chunks: {chunk_count} | 耗时: {elapsed}s | 来源: 报告")
            logger.info(f"[QA流式] 回答内容:\n{full_answer}")
            yield f"data: {_json.dumps({'type': 'done', 'sources': ['报告']}, ensure_ascii=False)}\n\n"

        # 保存历史
        _persist_qa_history(full_answer)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        }
    )


@router.post("/reports/export", response_model=APIResponse)
async def export_report(
    content: str = Body(...),
    format: ReportFormat = Body(default=ReportFormat.MARKDOWN),
    filename: Optional[str] = Body(default=None),
    current_user: UserResponse = Depends(get_current_user),
):
    """导出报告（按用户目录隔离）"""
    try:
        ts_name = f"report_{now_shanghai().strftime('%Y%m%d_%H%M%S')}"
        if not filename:
            filename = ts_name
        safe_name = sanitize_filename(filename, default=ts_name)

        file_path = await report_service.export_report(
            content,
            format,
            safe_name,
            subdir=current_user.id,
        )

        EXT_MAP = {"markdown": "md", "word": "docx", "pdf": "pdf"}
        real_ext = EXT_MAP.get(format.value, format.value)

        return APIResponse(
            success=True,
            data={
                "file_path": file_path,
                "filename": f"{safe_name}.{real_ext}",
                "format": format.value
            },
            message="报告导出成功"
        )

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/reports/download/{filename}")
async def download_report(
    filename: str,
    current_user: UserResponse = Depends(get_current_user),
):
    """下载当前用户的报告文件"""
    safe_name = os.path.basename(filename)
    try:
        resolved = safe_resolve_under(_user_export_dir(current_user.id), safe_name)
    except ValueError:
        raise HTTPException(status_code=400, detail="非法文件名")
    if not resolved.exists() or not resolved.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")

    return FileResponse(
        path=str(resolved),
        filename=resolved.name,
        media_type="application/octet-stream"
    )


@router.post("/search", response_model=APIResponse)
async def search(
    request: SearchRequest,
    background_tasks: BackgroundTasks,
    current_user: UserResponse = Depends(get_current_user),
):
    """网络搜索（异步：先返回任务ID，后台处理）"""
    task_id = str(uuid.uuid4())

    # 初始化任务状态
    init_task(task_id, user_id=current_user.id)

    # 定义后台任务（async：直接 await，不创建新事件循环）
    async def process_search_task(task_id: str, request_data: dict):
        start_time = now_shanghai()
        log_task_input(task_id, "搜索", request_data)

        try:
            result = await _run_legacy_request(request_data)

            if result["success"]:
                tasks[task_id]["status"] = "completed"
                tasks[task_id]["result"] = result["search_results"]
            else:
                tasks[task_id]["status"] = "failed"
                tasks[task_id]["error"] = "搜索失败"
                logger.error(f"[搜索任务 {task_id[:8]}] 搜索失败")

        except Exception as e:
            tasks[task_id]["status"] = "failed"
            tasks[task_id]["error"] = str(e)
            logger.error(f"[搜索任务 {task_id[:8]}] 搜索异常: {str(e)}")

        end_time = now_shanghai()
        duration = (end_time - start_time).total_seconds()
        logger.info(f"[搜索任务 {task_id[:8]}] 处理完成，耗时: {duration:.1f}秒")
        save_tasks()

    # 添加后台任务
    background_tasks.add_task(
        process_search_task,
        task_id,
        {
            "action": "search",
            "query": request.query,
            "max_results": request.max_results
        }
    )

    logger.info(f"[搜索任务 {task_id[:8]}] 任务已提交")
    # 立即返回任务ID
    return APIResponse(
        success=True,
        data={"task_id": task_id},
        message="搜索任务已提交，正在处理中"
    )


@router.get("/search/task/{task_id}", response_model=APIResponse)
async def get_search_task_status(task_id: str, current_user: UserResponse = Depends(get_current_user)):
    """查询搜索任务状态"""
    task = _assert_task_owner(task_id, current_user)

    if task["status"] == "completed":
        return APIResponse(
            success=True,
            data={
                "status": "completed",
                "result": task["result"]
            },
            message="搜索任务已完成"
        )
    elif task["status"] == "failed":
        return APIResponse(
            success=False,
            data={"status": "failed"},
            error=task["error"],
            message="搜索任务失败"
        )
    else:
        return APIResponse(
            success=True,
            data={"status": "processing"},
            message="搜索任务处理中"
        )


MAX_UPLOAD_SIZE_BYTES = 50 * 1024 * 1024  # 50MB


@router.post("/documents/upload", response_model=APIResponse)
async def upload_document(
    file: UploadFile = File(...),
    current_user: UserResponse = Depends(get_current_user),
):
    """上传文档（按用户目录隔离）"""
    try:
        if not file.filename:
            raise HTTPException(status_code=400, detail="文件名不能为空")

        # 验证文件类型
        allowed_types = [".pdf", ".docx", ".doc", ".txt", ".md"]
        file_ext = os.path.splitext(file.filename)[1].lower()

        if file_ext not in allowed_types:
            raise HTTPException(
                status_code=400,
                detail=f"不支持的文件类型: {file_ext}，支持的类型: {', '.join(allowed_types)}"
            )

        if file.size is not None and file.size > MAX_UPLOAD_SIZE_BYTES:
            raise HTTPException(status_code=413, detail="文件过大，最大支持 50MB")

        # 保存到当前用户隔离目录
        file_path = await file_service.save_upload_file(file, subdir=current_user.id)
        actual_size = os.path.getsize(file_path) if os.path.exists(file_path) else (file.size or 0)
        if actual_size > MAX_UPLOAD_SIZE_BYTES:
            try:
                os.remove(file_path)
            except OSError:
                pass
            raise HTTPException(status_code=413, detail="文件过大，最大支持 50MB")

        logger.info(f"[上传] user={current_user.username} | 文件名: {file.filename} | 大小: {actual_size} 字节")

        return APIResponse(
            success=True,
            data=FileUploadResponse(
                file_path=file_path,
                file_name=file.filename,
                file_size=actual_size,
                file_type=file_ext
            ),
            message="文件上传成功"
        )

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/documents/analyze", response_model=APIResponse)
async def analyze_document(
    request: AnalyzeDocumentRequest,
    background_tasks: BackgroundTasks,
    current_user: UserResponse = Depends(get_current_user),
):
    """分析文档（异步：先返回任务ID，后台处理）"""
    if resolve_within_any(request.file_path, _user_upload_dirs(current_user.id), deny_sensitive=True) is None:
        raise HTTPException(status_code=400, detail="仅允许分析当前用户上传目录内的文档")
    task_id = str(uuid.uuid4())

    # 初始化任务状态
    init_task(task_id, user_id=current_user.id)

    # 定义后台任务（async：直接 await，不创建新事件循环）
    async def process_analyze_task(task_id: str, request_data: dict):
        start_time = now_shanghai()
        log_task_input(task_id, "分析", request_data)

        try:
            result = await _run_legacy_request(request_data)

            if result["success"]:
                tasks[task_id]["status"] = "completed"
                tasks[task_id]["result"] = result["analysis"]
            else:
                tasks[task_id]["status"] = "failed"
                tasks[task_id]["error"] = "文档分析失败"
                logger.error(f"[分析任务 {task_id[:8]}] 文档分析失败")

        except Exception as e:
            import traceback
            tasks[task_id]["status"] = "failed"
            tasks[task_id]["error"] = str(e)
            logger.error(f"[分析任务 {task_id[:8]}] 文档分析异常: {str(e)}")
            logger.error(f"[分析任务 {task_id[:8]}] 堆栈:\n{traceback.format_exc()}")

        end_time = now_shanghai()
        duration = (end_time - start_time).total_seconds()
        logger.info(f"[分析任务 {task_id[:8]}] 处理完成，耗时: {duration:.1f}秒")
        save_tasks()

    # 添加后台任务
    background_tasks.add_task(
        process_analyze_task,
        task_id,
        {
            "action": "analyze_document",
            "file_path": request.file_path,
            "file_type": request.file_type,
            "analyze_action": request.action
        }
    )

    logger.info(f"[分析任务 {task_id[:8]}] 任务已提交")
    return APIResponse(
        success=True,
        data={"task_id": task_id},
        message="文档分析任务已提交，正在处理中"
    )


@router.get("/documents/analyze/task/{task_id}", response_model=APIResponse)
async def get_analyze_task_status(task_id: str, current_user: UserResponse = Depends(get_current_user)):
    """查询文档分析任务状态"""
    task = _assert_task_owner(task_id, current_user)

    if task["status"] == "completed":
        return APIResponse(
            success=True,
            data={
                "status": "completed",
                "result": task["result"]
            },
            message="文档分析任务已完成"
        )
    elif task["status"] == "failed":
        return APIResponse(
            success=False,
            data={"status": "failed"},
            error=task["error"],
            message="文档分析任务失败"
        )
    else:
        return APIResponse(
            success=True,
            data={"status": "processing"},
            message="文档分析任务处理中"
        )


@router.get("/history", response_model=APIResponse)
async def get_history(
    limit: Optional[int] = None,
    current_user: UserResponse = Depends(get_current_user),
):
    """获取当前用户的历史记录"""
    try:
        history = _get_user_memory_manager(current_user.id).conversation_memory.get_history(limit)
        qa_history = _load_user_qa_history(current_user.id)

        # 按时间倒序排列，最新的在前
        qa_history.sort(key=lambda x: parse_iso_to_epoch(x.get("timestamp")), reverse=True)

        return APIResponse(
            success=True,
            data=HistoryResponse(
                conversations=history,
                qa_history=qa_history[:50],  # 最近50条
                total=len(history) + len(qa_history)
            ),
            message="获取历史记录成功"
        )

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/history/save-qa", response_model=APIResponse)
async def save_qa_history(
    request: Request,
    current_user: UserResponse = Depends(get_current_user),
):
    """保存当前用户的问答历史（Agent Loop 路径使用）"""
    try:
        body = await request.json()
        question = body.get("question", "")
        answer = sanitize_output_references(body.get("answer", ""))
        report_content = body.get("report_content", "")
        session_id = body.get("session_id", "")

        qa_history = _load_user_qa_history(current_user.id)

        existing = None
        if session_id:
            for item in qa_history:
                if item.get("session_id") == session_id:
                    existing = item
                    break

        now_iso = now_shanghai_iso()
        if existing:
            msgs = existing["messages"]
            if question and not (msgs and msgs[-1].get("role") == "user" and msgs[-1].get("content") == question):
                msgs.append({"role": "user", "content": question})
            if answer and not (msgs and msgs[-1].get("role") == "assistant" and msgs[-1].get("content") == answer):
                msgs.append({"role": "assistant", "content": answer})
            existing["timestamp"] = now_iso
            record_id = existing.get("id")
        else:
            messages = []
            if question:
                messages.append({"role": "user", "content": question})
            if answer:
                messages.append({"role": "assistant", "content": answer})
            record_id = str(uuid.uuid4())
            qa_history.append({
                "id": record_id,
                "user_id": current_user.id,
                "session_id": session_id or str(uuid.uuid4()),
                "report_topic": report_content[:100] if report_content else None,
                "report_content": report_content,
                "messages": messages,
                "timestamp": now_iso,
            })

        _save_user_qa_history(current_user.id, qa_history)
        return APIResponse(success=True, data={"id": record_id}, message="保存问答历史成功")
    except Exception as e:
        logger.warning(f"[QA历史] 保存失败: {e}")
        return APIResponse(success=False, message=f"保存失败: {str(e)}")


@router.delete("/history/qa/{qa_id}", response_model=APIResponse)
async def delete_qa_history(
    qa_id: str,
    current_user: UserResponse = Depends(get_current_user),
):
    """删除当前用户的单条问答历史记录（支持按 id 或 session_id 匹配）"""
    try:
        safe_id = validate_safe_id(qa_id, "qa_id")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    qa_history = _load_user_qa_history(current_user.id)
    new_history = [
        item for item in qa_history
        if item.get("id") != safe_id and item.get("session_id") != safe_id
    ]
    if len(new_history) == len(qa_history):
        raise HTTPException(status_code=404, detail="问答记录不存在")

    _save_user_qa_history(current_user.id, new_history)
    log_audit_event("delete_qa_history", current_user, f"qa:{safe_id}")
    return APIResponse(success=True, message="问答记录删除成功")


@router.get("/memory/search", response_model=APIResponse)
async def search_memory(
    query: str,
    n_results: int = 5,
    current_user: UserResponse = Depends(get_current_user),
):
    """搜索当前用户记忆"""
    try:
        memory_manager = _get_user_memory_manager(current_user.id)
        memories = memory_manager.search_memory(query, n_results)
        results = [
            {
                "id": m.id,
                "content": m.content,
                "timestamp": m.timestamp.isoformat(),
                "importance": m.importance,
            }
            for m in memories
        ]

        return APIResponse(
            success=True,
            data=results,
            message="记忆搜索完成"
        )

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/memory/save", response_model=APIResponse)
async def save_memory(current_user: UserResponse = Depends(get_current_user)):
    """保存当前用户记忆"""
    try:
        _get_user_memory_manager(current_user.id).save_state()

        return APIResponse(
            success=True,
            message="记忆保存成功"
        )

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/health")
async def health_check(probe: bool = False):
    """结构化健康检查（含带缓存的真实 LLM 探活）"""
    engine = _get_agent_loop_engine()
    llm = _get_default_llm()
    llm_health = await llm.check_health(force=probe)
    tavily_key = os.getenv("TAVILY_API_KEY", "").strip()
    tavily_ok = bool(tavily_key and not tavily_key.startswith("your_"))
    data_writable = os.access("./data", os.W_OK)
    active_tasks = sum(
        1 for t in tasks.values()
        if isinstance(t, dict) and t.get("status") in ("processing", "running")
    )
    overall = "healthy" if (data_writable and llm_health.get("reachable")) else "degraded"
    return {
        "status": overall,
        "timestamp": now_shanghai_iso(),
        "checks": {
            "llm_configured": llm_health.get("configured", False),
            "llm_reachable": llm_health.get("reachable", False),
            "llm_provider": llm_health.get("provider"),
            "llm_error": llm_health.get("error"),
            "llm_checked_at": llm_health.get("checked_at"),
            "tavily_configured": tavily_ok,
            "tools_registered": len(engine.tool_registry.get_all_tools()),
            "active_tasks": active_tasks,
            "data_dir_writable": data_writable,
        },
    }


# 报告存储相关接口
class SaveReportRequest(BaseModel):
    topic: str
    content: str
    format: str = "markdown"
    mode: str = "ai"
    metadata: Optional[Dict[str, Any]] = None


@router.post("/reports/save", response_model=APIResponse)
async def save_report(
    request: SaveReportRequest,
    current_user: UserResponse = Depends(get_current_user),
):
    """保存报告到本地存储（按用户隔离，附带学术研究模式、arXiv 列表、引用核验与 BibTeX 元数据）"""
    try:
        report_id = await report_storage.save_report(
            topic=request.topic,
            content=sanitize_output_references(request.content),
            format=request.format,
            mode=request.mode,
            metadata=request.metadata,
            user_id=current_user.id,
        )
        return APIResponse(
            success=True,
            data={"report_id": report_id},
            message="报告保存成功"
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/reports/list", response_model=APIResponse)
async def list_reports(
    limit: int = 50,
    offset: int = 0,
    current_user: UserResponse = Depends(get_current_user),
):
    """列出当前用户的报告"""
    try:
        reports = await report_storage.list_reports(limit=limit, offset=offset, user_id=current_user.id)
        return APIResponse(
            success=True,
            data=reports,
            message="获取报告列表成功"
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/reports/{report_id}", response_model=APIResponse)
async def get_report(
    report_id: str,
    current_user: UserResponse = Depends(get_current_user),
):
    """获取当前用户的报告详情"""
    try:
        report = await report_storage.get_report(report_id, user_id=current_user.id)
        if not report:
            raise HTTPException(status_code=404, detail="报告不存在")

        return APIResponse(
            success=True,
            data=report,
            message="获取报告成功"
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/reports/{report_id}", response_model=APIResponse)
async def delete_report(
    report_id: str,
    current_user: UserResponse = Depends(get_current_user),
):
    """删除当前用户的报告（记录审计日志）"""
    try:
        success = await report_storage.delete_report(report_id, user_id=current_user.id)
        if not success:
            raise HTTPException(status_code=404, detail="报告不存在")

        log_audit_event("delete_report", current_user, f"report:{report_id}")
        return APIResponse(
            success=True,
            message="报告删除成功"
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ==================== 日志相关接口（仅管理员） ====================

@router.get("/logs", response_model=APIResponse)
async def get_logs(
    lines: int = 200,
    log_type: str = "backend",
    current_user: UserResponse = Depends(get_admin_user),
):
    """获取脱敏日志内容（仅管理员，有界尾部读取，隐藏真实绝对路径并压缩原始 JSON）"""
    try:
        lines = max(1, min(lines, 5000))
        project_root = Path(__file__).resolve().parent.parent.parent
        if log_type == "backend":
            log_file = project_root / "backend.log"
        elif log_type == "frontend":
            log_file = project_root / "frontend.log"
        else:
            raise HTTPException(status_code=400, detail="log_type 必须是 backend 或 frontend")

        if not log_file.exists():
            alt_log_file = Path("./backend.log") if log_type == "backend" else Path("./frontend.log")
            if alt_log_file.exists():
                log_file = alt_log_file
            else:
                return APIResponse(
                    success=True,
                    data={
                        "lines": [],
                        "file": log_file.name,
                        "exists": False,
                        "total_lines": 0,
                        "showing": 0,
                    },
                    message="日志文件不存在"
                )

        tail = deque(maxlen=lines)
        total_lines = 0
        with open(log_file, 'r', encoding='utf-8', errors='ignore') as f:
            for raw_line in f:
                total_lines += 1
                tail.append(sanitize_log_line(raw_line.rstrip('\r\n')))
        last_lines = list(tail)

        return APIResponse(
            success=True,
            data={
                "lines": last_lines,
                "file": log_file.name,
                "exists": True,
                "total_lines": total_lines,
                "showing": len(last_lines),
            },
            message="获取日志成功"
        )

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ============================================================
# Agent Loop migration
# ============================================================

_agent_loop_engine = None
_tools_registered = False


def _get_agent_loop_engine():
    global _agent_loop_engine, _tools_registered
    if _agent_loop_engine is None:
        from core.agent_loop import engine
        _agent_loop_engine = engine
    if not _tools_registered:
        from tools import register_all_tools
        register_all_tools()
        _tools_registered = True
    return _agent_loop_engine


def _get_default_llm():
    from core.llm import get_llm
    return get_llm()


def _get_user_memory_manager(user_id: str):
    from core.memory import get_memory_manager
    safe_uid = validate_safe_id(user_id, "user_id")
    return get_memory_manager(safe_uid)


async def _run_agent_loop_goal(
    goal: str,
    tool_group: str,
    max_loops: int = 20,
    include_tool_outputs: bool = False,
    user_id: Optional[str] = None,
) -> str:
    engine = _get_agent_loop_engine()
    task_id = str(uuid.uuid4())[:8]
    final_result = ""
    tool_results = []
    engine.tool_registry.set_task_context(task_id, no_interactive=True)
    try:
        async for event in engine.run(
            goal=goal,
            task_id=task_id,
            tool_group=tool_group,
            max_loops=max_loops,
            user_id=user_id,
        ):
            if event.type == "done" and event.result:
                final_result = event.result
            elif event.type == "think_chunk" and event.content:
                final_result += event.content
            elif event.type == "tool_call" and event.tool_output:
                tool_results.append(event.tool_output)
    finally:
        engine.tool_registry.clear_task_context()
    if include_tool_outputs and tool_results:
        final_result = final_result + "\n\n" + "\n".join(tool_results)
    return final_result or "Task completed"


async def _run_legacy_request(request: dict) -> dict:
    action = request.get("action", "")
    user_id = request.get("user_id")

    if action == "generate_report":
        mode = request.get("mode", "ai")
        topic = request.get("topic", "")
        file_path = request.get("file_path", "")
        if file_path and mode == "document":
            goal = (
                f"使用 read_file 工具读取文件 {file_path}，"
                f"然后严格基于文件内容生成一份关于「{topic}」的详细报告。"
                f"重要：只使用文件内容，不要调用 web_search 搜索互联网。"
            )
        elif file_path:
            goal = (
                f"首先使用 read_file 工具读取文件 {file_path}，"
                f"然后基于文件内容，搜索补充信息，生成关于「{topic}」的详细报告。\n\n"
                f"工作流程：先读取文件，再搜索补充信息，然后生成报告。"
            )
        else:
            goal = (
                f"请搜索并生成关于「{topic}」的详细报告。\n\n"
                f"工作流程：先搜索信息，然后生成报告。"
                f"对生成的报告质量不满意可以再次搜索并重新生成。"
            )
        if request.get("additional_requirements"):
            goal += f" Requirements: {request.get('additional_requirements')}"
        result = await _run_agent_loop_goal(goal, "report", max_loops=10, user_id=user_id)
        return {"success": True, "report": {"content": result, "sections": []}}

    if action == "ask_question":
        question = request.get("question", "")
        report = request.get("report", "")
        goal = f"Answer based on report:\n\n{report}\n\nQuestion: {question}"
        result = await _run_agent_loop_goal(goal, "qa", max_loops=10, user_id=user_id)
        return {"success": True, "question": question, "answer": result}

    if action == "search":
        from agents import SearchAgent, Task, TaskType

        search_agent = SearchAgent()
        result = await search_agent.execute(Task(
            id=str(uuid.uuid4())[:8],
            type=TaskType.SEARCH,
            input={
                "query": request.get("query", ""),
                "max_results": request.get("max_results", 10),
            },
        ))
        return {"success": True, "search_results": result}

    if action == "analyze_document":
        from agents import DocumentAgent, Task, TaskType

        document_agent = DocumentAgent()
        analyze_action = request.get("analyze_action") or request.get("action_type") or "analyze"
        result = await document_agent.execute(Task(
            id=str(uuid.uuid4())[:8],
            type=TaskType.DOCUMENT,
            input={
                "file_path": request.get("file_path", ""),
                "file_type": request.get("file_type", ""),
                "action": analyze_action,
            },
        ))
        return {"success": True, "analysis": result}

    if action == "modify_report":
        report = request.get("report", "")
        modifications = request.get("modifications", "")
        goal = f"Modify the following report based on these instructions:\n\n{modifications}\n\nReport:\n{report}"
        result = await _run_agent_loop_goal(goal, "report", max_loops=10, user_id=user_id)
        return {"success": True, "report": {"content": result, "sections": []}}

    raise ValueError(f"Unsupported action: {action}")


async def _generate_search_queries(question: str) -> List[str]:
    from agents import TopicAnalysisAgent

    agent = TopicAnalysisAgent()
    result = await agent.analyze_topic(question)
    queries = result.get("search_queries") or [question]
    return [q for q in queries if q]


async def _multi_search(search_queries: List[str], num_results: int = 3) -> List[dict]:
    from agents import SearchAgent, Task, TaskType

    search_agent = SearchAgent()
    merged_results = []
    for query in search_queries:
        result = await search_agent.execute(Task(
            id=str(uuid.uuid4())[:8],
            type=TaskType.SEARCH,
            input={"query": query, "max_results": num_results},
        ))
        merged_results.extend(result.get("results", []))

    source_priority = {"exa": 0, "tavily": 1, "bilibili": 2, "github": 2}
    seen_urls = set()
    deduped = []
    for item in merged_results:
        url = item.get("url", "")
        if url and url not in seen_urls:
            seen_urls.add(url)
            deduped.append(item)

    deduped.sort(key=lambda item: (source_priority.get(item.get("source", ""), 9), -item.get("score", 0)))
    return deduped[:num_results]


@router.post("/agent-loop/run", response_model=AgentLoopRunResponse)
async def agent_loop_run(
    request: AgentLoopRunRequest,
    background_tasks: BackgroundTasks,
    current_user: UserResponse = Depends(get_current_user),
):
    from services.paper_service import normalize_arxiv_id, strip_arxiv_version

    engine = _get_agent_loop_engine()
    task_id = str(uuid.uuid4())[:8]

    if request.topic and len(request.topic.strip()) > 500:
        raise HTTPException(status_code=400, detail="研究主题长度不能超过 500 个字符")
    if request.additional_requirements and len(request.additional_requirements) > 2000:
        raise HTTPException(status_code=400, detail="额外分析要求长度不能超过 2000 个字符")

    # 校验并归一化上传文件路径列表（强制限制在当前用户上传目录内）
    allowed_uploads = _user_upload_dirs(current_user.id)
    resolved_files: List[str] = []
    raw_files: List[str] = []
    if request.file_path:
        raw_files.append(request.file_path)
    for fp in request.file_paths or []:
        if fp and fp not in raw_files:
            raw_files.append(fp)
    for fp in raw_files:
        resolved = resolve_within_any(fp, allowed_uploads, deny_sensitive=True)
        if resolved is None:
            raise HTTPException(status_code=400, detail="仅允许访问当前用户上传目录内的文件")
        resolved_files.append(str(resolved))

    # 严格校验 arXiv ID 列表（防止 SSRF 与非法注入）
    clean_arxiv_ids: List[str] = []
    for raw_aid in request.arxiv_ids or []:
        if not raw_aid or not raw_aid.strip():
            continue
        try:
            clean_id = strip_arxiv_version(normalize_arxiv_id(raw_aid))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        if clean_id not in clean_arxiv_ids:
            clean_arxiv_ids.append(clean_id)

    # H3 后端强制拦截：多篇对比模式至少需要 2 篇真实论文来源，避免空篮启动浪费 LLM 额度
    normalized_mode = (request.research_mode or "").strip().lower()
    if normalized_mode == "paper_compare" and (len(resolved_files) + len(clean_arxiv_ids)) < 2:
        raise HTTPException(
            status_code=400,
            detail="多篇对比模式至少需要选择 2 篇论文（arXiv 论文或本地上传文档）",
        )

    use_paper_pipeline = bool(resolved_files) or (
        bool(clean_arxiv_ids) and normalized_mode != "literature_review"
    )

    if use_paper_pipeline:
        topic = request.topic or request.goal[:80] or "论文精读报告"
        task_id = await engine.run_file_report_in_background(
            task_id=task_id,
            topic=topic,
            file_path=resolved_files[0] if resolved_files else None,
            file_paths=resolved_files,
            arxiv_ids=clean_arxiv_ids,
            research_mode=request.research_mode,
            include_search=request.include_search or False,
            format="markdown",
            additional_requirements=request.additional_requirements or "",
            user_id=current_user.id,
        )
        tasks[task_id] = {
            "id": task_id,
            "user_id": current_user.id,
            "type": "file_report",
            "status": "running",
            "goal": f"论文分析({request.research_mode or 'document'}): {topic}",
            "created_at": now_shanghai_iso(),
            "stream_url": f"/api/agent-loop/{task_id}/stream",
        }
    else:
        task_id = await engine.run_in_background(
            goal=request.goal, task_id=task_id, max_loops=request.max_loops,
            model=request.model, tool_group=request.tool_group,
            context_strategy=request.context_strategy,
            research_mode=request.research_mode,
            arxiv_ids=clean_arxiv_ids or None,
            user_id=current_user.id,
        )
        tasks[task_id] = {
            "id": task_id,
            "user_id": current_user.id,
            "type": "agent_loop",
            "status": "running",
            "goal": request.goal,
            "created_at": now_shanghai_iso(),
            "stream_url": f"/api/agent-loop/{task_id}/stream",
        }

    save_tasks()
    return AgentLoopRunResponse(task_id=task_id, status="running", stream_url=f"/api/agent-loop/{task_id}/stream")


@router.get("/agent-loop/{task_id}/stream")
async def agent_loop_stream(
    task_id: str,
    request: Request,
    current_user: UserResponse = Depends(get_current_user),
):
    _assert_task_owner(task_id, current_user)
    engine = _get_agent_loop_engine()

    async def event_generator():
        terminal_status = "completed"
        try:
            async for event in engine.stream_events(task_id, heartbeat_interval=15.0):
                if await request.is_disconnected():
                    logger.info(f"[SSE] 客户端已断开连接: task_id={task_id}")
                    return
                if event is None:
                    yield ": heartbeat\n\n"
                    continue
                if event.type == "done" and event.status:
                    terminal_status = event.status
                elif event.type == "error":
                    terminal_status = "failed"
                event_dict = event.to_dict()
                yield f"event: step\ndata: {json.dumps(event_dict, ensure_ascii=False)}\n\n"

            if task_id in tasks:
                if tasks[task_id].get("status") == "interrupted":
                    terminal_status = "interrupted"
                else:
                    tasks[task_id]["status"] = terminal_status
                tasks[task_id]["finished_at"] = now_shanghai_iso()
                try:
                    save_tasks()
                except Exception as save_err:
                    logger.error(f"[Router] 保存任务状态失败: {save_err}")
            yield f"event: done\ndata: {json.dumps({'status': terminal_status})}\n\n"
        except Exception as e:
            if task_id in tasks:
                tasks[task_id]["status"] = "failed"
                tasks[task_id]["error"] = str(e)
                try:
                    save_tasks()
                except Exception as save_err:
                    logger.error(f"[Router] 保存任务状态失败: {save_err}")
            yield f"event: error\ndata: {json.dumps({'message': str(e)})}\n\n"

    return StreamingResponse(
        event_generator(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"}
    )


@router.post("/agent-loop/{task_id}/interrupt")
async def agent_loop_interrupt(
    task_id: str,
    current_user: UserResponse = Depends(get_current_user),
):
    _assert_task_owner(task_id, current_user)
    engine = _get_agent_loop_engine()
    stopped = engine.interrupt(task_id)
    if task_id in tasks:
        tasks[task_id]["status"] = "interrupted"
        tasks[task_id]["finished_at"] = now_shanghai_iso()
        save_tasks()
    return APIResponse(
        success=True,
        data={"status": "interrupted", "server_stopped": stopped},
        message=f"Task {task_id} interrupted",
    )


@router.post("/agent-loop/{task_id}/reply")
async def agent_loop_reply(
    task_id: str,
    reply: AskUserReply,
    current_user: UserResponse = Depends(get_current_user),
):
    _assert_task_owner(task_id, current_user)
    from tools.ask_user import set_user_answer
    if set_user_answer(task_id, reply.tool_call_id, reply.answer):
        return APIResponse(success=True, message="Reply sent")
    return APIResponse(success=False, error="Question not found")


@router.get("/agent-loop/{task_id}/trace")
async def agent_loop_get_trace(
    task_id: str,
    current_user: UserResponse = Depends(get_current_user),
):
    try:
        safe_id = validate_safe_id(task_id, "task_id")
        traces_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "traces")
        trace_path = safe_resolve_under(traces_dir, f"{safe_id}.json")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not trace_path.exists():
        raise HTTPException(status_code=404, detail="Trace not found")
    with open(trace_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if data.get("user_id") != current_user.id:
        raise HTTPException(status_code=404, detail="Trace not found")
    return APIResponse(success=True, data=data)


@router.delete("/agent-loop/traces/{trace_id}", response_model=APIResponse)
async def agent_loop_delete_trace(
    trace_id: str,
    current_user: UserResponse = Depends(get_current_user),
):
    """删除当前用户的单条执行轨迹（带归属校验与审计日志）"""
    try:
        safe_id = validate_safe_id(trace_id, "trace_id")
        traces_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "traces")
        trace_path = safe_resolve_under(traces_dir, f"{safe_id}.json")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not trace_path.exists():
        raise HTTPException(status_code=404, detail="Trace not found")
    try:
        with open(trace_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        raise HTTPException(status_code=404, detail="Trace not found")
    if data.get("user_id") != current_user.id:
        raise HTTPException(status_code=404, detail="Trace not found")

    os.remove(trace_path)
    log_audit_event("delete_trace", current_user, f"trace:{safe_id}")
    return APIResponse(success=True, message="执行轨迹删除成功")


@router.get("/agent-loop/traces")
async def agent_loop_list_traces(current_user: UserResponse = Depends(get_current_user)):
    """获取当前用户的执行轨迹列表（严格按创建时间倒序排列）"""
    traces_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "traces")
    os.makedirs(traces_dir, exist_ok=True)
    matched: List[tuple[float, Dict[str, Any]]] = []
    for fname in os.listdir(traces_dir):
        if not fname.endswith(".json"):
            continue
        full_path = os.path.join(traces_dir, fname)
        try:
            with open(full_path, "r", encoding="utf-8") as f:
                t = json.load(f)
            if t.get("user_id") != current_user.id:
                continue
            started_at = t.get("started_at")
            finished_at = t.get("finished_at")
            sort_ts = (
                parse_iso_to_epoch(started_at)
                or parse_iso_to_epoch(finished_at)
                or os.path.getmtime(full_path)
            )
            matched.append((
                sort_ts,
                {
                    "trace_id": t.get("trace_id", fname[:-5]),
                    "goal": t.get("goal", ""),
                    "status": t.get("status", ""),
                    "total_tokens": t.get("total_tokens", 0),
                    "started_at": started_at,
                    "finished_at": finished_at,
                },
            ))
        except Exception:
            pass
    matched.sort(key=lambda item: item[0], reverse=True)
    traces = [item[1] for item in matched]
    return APIResponse(success=True, data={"traces": traces, "total": len(traces)})


@router.get("/agent-loop/tools")
async def agent_loop_get_tools(current_user: UserResponse = Depends(get_current_user)):
    engine = _get_agent_loop_engine()
    return APIResponse(success=True, data={
        "tools": [{"name": t.name, "description": t.description, "enabled": t.enabled, "timeout": t.timeout, "group": t.group} for t in engine.tool_registry.get_all_tools()]
    })


@router.post("/agent-loop/tools/{tool_name}/toggle")
async def agent_loop_toggle_tool(
    tool_name: str,
    current_user: UserResponse = Depends(get_admin_user),
):
    engine = _get_agent_loop_engine()
    tool = engine.tool_registry.get_tool(tool_name)
    if not tool:
        raise HTTPException(status_code=404, detail=f"Tool not found: {tool_name}")
    new_state = not tool.enabled
    engine.tool_registry.toggle(tool_name, new_state)
    log_audit_event("toggle_tool", current_user, f"tool:{tool_name}", detail=f"enabled={new_state}")
    return APIResponse(success=True, data={"tool": tool_name, "enabled": new_state})


# ==================== PaperPilot 学术论文垂类接口 ====================

@router.get("/papers/search", response_model=APIResponse)
async def search_papers(
    query: str,
    category: Optional[str] = None,
    max_results: int = 8,
    sort_by: str = "relevance",
    current_user: UserResponse = Depends(get_current_user),
):
    """检索 arXiv 论文库，供前端学术搜索与加入待读论文篮使用"""
    from services.paper_service import paper_service

    if not query or not query.strip():
        raise HTTPException(status_code=400, detail="检索关键词或 arXiv ID 不能为空")
    try:
        papers = await paper_service.search_arxiv(
            query=query.strip(),
            category=category,
            max_results=max(1, min(max_results, 20)),
            sort_by=sort_by,
        )
        return APIResponse(
            success=True,
            data={"papers": papers, "total": len(papers), "query": query.strip()},
            message=f"找到 {len(papers)} 篇相关论文",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        logger.error(f"[Papers] arXiv 检索失败: {exc}")
        raise HTTPException(status_code=502, detail=f"arXiv 检索服务暂不可用: {exc}")


@router.post("/papers/fetch", response_model=APIResponse)
async def fetch_paper(
    request: PaperFetchRequest,
    current_user: UserResponse = Depends(get_current_user),
):
    """拉取指定 arXiv 论文 PDF 并执行双栏学术结构化解析与降噪统计"""
    from agents.document import DocumentAgent
    from services.paper_service import normalize_arxiv_id, paper_service, strip_arxiv_version

    try:
        clean_id = strip_arxiv_version(normalize_arxiv_id(request.arxiv_id))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    try:
        pdf_path, metadata = await paper_service.download_arxiv_pdf(clean_id)
        doc_agent = DocumentAgent()
        parsed = await doc_agent.parse_academic_pdf(
            str(pdf_path),
            strip_references=request.strip_references,
            target_sections=request.sections,
        )
        return APIResponse(
            success=True,
            data={
                "paper": metadata,
                "page_count": parsed.get("page_count", 0),
                "is_two_column": parsed.get("is_two_column", False),
                "section_names": parsed.get("section_names", []),
                "references_count": parsed.get("references_count", 0),
                "stats": parsed.get("stats", {}),
                "preview": (parsed.get("structured_text") or "")[:2000],
            },
            message=f"arXiv:{clean_id} 拉取与结构化解析成功",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        logger.error(f"[Papers] 拉取论文 {clean_id} 失败: {exc}")
        raise HTTPException(status_code=502, detail=f"拉取或解析论文失败: {exc}")


@router.post("/papers/verify-citations", response_model=APIResponse)
async def verify_citations_endpoint(
    request: VerifyCitationsRequest,
    current_user: UserResponse = Depends(get_current_user),
):
    """对论文精读/对比/综述正文执行引用溯源防幻觉核验并返回 BibTeX"""
    from tools.citation_verifier import verify_report_citations

    result = verify_report_citations(
        report_text=request.report_text,
        known_arxiv_ids=request.known_arxiv_ids,
    )
    return APIResponse(
        success=True,
        data=result,
        message="引用溯源核验完成",
    )
