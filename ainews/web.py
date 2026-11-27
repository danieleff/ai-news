"""Public read-only web UI. Read/star state lives in the visitor's browser (localStorage).

Routes under BASE_PATH/admin/ change data; protect them with HTTP basic auth in the reverse proxy.
"""
from __future__ import annotations

import os
from collections import OrderedDict
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import APIRouter, FastAPI, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from psycopg_pool import ConnectionPool
from psycopg.rows import dict_row

from . import config, db
from .classify import CATEGORIES

HERE = Path(__file__).resolve().parent
B = config.BASE_PATH
PAGE_SIZE = 60
DISPLAY_TZ = ZoneInfo(os.environ.get("DISPLAY_TZ", "UTC"))

CATEGORY_LABELS = {
    "coding-models": "Coding", "llms": "LLMs", "local-llms": "Local LLMs", "image": "Image",
    "video": "Video", "audio": "Audio", "agents-tools": "Agents & tools",
    "research-breakthroughs": "Research", "evals-reviews": "Evals & reviews", "other": "Other",
}
IMPORTANCE_FILTERS = {
    "major": ("major",),
    "mm": ("major", "medium"),
    "all": ("major", "medium", "minor"),
}

pool: ConnectionPool | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global pool
    db.migrate()
    pool = ConnectionPool(config.DATABASE_URL, min_size=1, max_size=4,
                          kwargs={"row_factory": dict_row}, open=True)
    yield
    pool.close()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
router = APIRouter(prefix=B)
templates = Jinja2Templates(directory=HERE / "templates")
templates.env.globals.update(B=B, CATEGORY_LABELS=CATEGORY_LABELS, CATEGORIES=CATEGORIES)


def age(ts: datetime) -> str:
    secs = (datetime.now(timezone.utc) - ts).total_seconds()
    if secs < 3600:
        return f"{max(1, int(secs // 60))}m"
    if secs < 86400:
        return f"{int(secs // 3600)}h"
    return f"{int(secs // 86400)}d"


templates.env.filters["age"] = age
templates.env.filters["rfc822"] = lambda ts: format_datetime(ts.astimezone(timezone.utc), usegmt=True)
templates.env.filters["local"] =lambda ts, fmt="%Y-%m-%d %H:%M": ts.astimezone(DISPLAY_TZ).strftime(fmt)


def load_stories(where: str, params: dict, limit: int, offset: int = 0) -> list[dict]:
    with pool.connection() as conn:
        stories = conn.execute(
            f"SELECT * FROM stories s WHERE {where} ORDER BY published_at DESC LIMIT %(limit)s"
            " OFFSET %(offset)s", {**params, "limit": limit, "offset": offset}).fetchall()
        if stories:
            links = conn.execute(
                """SELECT i.story_id, i.url, i.extra->>'discussion_url' AS discussion_url,
                          src.name, src.weight
                   FROM items i JOIN sources src ON src.id = i.source_id
                   WHERE i.story_id = ANY(%s) ORDER BY src.weight DESC, i.published_at""",
                ([s["id"] for s in stories],)).fetchall()
            by_story: dict[int, list] = {}
            for link in links:
                by_story.setdefault(link["story_id"], []).append(link)
            for s in stories:
                s["links"] = by_story.get(s["id"], [])
    return stories


def group_by_day(stories: list[dict]) -> "OrderedDict[str, list[dict]]":
    groups: OrderedDict[str, list[dict]] = OrderedDict()
    today = datetime.now(DISPLAY_TZ).date()
    for s in stories:
        d = s["published_at"].astimezone(DISPLAY_TZ).date()
        delta = (today - d).days
        label = "Today" if delta == 0 else "Yesterday" if delta == 1 else d.strftime("%A, %d %B %Y")
        groups.setdefault(label, []).append(s)
    return groups


@router.get("/")
def index(request: Request, cat: str = "", imp: str = "mm", q: str = "", page: int = Query(0, ge=0)):
    if imp not in IMPORTANCE_FILTERS:
        imp = "mm"
    clauses = ["importance = ANY(%(imp)s)"]
    params: dict = {"imp": list(IMPORTANCE_FILTERS[imp])}
    if imp != "all":
        clauses.append("relevant")
    if cat in CATEGORIES:
        clauses.append("category = %(cat)s")
        params["cat"] = cat
    if q.strip():
        clauses.append("tsv @@ websearch_to_tsquery('english', %(q)s)")
        params["q"] = q.strip()
    stories = load_stories(" AND ".join(clauses), params, PAGE_SIZE + 1, page * PAGE_SIZE)
    has_more = len(stories) > PAGE_SIZE
    stories = stories[:PAGE_SIZE]
    return templates.TemplateResponse(request, "index.html", {
        "groups": group_by_day(stories), "cat": cat, "imp": imp, "q": q, "page": page,
        "has_more": has_more, "view": "feed",
    })


@router.get("/starred")
def starred(request: Request, ids: str = ""):
    id_list = [int(x) for x in ids.split(",") if x.strip().isdigit()][:500]
    stories = load_stories("id = ANY(%(ids)s)", {"ids": id_list}, 500) if id_list else []
    return templates.TemplateResponse(request, "index.html", {
        "groups": group_by_day(stories), "cat": "", "imp": "all", "q": "", "page": 0,
        "has_more": False, "view": "starred",
    })


def _sources_context() -> dict:
    with pool.connection() as conn:
        sources = conn.execute(
            """SELECT s.*, (SELECT count(*) FROM items i WHERE i.source_id = s.id
                            AND i.fetched_at > now() - interval '7 days') AS items_7d,
                      (SELECT count(*) FROM items i JOIN stories st ON st.id = i.story_id
                       WHERE i.source_id = s.id AND st.relevant AND st.importance IN ('major', 'medium')
                       AND i.fetched_at > now() - interval '7 days') AS kept_7d
               FROM sources s ORDER BY s.enabled DESC, s.name""").fetchall()
    return {"sources": sources}


@router.get("/sources")
def sources_page(request: Request):
    return templates.TemplateResponse(request, "sources.html", {**_sources_context(), "admin": False,
                                                                "view": "sources"})


@router.get("/admin/sources")
def admin_sources(request: Request):
    return templates.TemplateResponse(request, "sources.html", {**_sources_context(), "admin": True,
                                                                "view": "sources"})


@router.post("/admin/sources/{source_id}/toggle")
def toggle_source(source_id: int):
    with pool.connection() as conn:
        conn.execute("UPDATE sources SET enabled = NOT enabled WHERE id = %s", (source_id,))
    return RedirectResponse(f"{B}/admin/sources", status_code=303)


@router.get("/stats")
def stats(request: Request):
    with pool.connection() as conn:
        counts = conn.execute(
            """SELECT count(*) FILTER (WHERE relevant AND importance = 'major') AS major,
                      count(*) FILTER (WHERE relevant AND importance = 'medium') AS medium,
                      count(*) FILTER (WHERE importance = 'minor' OR NOT relevant) AS minor,
                      count(*) FILTER (WHERE first_seen_at > now() - interval '24 hours') AS last_24h
               FROM stories""").fetchone()
        by_cat = conn.execute(
            """SELECT category, count(*) AS n FROM stories
               WHERE relevant AND importance IN ('major', 'medium')
                 AND first_seen_at > now() - interval '7 days'
               GROUP BY category ORDER BY n DESC""").fetchall()
        usage = conn.execute(
            """SELECT date_trunc('day', at AT TIME ZONE 'UTC')::date AS day, sum(input_tokens) AS input,
                      sum(output_tokens) AS output, sum(cost_usd) AS cost, sum(n_items) AS items,
                      count(*) AS calls
               FROM llm_usage WHERE at > now() - interval '14 days'
               GROUP BY 1 ORDER BY 1 DESC""").fetchall()
        runs = conn.execute("SELECT * FROM runs ORDER BY started_at DESC LIMIT 10").fetchall()
        item_total = conn.execute("SELECT count(*) AS n FROM items").fetchone()["n"]
    return templates.TemplateResponse(request, "stats.html", {
        "counts": counts, "by_cat": by_cat, "usage": usage, "runs": runs, "item_total": item_total,
        "budget": config.DAILY_BUDGET_USD, "view": "stats",
    })


@router.get("/feed.xml")
def rss(request: Request, imp: str = "mm"):
    levels = list(IMPORTANCE_FILTERS.get(imp, IMPORTANCE_FILTERS["mm"]))
    stories = load_stories("relevant AND importance = ANY(%(imp)s)", {"imp": levels}, 100)
    base_url = str(request.base_url).rstrip("/") + B + "/"
    body = templates.get_template("feed.xml").render(stories=stories, base_url=base_url)
    return Response(body, media_type="application/rss+xml; charset=utf-8")


@router.get("/healthz")
def healthz():
    with pool.connection() as conn:
        last = conn.execute("SELECT max(finished_at) AS t FROM runs").fetchone()["t"]
    stale = last is None or (datetime.now(timezone.utc) - last).total_seconds() > 3 * 3600
    return JSONResponse({"ok": True, "last_run": last.isoformat() if last else None, "stale": stale})


app.include_router(router)
app.mount(f"{B}/static", StaticFiles(directory=HERE / "static"), name="static")

if B:
    @app.get(B, include_in_schema=False)
    def _slash():
        return RedirectResponse(f"{B}/", status_code=308)
