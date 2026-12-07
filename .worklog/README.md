# Work log

Record the decisions that shaped your solution, and why you made them. Pick real choices you had to weigh, not every small step. Judges and reviewers read this alongside your code, demo and agent files.

Keep it short: a few lines per field is enough. Don't put your name or other personal details in this file.

## Linking decisions to your git history

Every decision must be traceable in your commits. Follow these three rules:

1. **Give each decision an ID**: `D1`, `D2`, `D3`, and so on, in the order you make them.
2. **Log it when you make it.** Add the entry to this file in the same commit as the first code that carries the decision out, or in an earlier commit. Don't write the log at the end.
3. **Tag every commit that carries the decision out** with a trailer on the last line of the commit message:

   ```
   Add retry wrapper for outbound HTTP calls

   Decision: D4
   ```

   A commit that carries out more than one decision gets one trailer line per decision.

Don't squash, rebase or force-push your history, because that removes the link between this log and your code.

Check your links before you submit:

```
git log --grep="Decision: D4" --oneline
git log --oneline -- .worklog/README.md
```

The first command should list the commits for that decision. The second should show this file growing over the five days, not appearing in one commit at the end.

## About your build

| | |
|---|---|
| Stack you built in | Python (FastAPI, SQLite, Jinja2) |
| Interface (API, CLI, UI, other) | JSON API + server-rendered web UI |
| Coding agent(s) and model(s) | Claude Code, Claude Opus 5.5 |
| LLM used in the agent feature | Claude (Anthropic API) |
| Extensions built, if any | |

## Decisions

Copy the block below once per decision.

### D1. Python with FastAPI, SQLite and a server-rendered UI

- **When:** day 2
- **Area:** architecture
- **Context:** home stack is PHP; allowed "close" stacks are TypeScript (Node.js) and Python. Need an API plus something that demos well in 3 minutes.
- **Options considered:** TypeScript + Fastify + React; Python + Django; Python + FastAPI + Jinja2 templates.
- **Choice:** Python 3.12+, FastAPI, SQLite (stdlib `sqlite3`), Jinja2 templates on the same app. `skills.json` loaded into an in-memory graph at startup.
- **Why:** FastAPI + Pydantic gives typed, idiomatic Python with little boilerplate; server-rendered pages avoid a separate frontend build. SQLite needs no setup for judges. Trade-off: less interactive UI than a SPA.
- **Agent's role:** I picked the stack; the agent proposed the layout and wrote the skeleton and graph loader. It caught that a parent (MS 365) appears after its child in `skills.json`, so the loader indexes before linking.
- **Commits:** 
- **Looking back:** 

---

### D2. Goal → required skills: templates first, LLM as an add-on

- **When:** day 2
- **Area:** data, agent setup
- **Context:** `skills.json` only has parent links; it doesn't say which skills a goal ("Backend Python developer", "move to Kotlin") needs, but gap analysis requires that list.
- **Options considered:** (1) hand-written goal templates in a JSON file; (2) ask the LLM for required skills every time; (3) templates as the base, LLM suggests extra skills on top.
- **Choice:** option 3. `goals.json` maps each goal to skill ids from the graph; the LLM proposes extra skills the user can accept or remove.
- **Why:** gap analysis keeps working when the LLM fails (a scoring criterion); templates make results predictable and testable; the LLM adds value for goals no template covers. LLM output is validated with Pydantic and unknown skill ids are dropped, so it can't invent skills. Off-graph goals (e.g. "Chief Accountant") get a clear "outside our skill graph" message, never an invented path; skills the user added manually are kept and the response says the goal wasn't recognised. "New stack" goals ("learn Go") need no template: the named skill and its parents from the graph become the requirement, so they also work without the LLM. Trade-off: templates are hand-written and only cover goals we prepare.
- **Agent's role:** the agent proposed the three options; I chose the hybrid because the app must work without the LLM. Testing in the browser, I found that a stack goal ("Lern Go lang") failed without the LLM, an unrecognised goal looked "in scope", and a missing API key crashed the app instead of falling back; I had the agent fix all three and add tests for each.
- **Commits:** 
- **Looking back:** 

---

## Anything else

Optional: known limitations, shortcuts you took because of the five-day window, or what you'd build next.
