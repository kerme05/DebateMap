"""Offline contract tests. All HTTP traffic goes to a real loopback Uvicorn server."""
import asyncio
import json
import os
import secrets
import socket
import threading
import time
import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
import uvicorn
from pydantic import ValidationError

from backend.app import Snapshots, create_app
from backend.errors import Failure
from backend.fixtures import TOPICS, fixture_analysis
from backend.live import Live, evidence
from backend.models import Analysis, FRAMES, Speech
from backend.schema import schema


@contextmanager
def server(**options):
    app = create_app(**options)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        config = uvicorn.Config(app, log_level="critical", lifespan="off", access_log=False)
        worker = uvicorn.Server(config)
        thread = threading.Thread(target=worker.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            for _ in range(300):
                if worker.started:
                    break
                time.sleep(.01)
            if not worker.started:
                raise RuntimeError("could not start HTTP server")
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=5) as client:
                yield client
        finally:
            worker.should_exit = True
            thread.join(5)
            if thread.is_alive():
                raise RuntimeError("server failed to stop")


def frames(response):
    result = []
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    name = None
    raw = None
    for line in response.iter_lines():
        if line.startswith("event: "):
            name = line[7:]
        elif line.startswith("data: "):
            raw = line[6:]
        elif line == "":
            assert name and raw
            frame = FRAMES[name].model_validate_json(raw)
            result.append((name, frame.model_dump(mode="json"), time.monotonic()))
            name = raw = None
    assert name is None and raw is None
    assert len({data["request_id"] for _, data, _ in result}) == 1
    assert [data["seq"] for _, data, _ in result] == list(range(1, len(result) + 1))
    assert [i for i, row in enumerate(result) if row[0] == "done"] == [len(result)-1]
    return result


def analyze(client, topic="ai-juniors", mode="test"):
    return frames(client.post("/api/analyze", json={"question": topic, "mode": mode}))


def round_body(analysis_id):
    return {"analysis_id": analysis_id, "challenge": "如果团队仍然需要培养新人呢？"}


class WaitingSource:
    """A cancellable local operation. Does not speak the Zhihu or model protocol."""
    def __init__(self):
        self.cancelled = threading.Event()

    async def search(self, question):
        try:
            await asyncio.Event().wait()
        finally:
            self.cancelled.set()


class ContractTests(unittest.TestCase):
    def test_offline_topics_and_rounds_no_external_io(self):
        connect = socket.socket.connect
        resolution = socket.getaddrinfo
        def local_only(sock, addr):
            if not isinstance(addr, tuple) or addr[0] != "127.0.0.1":
                self.fail("non-loopback connection")
            return connect(sock, addr)
        def local_dns(host, *args, **kwargs):
            if host not in ("127.0.0.1", b"127.0.0.1"):
                self.fail("network lookup")
            return resolution(host, *args, **kwargs)

        with ExitStack() as stack:
            stack.enter_context(patch.object(socket.socket, "connect", local_only))
            stack.enter_context(patch("socket.getaddrinfo", local_dns))
            cli = stack.enter_context(patch("asyncio.create_subprocess_exec", side_effect=AssertionError))
            model = stack.enter_context(patch.object(Live, "generate", side_effect=AssertionError))
            client = stack.enter_context(server())
            self.assertEqual(client.get("/healthz").json(), {"ok": True})
            for topic, expected in (("hong-kong", 3), ("AI 会取代初级程序员吗？", 4), ("career-35", 2)):
                a = analyze(client, topic)
                self.assertEqual([e[0] for e in a], ["status", "status", "analysis", "done"])
                snap = a[2][1]
                self.assertEqual(snap["mode"], "test")
                self.assertEqual(len(snap["viewpoints"]), expected)
                self.assertEqual(snap["evidence_status"], "sufficient" if expected == 4 else "limited")
                self.assertTrue(all(s["url"] is None for s in snap["sources"]))
                body = round_body(snap["analysis_id"])
                with client.stream("POST", "/api/roundtable", json=body) as res:
                    turns = frames(res)
                self.assertEqual([r[0] for r in turns], ["status", "speaker", "speaker", "speaker", "summary", "done"])
                self.assertEqual([r[1]["persona_id"] for r in turns[1:4]], ["practice","measurement","counterexample"])
                self.assertGreater(turns[3][2] - turns[1][2], .10)
                self.assertTrue(all(r[1]["is_simulated"] and not r[1]["source_ids"] and body["challenge"] in r[1]["text"]
                                    for r in turns[1:4]))
                self.assertTrue(turns[-1][1]["ok"])
            for topic in ("hong-kong", "AI 会取代初级程序员吗？", "career-35"):
                d = analyze(client, topic, mode="demo")
                self.assertEqual([e[0] for e in d], ["status", "status", "analysis", "done"])
                snap = d[2][1]
                self.assertEqual(snap["mode"], "demo")
                self.assertEqual(len(snap["viewpoints"]), 4)
                self.assertEqual(snap["evidence_status"], "sufficient")
                self.assertGreaterEqual(len(snap["sources"]), 4)
                self.assertTrue(all(
                    isinstance(s["url"], str) and s["url"].startswith("https://") and "zhihu.com/" in s["url"]
                    for s in snap["sources"]
                ))
                with client.stream("POST", "/api/roundtable", json=round_body(snap["analysis_id"])) as res:
                    turns = frames(res)
                self.assertEqual([r[0] for r in turns], ["status", "speaker", "speaker", "speaker", "summary", "done"])
                self.assertEqual(turns[0][1]["mode"], "demo")
                self.assertTrue(turns[-1][1]["ok"])
            cli.assert_not_called()
            model.assert_not_called()

    def test_bad_inputs_and_unconfigured_live(self):
        base_env = {k: v for k, v in os.environ.items() if k.upper() == "SYSTEMROOT"}
        with patch.dict("os.environ", base_env, clear=True), server() as c:
            for body in ({"question": " xx ", "mode": "live"}, {"question": 12345, "mode": "demo"},
                         {"question":"a"*121, "mode":"test"}, {"question":"未知话题","mode":"fake"},
                         {"question":"香港一年硕","mode":"test","extra":1}):
                r = c.post("/api/analyze", json=body)
                self.assertEqual((r.status_code,r.json()["code"]), (422,"INVALID_INPUT"))
            self.assertEqual(c.post("/api/analyze",content=b"{}").status_code,415)
            self.assertEqual(c.post("/api/analyze",content=b"{",headers={"content-type":"application/json"}).status_code,422)
            self.assertEqual(c.post("/api/analyze",json={"question":"a"*9000,"mode":"test"}).status_code,413)
            for mode in ("test","demo"):
                res = c.post("/api/analyze",json={"question":"一个未登记的议题", "mode":mode})
                self.assertEqual((res.status_code,res.json()["code"]), (404,"DEMO_TOPIC_NOT_FOUND"))
            out = analyze(c, mode="live")
            self.assertEqual([r[0] for r in out], ["status","error","done"])
            self.assertEqual(out[-2][1]["code"], "SOURCE_UNAVAILABLE")
            self.assertFalse(out[-1][1]["ok"])
            for body in (round_body("bad-id"), {**round_body(str(uuid4())), "challenge":"  "},
                         {**round_body(str(uuid4())), "challenge":"a"*241},
                         {**round_body(str(uuid4())), "mode":"live"}):
                self.assertEqual(c.post("/api/roundtable",json=body).status_code,422)

    def test_ttl_and_missing_analysis(self):
        with server(ttl=.04) as c:
            snap = analyze(c)[2][1]
            time.sleep(.07)
            for key in (snap["analysis_id"], str(uuid4())):
                r = c.post("/api/roundtable",json=round_body(key))
                self.assertEqual((r.status_code,r.json()["code"]), (404,"ANALYSIS_NOT_FOUND"))

    def test_model_and_evidence_integrity(self):
        snap = fixture_analysis(TOPICS["ai-juniors"]).model_dump()
        for override in ({"x": 1.1}, {"y": float("nan")}, {"x": "0.2"}, {"x": True},
                         {"source_ids":["unregistered"]}, {"source_ids":[]}, {"source_ids":["s1","s1"]},
                         {"premises":[]}, {"blind_spots":["   "]}, {"surprise":1}):
            with self.subTest(fields=override), self.assertRaises(ValidationError):
                Analysis(**{**snap, "evidence_status": "limited",
                            "viewpoints": [{**snap["viewpoints"][0], **override}]})
        with self.assertRaises(ValidationError):
            Analysis(**{**snap, "sources":snap["sources"]*2})
        view = {**snap["viewpoints"][0], "x":None}
        limited = Analysis(**{**snap,"viewpoints":[view],"evidence_status":"limited"})
        self.assertIsNone(limited.viewpoints[0].x)
        with self.assertRaises(ValidationError):
            Analysis(**{**snap,"mode":"live"})

    def test_speaker_citation_and_premise(self):
        analysis = fixture_analysis(TOPICS["career-35"])
        view = analysis.viewpoints[0]
        valid = {"text": "人工校验用发言", "viewpoint_id": view.id, "premise": view.premises[0],
                 "basis": "source", "source_ids": [view.source_ids[0]]}
        Speech(**valid).check_against(analysis)
        for override in ({"viewpoint_id": "missing"}, {"premise": "另一个前提"},
                         {"source_ids": ["unknown"]}, {"source_ids": []},
                         {"basis": "推演（无直接来源）"}):
            with self.subTest(override=override), self.assertRaises(ValueError):
                Speech(**{**valid, **override}).check_against(analysis)

    def test_missing_model_prevents_cli_call(self):
        live = Live()
        # Local executable path is used only to pass preflight; it may never be spawned.
        import sys
        live.cli = sys.executable
        live.access = secrets.token_urlsafe(16)
        live.url = live.key = live.model = ""
        with patch("asyncio.create_subprocess_exec", side_effect=AssertionError) as cli, server(live=live) as c:
            result = analyze(c, mode="live")
            self.assertEqual(result[-2][1]["code"], "MODEL_UNAVAILABLE")
            cli.assert_not_called()

    def test_original_link_dedup_and_plain_excerpt(self):
        # Only exercise the local normalization function, never fetch the links.
        url = "https://www.zhihu.com/question/123"
        row = {"Title":"本地单测","Url":url+"?utm_source=unit","ContentText":"<em>人工</em>输入"}
        result = evidence([row, {**row,"Url":url+"#fragment"}, {**row,"Url":"http://invalid.example/"},
                           {**row,"ContentText":None}, {**row,"Url":"https://www.zhihu.com@invalid.example/x"}])
        self.assertEqual(len(result),1)
        self.assertEqual((result[0].url,result[0].excerpt), (row["Url"],"人工输入"))

    def test_empty_pool_partial_round_and_timeout(self):
        class Empty:
            async def search(self, question):
                return []
        with server(live=Empty()) as c:
            self.assertEqual(analyze(c,mode="live")[-2][1]["code"], "INSUFFICIENT_EVIDENCE")
        waiting = WaitingSource()
        with server(live=waiting, budget=.15) as c:
            out = analyze(c,mode="live")
            self.assertEqual(out[-2][1]["code"],"MODEL_TIMEOUT")
            self.assertTrue(waiting.cancelled.is_set())
            snap = analyze(c)[2][1]
            turns = frames(c.post("/api/roundtable",json=round_body(snap["analysis_id"])))
            self.assertEqual([r[0] for r in turns],["status","speaker","error","done"])
            self.assertFalse(turns[-1][1]["ok"])

    def test_first_frame_concurrency_disconnect_retry(self):
        wait = WaitingSource()
        with server(live=wait, concurrency=1, budget=4) as c:
            t = time.monotonic()
            with c.stream("POST","/api/analyze",json={"question":"等待本地操作","mode":"live"}) as res:
                lines = res.iter_lines()
                self.assertEqual(next(lines), "event: status")
                self.assertLess(time.monotonic()-t,1)
                busy = c.post("/api/analyze",json={"question":"ai-juniors","mode":"test"})
                self.assertEqual((busy.status_code,busy.json()["code"]), (429,"RATE_LIMITED"))
            self.assertTrue(wait.cancelled.wait(1))
            self.assertTrue(analyze(c)[-1][1]["ok"])

    def test_cache_capacity_and_schema_consistency(self):
        c = Snapshots(900,1)
        a,b = (fixture_analysis(TOPICS["ai-juniors"]) for _ in range(2))
        c.put(a)
        c.put(b)
        with self.assertRaises(Failure):
            c.get(a.analysis_id)
        self.assertIs(c.get(b.analysis_id),b)
        path = Path(__file__).resolve().parents[1] / "contract.schema.json"
        self.assertEqual(json.loads(path.read_text()), schema())

    def test_cors(self):
        with server(origins=["http://127.0.0.1:5500"]) as c:
            for origin, expected in (("http://127.0.0.1:5500",200),("https://invalid.example",400)):
                r = c.options("/api/analyze",headers={"Origin":origin,
                              "Access-Control-Request-Method":"POST","Access-Control-Request-Headers":"content-type"})
                self.assertEqual(r.status_code, expected)


if __name__ == "__main__":
    unittest.main()
