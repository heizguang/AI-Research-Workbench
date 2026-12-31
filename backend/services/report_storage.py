"""
报告存储服务
保存生成的报告到本地文件系统
"""

import os
import json
import uuid
from typing import Optional, List, Dict, Any
import aiofiles
from utils.path_security import safe_resolve_under, validate_safe_id
from utils.helpers import now_shanghai_iso, parse_iso_to_epoch, strip_markdown_preview


class ReportStorage:
    """报告存储类（按 user_id 隔离）"""

    def __init__(self, storage_dir: str = "./data/reports"):
        self.storage_dir = storage_dir
        os.makedirs(storage_dir, exist_ok=True)

    async def save_report(
        self,
        topic: str,
        content: str,
        format: str = "markdown",
        mode: str = "ai",
        metadata: Optional[Dict[str, Any]] = None,
        user_id: Optional[str] = None,
    ) -> str:
        """保存报告"""
        report_id = str(uuid.uuid4())
        filename = f"{report_id}.json"
        now_iso = now_shanghai_iso()

        report_data = {
            "id": report_id,
            "user_id": user_id,
            "topic": topic,
            "content": content,
            "format": format,
            "mode": mode,
            "metadata": metadata or {},
            "created_at": now_iso,
            "updated_at": now_iso,
        }

        file_path = os.path.join(self.storage_dir, filename)

        async with aiofiles.open(file_path, 'w', encoding='utf-8') as f:
            await f.write(json.dumps(report_data, ensure_ascii=False, indent=2))

        return report_id

    def _resolve_report_path(self, report_id: str) -> str:
        safe_id = validate_safe_id(report_id, "report_id")
        return str(safe_resolve_under(self.storage_dir, f"{safe_id}.json"))

    async def get_report(self, report_id: str, user_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """获取报告（指定 user_id 时强制校验归属）"""
        file_path = self._resolve_report_path(report_id)

        if not os.path.exists(file_path):
            return None

        async with aiofiles.open(file_path, 'r', encoding='utf-8') as f:
            content = await f.read()
            data = json.loads(content)

        if user_id is not None and data.get("user_id") != user_id:
            return None
        return data

    async def list_reports(
        self,
        limit: int = 50,
        offset: int = 0,
        user_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """列出当前用户的报告（按创建时间倒序，摘要已去除 Markdown 符号）"""
        matched: List[tuple[float, Dict[str, Any]]] = []

        if not os.path.exists(self.storage_dir):
            return []

        for filename in os.listdir(self.storage_dir):
            if not filename.endswith('.json'):
                continue
            file_path = os.path.join(self.storage_dir, filename)
            try:
                with open(file_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                if user_id is not None and data.get("user_id") != user_id:
                    continue
                content_text = data.get("content", "") or ""
                meta = data.get("metadata") or {}
                citation_rep = meta.get("citation_report") or {}
                created_at = data.get("created_at")
                sort_ts = parse_iso_to_epoch(created_at) or os.path.getmtime(file_path)
                matched.append((
                    sort_ts,
                    {
                        "id": data.get("id"),
                        "topic": data.get("topic"),
                        "format": data.get("format"),
                        "mode": data.get("mode"),
                        "research_mode": meta.get("research_mode") or data.get("mode"),
                        "paper_ids": meta.get("paper_ids") or [],
                        "grounding_rate": citation_rep.get("grounding_rate"),
                        "citation_status": citation_rep.get("status"),
                        "has_bibtex": bool(meta.get("bibtex") or citation_rep.get("bibtex")),
                        "created_at": created_at,
                        "content_preview": strip_markdown_preview(content_text, max_len=300),
                    },
                ))
            except Exception:
                continue

        matched.sort(key=lambda item: item[0], reverse=True)
        return [item[1] for item in matched[offset:offset + limit]]

    async def delete_report(self, report_id: str, user_id: Optional[str] = None) -> bool:
        """删除报告（指定 user_id 时强制校验归属）"""
        file_path = self._resolve_report_path(report_id)

        if not os.path.exists(file_path):
            return False

        if user_id is not None:
            existing = await self.get_report(report_id, user_id=user_id)
            if existing is None:
                return False

        os.remove(file_path)
        return True

    async def update_report(
        self,
        report_id: str,
        content: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        user_id: Optional[str] = None,
    ) -> bool:
        """更新报告"""
        report = await self.get_report(report_id, user_id=user_id)
        if not report:
            return False

        if content is not None:
            report["content"] = content
        if metadata is not None:
            report["metadata"].update(metadata)

        report["updated_at"] = now_shanghai_iso()

        file_path = self._resolve_report_path(report_id)

        async with aiofiles.open(file_path, 'w', encoding='utf-8') as f:
            await f.write(json.dumps(report, ensure_ascii=False, indent=2))

        return True


# 全局实例
report_storage = ReportStorage()
