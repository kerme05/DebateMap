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
