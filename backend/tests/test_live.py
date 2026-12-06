"""Offline unit and end-to-end tests for Live CLI + structured chat adapters."""
import asyncio
import json
import os
import secrets
import stat
import sys
import tempfile
import threading
import unittest
from contextlib import contextmanager
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from backend.errors import Failure
from backend.live import Live
from backend.models import Source
from backend.tests.test_backend import frames, round_body, server


def _make_stub_cli(directory: Path, py_body: str) -> str:
    """Create a cross-platform executable CLI stub (no external network)."""
    script = directory / "stub_cli.py"
    script.write_text(py_body, encoding="utf-8")
    if os.name == "nt":
        wrapper = directory / "stub_cli.cmd"
        wrapper.write_text(f'@echo off\r\nset PYTHONUTF8=1\r\n"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
        return str(wrapper)
    wrapper = directory / "stub_cli.sh"
    wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return str(wrapper)


@contextmanager
def mock_llm_server(handler_fn):
    """Run a loopback HTTP server simulating an OpenAI-compatible chat endpoint."""
    requests_log = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            body = json.loads(raw.decode("utf-8"))
            requests_log.append({
                "path": self.path,
                "auth": self.headers.get("Authorization"),
                "body": body,
            })
            status, payload = handler_fn(len(requests_log), body, self.headers)
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, fmt, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}/v1/chat/completions", requests_log
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(5)


def _sample_map_draft(source_ids=("s1", "s2")):
    return {
        "axes": {
            "x": {"label": "责任范围", "low_label": "局部编码", "high_label": "系统交付"},
            "y": {"label": "时间尺度", "low_label": "当下效率", "high_label": "长期梯队"},
        },
        "viewpoints": [
            {
                "id": "v1",
                "label": "模板自动化",
                "conclusion": "可自动验证的样板任务正在向工具转移。",
                "premises": ["需求边界清晰且具备自动化测试。"],
                "blind_spots": ["忽略需求澄清与线上排障责任。"],
                "x": -0.7,
                "y": -0.6,
                "source_ids": [source_ids[0]],
            },
            {
                "id": "v2",
                "label": "评审与梯队",
                "conclusion": "资深工程师仍需投入时间评审并培养接班维护者。",
                "premises": ["团队需要对复杂系统做长期演进与故障兜底。"],
                "blind_spots": ["短期交付压力下企业未必愿意承担培养成本。"],
                "x": 0.7,
                "y": 0.8,
                "source_ids": [source_ids[-1]],
            },
        ],
    }


class LiveAdapterTests(unittest.TestCase):
    def _configured_live(self, cli_path: str, url: str = "https://api.example.invalid/v1/chat/completions"):
        live = Live()
        live.cli = cli_path
        live.access = "zh_secret_" + secrets.token_hex(8)
        live.url = url
        live.key = "sk_secret_" + secrets.token_hex(8)
        live.model = "test-json-model"
        return live

    def test_ready_rejects_invalid_configurations(self):
        with tempfile.TemporaryDirectory() as tmp:
            cli = _make_stub_cli(Path(tmp), "import sys; sys.exit(0)")
            base = self._configured_live(cli)
            base.ready()  # Valid configuration passes.

            bad_cli = self._configured_live("relative/path/cli")
            with self.assertRaises(Failure) as ctx:
                bad_cli.ready()
            self.assertEqual(ctx.exception.problem.code, "SOURCE_UNAVAILABLE")

            for bad_url in (
                "http://api.example.invalid/v1/chat",
                "https://user:pass@api.example.invalid/v1/chat",
                "https://api.example.invalid/v1/chat?foo=bar",
                "https://api.example.invalid/v1/chat#frag",
            ):
                bad = self._configured_live(cli, url=bad_url)
                with self.subTest(url=bad_url), self.assertRaises(Failure) as ctx:
                    bad.ready()
                self.assertEqual(ctx.exception.problem.code, "MODEL_UNAVAILABLE")

    def test_cli_search_success_env_isolation_and_error_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            stub_code = """
import json, os, sys
mode = os.environ.get("ZHIHU_ACCESS_SECRET", "")
assert "UNRELATED_PARENT_SECRET" not in os.environ, "leaked parent env"
query = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--query=")), "")
if query == "rate-exit":
    sys.exit(4)
if query == "down-exit":
    sys.exit(5)
if query == "rate-code":
    print(json.dumps({"Code": 30001, "Data": {"Items": []}}))
    sys.exit(0)
if query == "bad-json":
    print("{not-json")
    sys.exit(0)
if query == "overflow":
    sys.stdout.write("x" * 300000)
    sys.stdout.flush()
    sys.exit(0)
if query == "hang":
    import time
    time.sleep(30)
    sys.exit(0)
payload = {
    "Code": 0,
    "Data": {
        "Items": [
            {
                "Title": "<b>AI</b> 与初级岗位",
                "Url": "https://www.zhihu.com/question/1001?utm_source=test",
                "ContentText": "<p>团队用自动化测试校验生成代码。</p>",
            },
            {
                "Title": "重复链接应去重",
                "Url": "https://www.zhihu.com/question/1001",
                "ContentText": "重复项",
            },
            {
                "Title": "外站链接应忽略",
                "Url": "https://evil.example/question/1",
                "ContentText": "不应入选",
            },
            {
                "Title": "专栏实践总结",
                "Url": "https://zhuanlan.zhihu.com/p/2002",
                "ContentText": "资深工程师投入代码评审与梯队培养。",
            },
        ]
    },
}
print(json.dumps(payload, ensure_ascii=False))
"""
            cli = _make_stub_cli(tmp_dir, stub_code)
            live = self._configured_live(cli)

            with patch.dict(os.environ, {"UNRELATED_PARENT_SECRET": "must-not-leak"}):
                sources = asyncio.run(live.search("AI 会取代初级程序员吗？"))
            self.assertEqual(len(sources), 2)
            self.assertEqual(sources[0].id, "s1")
            self.assertEqual(sources[0].title, "AI 与初级岗位")
            self.assertEqual(sources[0].url, "https://www.zhihu.com/question/1001?utm_source=test")
            self.assertEqual(sources[0].excerpt, "团队用自动化测试校验生成代码。")
            self.assertEqual(sources[1].id, "s2")
            self.assertEqual(sources[1].url, "https://zhuanlan.zhihu.com/p/2002")

            for query, expected_code in (
                ("rate-exit", "RATE_LIMITED"),
                ("down-exit", "SOURCE_UNAVAILABLE"),
                ("rate-code", "RATE_LIMITED"),
                ("bad-json", "SOURCE_UNAVAILABLE"),
                ("overflow", "SOURCE_UNAVAILABLE"),
            ):
                with self.subTest(query=query), self.assertRaises(Failure) as ctx:
                    asyncio.run(live.search(query))
                self.assertEqual(ctx.exception.problem.code, expected_code)

            async def run_and_cancel():
                task = asyncio.create_task(live.search("hang"))
                await asyncio.sleep(0.15)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task

            asyncio.run(run_and_cancel())

    def test_generate_repair_retry_rate_limit_and_secret_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            cli = _make_stub_cli(Path(tmp), "import sys; sys.exit(0)")
            sources = [
                Source(id="s1", title="材料一", url="https://www.zhihu.com/question/1", excerpt="摘要一"),
                Source(id="s2", title="材料二", url="https://www.zhihu.com/question/2", excerpt="摘要二"),
            ]

            # 1. Attempt 1 cites unknown source_id -> auto-repair succeeds on attempt 2.
            def repair_handler(attempt, body, headers):
                if attempt == 1:
                    bad = _sample_map_draft(source_ids=("s999", "s2"))
                    return 200, {"choices": [{"message": {"content": json.dumps(bad, ensure_ascii=False)}}]}
                good = _sample_map_draft(source_ids=("s1", "s2"))
                return 200, {"choices": [{"message": {"content": json.dumps(good, ensure_ascii=False)}}]}

            with mock_llm_server(repair_handler) as (url, reqs):
                live = self._configured_live(cli, url=url)
                analysis = asyncio.run(live.analyze("AI 会取代初级程序员吗？", sources, datetime.now(UTC)))
                self.assertEqual(len(reqs), 2)
                self.assertIn("上次校验失败", reqs[1]["body"]["messages"][0]["content"])
                self.assertEqual(analysis.mode, "live")
                self.assertEqual(analysis.evidence_status, "limited")
                self.assertEqual(len(analysis.viewpoints), 2)

            # 2. HTTP 429 must fail fast without retrying.
            def rate_handler(attempt, body, headers):
                return 429, {"error": "rate_limited"}

            with mock_llm_server(rate_handler) as (url, reqs):
                live = self._configured_live(cli, url=url)
                with self.assertRaises(Failure) as ctx:
                    asyncio.run(live.analyze("AI 会取代初级程序员吗？", sources, datetime.now(UTC)))
                self.assertEqual(ctx.exception.problem.code, "RATE_LIMITED")
                self.assertEqual(len(reqs), 1)

            # 3. Secret echoed in model output is rejected as INVALID_INPUT (triggers failure).
            secret_box = {}

            def leak_handler(attempt, body, headers):
                bad = _sample_map_draft(source_ids=("s1", "s2"))
                bad["viewpoints"][0]["conclusion"] = f"泄露 {secret_box['key']}"
                return 200, {"choices": [{"message": {"content": json.dumps(bad, ensure_ascii=False)}}]}

            with mock_llm_server(leak_handler) as (url, _):
                live = self._configured_live(cli, url=url)
                secret_box["key"] = live.key
                with self.assertRaises(Failure) as ctx:
                    asyncio.run(live.analyze("AI 会取代初级程序员吗？", sources, datetime.now(UTC)))
                self.assertEqual(ctx.exception.problem.code, "INVALID_INPUT")

    def test_end_to_end_live_analyze_and_roundtable_stream(self):
        with tempfile.TemporaryDirectory() as tmp:
            cli_stub = """
import json
print(json.dumps({
    "Code": 0,
    "Data": {
        "Items": [
            {"Title": "样板编码测试", "Url": "https://www.zhihu.com/question/501", "ContentText": "有自动化测试时样板代码更容易交付。"},
            {"Title": "团队梯队培养", "Url": "https://zhuanlan.zhihu.com/p/502", "ContentText": "长期系统维护依赖资深成员带新人。"}
        ]
    }
}, ensure_ascii=False))
"""
            cli = _make_stub_cli(Path(tmp), cli_stub)

            def llm_handler(attempt, body, headers):
                if attempt == 1:
                    payload = _sample_map_draft(source_ids=("s1", "s2"))
                elif attempt == 2:
                    payload = {
                        "text": "若要求团队兼顾新人培养，短期内需预留评审与结对工时。",
                        "viewpoint_id": "v1",
                        "premise": "需求边界清晰且具备自动化测试。",
                        "basis": "source",
                        "source_ids": ["s1"],
                    }
                elif attempt == 3:
                    payload = {
                        "text": "可跟踪上线后三个月内的返工率与新人独立排障比例。",
                        "viewpoint_id": "v2",
                        "premise": "团队需要对复杂系统做长期演进与故障兜底。",
                        "basis": "source",
                        "source_ids": ["s2"],
                    }
                elif attempt == 4:
                    payload = {
                        "text": "若业务为一次性外包项目，长期梯队假设可能并不成立。",
                        "viewpoint_id": "v2",
                        "premise": "团队需要对复杂系统做长期演进与故障兜底。",
                        "basis": "推演（无直接来源）",
                        "source_ids": [],
                    }
                else:
                    payload = {
                        "assumptions_challenged": [
                            "需求边界清晰且具备自动化测试。",
                            "团队需要对复杂系统做长期演进与故障兜底。",
                        ],
                        "revised_takeaway": "短期样板任务可借助工具提效，但长期维护仍需明确梯队培养机制。",
                        "next_question": "团队能否量化新人参与评审后的故障率变化？",
                    }
                return 200, {"choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}]}

            with mock_llm_server(llm_handler) as (url, _):
                live = self._configured_live(cli, url=url)
                # Override ready() only for loopback HTTP in test; HTTPS check is covered in test_ready_rejects_invalid_configurations.
                live.ready = lambda: None
                with server(live=live, budget=10) as client:
                    out = frames(client.post("/api/analyze", json={"question": "AI 会取代初级程序员吗？", "mode": "live"}))
                    self.assertEqual([r[0] for r in out], ["status", "status", "analysis", "done"])
                    snap = out[2][1]
                    self.assertEqual(snap["mode"], "live")
                    self.assertEqual(len(snap["sources"]), 2)
                    self.assertTrue(all(s["url"].startswith("https://") for s in snap["sources"]))
                    self.assertTrue(out[-1][1]["ok"])

                    turns = frames(client.post("/api/roundtable", json=round_body(snap["analysis_id"])))
                    self.assertEqual([r[0] for r in turns], ["status", "speaker", "speaker", "speaker", "summary", "done"])
                    self.assertEqual([r[1]["basis"] for r in turns[1:4]], ["source", "source", "推演（无直接来源）"])
                    self.assertEqual([r[1]["source_ids"] for r in turns[1:4]], [["s1"], ["s2"], []])
                    self.assertTrue(turns[-1][1]["ok"])


if __name__ == "__main__":
    unittest.main()
