import json

from ainews.classify import build_user_message, parse_results


def _r(**kw):
    base = {"id": "i0", "relevant": True, "category": "llms", "importance": "major", "title": "T",
            "summary": "S", "reason": "R", "duplicate_of": ""}
    base.update(kw)
    return base


def test_parse_results_filters_unknown_ids():
    text = json.dumps({"results": [_r(id="i0"), _r(id="i9")]})
    out = parse_results(text, {"i0", "i1"})
    assert set(out) == {"i0"}


def test_parse_results_coerces_bad_values():
    text = json.dumps({"results": [_r(category="robots", importance="huge")]})
    c = parse_results(text, {"i0"})["i0"]
    assert c.category == "other" and c.importance == "minor"


def test_irrelevant_is_always_minor():
    text = json.dumps({"results": [_r(relevant=False, importance="major")]})
    assert parse_results(text, {"i0"})["i0"].importance == "minor"


def test_duplicate_of_sanitized():
    text = json.dumps({"results": [_r(id="i0", duplicate_of="i0"), _r(id="i1", duplicate_of="s12"),
                                   _r(id="i2", duplicate_of="banana")]})
    out = parse_results(text, {"i0", "i1", "i2"})
    assert out["i0"].duplicate_of == "" and out["i1"].duplicate_of == "s12" and out["i2"].duplicate_of == ""


def test_build_user_message_is_json_after_header():
    items = [{"key": "i0", "source_name": "HN", "weight": 1.0, "title": "x", "snippet": "y",
              "url": "https://e.com", "extra": {"hn_points": 300, "discussion_url": "z"}}]
    msg = build_user_message(items, [{"id": 5, "title": "old"}])
    payload = json.loads(msg.split("\n\n", 1)[1])
    assert payload["recent_stories"] == [{"id": "s5", "title": "old"}]
    assert payload["items"][0]["signals"] == {"hn_points": 300}
