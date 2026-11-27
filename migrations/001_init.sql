-- Sources we fetch from.
CREATE TABLE sources (
    id              serial PRIMARY KEY,
    name            text NOT NULL UNIQUE,
    kind            text NOT NULL,            -- rss | hn | reddit | hf_papers | hf_models | anthropic
    url             text NOT NULL,
    weight          real NOT NULL DEFAULT 1.0,  -- source trust/importance hint for the classifier
    config          jsonb NOT NULL DEFAULT '{}'::jsonb,  -- kind-specific options (thresholds, link patterns)
    enabled         boolean NOT NULL DEFAULT true,
    etag            text,
    last_modified   text,
    last_fetched_at timestamptz,
    last_success_at timestamptz,
    last_error      text,
    last_error_at   timestamptz,
    created_at      timestamptz NOT NULL DEFAULT now()
);

-- A story is one piece of news; several items (links from different sources) can belong to it.
CREATE TABLE stories (
    id              bigserial PRIMARY KEY,
    title           text NOT NULL,
    summary         text,
    category        text,
    importance      text,                      -- major | medium | minor
    relevant        boolean NOT NULL DEFAULT false,
    reason          text,
    main_url        text NOT NULL,
    published_at    timestamptz NOT NULL,
    first_seen_at   timestamptz NOT NULL DEFAULT now(),
    source_count    integer NOT NULL DEFAULT 1,
    is_read         boolean NOT NULL DEFAULT false,
    starred         boolean NOT NULL DEFAULT false,
    tsv             tsvector GENERATED ALWAYS AS (
                        to_tsvector('english', coalesce(title, '') || ' ' || coalesce(summary, ''))
                    ) STORED
);
CREATE INDEX stories_published_idx ON stories (published_at DESC);
CREATE INDEX stories_tsv_idx ON stories USING gin (tsv);

-- Raw fetched items (one per canonical URL).
CREATE TABLE items (
    id              bigserial PRIMARY KEY,
    source_id       integer NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    story_id        bigint REFERENCES stories(id) ON DELETE CASCADE,
    url             text NOT NULL UNIQUE,
    title           text NOT NULL,
    norm_title      text NOT NULL,
    snippet         text,
    published_at    timestamptz NOT NULL,
    fetched_at      timestamptz NOT NULL DEFAULT now(),
    extra           jsonb NOT NULL DEFAULT '{}'::jsonb,
    classify_attempts integer NOT NULL DEFAULT 0
);
CREATE INDEX items_story_idx ON items (story_id);
CREATE INDEX items_unassigned_idx ON items (fetched_at) WHERE story_id IS NULL;

CREATE TABLE llm_usage (
    id              bigserial PRIMARY KEY,
    at              timestamptz NOT NULL DEFAULT now(),
    model           text NOT NULL,
    input_tokens    integer NOT NULL,
    output_tokens   integer NOT NULL,
    cost_usd        numeric(10, 6) NOT NULL,
    n_items         integer NOT NULL
);
CREATE INDEX llm_usage_at_idx ON llm_usage (at);

CREATE TABLE runs (
    id              bigserial PRIMARY KEY,
    started_at      timestamptz NOT NULL DEFAULT now(),
    finished_at     timestamptz,
    new_items       integer NOT NULL DEFAULT 0,
    classified      integer NOT NULL DEFAULT 0,
    errors          integer NOT NULL DEFAULT 0,
    note            text
);
