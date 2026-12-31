"""
API 集成测试（覆盖鉴权隔离、PPT 下线、安全响应头、防编造清洗、轨迹排序/删除与健康探活）
"""

import json
import os
import pytest


def test_root_health_robots_and_security_headers(client):
    r_root = client.get("/")
    assert r_root.status_code == 200
    assert "version" in r_root.json()
    assert r_root.headers.get("x-content-type-options") == "nosniff"
    assert r_root.headers.get("x-frame-options") == "DENY"
    assert "content-security-policy" in r_root.headers
    assert "referrer-policy" in r_root.headers

    r_robots = client.get("/robots.txt")
    assert r_robots.status_code == 200
    assert "Disallow: /api/" in r_robots.text

    r_health = client.get("/health")
    assert r_health.status_code == 200
    body = r_health.json()
    assert body["status"] == "healthy"
    assert body["checks"]["llm_reachable"] is True
    assert body["checks"]["tools_registered"] >= 10

    r_api_health = client.get("/api/health")
    assert r_api_health.status_code == 200
    assert r_api_health.json()["status"] == "healthy"
    assert "+08:00" in r_api_health.json()["timestamp"]


def test_health_reports_degraded_when_llm_unreachable(client):
    from core.llm import get_llm

    llm = get_llm()
    prev = llm.check_health

    async def _down(force: bool = False, cache_ttl: float = 60.0):
        return {
            "configured": True,
            "reachable": False,
            "provider": None,
            "error": "API Key 无效或未授权，请检查 LLM 密钥配置",
            "checked_at": "2026-12-31T17:35:00+08:00",
        }

    llm.check_health = _down
    try:
        resp = client.get("/api/health?probe=true")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "degraded"
        assert body["checks"]["llm_reachable"] is False
        assert "API Key" in body["checks"]["llm_error"]
    finally:
        llm.check_health = prev


def test_unauthenticated_business_endpoints_blocked(client):
    for method, path in [
        ("GET", "/api/history"),
        ("GET", "/api/reports/list"),
        ("GET", "/api/logs"),
        ("GET", "/api/agent-loop/traces"),
        ("GET", "/api/agent-loop/tools"),
        ("GET", "/api/auth/users"),
        ("GET", "/api/papers/search?query=transformer"),
        ("POST", "/api/agent-loop/run"),
    ]:
        resp = client.request(method, path)
        assert resp.status_code == 401, f"{method} {path} should require auth, got {resp.status_code}"


def test_ppt_routes_and_tool_decommissioned(client, admin_headers):
    assert client.get("/api/ppt/templates", headers=admin_headers).status_code == 404
    assert client.get("/api/ppt/list", headers=admin_headers).status_code == 404
    assert client.post("/api/ppt/generate", json={"report_content": "demo"}, headers=admin_headers).status_code == 404

    resp = client.get("/api/agent-loop/tools", headers=admin_headers)
    assert resp.status_code == 200
    names = {t["name"] for t in resp.json()["data"]["tools"]}
    assert "generate_ppt" not in names
    assert {
        "web_search", "read_file", "write_file", "run_code",
        "generate_report", "modify_report", "ask_user",
        "arxiv_search", "fetch_arxiv_paper", "verify_citations",
    }.issubset(names)


def test_tools_toggle_requires_admin(client, admin_headers, user_headers):
    forbidden = client.post("/api/agent-loop/tools/run_code/toggle", headers=user_headers)
    assert forbidden.status_code == 403

    t1 = client.post("/api/agent-loop/tools/run_code/toggle", headers=admin_headers)
    assert t1.status_code == 200
    toggled_state = t1.json()["data"]["enabled"]
    t2 = client.post("/api/agent-loop/tools/run_code/toggle", headers=admin_headers)
    assert t2.status_code == 200
    assert t2.json()["data"]["enabled"] is (not toggled_state)


def test_logs_endpoint_admin_only_and_sanitized(client, admin_headers, user_headers):
    assert client.get("/api/logs?lines=10", headers=user_headers).status_code == 403
    assert client.get("/api/auth/users", headers=user_headers).status_code == 403

    resp = client.get("/api/logs?lines=10&log_type=backend", headers=admin_headers)
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert "exists" in data and "total_lines" in data and "showing" in data
    # 不暴露服务器绝对路径
    assert "/" not in data["file"] and "\\" not in data["file"]

    bad = client.get("/api/logs?log_type=invalid", headers=admin_headers)
    assert bad.status_code == 400


def test_upload_rejects_unsupported_extension(client, admin_headers):
    resp = client.post(
        "/api/documents/upload",
        files={"file": ("malware.exe", b"MZ...", "application/octet-stream")},
        headers=admin_headers,
    )
    assert resp.status_code == 400


def test_paper_compare_requires_at_least_two_papers(client, admin_headers):
    r0 = client.post(
        "/api/agent-loop/run",
        json={"goal": "对比论文", "research_mode": "paper_compare", "arxiv_ids": []},
        headers=admin_headers,
    )
    assert r0.status_code == 400

    r1 = client.post(
        "/api/agent-loop/run",
        json={"goal": "对比论文", "research_mode": "paper_compare", "arxiv_ids": ["1706.03762"]},
        headers=admin_headers,
    )
    assert r1.status_code == 400


def test_report_storage_isolation_preview_and_reference_sanitization(client, admin_headers, user_headers):
    raw_md = (
        "# **Pytest 验证报告**\n\n"
        "正文含 [假链接](#) 以及 [真实链接](https://arxiv.org/abs/1706.03762)。\n\n"
        "## 参考文献\n"
        "1. ZQX9999. [论文标题] — DOI: [若有]\n"
    )
    save_resp = client.post(
        "/api/reports/save",
        json={"topic": "Pytest 隔离报告", "content": raw_md, "format": "markdown", "mode": "single_paper"},
        headers=admin_headers,
    )
    assert save_resp.status_code == 200
    report_id = save_resp.json()["data"]["report_id"]

    # 管理员可见，且预览已去 Markdown 符号、时区为 +08:00
    list_resp = client.get("/api/reports/list?limit=10", headers=admin_headers)
    assert list_resp.status_code == 200
    matched = [r for r in list_resp.json()["data"] if r["id"] == report_id]
    assert len(matched) == 1
    assert "**" not in matched[0]["content_preview"]
    assert "#" not in matched[0]["content_preview"]
    assert "+08:00" in matched[0]["created_at"]

    # 保存正文已清除占位文献与 # 假链接
    get_resp = client.get(f"/api/reports/{report_id}", headers=admin_headers)
    assert get_resp.status_code == 200
    saved_content = get_resp.json()["data"]["content"]
    assert "](#)" not in saved_content
    assert "[论文标题]" not in saved_content
    assert "DOI: [若有]" not in saved_content
    assert "https://arxiv.org/abs/1706.03762" in saved_content

    # 普通用户完全隔离：列表看不到、详情 404、删除 404
    user_list = client.get("/api/reports/list?limit=50", headers=user_headers)
    assert all(r["id"] != report_id for r in user_list.json()["data"])
    assert client.get(f"/api/reports/{report_id}", headers=user_headers).status_code == 404
    assert client.delete(f"/api/reports/{report_id}", headers=user_headers).status_code == 404

    # 管理员自己可正常删除
    assert client.delete(f"/api/reports/{report_id}", headers=admin_headers).status_code == 200
    assert client.get(f"/api/reports/{report_id}", headers=admin_headers).status_code == 404


def test_qa_history_isolation_and_delete(client, admin_headers, user_headers):
    save_res = client.post(
        "/api/history/save-qa",
        json={
            "question": "请介绍 Transformer 注意力公式",
            "answer": "基于缩放点积注意力机制。\n\n## 参考来源\n1. ZQX9999. [论文标题] — DOI: [若有]",
            "session_id": "sess_admin_001",
        },
        headers=admin_headers,
    )
    assert save_res.status_code == 200
    qa_id = save_res.json()["data"]["id"]

    # 管理员可见且占位参考文献被剔除
    admin_hist = client.get("/api/history", headers=admin_headers)
    assert admin_hist.status_code == 200
    items = admin_hist.json()["data"]["qa_history"]
    target = [x for x in items if x["id"] == qa_id]
    assert len(target) == 1
    assert "[论文标题]" not in target[0]["messages"][-1]["content"]

    # 普通用户不可见、不可删除
    user_hist = client.get("/api/history", headers=user_headers)
    assert all(x["id"] != qa_id for x in user_hist.json()["data"]["qa_history"])
    assert client.delete(f"/api/history/qa/{qa_id}", headers=user_headers).status_code == 404

    # 管理员删除成功
    assert client.delete(f"/api/history/qa/{qa_id}", headers=admin_headers).status_code == 200
    assert client.delete(f"/api/history/qa/{qa_id}", headers=admin_headers).status_code == 404


def test_traces_chronological_sort_isolation_and_delete(client, admin_auth, user_auth):
    admin_uid = admin_auth["user"]["id"]
    traces_dir = os.path.join(os.getcwd(), "data", "traces")
    os.makedirs(traces_dir, exist_ok=True)

    # 故意让文件名顺序与时间顺序相反，验证按 started_at 倒序而非按文件名倒序
    samples = [
        ("zzz_old1", "2026-12-30T19:42:00+08:00"),
        ("aaa_new3", "2026-12-30T20:15:00+08:00"),
        ("mmm_mid2", "2026-12-30T19:51:00+08:00"),
    ]
    created_paths = []
    try:
        for tid, ts in samples:
            p = os.path.join(traces_dir, f"{tid}.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "trace_id": tid,
                        "user_id": admin_uid,
                        "goal": f"goal {tid}",
                        "status": "completed",
                        "total_tokens": 120,
                        "started_at": ts,
                        "finished_at": ts,
                        "steps": [],
                    },
                    f,
                )
            created_paths.append(p)

        list_res = client.get("/api/agent-loop/traces", headers=admin_auth["headers"])
        assert list_res.status_code == 200
        ids = [t["trace_id"] for t in list_res.json()["data"]["traces"] if t["trace_id"] in {"zzz_old1", "aaa_new3", "mmm_mid2"}]
        assert ids == ["aaa_new3", "mmm_mid2", "zzz_old1"]

        # 普通用户隔离
        user_res = client.get("/api/agent-loop/traces", headers=user_auth["headers"])
        assert all(t["trace_id"] not in {"zzz_old1", "aaa_new3", "mmm_mid2"} for t in user_res.json()["data"]["traces"])
        assert client.get("/api/agent-loop/aaa_new3/trace", headers=user_auth["headers"]).status_code == 404
        assert client.delete("/api/agent-loop/traces/aaa_new3", headers=user_auth["headers"]).status_code == 404

        # 管理员删除轨迹成功
        assert client.delete("/api/agent-loop/traces/aaa_new3", headers=admin_auth["headers"]).status_code == 200
        assert client.get("/api/agent-loop/aaa_new3/trace", headers=admin_auth["headers"]).status_code == 404
    finally:
        for p in created_paths:
            if os.path.exists(p):
                os.remove(p)
