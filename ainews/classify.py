"""LLM classification of news items with Claude."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass

import anthropic

from . import config

log = logging.getLogger(__name__)

CATEGORIES = [
    "coding-models", "llms", "local-llms", "image", "video", "audio",
    "agents-tools", "research-breakthroughs", "evals-reviews", "other",
]
IMPORTANCE = ["major", "medium", "minor"]

SYSTEM_PROMPT = """You curate a personal AI news feed for a software developer who runs local models \
(LLMs via Ollama, image/video generation via ComfyUI) and uses AI coding tools daily.

The feed covers AI in the digital world:
- New model releases: coding models, frontier and open-weight LLMs, local/quantized models, image \
generation, video generation, audio/speech/music, multimodal.
- AI developer tools, coding agents, inference runtimes and notable open-source releases.
- Breakthroughs, benchmarks, evaluations, leaderboards and hands-on reviews or comparisons.

Not relevant (relevant=false): funding rounds, valuations, executive moves, lawsuits, policy and \
regulation, politics, opinion pieces without new information, generic "AI will change X" articles, \
robotics or hardware not about running models, tutorials and listicles, job posts, memes, \
and anything not about AI.

Importance, for relevant items:
- major: a release or result most AI practitioners will hear about this week. Examples: a new \
frontier model or major version from a top lab, a widely adopted open-weight model family, a \
state-of-the-art image/video model, a big jump on a respected benchmark.
- medium: worth a developer's attention. Examples: a solid new open model or fine-tune, a notable \
tool or runtime release, a credible evaluation or in-depth review, an interesting research result \
with practical impact.
- minor: incremental updates, small fine-tunes, niche papers, product tweaks, rumours.

Signals such as HN points, Reddit score, Hugging Face upvotes and the source weight (1.0 is normal, \
higher is a more authoritative source) are hints, not rules.

For every input item return:
- id: the item id as given.
- relevant, category, importance (use "minor" when not relevant).
- title: a clear, factual headline of at most 90 characters. Rewrite clickbait, questions and \
Reddit-style titles; name the model or product.
- summary: one or two plain sentences on what is new and why it matters; no hype.
- reason: a few words on why you picked this importance.
- duplicate_of: if the item reports the same news as one of the recent stories (id "s<number>") \
or an earlier item in this batch (id "i<number>"), give that id; otherwise an empty string. Same \
news means the same release or result, not merely the same company or topic."""

OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "results": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "relevant": {"type": "boolean"},
                    "category": {"type": "string", "enum": CATEGORIES},
                    "importance": {"type": "string", "enum": IMPORTANCE},
                    "title": {"type": "string"},
                    "summary": {"type": "string"},
                    "reason": {"type": "string"},
                    "duplicate_of": {"type": "string"},
                },
                "required": ["id", "relevant", "category", "importance", "title", "summary",
                             "reason", "duplicate_of"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["results"],
    "additionalProperties": False,
}


@dataclass
class Classification:
    id: str
    relevant: bool
    category: str
    importance: str
    title: str
    summary: str
    reason: str
    duplicate_of: str


@dataclass
class BatchResult:
    results: dict[str, Classification]
    input_tokens: int
    output_tokens: int

    @property
    def cost_usd(self) -> float:
        return (self.input_tokens * config.PRICE_IN_PER_MTOK
                + self.output_tokens * config.PRICE_OUT_PER_MTOK) / 1_000_000


def build_user_message(items: list[dict], recent_stories: list[dict]) -> str:
    payload = {
        "recent_stories": [{"id": f"s{s['id']}", "title": s["title"]} for s in recent_stories],
        "items": [
            {
                "id": it["key"],
                "source": it["source_name"],
                "source_weight": round(float(it["weight"]), 2),
                "title": it["title"][:300],
                "text": (it.get("snippet") or "")[:700],
                "url": it["url"][:200],
                "signals": {k: v for k, v in (it.get("extra") or {}).items()
                            if k in ("hn_points", "hn_comments", "reddit_score", "reddit_comments",
                                     "flair", "hf_upvotes", "hf_likes") and v is not None},
            }
            for it in items
        ],
    }
    return ("Classify these news items. Return one result per item.\n\n"
            + json.dumps(payload, ensure_ascii=False))


def parse_results(text: str, valid_ids: set[str]) -> dict[str, Classification]:
    """Parse and sanitize the model's JSON; drops unknown ids and coerces bad enum values."""
    data = json.loads(text)
    out: dict[str, Classification] = {}
    for r in data.get("results", []):
        rid = str(r.get("id", ""))
        if rid not in valid_ids:
            continue
        category = r.get("category") if r.get("category") in CATEGORIES else "other"
        importance = r.get("importance") if r.get("importance") in IMPORTANCE else "minor"
        relevant = bool(r.get("relevant"))
        if not relevant:
            importance = "minor"
        dup = str(r.get("duplicate_of") or "").strip()
        if dup == rid or not (dup.startswith("s") or dup.startswith("i")):
            dup = ""
        out[rid] = Classification(
            id=rid, relevant=relevant, category=category, importance=importance,
            title=(r.get("title") or "").strip()[:200], summary=(r.get("summary") or "").strip()[:800],
            reason=(r.get("reason") or "").strip()[:300], duplicate_of=dup,
        )
    return out


class Classifier:
    def __init__(self) -> None:
        self.client = anthropic.Anthropic(max_retries=3, timeout=180.0)

    def classify(self, items: list[dict], recent_stories: list[dict]) -> BatchResult:
        response = self.client.messages.create(
            model=config.CLAUDE_MODEL,
            max_tokens=16000,
            system=SYSTEM_PROMPT,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": OUTPUT_SCHEMA}},
            messages=[{"role": "user", "content": build_user_message(items, recent_stories)}],
        )
        usage = response.usage
        in_tokens = (usage.input_tokens or 0) + (usage.cache_read_input_tokens or 0) \
            + (usage.cache_creation_input_tokens or 0)
        if response.stop_reason != "end_turn":
            log.warning("classifier stop_reason=%s", response.stop_reason)
            return BatchResult({}, in_tokens, usage.output_tokens)
        text = next((b.text for b in response.content if b.type == "text"), "")
        results = parse_results(text, {it["key"] for it in items})
        return BatchResult(results, in_tokens, usage.output_tokens)
