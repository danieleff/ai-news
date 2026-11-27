from ainews.textutil import canonical_url, is_same_story, normalize_title, strip_html


def test_canonical_url_strips_tracking_and_normalizes():
    a = canonical_url("http://www.Example.com/post/?utm_source=x&b=2&a=1&fbclid=zz#frag")
    b = canonical_url("https://example.com/post?a=1&b=2")
    assert a == b == "https://example.com/post?a=1&b=2"


def test_canonical_url_reddit_hosts_collapse():
    assert canonical_url("https://old.reddit.com/r/LocalLLaMA/comments/abc/x/") == \
        canonical_url("https://www.reddit.com/r/LocalLLaMA/comments/abc/x")


def test_canonical_url_keeps_meaningful_query():
    assert canonical_url("https://news.ycombinator.com/item?id=123") == "https://news.ycombinator.com/item?id=123"


def test_strip_html():
    assert strip_html("<p>Hello&nbsp;<b>world</b></p><script>x()</script>") == "Hello world"


def test_normalize_title_drops_tags_and_stopwords():
    assert normalize_title("[D] Introducing Qwen3.5-Coder: the new SOTA (video)") == "qwen3.5-coder sota"


def test_same_story_matches_reworded_titles():
    a = normalize_title("OpenAI releases GPT-6 with 2M token context window")
    b = normalize_title("GPT-6 released by OpenAI: 2M token context window")
    assert is_same_story(a, b)


def test_same_story_rejects_different_news():
    a = normalize_title("OpenAI releases GPT-6 with 2M token context window")
    b = normalize_title("OpenAI raises $40B funding round led by SoftBank")
    assert not is_same_story(a, b)


def test_same_story_needs_enough_overlap():
    assert not is_same_story(normalize_title("Llama 5"), normalize_title("Llama 5"))
