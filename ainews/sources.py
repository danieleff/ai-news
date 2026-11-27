"""Source definitions and fetchers. Each fetcher returns a list of RawItem."""
from __future__ import annotations

import calendar
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin

import feedparser
import httpx

from . import config
from .textutil import strip_html

log = logging.getLogger(__name__)

AI_KEYWORDS = re.compile(
    r"\b(ai|a\.i\.|llm|llms|gpt|chatgpt|openai|anthropic|claude|gemini|deepmind|llama|mistral|qwen|"
    r"deepseek|grok|copilot|cursor|codex|agent|agents|agentic|diffusion|stable diffusion|flux|sora|veo|"
    r"midjourney|runway|kling|transformer|neural|machine learning|ml|model|models|benchmark|inference|"
    r"fine-?tun\w*|rag|embedding|multimodal|text-to-\w+|image generation|video generation|ollama|"
    r"hugging ?face|gguf|lora|nvidia|gpu|tpu|reasoning|chatbot|vibe coding)\b",
    re.I,
)


@dataclass
class RawItem:
    url: str
    title: str
    snippet: str = ""
    published_at: datetime | None = None
    extra: dict = field(default_factory=dict)


@dataclass
class FetchResult:
    items: list[RawItem]
    etag: str | None = None
    last_modified: str | None = None
    not_modified: bool = False


# name, kind, url, weight, config
SEED_SOURCES: list[tuple[str, str, str, float, dict]] = [
    # Labs and vendors
    ("OpenAI", "rss", "https://openai.com/news/rss.xml", 1.5, {}),
    ("Anthropic", "html", "https://www.anthropic.com/news", 1.5, {"link_pattern": r"^/news/[a-z0-9\-]+/?$"}),
    ("Google DeepMind", "rss", "https://deepmind.google/blog/rss.xml", 1.5, {}),
    ("Google AI (Keyword)", "rss", "https://blog.google/technology/ai/rss/", 1.3, {}),
    ("Google Research", "rss", "https://research.google/blog/rss/", 1.1, {}),
    ("Meta AI", "html", "https://ai.meta.com/blog/", 1.3, {"link_pattern": r"^/blog/[a-z0-9\-]+/?$"}),
    ("Hugging Face", "rss", "https://huggingface.co/blog/feed.xml", 1.2, {}),
    ("NVIDIA Developer", "rss", "https://developer.nvidia.com/blog/feed", 0.9, {}),
    ("Microsoft Research", "rss", "https://www.microsoft.com/en-us/research/feed/", 0.9, {}),
    ("Mistral AI", "html", "https://mistral.ai/news", 1.3, {"link_pattern": r"^/news/[a-z0-9\-]+/?$"}),
    ("Stability AI", "rss", "https://stability.ai/news-updates?format=rss", 1.0, {}),
    ("Qwen", "rss", "https://qwenlm.github.io/blog/index.xml", 1.2, {}),
    ("GitHub Blog AI", "rss", "https://github.blog/ai-and-ml/feed/", 1.0, {}),
    ("Ollama", "html", "https://ollama.com/blog", 1.1, {"link_pattern": r"^/blog/[a-z0-9\-]+/?$"}),
    ("Ollama new models", "html", "https://ollama.com/library?sort=newest", 1.0,
     {"link_pattern": r"^/library/[a-z0-9.\-]+/?$"}),
    ("LM Studio", "html", "https://lmstudio.ai/blog", 1.0, {"link_pattern": r"^/blog/[a-z0-9\-]+/?$"}),
    ("ComfyUI", "rss", "https://blog.comfy.org/feed", 1.1, {}),
    ("Black Forest Labs", "html", "https://bfl.ai/blog", 1.3, {"link_pattern": r"^/blog/[a-z0-9\-]+/?$"}),
    ("fal", "rss", "https://blog.fal.ai/rss/", 0.9, {}),
    ("Replicate", "rss", "https://replicate.com/blog/rss", 0.9, {}),
    ("Together AI", "rss", "https://www.together.ai/blog/rss.xml", 0.9, {}),
    # Analysts and newsletters
    ("Simon Willison", "rss", "https://simonwillison.net/atom/everything/", 1.2, {}),
    ("Latent Space", "rss", "https://www.latent.space/feed", 1.1, {}),
    ("Interconnects", "rss", "https://www.interconnects.ai/feed", 1.1, {}),
    ("Ahead of AI", "rss", "https://magazine.sebastianraschka.com/feed", 1.0, {}),
    # News sites
    ("The Decoder", "rss", "https://the-decoder.com/feed/", 1.1, {}),
    ("MarkTechPost", "rss", "https://www.marktechpost.com/feed/", 0.8, {}),
    ("The Verge AI", "rss", "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml", 1.0, {}),
    ("TechCrunch AI", "rss", "https://techcrunch.com/category/artificial-intelligence/feed/", 0.9, {}),
    ("Ars Technica AI", "rss", "https://arstechnica.com/ai/feed/", 1.0, {}),
    ("VentureBeat AI", "rss", "https://venturebeat.com/category/ai/feed/", 0.9, {"browser_ua": True}),
    # Community. Reddit is not listed: since Nov 2025 its API needs approval (Responsible Builder
    # Policy) and anonymous requests from servers get 403. fetch_reddit still works with approved
    # credentials: add ("r/LocalLLaMA", "reddit", "https://www.reddit.com/r/LocalLLaMA", 1.1,
    # {"min_score": 150}) and set REDDIT_CLIENT_ID / REDDIT_CLIENT_SECRET.
    ("Hacker News", "hn", "https://hn.algolia.com/api/v1/search_by_date", 1.0, {"min_points": 60}),
    ("Lobsters AI", "rss", "https://lobste.rs/t/ai.rss", 0.8, {}),
    ("HF Daily Papers", "hf_papers", "https://huggingface.co/api/daily_papers", 1.0, {"min_upvotes": 25}),
    ("HF Trending Models", "hf_models", "https://huggingface.co/api/models", 1.0,
     {"limit": 30, "max_age_days": 14, "min_likes": 50}),
]


def seed_sources(conn) -> None:
    """Insert or update the built-in sources. The enabled flag is left as the admin set it."""
    for name, kind, url, weight, cfg in SEED_SOURCES:
        conn.execute(
            "INSERT INTO sources (name, kind, url, weight, config) VALUES (%s, %s, %s, %s, %s)"
            " ON CONFLICT (name) DO UPDATE SET kind = EXCLUDED.kind, url = EXCLUDED.url,"
            " weight = EXCLUDED.weight, config = EXCLUDED.config",
            (name, kind, url, weight, json.dumps(cfg)),
        )
    conn.commit()


BROWSER_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


def _ua_headers(source: dict) -> dict:
    return {"User-Agent": BROWSER_UA} if source["config"].get("browser_ua") else {}


def make_client() -> httpx.Client:
    return httpx.Client(
        timeout=httpx.Timeout(20.0, connect=10.0),
        follow_redirects=True,
        headers={"User-Agent": config.USER_AGENT, "Accept-Language": "en"},
    )


def fetch_source(client: httpx.Client, source: dict) -> FetchResult:
    fn = FETCHERS[source["kind"]]
    return fn(client, source)


def _ts(struct) -> datetime | None:
    if not struct:
        return None
    return datetime.fromtimestamp(calendar.timegm(struct), tz=timezone.utc)


def _iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def fetch_rss(client: httpx.Client, source: dict) -> FetchResult:
    headers = _ua_headers(source)
    if source.get("etag"):
        headers["If-None-Match"] = source["etag"]
    if source.get("last_modified"):
        headers["If-Modified-Since"] = source["last_modified"]
    resp = client.get(source["url"], headers=headers)
    if resp.status_code == 304:
        return FetchResult([], source.get("etag"), source.get("last_modified"), not_modified=True)
    resp.raise_for_status()
    feed = feedparser.parse(resp.content)
    if feed.bozo and not feed.entries:
        raise ValueError(f"unparseable feed: {feed.bozo_exception!r}")
    items = []
    for e in feed.entries:
        link = e.get("link")
        title = strip_html(e.get("title", ""))
        if not link or not title:
            continue
        summary = e.get("summary") or ""
        if not summary and e.get("content"):
            summary = e.content[0].get("value", "")
        items.append(RawItem(
            url=urljoin(source["url"], link),
            title=title,
            snippet=strip_html(summary)[:1500],
            published_at=_ts(e.get("published_parsed") or e.get("updated_parsed")),
        ))
    return FetchResult(items, resp.headers.get("etag"), resp.headers.get("last-modified"))


_ANCHOR = re.compile(r"<a\b[^>]*?href=\"([^\"#?]+)\"[^>]*>(.*?)</a>", re.S | re.I)


def fetch_html(client: httpx.Client, source: dict) -> FetchResult:
    """Scrape article links from a news index page that has no feed.

    Items get no date (they are stamped with the fetch time on first sight), so the first run
    would flood with old posts; to avoid that, the first fetch of a source only records the URLs
    as already-seen (see pipeline: html items from a never-successful source are marked old).
    """
    pattern = re.compile(source["config"].get("link_pattern", r"."))
    resp = client.get(source["url"], headers=_ua_headers(source))
    resp.raise_for_status()
    seen: dict[str, str] = {}
    for href, inner in _ANCHOR.findall(resp.text):
        path = re.sub(r"^https?://[^/]+", "", href)
        if not pattern.search(path):
            continue
        text = strip_html(inner)
        # Card links often contain category, date and blurb; keep the longest text we saw.
        if len(text) > len(seen.get(path, "")):
            seen[path] = text
    items = [
        RawItem(url=urljoin(source["url"], path), title=text[:300], snippet=text[:1000])
        for path, text in seen.items() if len(text) >= 8
    ]
    if not items:
        raise ValueError("no article links matched the link pattern")
    return FetchResult(items)


def fetch_hn(client: httpx.Client, source: dict) -> FetchResult:
    min_points = int(source["config"].get("min_points", 100))
    since = int((datetime.now(timezone.utc) - timedelta(days=config.MAX_ITEM_AGE_DAYS)).timestamp())
    items = []
    for page in range(3):
        resp = client.get(source["url"], params={
            "tags": "story",
            "numericFilters": f"points>={min_points},created_at_i>{since}",
            "hitsPerPage": 200,
            "page": page,
        })
        resp.raise_for_status()
        data = resp.json()
        for h in data.get("hits", []):
            title = h.get("title") or ""
            if not title or not AI_KEYWORDS.search(title):
                continue
            hn_url = f"https://news.ycombinator.com/item?id={h['objectID']}"
            items.append(RawItem(
                url=h.get("url") or hn_url,
                title=title,
                snippet=strip_html(h.get("story_text") or "")[:800],
                published_at=_iso(h.get("created_at")),
                extra={"hn_points": h.get("points"), "hn_comments": h.get("num_comments"),
                       "discussion_url": hn_url},
            ))
        if page + 1 >= data.get("nbPages", 0):
            break
    return FetchResult(items)


_reddit_token: dict = {}


def _reddit_auth(client: httpx.Client) -> dict | None:
    """App-only OAuth token, when REDDIT_CLIENT_ID / REDDIT_CLIENT_SECRET are configured."""
    if not (config.REDDIT_CLIENT_ID and config.REDDIT_CLIENT_SECRET):
        return None
    if _reddit_token.get("expires", 0) < time.time() + 60:
        resp = client.post(
            "https://www.reddit.com/api/v1/access_token",
            data={"grant_type": "client_credentials"},
            auth=(config.REDDIT_CLIENT_ID, config.REDDIT_CLIENT_SECRET),
        )
        resp.raise_for_status()
        data = resp.json()
        _reddit_token.update(token=data["access_token"], expires=time.time() + data.get("expires_in", 3600))
    return {"Authorization": f"Bearer {_reddit_token['token']}"}


def fetch_reddit(client: httpx.Client, source: dict) -> FetchResult:
    min_score = int(source["config"].get("min_score", 100))
    sub_path = re.sub(r"^https?://[^/]+", "", source["url"]).rstrip("/")  # "/r/LocalLLaMA"
    auth = _reddit_auth(client)
    params = {"t": "day", "limit": 50, "raw_json": 1}
    if auth:
        resp = client.get(f"https://oauth.reddit.com{sub_path}/top", params=params, headers=auth)
    else:
        resp = client.get(f"https://www.reddit.com{sub_path}/top.json", params=params)
        if resp.status_code in (403, 429):
            raise RuntimeError(f"Reddit refused anonymous access (HTTP {resp.status_code}); "
                               "set REDDIT_CLIENT_ID and REDDIT_CLIENT_SECRET in the env file")
    resp.raise_for_status()
    items = []
    for child in resp.json().get("data", {}).get("children", []):
        p = child.get("data", {})
        if p.get("stickied") or p.get("score", 0) < min_score:
            continue
        permalink = "https://www.reddit.com" + p.get("permalink", "")
        link = p.get("url_overridden_by_dest") or permalink
        # Image/video posts link to media hosts; the discussion is the useful page.
        if re.search(r"(i\.redd\.it|v\.redd\.it|imgur\.com|reddit\.com/gallery)", link):
            link = permalink
        items.append(RawItem(
            url=link,
            title=p.get("title", ""),
            snippet=(p.get("selftext") or "")[:1200],
            published_at=datetime.fromtimestamp(p.get("created_utc", 0), tz=timezone.utc),
            extra={"reddit_score": p.get("score"), "reddit_comments": p.get("num_comments"),
                   "flair": p.get("link_flair_text"), "discussion_url": permalink},
        ))
    return FetchResult(items)


def fetch_hf_papers(client: httpx.Client, source: dict) -> FetchResult:
    min_upvotes = int(source["config"].get("min_upvotes", 25))
    resp = client.get(source["url"], params={"limit": 100})
    resp.raise_for_status()
    items = []
    for row in resp.json():
        paper = row.get("paper", {})
        upvotes = paper.get("upvotes", 0)
        if upvotes < min_upvotes:
            continue
        pid = paper.get("id")
        items.append(RawItem(
            url=f"https://huggingface.co/papers/{pid}",
            title=row.get("title") or paper.get("title", ""),
            snippet=(paper.get("ai_summary") or paper.get("summary") or "")[:1200],
            published_at=_iso(row.get("publishedAt") or paper.get("publishedAt")),
            extra={"hf_upvotes": upvotes},
        ))
    return FetchResult(items)


def fetch_hf_models(client: httpx.Client, source: dict) -> FetchResult:
    cfg = source["config"]
    max_age = timedelta(days=int(cfg.get("max_age_days", 14)))
    min_likes = int(cfg.get("min_likes", 50))
    resp = client.get(source["url"], params={
        "sort": "trendingScore", "limit": int(cfg.get("limit", 30)), "full": "false",
    })
    resp.raise_for_status()
    now = datetime.now(timezone.utc)
    items = []
    for m in resp.json():
        created = _iso(m.get("createdAt"))
        if not created or now - created > max_age or m.get("likes", 0) < min_likes:
            continue
        mid = m.get("id") or m.get("modelId")
        tag = m.get("pipeline_tag") or "model"
        items.append(RawItem(
            url=f"https://huggingface.co/{mid}",
            title=f"{mid} ({tag}) trending on Hugging Face",
            snippet=f"New {tag} model {mid}. Likes: {m.get('likes')}, downloads: {m.get('downloads')}. "
                    f"Tags: {', '.join((m.get('tags') or [])[:12])}",
            # Stamp with fetch time: a model is "news" when it starts trending, not when uploaded.
            published_at=now,
            extra={"hf_likes": m.get("likes"), "hf_trending": m.get("trendingScore")},
        ))
    return FetchResult(items)


FETCHERS = {
    "rss": fetch_rss,
    "html": fetch_html,
    "hn": fetch_hn,
    "reddit": fetch_reddit,
    "hf_papers": fetch_hf_papers,
    "hf_models": fetch_hf_models,
}
