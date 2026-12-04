"""Handwritten scenarios. Never loaded as live or historical Zhihu material."""
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from .models import Analysis, Speaker, Summary


def normalize(text):
    return "".join(text.casefold().split()).rstrip("?？")


TOPICS = {}
for record in json.loads(Path(__file__).with_name("fixtures").joinpath("topics.json").read_text("utf-8")):
    for alias in (record["id"], record["question"], *record["aliases"]):
        TOPICS[normalize(alias)] = record


def fixture_analysis(record):
    return Analysis(
        analysis_id=uuid4(), question=record["question"], mode=record["mode"],
        captured_at=datetime(2026, 12, 4, tzinfo=UTC),
        evidence_status="sufficient" if len(record["viewpoints"]) == 4 else "limited",
        axes=record["axes"], sources=record["sources"], viewpoints=record["viewpoints"],
    )


ROLES = {
    "practice": ("实践观察员", "从执行成本出发，检验这个前提是否仍能维持。"),
    "measurement": ("指标观察员", "给出可以区分两种解释的观察指标。"),
    "counterexample": ("反例观察员", "提出能改变结论的边界条件。"),
}


async def fixture_round(analysis, challenge):
    premises = []
    for i, (persona, (name, _)) in enumerate(ROLES.items()):
        await asyncio.sleep(0.09)  # Pace deterministic playback of the three complete turns.
        view = analysis.viewpoints[i % len(analysis.viewpoints)]
        premise = view.premises[0]
        premises.append(premise)
        texts = [
            f"把「{challenge}」作为新增条件后，先核对「{premise}」还能否落实，再决定是否保留原建议。",
            f"针对「{challenge}」，需要比较有无这一条件时的结果；材料里的「{premise}」只覆盖其中一种情形。",
            f"若「{premise}」失效，「{view.conclusion}」就需要缩小适用范围；请用「{challenge}」检验这个边界。",
        ]
        yield "speaker", Speaker(persona_id=persona, display_name=f"{name}（AI 模拟）",
                                 is_simulated=True, text=texts[i], viewpoint_id=view.id,
                                 premise=premise, basis="推演（无直接来源）", source_ids=[])
    yield "summary", Summary(
        assumptions_challenged=list(dict.fromkeys(premises)),
        revised_takeaway=f"加入「{challenge}」后，仅在「{premises[0]}」仍成立时暂时保留第一项判断。其他条件需要另行核对。",
        next_question=f"能用什么观察结果检验「{premises[0]}」？",
    )
