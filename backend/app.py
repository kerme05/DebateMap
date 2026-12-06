import asyncio
import os
from collections import OrderedDict
from contextlib import aclosing
from datetime import UTC, datetime
from time import monotonic
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import ValidationError
from starlette.responses import JSONResponse, StreamingResponse

from .errors import Failure
from .fixtures import TOPICS, fixture_analysis, fixture_round, normalize
from .live import Live
from .models import Analysis, AnalyzeRequest, FRAMES, RoundRequest


class Snapshots:
    def __init__(self, ttl, capacity):
        self.ttl = ttl
        self.capacity = capacity
        self.rows = OrderedDict()

    def prune(self):
        while self.rows and next(iter(self.rows.values()))[0] <= monotonic():
            self.rows.popitem(last=False)

    def put(self, analysis):
        self.prune()
        self.rows[analysis.analysis_id] = (monotonic() + self.ttl, analysis)
        while len(self.rows) > self.capacity:
            self.rows.popitem(last=False)

    def get(self, key):
        self.prune()
        if key not in self.rows:
            raise Failure("ANALYSIS_NOT_FOUND", 404)
        return self.rows[key][1]


class Stream(StreamingResponse):
    """Cancel in-flight provider work even while no SSE frame is ready."""
    async def __call__(self, scope, receive, send):
        async def bounded_send(message):
            await asyncio.wait_for(send(message), timeout=15)

        sender = asyncio.create_task(self.stream_response(bounded_send))
        disconnect = asyncio.create_task(self.listen_for_disconnect(receive))
        try:
            finished, _ = await asyncio.wait((sender, disconnect), return_when=asyncio.FIRST_COMPLETED)
            for task in finished:
                task.result()
        finally:
            for task in (sender, disconnect):
                if not task.done():
                    task.cancel()
            await asyncio.gather(sender, disconnect, return_exceptions=True)
            await self.body_iterator.aclose()
            await self.background()


async def read_request(request, schema):
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise Failure("INVALID_INPUT", 415)
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 8192:
            raise Failure("INVALID_INPUT", 413)
        raw.extend(chunk)
    try:
        return schema.model_validate_json(raw)
    except ValidationError:
        raise Failure("INVALID_INPUT", 422) from None


def create_app(*, live=None, ttl=900, capacity=256, concurrency=4, budget=15, origins=None):
    app = FastAPI(title="DebateMap", docs_url=None, redoc_url=None, openapi_url=None)
    if origins is None:
        origins = [s.strip() for s in os.getenv("DEBATEMAP_CORS_ORIGINS", "").split(",") if s.strip()]
    if "*" in origins or "null" in origins:
        raise ValueError("configure explicit HTTP(S) origins")
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["POST", "GET"],
                       allow_headers=["Content-Type"])
    cache = Snapshots(ttl, capacity)
    provider = live if live is not None else Live()
    active = 0

    @app.exception_handler(Failure)
    async def failure_handler(request, exc):
        return JSONResponse(exc.problem.model_dump(), status_code=exc.status)

    @app.get("/healthz")
    async def health():
        return {"ok": True}

    def stream(events):
        nonlocal active
        if active >= concurrency:
            raise Failure("RATE_LIMITED", 429)
        active += 1
        request_id = uuid4()

        async def release():
            nonlocal active
            active -= 1

        async def frames():
            seq = 0
            deadline = asyncio.get_running_loop().time() + budget

            def encode(name, payload):
                nonlocal seq
                seq += 1
                obj = FRAMES[name](request_id=request_id, seq=seq, **payload)
                return f"event: {name}\ndata: {obj.model_dump_json()}\n\n".encode()

            ok = False
            try:
                async with aclosing(events):
                    while True:
                        try:
                            async with asyncio.timeout_at(deadline):
                                name, payload = await anext(events)
                        except StopAsyncIteration:
                            break
                        yield encode(name, payload)
                ok = True
            except TimeoutError:
                yield encode("error", Failure("MODEL_TIMEOUT").problem.model_dump())
            except Failure as exc:
                yield encode("error", exc.problem.model_dump())
            except Exception:
                yield encode("error", Failure("INTERNAL_ERROR").problem.model_dump())
            yield encode("done", {"ok": ok})

        return Stream(frames(), media_type="text/event-stream", background=release,
                      headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"})

    @app.post("/api/analyze")
    async def analyze(request: Request):
        body = await read_request(request, AnalyzeRequest)
        topic = None
        if body.mode in ("demo", "test"):
            topic = TOPICS.get(normalize(body.question))
            if topic is None:
                raise Failure("DEMO_TOPIC_NOT_FOUND", 404)

        async def events():
            yield "status", {"stage": "retrieving", "mode": body.mode}
            if body.mode == "demo":
                raise Failure("SOURCE_UNAVAILABLE")
            if body.mode == "live":
                sources = await provider.search(body.question)
                captured = datetime.now(UTC)
                if not sources:
                    raise Failure("INSUFFICIENT_EVIDENCE")
            yield "status", {"stage": "synthesizing", "mode": body.mode}
            if body.mode == "test":
                await asyncio.sleep(.08)  # Short, explicit playback interval in test mode only.
                analysis = fixture_analysis(topic)
            else:
                try:
                    analysis = await provider.analyze(body.question, sources, captured)
                except Failure as exc:
                    if exc.problem.code != "INVALID_MODEL_OUTPUT":
                        raise
                    unavailable = {"label": "未生成", "low_label": "未生成", "high_label": "未生成"}
                    analysis = Analysis(analysis_id=uuid4(), question=body.question, mode="live",
                                        generation_status="sources_only", evidence_status="limited",
                                        captured_at=captured, sources=sources, viewpoints=[],
                                        axes={"x": unavailable, "y": unavailable})
            cache.put(analysis)
            yield "analysis", analysis.model_dump()

        return stream(events())

    @app.post("/api/roundtable")
    async def roundtable(request: Request):
        body = await read_request(request, RoundRequest)
        analysis = cache.get(body.analysis_id)

        async def events():
            yield "status", {"stage": "roundtable", "mode": analysis.mode}
            if not analysis.viewpoints:
                raise Failure("INSUFFICIENT_EVIDENCE")
            rounds = (fixture_round if analysis.mode == "test" else provider.roundtable)
            async with aclosing(rounds(analysis, body.challenge)) as turns:
                async for name, value in turns:
                    yield name, value.model_dump()

        return stream(events())

    return app


app = create_app()
