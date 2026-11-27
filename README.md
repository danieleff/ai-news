# AI News

A personal, curated feed of AI news about the digital world: model releases (coding models, LLMs,
local models, image, video, audio), developer tools, breakthroughs, benchmarks and reviews.
Only **major** and **medium** stories are shown by default.

Live at <https://danieleff.com/news/>.

## How it works

Every 30 minutes, a systemd timer runs `python -m ainews.pipeline`, which does the following:

1. **Fetch.** It reads about 35 sources: lab blogs (RSS, or scraped index pages when there is no
   feed), news sites, newsletters, Hacker News (Algolia API), Lobsters, Ollama's newest-models
   list, Hugging Face Daily Papers and Hugging Face trending models. Items older than 3 days are ignored. Each item is stored once,
   keyed by its canonical URL.
2. **Cluster.** A new item whose title closely matches an item of a recent story is attached to
   that story (word-set Jaccard similarity).
3. **Classify.** The remaining items go to Claude Haiku (`claude-haiku-5-5`) in batches of 20,
   using a JSON-schema structured output. For each item it returns:
   - whether the item is relevant;
   - a category and an importance (major, medium or minor);
   - a cleaned-up headline and a one-to-two-sentence summary;
   - whether the item duplicates a recent story.

   Stories covered by 3 or more sources are bumped up in importance. A daily spend guard
   (`DAILY_BUDGET_USD`) stops classification once the budget is used.
4. **Clean up.** Minor and off-topic stories are deleted after 14 days. Major and medium stories
   are kept.

The web UI (FastAPI + Jinja, no build step) is public and read-only. Read and starred state is
kept in each visitor's browser (localStorage). There is also an RSS feed at `/news/feed.xml`.
`/news/admin/sources` can enable or disable sources and must be protected by the reverse proxy
(HTTP basic auth).

## Layout

```
ainews/            app package
  sources.py       source list (SEED_SOURCES) and fetchers
  classify.py      Claude prompt, schema, response parsing
  pipeline.py      the fetch -> cluster -> classify -> cleanup run
  web.py           web UI
migrations/        SQL migrations, applied automatically at startup
deploy/            systemd units, install script, nginx locations
tests/             pytest unit tests
```

## Server setup (Ubuntu)

- Postgres: role and database `ainews`, using peer auth over the unix socket
  (`DATABASE_URL=postgresql:///ainews`).
- The `ainews` system user. The code lives in `/opt/ainews/app` and the virtualenv in
  `/opt/ainews/venv`.
- `/etc/ainews/env` (mode 640, root:ainews):

  ```
  ANTHROPIC_API_KEY=...
  DATABASE_URL=postgresql:///ainews
  CLAUDE_MODEL=claude-haiku-5-5
  DAILY_BUDGET_USD=0.50
  BASE_PATH=/news
  # DISPLAY_TZ=Europe/Berlin   (default UTC; used for day grouping)
  # optional, only with approved Reddit API access:
  # REDDIT_CLIENT_ID=...
  # REDDIT_CLIENT_SECRET=...
  ```

- Install or update: `sudo ./deploy/install.sh` from a checkout. This rsyncs the code to
  `/opt/ainews/app`, updates the venv, installs the systemd units and restarts the web service.
- Reverse proxy: nginx, see `deploy/nginx-news.conf`. Keep the `/news` prefix when proxying.

## Operations

| Task | Command |
|---|---|
| Run a fetch now | `sudo systemctl start ainews-fetch.service` |
| Fetch logs | `journalctl -u ainews-fetch -n 200` |
| Web logs | `journalctl -u ainews-web -f` |
| Next scheduled runs | `systemctl list-timers ainews-fetch.timer` |
| DB shell | `sudo -u ainews psql ainews` |
| Change the budget, key or model | edit `/etc/ainews/env`; the next fetch picks it up (restart `ainews-web` for web-side settings) |
| Change the admin password | `sudo htpasswd -iB /etc/nginx/ainews.htpasswd dani` (no reload needed) |

**Adding a source:** add a row to `SEED_SOURCES` in `ainews/sources.py` and redeploy. The built-in
sources are upserted on every run, but whether a source is enabled is left as you set it on the
admin page. Supported kinds:

- `rss`: any RSS or Atom feed.
- `html`: scrapes links matching `config.link_pattern` from an index page. On the first fetch, only
  the top 3 links are treated as new.
- `hn`, `reddit`, `hf_papers`, `hf_models`: options such as `min_points`, `min_score`,
  `min_upvotes` and `min_likes` go in `config`.

**Reddit:** not used. Since November 2025 Reddit's API needs approval under its Responsible
Builder Policy, and anonymous requests from servers get 403. `fetch_reddit` still works with
approved credentials: add a `reddit` source to `SEED_SOURCES` (there is an example in a comment)
and set `REDDIT_CLIENT_ID` and `REDDIT_CLIENT_SECRET` in the env file.

## Development

```
python -m venv .venv && .venv/Scripts/pip install -r requirements.txt pytest
.venv/Scripts/python -m pytest -q
DATABASE_URL=postgresql://postgres@localhost:5432/ainews python -m ainews.pipeline
DATABASE_URL=... uvicorn ainews.web:app --port 8000   # then open http://127.0.0.1:8000/news/
```
