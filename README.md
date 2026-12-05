# BeyondPath

Learning paths into an unfamiliar stack. BeyondPath stores a skill profile, finds the gaps
for a goal using the skill graph in `skills.json`, builds a learning path, and tracks progress.

**Stack:** Python 3.12+ · FastAPI · SQLite · Jinja2

The challenge brief is in [`docs/CHALLENGE.md`](docs/CHALLENGE.md). Decisions are logged in
[`.worklog/README.md`](.worklog/README.md).

## Run locally

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/uvicorn beyond_path.main:app --reload
```

Open http://127.0.0.1:8000/health.

## Test and lint

```bash
.venv/bin/pytest
.venv/bin/ruff check . && .venv/bin/ruff format --check .
```
