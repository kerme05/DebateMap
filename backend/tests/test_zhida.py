"""Offline adapter tests. The fake CLI boundary never accesses a network or key store."""
import json
import os
import secrets
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from backend.errors import Failure
from backend.live import Live, OUTPUT_LIMIT
from backend.models import Summary


class AdapterTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        with patch.dict(os.environ, {}, clear=True):
            self.live = Live()
        self.live.cli = sys.executable
        self.live.provider = "zhida"
        self.live.access = secrets.token_hex(20)

    async def test_request_shape_cleanup_and_single_repair(self):
        item = {"assumptions_challenged": ["人工前提"], "revised_takeaway": "人工判断", "next_question": "下一步？"}
        paths = []

        async def run(args, failure):
            self.assertEqual(args[:-1], ["http", "request", "--method", "POST", "--url",
                                         "https://developer.zhihu.com/v1/chat/completions", "--body-file"])
            path = Path(args[-1])
            paths.append(path)
            raw = path.read_text(encoding="utf-8")
            self.assertNotIn(self.live.access, raw)
            body = json.loads(raw)
            self.assertEqual(set(body), {"model", "messages", "stream"})
            self.assertEqual(body["model"], "zhida-fast-1p5")
            self.assertIs(body["stream"], False)
            self.assertEqual([m["role"] for m in body["messages"]], ["system", "user"])
            content = "{}" if len(paths) == 1 else json.dumps(item)
            wrapper = {"http_status": 200, "body": {"choices": [{"message": {"content": content}}]}}
            return 0, json.dumps(wrapper).encode()

        self.live.url = "https://unused.invalid"
        self.live.ready()
        with patch.object(self.live, "run_cli", side_effect=run), patch.object(self.live, "generic", side_effect=AssertionError):
            result = await self.live.generate(Summary, "人工任务", {}, lambda value: value)
        self.assertEqual(result.model_dump(), item)
        self.assertEqual(len(paths), 2)
        self.assertTrue(all(not path.parent.exists() for path in paths))

    async def test_upstream_failures_stop_without_retry(self):
        for rc, obj, code in [(4, {}, "RATE_LIMITED"), (3, {}, "MODEL_UNAVAILABLE"),
                              (5, {"ok": False, "error": {"code": "TIMEOUT"}}, "MODEL_TIMEOUT"),
                              (5, {"ok": False, "error": {"code": "NETWORK_ERROR"}}, "MODEL_UNAVAILABLE"),
                              (3, {"http_status": 403, "body": "private diagnostic"}, "MODEL_UNAVAILABLE"),
                              (6, {"http_status": 307}, "MODEL_UNAVAILABLE"),
                              (0, {"http_status": 200, "body_incomplete": True}, "MODEL_UNAVAILABLE")]:
            with patch.object(self.live, "run_cli", return_value=(rc, json.dumps(obj).encode())) as run:
                with self.assertRaises(Failure) as cm:
                    await self.live.generate(Summary, "人工任务", {}, lambda value: value)
                self.assertEqual(cm.exception.problem.code, code)
                if obj.get("http_status") == 403:
                    self.assertIn("HTTP 403", cm.exception.problem.message)
                    self.assertNotIn("private diagnostic", cm.exception.problem.message)
                run.assert_awaited_once()

    async def test_platform_spawn_and_cleanup_on_overflow(self):
        for platform in ("nt", "posix"):
            proc = Mock(returncode=None, pid=42)
            proc.stdout.read = AsyncMock(side_effect=[b"x" * (OUTPUT_LIMIT + 1), b""])
            proc.wait = AsyncMock()
            with patch.dict(os.environ, {"SystemRoot": "WindowsRoot", "UNRELATED": "unused"}), \
                    patch("backend.live.os.name", platform), \
                    patch("asyncio.create_subprocess_exec", return_value=proc) as spawn, \
                    patch("backend.live.signal.SIGKILL", 9, create=True), \
                    patch("backend.live.os.killpg", create=True) as killpg:
                with self.assertRaises(Failure):
                    await self.live.run_cli(["search", "zhihu", "--query=test"], "SOURCE_UNAVAILABLE")
                opts = spawn.await_args.kwargs
                self.assertEqual(opts["start_new_session"], platform != "nt")
                self.assertNotIn("UNRELATED", opts["env"])
                if platform == "nt":
                    self.assertEqual(set(opts["env"]), {"SystemRoot", "ZHIHU_ACCESS_SECRET"})
                    proc.kill.assert_called_once()
                    killpg.assert_not_called()
                else:
                    killpg.assert_called_once()
                proc.wait.assert_awaited_once()

    async def test_generic_credential_isolation(self):
        self.live.provider = "generic"
        self.live.url = "https://model.invalid/chat"
        self.live.model = "local-test"
        self.live.key = self.live.access
        with self.assertRaises(Failure):
            self.live.ready()
        with self.assertRaises(Failure):
            await self.live.generic(None, [])
        self.live.key = secrets.token_hex(20)
        self.live.ready()

    async def test_json_fences_and_safe_failure_categories(self):
        value = {"assumptions_challenged": ["测试前提"], "revised_takeaway": "修正", "next_question": "问题"}
        raw = json.dumps(value, ensure_ascii=False)
        def wrap(text):
            return {"choices": [{"message": {"content": text, "reasoning_content": "private-marker"}}]}

        for text in (raw, "```json\n" + raw + "\n```", "\r\n```JSON\r\n" + raw + "\r\n```\n"):
            with patch.object(self.live, "zhida", return_value=wrap(text)) as request:
                result = await self.live.generate(Summary, "测试", {}, lambda obj: obj)
                self.assertEqual(result.model_dump(), value)
                request.assert_awaited_once()

        for doc, reason in [
            ({"choices": [{"message": {"reasoning_content": raw}}]}, "回复结构"),
            ({"choices": [{"finish_reason": "length", "message": {"content": raw}}]}, "截断"),
            (wrap("private-marker\n" + raw), "JSON 语法"),
            (wrap("```json\n" + raw + "\n```\n```json\n" + raw + "\n```"), "JSON 语法"),
            (wrap('{"private-marker":1,"private-marker":2}'), "JSON 语法"),
            (wrap(json.dumps({**value, "next_question": [123], "private-marker": 1})), "next_question"),
        ]:
            with self.subTest(reason=reason), patch.object(self.live, "zhida", return_value=doc) as request:
                with self.assertRaises(Failure) as cm:
                    await self.live.generate(Summary, "测试", {}, lambda obj: obj)
                self.assertEqual(cm.exception.problem.code, "INVALID_MODEL_OUTPUT")
                self.assertIn(reason, cm.exception.problem.message)
                self.assertNotIn("private-marker", cm.exception.problem.message)
                self.assertEqual(request.await_count, 2)
                repair = request.await_args.args[0][0]["content"]
                self.assertIn(reason, repair)
                self.assertNotIn("private-marker", repair)

    async def test_zhida_wrapper_is_unique_and_unambiguous(self):
        from backend.live import model_json

        raw = '{"conclusion":"保留正文中的括号 {} 与引用 [1]"}'
        expected = json.loads(raw)
        fence = '```json\n' + raw + '\n```'
        for wrapped in ("整理如下：\n" + fence + "\n以上为分析。[^1]",
                        "以下是JSON结果：\n" + raw, "分析结果：" + raw):
            self.assertEqual(model_json(wrapped, allow_wrapper=True), expected)
            with self.assertRaises(ValueError):
                model_json(wrapped)
        for ambiguous in (raw + "\n" + fence, fence + "\n" + raw,
                          fence + "\n" + fence, fence + "\n[{}]",
                          "文字" + raw, "注释\n" + fence.replace("```json", "```"),
                          "JSON：" + raw + " #1", fence.replace(raw, '{"x":0,"x":1}'),
                          fence.replace(raw, '{"x":1,}'), fence.replace(raw, '{"x":[1}')):
            with self.subTest(ambiguous=ambiguous), self.assertRaises(ValueError):
                model_json(ambiguous, allow_wrapper=True)

    async def test_short_line_protocol_checks_complete_rows_coordinates_and_citations(self):
        from datetime import UTC, datetime
        from backend.models import Source

        source = Source(id="s1", url="https://www.zhihu.com/question/123", title="离线测试",
                        excerpt="人工构造的输入")
        lines = "X|任务|实现|维护\nY|周期|近期|长期\nV|培养|需要导师|有指导时间|样本有限|?|0.4|s1|END"
        cases = [(lines, True), ("引言\n" + lines, False), (lines.replace("s1|END", "s2|END"), False),
                 (lines.replace("s1|END", "s1,s1|END"), False), (lines.replace("|0.4|", "|nan|"), False),
                 (lines.replace("|0.4|", "|2|"), False), (lines.removesuffix("|END"), False)]
        for content, valid in cases:
            doc = {"choices": [{"message": {"content": content}}]}
            with self.subTest(content=content), patch.object(self.live, "zhida", return_value=doc) as req:
                if valid:
                    result = await self.live.analyze("离线测试议题", [source], datetime.now(UTC))
                    self.assertEqual(result.viewpoints[0].source_ids, ["s1"])
                    self.assertIsNone(result.viewpoints[0].x)
                    self.assertEqual(result.generation_status, "complete")
                else:
                    with self.assertRaises(Failure) as err:
                        await self.live.analyze("离线测试议题", [source], datetime.now(UTC))
                    self.assertEqual(err.exception.problem.code, "INVALID_MODEL_OUTPUT")
                req.assert_awaited_once()
                self.assertIn("白名单：s1", req.await_args.args[0][0]["content"])

    def test_http_unstructured_1132_characters_preserves_only_search_sources(self):
        from backend.models import Source
        from backend.tests.test_backend import analyze, frames, round_body, server

        src = Source(id="s1", title="人工测试标题", excerpt="合成检索材料",
                     url="https://www.zhihu.com/question/123")
        doc = {"choices": [{"message": {"content": "文" * 1132}}]}
        with patch.object(self.live, "search", return_value=[src]), patch.object(
                self.live, "zhida", return_value=doc) as model, server(live=self.live) as client:
            result = analyze(client, "人工测试问题", mode="live")
            self.assertEqual([r[0] for r in result], ["status", "status", "analysis", "done"])
            snap = result[-2][1]
            self.assertTrue(result[-1][1]["ok"])
            self.assertEqual((snap["generation_status"], snap["viewpoints"], snap["mode"],
                              snap["evidence_status"]), ("sources_only", [], "live", "limited"))
            self.assertEqual(snap["sources"], [src.model_dump()])
            self.assertNotIn("文" * 20, str(snap))
            turns = frames(client.post("/api/roundtable", json=round_body(snap["analysis_id"])))
            self.assertEqual(turns[-2][1]["code"], "INSUFFICIENT_EVIDENCE")
            self.assertFalse(turns[-1][1]["ok"])
            model.assert_awaited_once()

    def test_sources_only_page_over_http(self):
        import shutil
        import subprocess
        from backend.app import create_app
        from backend.local_demo import home, client_module
        from backend.models import Source
        from backend.tests.test_backend import server

        node = shutil.which("node")
        if not node or subprocess.run([node, "-e", "require('jsdom')"], capture_output=True).returncode:
            self.skipTest("optional DOM test requires Node with jsdom")
        app = create_app(live=self.live)
        app.get("/")(home)
        app.get("/backend/client.mjs")(client_module)
        src = Source(id="s1", url="https://www.zhihu.com/question/123", title="测试标题", excerpt="合成摘要")
        doc = {"choices": [{"message": {"content": "文" * 1132}}]}
        with patch("backend.tests.test_backend.create_app", return_value=app), patch.object(
                self.live, "search", return_value=[src]), patch.object(self.live, "zhida", return_value=doc), server() as c:
            subprocess.run([node, str(Path(__file__).with_name("source_page.cjs")), str(c.base_url)],
                           check=True, timeout=10)
