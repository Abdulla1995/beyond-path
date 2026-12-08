# BeyondPath

Learning paths into an unfamiliar stack. Tell BeyondPath what you know and where you want to
go ("Backend Python developer", "learn Go", "AI engineer"). It finds your gaps in the skill
graph, skips what you already know from another stack, builds a step-by-step path with hours
and dates, and tracks your progress session by session.

**Stack:** Python 3.12+ · FastAPI · Pydantic v2 · SQLite (stdlib `sqlite3`) · Jinja2 + vanilla JS
· Anthropic SDK (Claude) · pytest · ruff

Built for the "Go beyond your stack" hackathon ([brief](docs/CHALLENGE.md)). Every decision and
why it was made is in the [decision log](.worklog/README.md); how each feature decides what it
shows is in [docs/LOGIC.md](docs/LOGIC.md).

## Demo

▶️ **[Watch the demo video on YouTube](https://youtu.be/Xq8_oC4dvak)**: a walkthrough of the five
core capabilities.

## Run it locally

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'

export ANTHROPIC_API_KEY=sk-ant-...   # optional, see below
.venv/bin/uvicorn beyond_path.main:app --reload
```

Open http://127.0.0.1:8000 and click one of the **"Try an example"** buttons, or fill in your
own profile.

**Without an API key** the app still works end to end: every AI call falls back to rules and
the page says so. You can also flip the **AI** switch at the top of the page to see this
fallback without restarting the server.

| Environment variable | Default | What it does |
|---|---|---|
| `ANTHROPIC_API_KEY` | not set | Enables the AI features. Never commit it. |
| `BEYOND_PATH_MODEL` | `claude-opus-5-5` | Claude model used for AI calls. |
| `BEYOND_PATH_DB` | `beyond_path.db` | SQLite file for saved profiles and progress. |

## What it does

| Capability | How BeyondPath does it |
|---|---|
| **Skill profile** | Skills with level and years, total experience, a short experience summary and a goal. Saved in SQLite; the profile link (`?profile=…`) brings you back. |
| **Gap analysis** | Matches the goal to a reviewed template (10 roles) or a stack in the graph, adjusts levels for "junior"/"senior", and marks each skill as *you have it*, *likely known* (inferred from the graph, transfer rules or the AI) or *to learn*. Skills can be added, skipped or marked "I know this". |
| **Learning path** | Orders steps so parents come first (Python before FastAPI), gives each step topics and hours, and turns hours into daily sessions and a finish date. Every step shows how its hours were calculated. |
| **Progress check** | Tick topics or log "I did today's session". Shows % done, what's next and the finish date. After missed days it says how far behind the plan you are and offers to keep the date (more minutes a day) or move it. Rebuilding the path keeps finished topics and says what changed. |
| **Agent feature** | Claude suggests extra skills and skills you likely know, writes a tip and a project idea per step, sizes each topic's hours for you, and argues when you skip a prerequisite (you still decide). |

### When the AI fails

Every AI call has a tested rule-based fallback, and the page tells the user when it was used:

- **Gap analysis:** goal templates and transfer rules (e.g. 2+ years of backend work → REST API,
  Git, SQL) still find gaps and likely-known skills.
- **Learning path:** rule hours (fixed hours per level, minus discounts for related skills, other
  languages and years of experience) instead of AI hours; no tips.
- **Order check:** a rule-based argument names the unfinished prerequisite.
- **Limits on the AI:** AI hours stay within 60–140% of the rule hours (40–100% with 5+ years,
  so the AI can never make a senior slower). Unknown skill ids and topics from the AI are
  dropped, and AI answers are saved so repeat clicks don't change results.

## Project layout

```
src/beyond_path/
  main.py           FastAPI app and routes
  models.py         Pydantic models for every request and response
  skill_graph.py    skills.json as a graph (parents, ancestors, search)
  goals.py          goal templates, seniority, stack goals
  inference.py      skills you likely know (graph + transfer rules)
  gap.py            gap analysis
  planner.py        learning path: order, topics, hours, sessions
  progress.py       progress, path changes, order check
  advisor.py        Claude calls, prompts, and the "AI off" advisor
  advisor_cache.py  cached and saved AI answers
  store.py          SQLite storage
  templates/, static/   the single-page UI
goals.json, transfer_rules.json, topics.json   hand-reviewed data on top of skills.json
tests/              pytest suite (no network: the LLM is replaced by fakes)
```

## API

The UI uses these JSON endpoints; FastAPI's interactive docs are at `/docs`.

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/profiles` | Create a profile |
| `GET` / `PUT` | `/api/profiles/{id}` | Read or update it |
| `POST` | `/api/profiles/{id}/analysis` | Run and save the gap analysis |
| `POST` | `/api/profiles/{id}/path?minutes_per_day=60` | Build and save the learning path |
| `GET` / `PUT` | `/api/profiles/{id}/progress` | Progress; tick or untick a topic |
| `POST` | `/api/profiles/{id}/progress/sessions` | Log (or undo) one study session |
| `POST` | `/api/profiles/{id}/progress/complete` | Mark every topic done (demo) |
| `POST` | `/api/profiles/{id}/demo/skip-days?days=3` | Act as if days passed (demo) |
| `POST` | `/api/profiles/{id}/progress/check-order` | Should this topic wait? (AI argument) |
| `POST` | `/api/gap-analysis` | Gap analysis without saving anything |
| `GET` | `/api/skills/search?q=postg` | Search the skill graph |

Send the header `X-BeyondPath-AI: off` with any request to get the rule-based result.

## Test and lint

```bash
.venv/bin/pytest -q
.venv/bin/ruff check . && .venv/bin/ruff format --check .
```
