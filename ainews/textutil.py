"""URL canonicalization and title similarity helpers (pure functions, unit-tested)."""
import html
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_TRACKING_PARAMS = {
    "fbclid", "gclid", "mc_cid", "mc_eid", "ref", "ref_src", "ref_url", "source",
    "utm_campaign", "utm_content", "utm_medium", "utm_name", "utm_source", "utm_term",
    "cmpid", "share", "via", "s", "si", "igshid", "_hsenc", "_hsmi", "mkt_tok",
}


def canonical_url(url: str) -> str:
    """Normalize a URL so the same article from different feeds dedupes to one key."""
    url = url.strip()
    parts = urlsplit(url)
    scheme = "https" if parts.scheme in ("http", "https", "") else parts.scheme
    host = parts.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    if host.startswith("old.reddit.com") or host.startswith("np.reddit.com"):
        host = "reddit.com"
    if host.endswith(":443") or host.endswith(":80"):
        host = host.rsplit(":", 1)[0]
    path = re.sub(r"/{2,}", "/", parts.path or "/")
    if len(path) > 1 and path.endswith("/"):
        path = path[:-1]
    query = [
        (k, v) for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if k.lower() not in _TRACKING_PARAMS and not k.lower().startswith("utm_")
    ]
    query.sort()
    return urlunsplit((scheme, host, path, urlencode(query), ""))


_STOPWORDS = set(
    """a an and are as at be by for from has have how i in into is it its new of on or our
    that the their this to was we what when why will with you your vs via just now out up
    introducing announcing announces released releases release launch launches launched
    today here first""".split()
)


def strip_html(text: str | None) -> str:
    if not text:
        return ""
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def normalize_title(title: str) -> str:
    title = strip_html(title).lower()
    title = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", title)  # drop [D], (video) style tags
    title = re.sub(r"[^a-z0-9.+\- ]+", " ", title)
    tokens = [t.strip(".-") for t in title.split()]
    return " ".join(t for t in tokens if t and t not in _STOPWORDS)


def title_tokens(norm_title: str) -> set[str]:
    return {t for t in norm_title.split() if len(t) > 1}


def title_similarity(a: str, b: str) -> float:
    """Jaccard similarity of normalized-title token sets."""
    ta, tb = title_tokens(a), title_tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def is_same_story(a: str, b: str, threshold: float = 0.6) -> bool:
    ta, tb = title_tokens(a), title_tokens(b)
    if len(ta & tb) < 3:
        return False
    return title_similarity(a, b) >= threshold
