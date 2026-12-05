# BeyondPath — agent guide

Hackathon entry for "Go beyond your stack" (brief: `docs/CHALLENGE.md`). Deadline: Wed 9 Dec 2026, 09:00 CET.

## How it's scored — optimise every choice for these
1. All five core capabilities working in the demo video (profile, gap analysis, learning path,
   progress check, agent feature).
2. Idiomatic code in the stack (Python): typed, Pydantic models, small modules, pytest, ruff.
3. An agent feature that holds up, even when an LLM call fails: every LLM call has a tested
   rule-based fallback, and the UI says when the fallback was used.

## Hard rules
- Stack is **Python** (FastAPI, SQLite, Jinja2). No other languages for app code.
- Never commit secrets. LLM keys come from environment variables only.
- Never squash, rebase or force-push.
- `skills.json` is input data: read it, never edit it.

## Decision log
- Every real decision gets an ID (`D1`, `D2`, …) in `.worklog/README.md`, added in the same
  commit as its first code (or earlier). Keep the file under 200 lines.
- Every commit that carries out a decision ends with one trailer line per decision:
  `Decision: D3`

## Code conventions
- Source in `src/beyond_path/`, tests in `tests/`. Type hints everywhere, Pydantic for I/O models.
- Before committing: `.venv/bin/pytest -q && .venv/bin/ruff check . && .venv/bin/ruff format --check .`
- Agent feature must degrade gracefully: if the LLM call fails, the app still works with a
  rule-based result and tells the user.
