"""
PaperPilot 学术垂直能力单元测试、安全测试与 API 集成测试
（全离线可复现，不依赖外部付费 API）
"""
from __future__ import annotations

import fitz
import pytest

from agents.document import parse_academic_pdf_sync
from services.paper_service import (
    PaperService,
    extract_arxiv_ids,
    generate_bibtex_entry,
    normalize_arxiv_id,
    parse_arxiv_atom_xml,
    strip_arxiv_version,
)
from tools.citation_verifier import verify_report_citations


SAMPLE_ARXIV_ATOM = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
  <entry>
    <id>http://arxiv.org/abs/1706.03762v7</id>
    <updated>2023-08-02T00:41:18Z</updated>
    <published>2017-06-12T17:57:34Z</published>
    <title>Attention Is All You Need</title>
    <summary>We propose the Transformer, based solely on attention mechanisms.</summary>
    <author><name>Ashish Vaswani</name></author>
    <author><name>Noam Shazeer</name></author>
    <arxiv:primary_category term="cs.CL"/>
    <category term="cs.CL"/>
    <category term="cs.LG"/>
    <link title="pdf" href="http://arxiv.org/pdf/1706.03762v7" rel="related" type="application/pdf"/>
  </entry>
</feed>"""


def test_arxiv_id_normalization_and_ssrf_rejection():
    assert normalize_arxiv_id("2310.06825") == "2310.06825"
    assert normalize_arxiv_id("arXiv:1706.03762v7") == "1706.03762v7"
    assert normalize_arxiv_id("https://arxiv.org/abs/2401.12345v2") == "2401.12345v2"
    assert normalize_arxiv_id("https://arxiv.org/pdf/2401.12345.pdf") == "2401.12345"
    assert strip_arxiv_version("1706.03762v7") == "1706.03762"

    for malicious in [
        "",
        "../../etc/passwd",
        "http://127.0.0.1:8081/health",
        "https://evil.example.com/1706.03762.pdf",
        "1706.03762; cat /etc/passwd",
    ]:
        with pytest.raises(ValueError):
            normalize_arxiv_id(malicious)

    found = extract_arxiv_ids("参考 [arXiv:1706.03762] 与 https://arxiv.org/abs/2310.06825v1 和 [arXiv:1706.03762]")
    assert found == ["1706.03762", "2310.06825"]


def test_arxiv_xml_parsing_and_bibtex_generation():
    papers = parse_arxiv_atom_xml(SAMPLE_ARXIV_ATOM)
    assert len(papers) == 1
    paper = papers[0]
    assert paper["arxiv_id"] == "1706.03762"
    assert paper["versioned_id"] == "1706.03762v7"
    assert paper["primary_category"] == "cs.CL"
    assert paper["pdf_url"].startswith("https://")
    assert paper["bibtex_key"] == "vaswani2017attention"
    assert "@article{vaswani2017attention," in paper["bibtex"]
    assert "eprint={1706.03762}" in paper["bibtex"]

    bib = generate_bibtex_entry(paper)
    assert "archivePrefix={arXiv}" in bib


@pytest.mark.asyncio
async def test_openalex_circuit_breaker_on_429(tmp_path, monkeypatch):
    svc = PaperService(papers_dir=str(tmp_path))
    calls = {"count": 0}

    class _MockResp:
        status_code = 429

    class _MockClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url):
            calls["count"] += 1
            return _MockResp()

    import httpx
    monkeypatch.setattr(httpx, "AsyncClient", _MockClient)

    r1 = await svc.enrich_citation_metrics("1706.03762")
    assert r1["citation_source"] == "arxiv_only_rate_limited"
    assert calls["count"] == 1

    # 熔断开启后第二次调用不应再发 HTTP 请求
    r2 = await svc.enrich_citation_metrics("2310.06825")
    assert r2["citation_source"] == "arxiv_only_circuit_open"
    assert calls["count"] == 1


def test_two_column_academic_pdf_parser_order_and_noise_reduction(tmp_path):
    pdf_path = tmp_path / "two_col_paper.pdf"
    doc = fitz.open()
    page1 = doc.new_page(width=612, height=792)
    page1.insert_textbox(fitz.Rect(50, 60, 560, 100), "PaperPilot: Academic Dual-Column Benchmark", fontsize=16)
    page1.insert_textbox(fitz.Rect(50, 120, 290, 210), "Abstract\nStructured academic parsing saves context budget.", fontsize=10)
    page1.insert_textbox(fitz.Rect(50, 230, 290, 360), "1. Introduction\nLEFT_COLUMN_FIRST introduces key challenges.", fontsize=10)
    page1.insert_textbox(fitz.Rect(320, 120, 560, 250), "2. Method\nRIGHT_COLUMN_SECOND details coordinate column sorting.", fontsize=10)
    page1.insert_textbox(fitz.Rect(320, 270, 560, 400), "3. Experiments\nResults show 97.5% accuracy on double-column layouts.", fontsize=10)
    page1.insert_textbox(fitz.Rect(290, 755, 320, 775), "1", fontsize=9)

    page2 = doc.new_page(width=612, height=792)
    page2.insert_textbox(fitz.Rect(50, 80, 560, 150), "4. Conclusion\nClean section chunks improve agent grounding.", fontsize=10)
    refs = "\n".join([f"[{i}] Researcher {i}. Benchmark paper {i}, ICML 2024." for i in range(1, 25)])
    page2.insert_textbox(fitz.Rect(50, 180, 560, 720), f"References\n{refs}", fontsize=9)
    doc.save(str(pdf_path))
    doc.close()

    parsed = parse_academic_pdf_sync(str(pdf_path), strip_references=True)
    assert parsed["page_count"] == 2
    assert parsed["is_two_column"] is True
    txt = parsed["structured_text"]
    assert txt.index("LEFT_COLUMN_FIRST") < txt.index("RIGHT_COLUMN_SECOND")
    assert "[P1]" in txt and "[P2]" in txt
    assert "Benchmark paper 15" not in txt
    assert parsed["references_count"] >= 10
    assert parsed["stats"]["compression_ratio"] > 0.2

    method_only = parse_academic_pdf_sync(str(pdf_path), target_sections=["method"])
    assert len(method_only["sections"]) == 1
    assert method_only["sections"][0]["key"] == "method"


def test_citation_verifier_grounding_and_hallucination_detection():
    report = (
        "Transformer [arXiv:1706.03762] [P2] 奠定了自注意力基础，"
        "但此处混入了一个未检索过的伪造引用 [arXiv:9999.88888]。"
    )
    res = verify_report_citations(
        report,
        known_arxiv_ids=["1706.03762"],
        extra_papers={
            "1706.03762": {
                "title": "Attention Is All You Need",
                "authors": ["Ashish Vaswani"],
                "published": "2017-06-12",
            }
        },
    )
    assert res["status"] == "warning"
    assert res["verified_ids"] == ["1706.03762"]
    assert res["unverified_ids"] == ["9999.88888"]
    assert res["grounding_rate"] == 0.5
    assert res["page_anchors_count"] == 1
    assert "@article{" in res["bibtex"]

    clean_res = verify_report_citations(
        "本文核心实验见表 1 [P4]，方法沿用 [arXiv:1706.03762]。",
        known_arxiv_ids=["1706.03762"],
        paper_page_counts={"1706.03762": 15},
        strict_scope=True,
    )
    assert clean_res["status"] == "verified"
    assert clean_res["grounding_rate"] == 1.0

    # 作者/年份张冠李戴检测
    mismatch_res = verify_report_citations(
        "Smith et al. (2022) [arXiv:1706.03762] 提出了自注意力架构。",
        known_arxiv_ids=["1706.03762"],
        extra_papers={
            "1706.03762": {
                "title": "Attention Is All You Need",
                "authors": ["Ashish Vaswani", "Noam Shazeer"],
                "published": "2017-06-12",
            }
        },
        strict_scope=True,
    )
    assert mismatch_res["status"] == "warning"
    assert "author_year_mismatch" in mismatch_res["issue_types"]
    assert mismatch_res["metadata_mismatches_count"] >= 1

    # 页码锚点越界检测
    oob_res = verify_report_citations(
        "消融实验见表 5 [P42] [arXiv:1706.03762]。",
        known_arxiv_ids=["1706.03762"],
        paper_page_counts={"1706.03762": 15},
        strict_scope=True,
    )
    assert oob_res["status"] == "warning"
    assert "page_anchor_out_of_bounds" in oob_res["issue_types"]

    # 严格作用域跨论文未检索污染检测
    cross_res = verify_report_citations(
        "对比未在本轮检索池中的论文 [arXiv:2305.10601]。",
        known_arxiv_ids=["1706.03762"],
        strict_scope=True,
    )
    assert cross_res["status"] == "warning"
    assert "cross_paper_unretrieved" in cross_res["issue_types"]


def test_papers_api_routes_and_security(client):
    # 1. 启动后应注册 11 个内置工具（含 3 个学术垂类工具）
    tools_resp = client.get("/api/agent-loop/tools")
    assert tools_resp.status_code == 200
    tool_names = {t["name"] for t in tools_resp.json()["data"]["tools"]}
    assert {"arxiv_search", "fetch_arxiv_paper", "verify_citations"}.issubset(tool_names)
    assert len(tool_names) >= 11

    # 2. PPT 模板应包含学术组会/综述/答辩模板
    tpl_resp = client.get("/api/ppt/templates")
    assert tpl_resp.status_code == 200
    tpl_names = [t["name"] for t in tpl_resp.json()["data"]]
    assert "组会论文精读" in tpl_names
    assert "文献综述汇报" in tpl_names

    # 3. /api/papers/fetch 与 /api/agent-loop/run 拦截非法 arXiv ID / 路径穿越
    bad_fetch = client.post("/api/papers/fetch", json={"arxiv_id": "../../etc/passwd"})
    assert bad_fetch.status_code == 400

    bad_run_id = client.post(
        "/api/agent-loop/run",
        json={"goal": "精读论文", "arxiv_ids": ["http://127.0.0.1/secret"]},
    )
    assert bad_run_id.status_code == 400

    bad_run_file = client.post(
        "/api/agent-loop/run",
        json={"goal": "对比文档", "file_paths": ["../../backend/.env"]},
    )
    assert bad_run_file.status_code == 400

    # 4. 引用溯源核验接口
    ver_resp = client.post(
        "/api/papers/verify-citations",
        json={
            "report_text": "结合 [arXiv:1706.03762] [P3] 的多头注意力机制。",
            "known_arxiv_ids": ["1706.03762"],
        },
    )
    assert ver_resp.status_code == 200
    vdata = ver_resp.json()["data"]
    assert vdata["status"] == "verified"
    assert vdata["grounding_rate"] == 1.0
    assert "@article{" in vdata["bibtex"]

    # 5. 保存带学术元数据的报告并在列表接口回显
    save_resp = client.post(
        "/api/reports/save",
        json={
            "topic": "Transformer 精读测试",
            "content": "# Transformer 精读\n核心结论 [arXiv:1706.03762] [P2]",
            "format": "markdown",
            "mode": "single_paper",
            "metadata": {
                "research_mode": "single_paper",
                "paper_ids": ["1706.03762"],
                "citation_report": vdata,
                "bibtex": vdata["bibtex"],
            },
        },
    )
    assert save_resp.status_code == 200
    rid = save_resp.json()["data"]["report_id"]

    list_resp = client.get("/api/reports/list?limit=10")
    assert list_resp.status_code == 200
    matched = [item for item in list_resp.json()["data"] if item["id"] == rid]
    assert len(matched) == 1
    assert matched[0]["research_mode"] == "single_paper"
    assert matched[0]["paper_ids"] == ["1706.03762"]
    assert matched[0]["grounding_rate"] == 1.0
    assert matched[0]["has_bibtex"] is True

    # 清理测试报告
    del_resp = client.delete(f"/api/reports/{rid}")
    assert del_resp.status_code == 200
