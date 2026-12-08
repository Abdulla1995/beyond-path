# How BeyondPath decides what it shows

This is the logic behind every screen, in plain words. Code references point to
`src/beyond_path/`. Decisions and their reasons are in the [decision log](../.worklog/README.md).

The one rule behind everything: **rules give a complete, predictable answer; the AI makes it
personal, within limits.** If the AI fails or is switched off, the rule answer is shown and the
page says so.

---

## 1. Skill profile

A profile is a name, **total years of experience**, an optional **experience summary**, a
**goal**, and a list of **skills** (each with level and years). It's saved in SQLite and lives at
its own link (`?profile=…`); the browser also remembers the last one.

- **Skill search** (`skill_search.py`): exact name → alias (`k8s`, `postgres`) → prefix →
  substring → typo-tolerant match. A skill not in the graph can still be added as a custom
  skill; it's kept but can't be used for inference.
- **Levels:** beginner, intermediate, advanced, expert.
- **Total years left empty** → the longest single skill's years is used, so experience is never
  silently ignored.
- **Examples:** three buttons create ready-made profiles (PHP → Python backend, Java → React,
  data analyst → AI engineer).

## 2. Gap analysis (`gap.py`)

### Which skills the goal needs

1. **Seniority word** in the goal: *junior* lowers every needed level by one; *senior, lead,
   staff, principal* raise it by one, **never above advanced**. The word is removed before matching.
2. **Role template** (`goals.json`, 10 hand-reviewed roles): exact title or alias, then an alias
   inside a sentence ("I want to be a python backend developer"), then a typo-tolerant match
   that ignores role words (so "golang developer" never matches "django developer").
3. **Stack goal** if no template matches: a skill named in the text ("learn Go", "Kubernetes")
   becomes the goal, plus the skills it builds on, at intermediate.
4. **Umbrella areas** (DevOps, Mobile, QA, AI…) are never steps; the concrete skills inside
   them are used instead.
5. **The AI** may add **up to 3 extra skills**. Only ids that exist in the graph are kept.
6. **Nothing matched** (e.g. "make my cat famous on TikTok") → "We couldn't match … to our skill
   graph", and no made-up path.

### What the user likely knows already (`inference.py`)

| Source | Rule | Example |
|---|---|---|
| Graph | Knowing a skill means knowing its parent **at the same level** | Node.js intermediate → JavaScript intermediate |
| Transfer rules (`transfer_rules.json`) | A skill at intermediate+ for 2+ years implies related skills | 2+ years of backend work → REST API, Git, SQL basics |
| AI | Up to 8 guesses from the whole profile, only for gaps the rules left | Java + Spring → HTML basics |

A guess is never counted as "you have it"; the user confirms with **I know this** or chooses
**Learn it anyway**.

### The groups on screen

| Group | Meaning | In the path? |
|---|---|---|
| **To learn** | Needed and missing, or below the needed level | Yes |
| **You likely know these** | Inferred at the needed level or above | Only if "Learn it anyway" |
| **Recommended by AI** | Nice to have, not needed for the goal | Only if "Add to my path" |
| **You have it** | In the profile at the needed level | No |
| **Skipped** | Removed with ✕; can be restored | No |

Edits (✕, add, I know this) are collected and applied with one **Update analysis** click.

### Keeping AI answers stable

- Same goal and profile within **1 minute** → cached answer, no new AI call.
- A saved profile keeps its AI suggestion until its **goal, skills or experience change**, so
  skipping or adding skills never calls the AI again. "Refresh AI suggestions" asks on purpose.

## 3. Learning path (`planner.py`)

### Order

Required skills first, then the ones the user added. Within each group, **parents come before
children** (Python before FastAPI).

### Hours per step: the rule estimate

**From scratch**, by level jump: beginner **20 h**, intermediate **+40 h**, advanced **+80 h**,
expert **+160 h**. From nothing to intermediate = 60 h. A skill below level starts from the
user's current level.

**Discounts** for what the user already knows (added up, at most 60% in total):

| Discount | When |
|---|---|
| −40% | The user knows a sibling skill (MySQL → PostgreSQL) |
| −30% | The step is a language and the user already programs in another one (PHP → Go) |
| −10% / −15% | 5+ / 10+ years of total experience |

**Topics:** each step is split into topics. Ten common skills have their own topic lists
(`topics.json`); the rest use *Basics and setup*, *Core concepts*, *Hands-on practice project*.

- The **practice project has a fixed size**: 2 / 4 / 8 / 12 h for beginner / intermediate /
  advanced / expert. It is part of the hours from scratch, not a saving.
- The rest is split 3:4 between basics and concepts, or **1:2 for 5+ years** (an experienced
  engineer gets through setup fast).
- A topic the user's skills cover (e.g. Docker basics for a Kubernetes user) counts half.

### Hours per step: the AI estimate

The AI sees each step's topics with their rule hours, plus the profile, and returns **hours per
topic**, a **short reason**, a **tip** and a **project idea**. Code then limits the step total:

| Person | Allowed range |
|---|---|
| Fewer than 5 years | 60–140% of the rule hours |
| 5+ years | **40–100%**: the AI can never make an experienced person slower |

The step line shows `60 h from scratch to intermediate → 24 h`, and the **?** shows the full
calculation (discounts in green, AI additions in orange).

### Sessions and dates

- Minutes per day: **20 to 480**.
- Sessions per topic = hours ÷ daily minutes, rounded up.
- Finish date = today + number of sessions (one per day).
- The summary shows total hours, "X h from scratch − Y h for what you already know", sessions,
  about how many months, and how long it would take at a higher daily pace.

### Rebuilding the path

Steps whose skill, levels, topics and rule hours didn't change **keep their AI tip and hours**.
So changing minutes per day only changes sessions and dates, never the hours.

## 4. Progress check (`progress.py`)

- **I did today's X min** logs one session on the next unfinished topic; **Undo** removes it.
  Each session is stored with its time.
- **Ticking a topic** marks it done. Unticking keeps the logged sessions (it goes back to the last
  session), so an accidental click never loses work.
- A topic is done when it's ticked **or** its logged time reaches its hours.
- **Demo buttons:** **Skip 3 days for DEMO** moves the plan and history 3 days back, to show
  the catch-up advice; **Mark as done for DEMO** ticks every topic, to show "Path complete".
- **% done, hours left, next topic and finish date** are always counted from today. A missed day
  never breaks anything: "Welcome back! Nothing is lost after 3 days away…", and the date moves.
- **Behind the plan:** each path has a planned date (when the work left at build time ends).
  If missed days push the finish date past it, the page says "You're 3 days behind your plan"
  and offers **Keep my date** (daily minutes = hours left ÷ days left, rounded up to 5, at most
  480) or **Move my date** (same minutes, the new date becomes the plan). Both rebuild the path
  with the same hours.
- **"Studied today"** counts only today's sessions on this path's topics.
- **Path changes:** a rebuilt path says which steps were kept, added or removed, and how many
  finished topics carried over. Done topics are matched by skill and topic title.
- **Level-aware ticks:** a topic ticked at a lower level (e.g. GitHub Actions basics for a
  beginner path) doesn't count when the new path needs it at a higher level. The topic reopens
  with "Done earlier at beginner level · now needed at intermediate, so it's open again."

## 5. The agent that argues about the order

Before a tick, the app checks whether it skips something it really builds on:

- **Between steps:** an unfinished earlier step that the skill depends on in the graph
  (FastAPI needs Python; Docker doesn't).
- **Inside a step:** the first topic not even started, or ticking the project before the topics
  it needs. Middle topics are free.

If something is skipped, the AI writes a short argument (≤ 60 words) for this person. The user
picks **Tick it anyway** or **Keep the order**: the agent argues, the user decides.

## 6. When the AI fails or is switched off

| Feature | With AI | Without AI |
|---|---|---|
| Gap analysis | Template + up to 3 extras + likely-known guesses | Template and rule inference only |
| Skill search | AI maps free text to a skill | Rule ranking only |
| Path hours | AI hours per topic, within limits | Rule hours |
| Tips and project ideas | Shown | Hidden |
| Order argument | Personal argument | Rule argument naming the prerequisite |

- Every AI answer is validated with Pydantic; unknown skill ids and topics are dropped; long
  text is shortened in code.
- Any AI error, timeout or missing key becomes a rule-based result and the page says
  "AI … unavailable".
- The **AI switch** at the top of the page makes every AI call fail on purpose (only for that
  browser) and skips saved AI answers, so the fallback can be shown at any time.

---

## 3-minute demo script

| Time | Show | Say |
|---|---|---|
| 0:00–0:15 | Start page | "BeyondPath builds a learning path into a new stack, and skips what you already know." |
| 0:15–0:40 | Click **PHP → Python backend** | Profile: skills, levels, years, experience, goal. "It's saved at its own link." |
| 0:40–1:10 | Gap analysis | REST API and Git under *likely know*; Python, FastAPI, PostgreSQL to learn; AI extras. Skip one with ✕, click **Update analysis**. |
| 1:10–1:45 | **Build my path** | Order (Python before FastAPI), hours and finish date. Hover **?**: "60 h from scratch, −30% because you program in PHP, −10% for 9 years, AI adjusted". Show a tip and a project idea. |
| 1:45–2:15 | Progress | Click **I did today's 60 min**, then Undo. Tick the last topic of a step first: the agent argues; click **Tick it anyway**. |
| 2:15–2:35 | Missed days | Click **Skip 3 days for DEMO**: "3 days behind your plan". Click **Keep my date**: more minutes a day, same hours, the date holds. |
| 2:35–3:00 | Flip the **AI** switch off | Re-run the analysis and the path: rule-based result with the "unavailable" note. "Every AI feature has a fallback." Switch back on. |
