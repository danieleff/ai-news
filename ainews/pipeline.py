"""One fetch-and-curate run: fetch sources, dedupe, classify, clean up.

Run with `python -m ainews.pipeline` (the systemd timer does this every 30 minutes).
"""
from __future__ import annotations

import json
import logging
import sys
import time
from datetime import datetime, timedelta, timezone

from . import config, db
from .classify import Classification, Classifier
from .sources import fetch_source, make_client, seed_sources
from .textutil import canonical_url, is_same_story, normalize_title

log = logging.getLogger("ainews.pipeline")

PRIMARY_KINDS = ("rss", "html")
# The first time an html index page is scraped, only this many links (in page order, newest
# first on the sites we scrape) are treated as news; the rest are recorded as already seen.
HTML_FIRST_RUN_KEEP = 3
SEEN_ONLY = 99  # classify_attempts marker for items we never want to classify


def now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------- fetching

def fetch_all(conn) -> tuple[int, int]:
    """Fetch every enabled source. Returns (new_items, errors)."""
    sources = conn.execute("SELECT * FROM sources WHERE enabled ORDER BY id").fetchall()
    cutoff = now() - timedelta(days=config.MAX_ITEM_AGE_DAYS)
    new_items = errors = 0
    with make_client() as client:
        for src in sources:
            started = time.monotonic()
            try:
                result = fetch_source(client, src)
            except Exception as exc:  # one bad source must not stop the run
                errors += 1
                msg = f"{type(exc).__name__}: {exc}"[:500]
                log.warning("source %s failed: %s", src["name"], msg)
                conn.execute(
                    "UPDATE sources SET last_fetched_at = now(), last_error = %s, last_error_at = now()"
                    " WHERE id = %s", (msg, src["id"]))
                conn.commit()
                continue
            first_html_run = src["kind"] == "html" and src["last_success_at"] is None
            added = 0
            for idx, item in enumerate(result.items):
                published = item.published_at or now()
                if published < cutoff:
                    continue
                if published > now() + timedelta(hours=1):
                    published = now()
                attempts = SEEN_ONLY if first_html_run and idx >= HTML_FIRST_RUN_KEEP else 0
                row = conn.execute(
                    "INSERT INTO items (source_id, url, title, norm_title, snippet, published_at, extra,"
                    " classify_attempts) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)"
                    " ON CONFLICT (url) DO NOTHING RETURNING id",
                    (src["id"], canonical_url(item.url), item.title[:500], normalize_title(item.title),
                     item.snippet, published, json.dumps(item.extra), attempts),
                ).fetchone()
                if row and attempts == 0:
                    added += 1
            conn.execute(
                "UPDATE sources SET last_fetched_at = now(), last_success_at = now(), last_error = NULL,"
                " etag = %s, last_modified = %s WHERE id = %s",
                (result.etag, result.last_modified, src["id"]))
            conn.commit()
            new_items += added
            log.info("source %-22s %3d items, %3d new (%.1fs)%s", src["name"], len(result.items), added,
                     time.monotonic() - started, " [304]" if result.not_modified else "")
    return new_items, errors


# ---------------------------------------------------------------- story bookkeeping

def attach_item(conn, item_id: int, story_id: int) -> None:
    conn.execute("UPDATE items SET story_id = %s WHERE id = %s", (story_id, item_id))
    story = conn.execute(
        "UPDATE stories s SET source_count = (SELECT count(DISTINCT source_id) FROM items"
        " WHERE story_id = s.id) WHERE id = %s RETURNING *", (story_id,)).fetchone()
    # Wide coverage is a strong importance signal.
    if story["relevant"]:
        if story["source_count"] >= 4 and story["importance"] in ("minor", "medium"):
            conn.execute("UPDATE stories SET importance = 'major' WHERE id = %s", (story_id,))
        elif story["source_count"] >= 3 and story["importance"] == "minor":
            conn.execute("UPDATE stories SET importance = 'medium' WHERE id = %s", (story_id,))
    # Prefer linking to a primary source (lab blog, news site) over an aggregator.
    conn.execute(
        """UPDATE stories s SET main_url = i.url FROM items i JOIN sources src ON src.id = i.source_id
           WHERE s.id = %(sid)s AND i.id = %(iid)s AND src.kind = ANY(%(primary)s)
             AND NOT EXISTS (SELECT 1 FROM items i2 JOIN sources s2 ON s2.id = i2.source_id
                             WHERE i2.url = s.main_url AND s2.kind = ANY(%(primary)s))""",
        {"sid": story_id, "iid": item_id, "primary": list(PRIMARY_KINDS)})


def create_story(conn, item: dict, c: Classification) -> int:
    row = conn.execute(
        "INSERT INTO stories (title, summary, category, importance, relevant, reason, main_url,"
        " published_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
        (c.title or item["title"], c.summary, c.category, c.importance, c.relevant, c.reason,
         item["url"], item["published_at"]),
    ).fetchone()
    conn.execute("UPDATE items SET story_id = %s WHERE id = %s", (row["id"], item["id"]))
    return row["id"]


def recent_window() -> datetime:
    return now() - timedelta(days=config.MAX_ITEM_AGE_DAYS)


def cluster_by_title(conn) -> int:
    """Attach unassigned items whose title closely matches an item of a recent story."""
    pending = conn.execute(
        "SELECT id, norm_title FROM items WHERE story_id IS NULL AND classify_attempts < 3").fetchall()
    if not pending:
        return 0
    recent = conn.execute(
        "SELECT i.story_id, i.norm_title FROM items i JOIN stories s ON s.id = i.story_id"
        " WHERE s.first_seen_at > %s", (recent_window(),)).fetchall()
    attached = 0
    for it in pending:
        for r in recent:
            if is_same_story(it["norm_title"], r["norm_title"]):
                attach_item(conn, it["id"], r["story_id"])
                attached += 1
                break
    conn.commit()
    return attached


# ---------------------------------------------------------------- classification

def spent_today(conn) -> float:
    row = conn.execute(
        "SELECT coalesce(sum(cost_usd), 0) AS c FROM llm_usage"
        " WHERE at >= date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'").fetchone()
    return float(row["c"])


def classify_pending(conn, classifier: Classifier) -> int:
    classified = 0
    while True:
        if spent_today(conn) >= config.DAILY_BUDGET_USD:
            log.warning("daily LLM budget of $%.2f reached; leaving the rest for tomorrow",
                        config.DAILY_BUDGET_USD)
            break
        rows = conn.execute(
            """SELECT i.id, i.url, i.title, i.snippet, i.published_at, i.extra,
                      s.name AS source_name, s.weight
               FROM items i JOIN sources s ON s.id = i.source_id
               WHERE i.story_id IS NULL AND i.classify_attempts < 3
               ORDER BY i.published_at DESC LIMIT %s""", (config.CLASSIFY_BATCH_SIZE,)).fetchall()
        if not rows:
            break
        batch = [dict(r, key=f"i{n}") for n, r in enumerate(rows)]
        recent = conn.execute(
            "SELECT id, title FROM stories WHERE relevant AND first_seen_at > %s"
            " ORDER BY first_seen_at DESC LIMIT 120", (recent_window(),)).fetchall()
        conn.execute("UPDATE items SET classify_attempts = classify_attempts + 1 WHERE id = ANY(%s)",
                     ([r["id"] for r in rows],))
        conn.commit()
        try:
            result = classifier.classify(batch, recent)
        except Exception:
            log.exception("classification call failed")
            break
        conn.execute(
            "INSERT INTO llm_usage (model, input_tokens, output_tokens, cost_usd, n_items)"
            " VALUES (%s, %s, %s, %s, %s)",
            (config.CLAUDE_MODEL, result.input_tokens, result.output_tokens, result.cost_usd, len(batch)))
        recent_ids = {f"s{s['id']}": s["id"] for s in recent}
        story_of_key: dict[str, int] = {}
        for it in batch:
            c = result.results.get(it["key"])
            if c is None:
                continue
            target = None
            if c.duplicate_of in recent_ids:
                target = recent_ids[c.duplicate_of]
            elif c.duplicate_of in story_of_key:
                target = story_of_key[c.duplicate_of]
            if target is not None:
                attach_item(conn, it["id"], target)
                story_of_key[it["key"]] = target
            else:
                story_of_key[it["key"]] = create_story(conn, it, c)
            classified += 1
        conn.commit()
        log.info("classified batch: %d/%d items, %d in / %d out tokens, $%.4f", len(result.results),
                 len(batch), result.input_tokens, result.output_tokens, result.cost_usd)
    return classified


# ---------------------------------------------------------------- cleanup

def cleanup(conn) -> None:
    old = now() - timedelta(days=config.RETENTION_MINOR_DAYS)
    doomed = "SELECT id FROM stories WHERE (NOT relevant OR importance = 'minor') AND first_seen_at < %(old)s"
    # Items from scraped index pages stay as "seen" markers, or they would come back as new.
    conn.execute(
        f"""UPDATE items SET story_id = NULL, classify_attempts = {SEEN_ONLY}
            WHERE story_id IN ({doomed})
              AND source_id IN (SELECT id FROM sources WHERE kind = 'html')""", {"old": old})
    conn.execute(f"DELETE FROM stories WHERE id IN ({doomed})", {"old": old})
    conn.execute(
        "DELETE FROM items WHERE story_id IS NULL AND classify_attempts BETWEEN 3 AND 98"
        " AND fetched_at < %s", (old,))
    conn.execute("DELETE FROM llm_usage WHERE at < now() - interval '180 days'")
    conn.execute("DELETE FROM runs WHERE started_at < now() - interval '30 days'")
    conn.commit()


# ---------------------------------------------------------------- entry point

def run() -> int:
    db.migrate()
    with db.connect() as conn:
        seed_sources(conn)
        run_id = conn.execute("INSERT INTO runs DEFAULT VALUES RETURNING id").fetchone()["id"]
        conn.commit()
        new_items, errors = fetch_all(conn)
        clustered = cluster_by_title(conn)
        classified = 0
        note = None
        if config.ANTHROPIC_API_KEY_SET:
            classified = classify_pending(conn, Classifier())
        else:
            note = "ANTHROPIC_API_KEY not set; classification skipped"
            log.warning(note)
        cleanup(conn)
        conn.execute(
            "UPDATE runs SET finished_at = now(), new_items = %s, classified = %s, errors = %s, note = %s"
            " WHERE id = %s", (new_items, classified + clustered, errors, note, run_id))
        conn.commit()
        log.info("run done: %d new items, %d clustered by title, %d classified, %d source errors",
                 new_items, clustered, classified, errors)
    return 0


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    sys.exit(run())


if __name__ == "__main__":
    main()
