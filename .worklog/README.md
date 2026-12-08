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
| Extensions built, if any | Agent that argues about step order (D9); catch-up after missed days; goals in any language; AI on/off switch; one-click example profiles; level-aware progress |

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
- **Commits:** `50ea528`
- **Looking back:** Held up. A single FastAPI app with Jinja2 and vanilla JS was enough for every screen; the UI grew bigger than planned, and a small component library would have made `app.js` easier to keep tidy.

---

### D2. Goal → required skills: templates first, LLM as an add-on

- **When:** day 2
- **Area:** data, agent setup
- **Context:** `skills.json` only has parent links; it doesn't say which skills a goal ("Backend Python developer", "move to Kotlin") needs, but gap analysis requires that list.
- **Options considered:** (1) hand-written goal templates in a JSON file; (2) ask the LLM for required skills every time; (3) templates as the base, LLM suggests extra skills on top.
- **Choice:** option 3. `goals.json` maps each goal to skill ids from the graph; the LLM proposes extra skills the user can accept or remove. When no template matches (e.g. a goal written in Spanish), the LLM may also name the closest template; only ids that exist in `goals.json` are accepted, and the page says "matched by AI".
- **Why:** gap analysis keeps working when the LLM fails (a scoring criterion); templates make results predictable and testable; the LLM adds value for goals no template covers. LLM output is validated with Pydantic and unknown skill ids are dropped, so it can't invent skills. Off-graph goals (e.g. "Chief Accountant") get a clear "outside our skill graph" message, never an invented path; skills the user added manually are kept and the response says the goal wasn't recognised. "New stack" goals ("learn Go") need no template: the named skill and its parents from the graph become the requirement, so they also work without the LLM. Seniority words ("junior", "senior", "lead") are read from the goal and shift every needed level one step, but senior never past advanced (a first version made "Senior DevOps" need Linux and Docker at expert: 924 h), so "Senior Go developer" needs Go at advanced. Templates list only what someone needs to start in the role, each skill with a one-line reason shown to the user; popular extras (Redis, Tailwind, Next.js, RabbitMQ, Firebase, …) were removed after a review and are left to the AI's optional recommendations. Trade-off: templates are hand-written and only cover goals we prepare. Later, an AI switch on the page (sent per request, so it affects only that browser) makes every LLM call fail on purpose and skips saved AI answers, so anyone can see the rule-based fallback without stopping the server.
- **Agent's role:** the agent proposed the three options; I chose the hybrid because the app must work without the LLM. Testing in the browser, I found that a stack goal ("Lern Go lang") failed without the LLM, an unrecognised goal looked "in scope", and a missing API key crashed the app instead of falling back; I had the agent fix all three and add tests for each.
- **Commits:** `e110ccf`
- **Looking back:** The most important call. With the LLM down or switched off, every goal with a template still gets a full analysis; the LLM's best work turned out to be goals the rules can't read, such as ones in other languages.

---

### D3. Skill input: search with suggestions, fuzzy match for typos, LLM on request

- **When:** day 4
- **Area:** interface, data, agent setup
- **Context:** users type skill names freely ("posgre", "k8s", "Rust"). Gap analysis needs graph ids, and the brief says skills can be added beyond the graph.
- **Options considered:** (1) dropdown of graph skills only; (2) free text only; (3) search box suggesting graph skills, with custom skills as a fallback.
- **Choice:** option 3. Rules rank suggestions (exact → alias → prefix → substring → fuzzy). An "Ask AI" action lets the LLM map descriptions ("frontend framework by facebook") to one graph id. Unmatched names are saved as custom skills marked "not in graph".
- **Why:** picking from suggestions keeps data clean for gap analysis; typos and common aliases work without the LLM; the LLM is called only when the user asks, so typing stays fast and free, and its answer must be a graph id or it's ignored. Trade-off: custom skills don't take part in the gap analysis.
- **Agent's role:** I chose the hybrid input and asked for a UI to drive all operations; the agent built the search, the "Ask AI" path and the page.
- **Commits:** `dbda3d9`
- **Looking back:** Fine for the demo. Most users pick from suggestions; the LLM match is rarely needed once aliases (k8s, postgres) are in place.

---

### D4. Infer "likely known" skills instead of asking users to learn what they already know

- **When:** day 4
- **Area:** data, agent setup
- **Context:** a PHP developer with 5 years was told to "learn" REST API and Git. Gap analysis compared exact skill ids, and the skill graph has no "PHP implies REST API" link.
- **Options considered:** (1) exact matching only; (2) treat inferred skills as known; (3) mark them "likely known" and let the user confirm, using rules first and the LLM on top.
- **Choice:** option 3. Three sources, in order: the graph (knowing a child implies its parent at the same level, e.g. Node.js → JavaScript; first built as one level lower, changed after a user saw "JavaScript: beginner" for two years of Node.js); a hand-written `transfer_rules.json` (e.g. a backend language at intermediate+ for 2+ years implies REST API, Git, SQL); and the LLM, which can add personalised guesses from the whole profile. Every row has an "I know this" button that moves the skill into the profile.
- **Why:** the path stops looking naive for experienced developers, which is the whole audience of "go beyond your stack". Inferences are shown, never silently assumed, so a wrong guess costs one click. Rules keep it working when the LLM fails. Umbrella nodes in the graph (Mobile, DevOps, QA, AI, …) are areas, not steps: they are filtered from templates, rules and LLM output and shown as context instead, so nobody is told to "learn Mobile". Trade-off: the rules are coarse and hand-written.
- **Agent's role:** I spotted the problem in the UI (REST API "to learn" for a PHP developer) and asked whether it was the missing LLM key; the agent explained it wasn't, proposed the three sources and built them.
- **Commits:** `dbda3d9`
- **Looking back:** Biggest effect on usefulness: a PHP developer no longer gets told to learn REST API and Git. The first version guessed one level too low; same level was the right rule.

---

### D5. Keep AI suggestions stable until the goal or profile changes

- **When:** day 4
- **Area:** agent setup, architecture
- **Context:** running the same analysis twice gave a different third AI suggestion (JWT, then SQLite). Current Claude models don't accept temperature 0, and a learning path that shifts on every click would break progress tracking.
- **Options considered:** (1) accept the variation; (2) cache the AI answer per goal and profile, with a manual refresh; (3) drop AI suggestions from the path entirely.
- **Choice:** option 2. An in-memory LRU cache wraps the advisor, keyed by the goal text and the profile (skill, level, years); entries expire after one minute. Failures are never cached. A "Refresh AI suggestions" link asks for a fresh answer on purpose. Saved profiles also store the AI answer with the key it was made for, so skipping, restoring or adding goal skills reuses it and never calls the LLM; only a changed goal, skill list or experience does.
- **Why:** same input gives the same path, repeat clicks are instant and cost nothing, and a real change (new skill, new goal) still gets a new answer. Trade-off: after a minute a repeat run may differ, and the cache is per process; storing the answer with the saved profile comes with profile storage (D6).
- **Agent's role:** I noticed the different third suggestion on a repeat run and asked whether responses were the same; the agent explained the non-determinism and proposed the cache with refresh.
- **Commits:** `735cd26`, `925c905`
- **Looking back:** A one-minute cache alone wasn't enough: saving the AI answer per profile, and reusing path tips on rebuild, is what made results stable.

---

### D6. Save profiles in SQLite, with total experience and an experience summary

- **When:** day 5
- **Area:** data, architecture
- **Context:** the profile lived only in the page (a refresh lost it), and "Total experience" was shown but never sent. The brief asks to store skills, levels, experience and goal.
- **Options considered:** (1) browser storage only; (2) SQLite with the whole profile as one JSON document; (3) SQLite with a `profiles` table and a `profile_skills` table.
- **Choice:** option 3 with the stdlib `sqlite3` module and a small repository class. A profile has a name, total years, an optional one-paragraph experience summary, a goal, its skills, the user's goal edits (added/skipped skills) and the last gap report. The page keeps the profile id in the URL (`?profile=…`) and remembers the last one in the browser, so a refresh, a shared link or the plain address restores it; "Start a new profile" begins a fresh one.
- **Why:** skills as rows keep levels and years queryable and match the brief's "store skills, levels, experience". The last report is stored so the learning path (D7) builds on the exact analysis the user saw, not on a fresh AI answer. Total years and the summary go to the LLM as extra context (treated as data, never instructions); rules work without them. Trade-off: no accounts or auth, anyone with the link can edit that profile. Left empty, total years falls back to the longest single skill's years (added after a 7-year Java developer got no experience discount).
- **Agent's role:** I asked whether "experience" in the brief matched what we collect; the agent found that total years was never sent and proposed the summary field. I asked to fold both into this decision.
- **Commits:** `7940601`
- **Looking back:** Right for a hackathon. No login keeps the demo fast; a real product would need accounts before storing anyone's profile.

---

### D7. Learning path: ordered steps, topics, rule-based hours, AI tips on top

- **When:** day 5
- **Area:** architecture, agent setup
- **Context:** the brief asks for "the steps to get there, and how long they'll take"; the example ideas add "what to skip because you know it from another language" and "fits into 20 minutes before standup".
- **Options considered:** (1) let the LLM write the whole path and estimate; (2) rules build steps, order and hours, the LLM adds tips and marks topics the user already knows; (3) rules only.
- **Choice:** option 2. Steps come from the stored gap report: required skills first, parents before children in the graph, AI "recommended" skills last. Hours per level jump (beginner 20, intermediate +40, advanced +80, expert +160) are cut for transfer: a sibling skill in the graph (MySQL → PostgreSQL), another programming language for a language step, and long total experience. Each step shows its own calculation (hours from scratch, minus each saving with its reason, equals the step's hours). Each step splits into topics from a hand-written `topics.json` (generic basics / core / project otherwise). The LLM returns a tip per step and which topics the user already knows; those topics are halved. Hours become sessions of the user's daily minutes (default 20) and a finish date. The path is stored with the profile; a rebuild reuses the saved AI tips and familiar topics for unchanged steps, so changing the daily minutes never changes the hours (a user saw 307 h drop to 293 h after a rebuild before this).
- **Why:** estimates stay explainable and stable, and the path is complete without the LLM; the LLM adds what rules can't (e.g. "Go interfaces are implicit, unlike PHP's `implements`"), and it can only pick topics from our list, never invent steps or hours. Trade-off: hours are rough averages, not measured.
- **Agent's role:** the agent proposed the split between rules and LLM and the hour table; I asked for Go-specific detail to appear here rather than in the gap analysis.
- **Commits:** `ad33f07`
- **Looking back:** Fixed hours per level were too blunt for experienced people (a Java expert got 222 h for junior React); D10 fixed that. Reusing AI output on rebuild came from a user who saw hours change when only minutes changed.

---

### D8. Progress per topic, keyed by skill and topic so it survives path changes

- **When:** day 5
- **Area:** data, interface
- **Context:** the brief asks "tell when a step is done, what comes next, and what happens if the path changes"; the example idea adds "still works after a day you missed".
- **Options considered:** (1) a done flag per step, stored inside the saved path; (2) done topics in their own table keyed by (skill, topic), independent of any path version; (3) time-based tracking (minutes logged per session).
- **Choice:** option 2, plus study time. Users log "+1 session" (their daily minutes) on the next topic or tick a topic outright; a topic is done when its time is used up or it's ticked, and a step when all its topics are. Time is stored in minutes, not sessions, so changing the daily minutes later keeps it right. Ticks and logged time are independent: unticking never deletes study time (a fully logged topic goes back to its last session), and "Undo" takes back an accidental session. A first version reset the time on untick; a user lost logged sessions with one accidental click, so it was changed. Progress is computed on read: percent, hours and sessions left, the next topic, and a finish date counted from today. Rebuilding the path compares it with the previous one and reports kept, added and removed steps plus how many done topics carried over; progress for removed skills stays stored and comes back if the skill returns, but a tick only counts at the level it was made (GitHub Actions ticked at beginner in one path showed as done at intermediate in the next, so ticks now store their level and lower ones reopen with a note). A missed day only moves the finish date, with a welcome-back note instead of a broken streak. Later, a planned date per path: after missed days the page says how far behind the plan the user is and offers to keep the date (more minutes a day) or move it, the brief's "still works after a day you missed".
- **Why:** keying by skill and topic (not by step position) is what makes progress survive re-analysis, skipped skills and new AI tips. Finish dates from today make missed days harmless by design. Trade-off: renaming a topic in `topics.json` drops its done mark.
- **Agent's role:** the agent proposed keying progress by topic; I asked for the missed-day behaviour from the brief's ideas to be part of it. I removed a one-click "Mark done" button as redundant, then asked for session tracking after seeing 21-hour topics at 40 minutes a day, which gave no visible progress for weeks. The "+1 session" button read as jargon, so it became "I did today's 40 min", which turns into "You studied today" (by the learner's local date).
- **Commits:** `08b9629`
- **Looking back:** Most of the fixes came from clicking through it: unticking lost sessions, "studied today" counted the wrong things, low-level ticks counted for higher levels. Tests now cover each case.

---

### D9. An agent that argues about the order, then lets the user decide (extension)

- **When:** day 5
- **Area:** agent setup, interface
- **Context:** users can tick any topic. Locking the order would hide real progress made elsewhere, but some steps really depend on others (Python before FastAPI). The brief suggests "an agent that argues with you about the order of the steps".
- **Options considered:** (1) lock steps until their prerequisites are done; (2) no checks; (3) allow everything, but argue when a tick skips an unfinished prerequisite.
- **Choice:** option 3. Only real dependencies count: an earlier step in the path whose skill is a graph ancestor of the ticked step's skill, and inside a step the first topic (basics, if not started) and the last one (the project, which needs the earlier topics). Middle topics stay free. The in-step rule was added after a user ticked "Hands-on practice project" first and nothing argued. The LLM writes a short argument for this person (their profile and experience); if it fails, a rule-based argument names the prerequisite and its progress. The user always gets "Tick it anyway" and "Keep the order".
- **Why:** it guides without blocking, matches the brief's idea, and shows the agent doing visible work with a clean fallback. Trade-off: one extra click when someone skips ahead on purpose.
- **Agent's role:** I asked whether the order should be forced; the agent argued against locking and proposed the soft warning. I asked for the AI argument with the final decision left to the user.
- **Commits:** `08b9629`
- **Looking back:** Works well and shows the agent clearly. The in-step rule (project before basics) mattered more in practice than the graph rule.

---

### D10. The AI sets each topic's hours, within limits set by the rules

- **When:** day 5
- **Area:** agent setup, data model
- **Context:** a Java expert with 7 years aiming at junior React got 222 h: fixed hours per level treat HTML as new for someone who wrote Spring templates for years. Rules can't see that; the LLM can.
- **Options considered:** (1) more hand-written rules; (2) let the LLM set hours freely; (3) rules give a base, the LLM adjusts it within limits and says why.
- **Choice:** option 3. The path call already sends each step to the LLM for a tip; it now also gets the rule hours per topic and returns its own hours per topic, a short reason and a concrete project idea. Code keeps the step total at 60–140% of the rule hours, and at 40–100% for anyone with 5+ years, so the AI can never make an experienced person slower than the rules. The experience discount itself now grows with years (10% from 5 years, 15% from 10), and for 5+ years a step without its own topic list is split 20/40/40 (basics, concepts, project) instead of 30/40/30: a skilled engineer gets through setup fast and learns most by building. That generic project has a fixed size by level (2/4/8/12 h) inside the hours from scratch, and the other topics share the rest: a user pointed out that a 14 h HTML project made no sense, and later that the project's size is not a saving, so the calculation lists only what the user's knowledge or the AI changed. Estimates are saved with the path and reused while the step's rule hours are unchanged. AI down or no estimate → rule hours.
- **Why:** hours fit the person, every change is shown in the step's calculation ("− 19 h AI: …"), and a wrong number is bounded. Trade-off: the same profile may get slightly different hours on a fresh path.
- **Agent's role:** I said 222 h looked unrealistic for a senior and that rule-based assumptions should be the fallback, not the only source. The agent proposed the limits; I asked that seniors never get more hours than the rules, and that fixed sizes stay the offline fallback while the AI decides each topic.
- **Commits:** `6e90618`
- **Looking back:** Hours now feel realistic (222 h → 98 h for the Java expert), and the limits keep the AI honest. Showing the full calculation only behind a "?" kept the page readable.

---

## Anything else

- **Limits:** no login (anyone with a profile link can edit it); the rules read goals in English or by skill name, so other languages need the LLM; hours are estimates, not measured learning time.
- **Shortcuts:** goal templates (10 roles) and topic lists (10 skills) are hand-written; the UI is one vanilla JS file.
- **Next:** accounts, a calendar export of sessions, a weekly review, and letting users correct hours so estimates learn from real progress.
