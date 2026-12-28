"""
API 集成测试（无外部计费调用，聚焦路由契约、生命周期注册与存储读写）
"""

import pytest


def test_root_and_health(client):
    r_root = client.get("/")
    assert r_root.status_code == 200
    assert "version" in r_root.json()

    r_health = client.get("/health")
    assert r_health.status_code == 200
    body = r_health.json()
    assert body["status"] == "healthy"
    assert body["checks"]["tools_registered"] >= 8

    r_api_health = client.get("/api/health")
    assert r_api_health.status_code == 200
    assert r_api_health.json()["status"] == "healthy"


def test_tools_registered_at_startup_and_toggle(client):
    resp = client.get("/api/agent-loop/tools")
    assert resp.status_code == 200
    tools = resp.json()["data"]["tools"]
    names = {t["name"] for t in tools}
    assert {"web_search", "read_file", "write_file", "run_code", "generate_report", "modify_report", "generate_ppt", "ask_user"}.issubset(names)

    t1 = client.post("/api/agent-loop/tools/run_code/toggle")
    assert t1.status_code == 200
    toggled_state = t1.json()["data"]["enabled"]
    # 恢复原状态
    t2 = client.post("/api/agent-loop/tools/run_code/toggle")
    assert t2.status_code == 200
    assert t2.json()["data"]["enabled"] is (not toggled_state)


def test_logs_endpoint_and_validation(client):
    resp = client.get("/api/logs?lines=10&log_type=backend")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert "exists" in data and "total_lines" in data and "showing" in data

    bad = client.get("/api/logs?log_type=invalid")
    assert bad.status_code == 400


def test_upload_rejects_unsupported_extension(client):
    resp = client.post(
        "/api/documents/upload",
        files={"file": ("malware.exe", b"MZ...", "application/octet-stream")},
    )
    assert resp.status_code == 400


def test_report_storage_crud_lifecycle(client):
    save_resp = client.post(
        "/api/reports/save",
        json={"topic": "Pytest 验证报告", "content": "# 标题\n\n" + "内容" * 200, "format": "markdown", "mode": "ai"},
    )
    assert save_resp.status_code == 200
    report_id = save_resp.json()["data"]["report_id"]

    list_resp = client.get("/api/reports/list?limit=10")
    assert list_resp.status_code == 200
    items = list_resp.json()["data"]
    matched = [r for r in items if r["id"] == report_id]
    assert len(matched) == 1
    assert len(matched[0]["content_preview"]) <= 305

    get_resp = client.get(f"/api/reports/{report_id}")
    assert get_resp.status_code == 200
    assert get_resp.json()["data"]["topic"] == "Pytest 验证报告"

    del_resp = client.delete(f"/api/reports/{report_id}")
    assert del_resp.status_code == 200

    gone_resp = client.get(f"/api/reports/{report_id}")
    assert gone_resp.status_code == 404


def test_ppt_templates_and_history_endpoints(client):
    tpl = client.get("/api/ppt/templates")
    assert tpl.status_code == 200
    assert tpl.json()["success"] is True

    hist = client.get("/api/history")
    assert hist.status_code == 200
    assert hist.json()["success"] is True
