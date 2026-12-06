"""Shared wire models for inputs, upstream synthesis and SSE payloads."""
from datetime import timedelta
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import (
    AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints,
    model_validator,
)


class Wire(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


def bounded(limit, minimum=1):
    return Annotated[str, StringConstraints(min_length=minimum, max_length=limit)]


Question = bounded(120, 4)
Challenge = bounded(240, 4)
Label = bounded(80)
Paragraph = bounded(600)
Id = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]{0,39}$")]
Mode = Literal["live", "demo", "test"]
Refs = Annotated[list[Id], Field(max_length=10)]
Notes = Annotated[list[Paragraph], Field(min_length=1, max_length=4)]
Coordinate = Annotated[float, Field(ge=-1, le=1, allow_inf_nan=False)] | None


def source_url(url: str) -> str:
    parts = urlsplit(url)
    if (parts.scheme != "https" or parts.hostname not in {"www.zhihu.com", "zhuanlan.zhihu.com", "zhihu.com"}
            or parts.username is not None or parts.password is not None or parts.port not in (None, 443)
            or not parts.path.strip("/") or any(c.isspace() or ord(c) < 32 or c == chr(92) for c in url)):
        raise ValueError("invalid source link")
    return url


class AnalyzeRequest(Wire):
    question: Question
    mode: Mode


class RoundRequest(Wire):
    analysis_id: UUID
    challenge: Challenge


class Axis(Wire):
    label: Label
    low_label: Label
    high_label: Label


class Axes(Wire):
    x: Axis
    y: Axis


class Source(Wire):
    id: Id
    title: bounded(200)
    url: Annotated[bounded(2048), AfterValidator(source_url)] | None
    excerpt: Paragraph


class Viewpoint(Wire):
    id: Id
    label: Label
    conclusion: Paragraph
    premises: Notes
    blind_spots: Notes
    x: Coordinate
    y: Coordinate
    source_ids: Annotated[Refs, Field(min_length=1)]


class MapDraft(Wire):
    axes: Axes
    viewpoints: Annotated[list[Viewpoint], Field(max_length=4)]


def unique(values):
    if len(values) != len(set(values)):
        raise ValueError("duplicate identifiers")


def references(refs, allowed):
    unique(refs)
    if not set(refs) <= set(allowed):
        raise ValueError("unknown evidence")


class Analysis(MapDraft):
    generation_status: Literal["complete", "sources_only"] = "complete"
    analysis_id: UUID
    question: Question
    mode: Mode
    evidence_status: Literal["sufficient", "limited"]
    captured_at: AwareDatetime
    sources: Annotated[list[Source], Field(max_length=10)]

    @model_validator(mode="after")
    def validate_evidence(self) -> Self:
        if self.captured_at.utcoffset() != timedelta(0):
            raise ValueError("UTC required")
        if self.generation_status == "sources_only" and (self.mode != "live" or not self.sources
                or self.viewpoints or self.evidence_status != "limited"):
            raise ValueError("invalid sources-only analysis")
        ids = [s.id for s in self.sources]
        unique(ids)
        unique([v.id for v in self.viewpoints])
        for s in self.sources:
            if (self.mode == "test") != (s.url is None):
                raise ValueError("source provenance mismatch")
        unique([s.url for s in self.sources if s.url])
        for v in self.viewpoints:
            references(v.source_ids, ids)
        cited = {ref for v in self.viewpoints for ref in v.source_ids}
        if self.evidence_status == "sufficient" and (len(cited) < 2 or len(self.viewpoints) < 4):
            raise ValueError("insufficient evidence")
        return self


Persona = Literal["practice", "measurement", "counterexample"]


class Speech(Wire):
    text: Paragraph
    viewpoint_id: Id
    premise: Paragraph
    basis: Literal["source", "推演（无直接来源）"]
    source_ids: Refs

    def check_against(self, analysis: Analysis) -> Self:
        references(self.source_ids, [s.id for s in analysis.sources])
        view = next((v for v in analysis.viewpoints if v.id == self.viewpoint_id), None)
        if (view is None or self.premise not in view.premises
                or bool(self.source_ids) != (self.basis == "source")):
            raise ValueError("invalid premise or basis")
        return self


class Speaker(Speech):
    persona_id: Persona
    display_name: Label
    is_simulated: Literal[True]


class Summary(Wire):
    assumptions_challenged: Annotated[list[Paragraph], Field(min_length=1, max_length=3)]
    revised_takeaway: Paragraph
    next_question: Paragraph


class Frame(Wire):
    request_id: UUID
    seq: Annotated[int, Field(ge=1)]


class StatusFrame(Frame):
    stage: Literal["retrieving", "synthesizing", "roundtable"]
    mode: Mode


class AnalysisFrame(Analysis, Frame):
    pass


class SpeakerFrame(Speaker, Frame):
    pass


class SummaryFrame(Summary, Frame):
    pass


Code = Literal["INVALID_INPUT", "RATE_LIMITED", "SOURCE_UNAVAILABLE", "INSUFFICIENT_EVIDENCE",
               "MODEL_TIMEOUT", "MODEL_UNAVAILABLE", "INVALID_MODEL_OUTPUT", "ANALYSIS_NOT_FOUND",
               "DEMO_TOPIC_NOT_FOUND", "INTERNAL_ERROR"]


class Problem(Wire):
    code: Code
    message: Paragraph
    retryable: bool


class ErrorFrame(Problem, Frame):
    pass


class DoneFrame(Frame):
    ok: bool


FRAMES = {"status": StatusFrame, "analysis": AnalysisFrame, "speaker": SpeakerFrame,
          "summary": SummaryFrame, "error": ErrorFrame, "done": DoneFrame}
