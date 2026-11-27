import os


def _float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql:///ainews")
ANTHROPIC_API_KEY_SET = bool(os.environ.get("ANTHROPIC_API_KEY"))
# URL prefix the app is served under (e.g. "/news" for https://example.com/news/).
_base = os.environ.get("BASE_PATH", "/news").strip("/")
BASE_PATH = f"/{_base}" if _base else ""
CLAUDE_MODEL =os.environ.get("CLAUDE_MODEL", "claude-haiku-5-5")
DAILY_BUDGET_USD = _float("DAILY_BUDGET_USD", 0.50)
# Claude Haiku 5.5 list price per million tokens (prompts under 100K tokens).
PRICE_IN_PER_MTOK = _float("PRICE_IN_PER_MTOK", 0.10)
PRICE_OUT_PER_MTOK = _float("PRICE_OUT_PER_MTOK", 0.50)

# Items published earlier than this are ignored when fetching (also the first-run backfill window).
MAX_ITEM_AGE_DAYS = int(_float("MAX_ITEM_AGE_DAYS", 3))
# Minor / irrelevant stories are deleted after this many days.
RETENTION_MINOR_DAYS = int(_float("RETENTION_MINOR_DAYS", 14))
CLASSIFY_BATCH_SIZE = int(_float("CLASSIFY_BATCH_SIZE", 20))

USER_AGENT = os.environ.get(
    "FETCH_USER_AGENT",
    "linux:ai-news-curator:1.0 (personal RSS reader; low volume)",
)

# Optional Reddit "script" app credentials (https://www.reddit.com/prefs/apps); Reddit blocks
# most anonymous requests from servers.
REDDIT_CLIENT_ID = os.environ.get("REDDIT_CLIENT_ID", "")
REDDIT_CLIENT_SECRET = os.environ.get("REDDIT_CLIENT_SECRET", "")
