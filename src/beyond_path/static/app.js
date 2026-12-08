// BeyondPath UI: profile form, skill picker (D3) and gap analysis (D2).

const $ = (id) => document.getElementById(id);

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (value !== null && value !== undefined && value !== false) node.setAttribute(key, value);
  }
  node.append(...children.flat().filter((c) => c !== null && c !== undefined));
  return node;
}

// The AI switch (D2) is per browser: off sends a header that makes every AI call
// fail on purpose, so the page shows the same fallback as a real outage.
const AI_KEY = "beyondpath.ai";
const aiSetting = {
  get() { try { return localStorage.getItem(AI_KEY) !== "off"; } catch { return true; } },
  set(on) { try { localStorage.setItem(AI_KEY, on ? "on" : "off"); } catch { /* storage blocked */ } },
};

function showAiSwitch(on) {
  $("ai-on").checked = on;
  $("ai-off-note").hidden = on;
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json", "X-BeyondPath-AI": aiSetting.get() ? "on" : "off" },
    ...options,
  });
  const body = await response.json();
  if (!response.ok) {
    const detail = typeof body.detail === "string" ? body.detail : "Please check your input.";
    throw new Error(detail);
  }
  return body;
}

// ---------- Skill picker ----------

function createPicker(root, { placeholder, allowCustom, onPick }) {
  const input = el("input", { placeholder, autocomplete: "off", maxlength: "60", "aria-label": placeholder });
  const list = el("ul", { class: "suggestions", role: "listbox", hidden: true });
  root.append(input, list);

  let timer = null;
  let options = [];
  let active = -1;
  const picker = { selected: null, clear() { input.value = ""; picker.selected = null; close(); } };

  function close() { list.hidden = true; active = -1; }

  function pick(selection) {
    picker.selected = selection;
    input.value = selection.name;
    close();
    onPick?.(selection);
  }

  function render(result, { loading = false } = {}) {
    const query = input.value.trim();
    options = result?.matches ?? [];
    const rows = [
      ...options.map((m, i) =>
        el("li", { role: "option", class: i === active ? "active" : null,
                   onmousedown: (e) => { e.preventDefault(); pick({ skill_id: m.id, name: m.name }); } },
          m.name, m.parent ? el("span", { class: "parent" }, `in ${m.parent}`) : null)),
      result?.note ? el("li", { class: "note" }, result.advisor === "used" ? `AI: ${result.note}` : result.note) : null,
      options.length === 0 && !loading ? el("li", { class: "note" }, `No skill matches “${query}”.`) : null,
      el("li", { class: "footer" },
        loading ? el("span", { class: "note" }, "Asking AI…")
          : el("button", { type: "button", class: "link",
                           onmousedown: (e) => { e.preventDefault(); askAi(); } }, "Ask AI"),
        allowCustom && query
          ? el("button", { type: "button", class: "link",
                           onmousedown: (e) => { e.preventDefault(); pick({ skill_id: null, name: query }); } },
              `Add “${query}” as custom skill`)
          : null),
    ];
    // replaceChildren() would render null as the text "null", so drop empty rows.
    list.replaceChildren(...rows.filter(Boolean));
    list.hidden = false;
  }

  async function lookup(useAi) {
    const query = input.value.trim();
    if (!query) return close();
    const params = new URLSearchParams({ q: query, ai: useAi });
    try {
      const result = await api(`/api/skills/search?${params}`);
      if (input.value.trim() === query) render(result);
    } catch {
      render({ matches: [], note: "Search failed. Try again." });
    }
  }

  function askAi() {
    render({ matches: options }, { loading: true });
    lookup(true);
  }

  input.addEventListener("input", () => {
    picker.selected = null;
    clearTimeout(timer);
    timer = setTimeout(() => lookup(false), 180);
  });
  input.addEventListener("keydown", (e) => {
    if (list.hidden) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const step = e.key === "ArrowDown" ? 1 : -1;
      active = (active + step + options.length) % Math.max(options.length, 1);
      [...list.querySelectorAll("[role=option]")].forEach((li, i) => li.classList.toggle("active", i === active));
    } else if (e.key === "Enter" && options[active]) {
      e.preventDefault();
      pick({ skill_id: options[active].id, name: options[active].name });
    } else if (e.key === "Escape") {
      close();
    }
  });
  input.addEventListener("blur", () => setTimeout(close, 120));
  return picker;
}

// ---------- Profile ----------

// The browser remembers the last profile id, so the plain address brings you back (D6).
const LAST_PROFILE_KEY = "beyondpath.lastProfile";
const remembered = {
  get() { try { return localStorage.getItem(LAST_PROFILE_KEY); } catch { return null; } },
  set(id) { try { localStorage.setItem(LAST_PROFILE_KEY, id); } catch { /* storage blocked */ } },
  clear() { try { localStorage.removeItem(LAST_PROFILE_KEY); } catch { /* storage blocked */ } },
};

const profile = {
  id: new URLSearchParams(location.search).get("profile") ?? remembered.get(),
  skills: [],
};
const goalEdits = { added: new Set(), removed: new Set() };

const skillPicker = createPicker($("skill-picker"), {
  placeholder: "Search a skill, e.g. postgres",
  allowCustom: true,
});

function showSkillError(message) {
  $("skill-error").textContent = message;
  $("skill-error").hidden = !message;
}

function renderSkills() {
  const list = $("skills");
  if (profile.skills.length === 0) {
    list.replaceChildren(el("li", { class: "empty" }, "No skills yet."));
    return;
  }
  list.replaceChildren(...profile.skills.map((s, i) =>
    el("li", {},
      el("span", { class: "name" }, s.name),
      s.skill_id === null ? el("span", { class: "tag custom", title: "Not in the skill graph" }, "not in graph") : null,
      el("span", { class: "meta" }, `${s.level} · ${s.years} yrs`),
      el("button", { type: "button", class: "remove", "aria-label": `Remove ${s.name}`,
                     onclick: () => {
                       profile.skills.splice(i, 1);
                       renderSkills();
                       noteProfileChange();
                     } }, "✕"))));
}

$("add-skill").addEventListener("click", () => {
  const selected = skillPicker.selected;
  if (!selected) return showSkillError("Pick a suggestion, or choose “Add as custom skill”.");
  const duplicate = profile.skills.some((s) =>
    selected.skill_id !== null ? s.skill_id === selected.skill_id : s.name.toLowerCase() === selected.name.toLowerCase());
  if (duplicate) return showSkillError(`${selected.name} is already in your skills.`);
  profile.skills.push({
    skill_id: selected.skill_id,
    name: selected.name,
    level: $("skill-level").value,
    years: Number($("skill-years").value) || 0,
  });
  showSkillError("");
  skillPicker.clear();
  renderSkills();
  noteProfileChange();
});

// Goal box: suggests template goals but accepts any text (a native <datalist> can't be styled).
function setupGoalBox() {
  const input = $("goal");
  const list = $("goal-options");
  const titles = JSON.parse($("goal-titles").textContent);
  let shown = [];
  let active = -1;

  const close = () => { list.hidden = true; active = -1; input.setAttribute("aria-expanded", "false"); };
  const choose = (title) => { input.value = title; close(); resetGoalEdits(); noteProfileChange(); };

  // Suggestions appear only once the user types; an empty box shows nothing.
  function open() {
    const query = input.value.trim().toLowerCase();
    if (!query) return close();
    shown = titles.filter((t) => t.toLowerCase().includes(query));
    if (shown.length === 0) return close();
    list.replaceChildren(...shown.map((title, i) =>
      el("li", { role: "option", class: i === active ? "active" : null,
                 onmousedown: (e) => { e.preventDefault(); choose(title); } }, title)));
    list.hidden = false;
    input.setAttribute("aria-expanded", "true");
  }

  input.addEventListener("input", () => { active = -1; open(); resetGoalEdits(); noteProfileChange(); });
  input.addEventListener("blur", () => setTimeout(close, 120));
  input.addEventListener("keydown", (e) => {
    if (list.hidden) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      active = (active + (e.key === "ArrowDown" ? 1 : -1) + shown.length) % shown.length;
      open();
    } else if (e.key === "Enter" && shown[active]) {
      e.preventDefault();
      choose(shown[active]);
    } else if (e.key === "Escape") {
      close();
    }
  });
}

function resetGoalEdits() {
  goalEdits.added.clear();
  goalEdits.removed.clear();
}

setupGoalBox();

// ---------- Gap analysis ----------

function banner(kind, text) {
  const node = $("gap-banner");
  node.className = `banner ${kind}`;
  node.textContent = text;
  node.hidden = !text;
}

const STATUS_LABEL = {
  has: "you have it", likely_known: "likely known", below_level: "level up", missing: "to learn",
};
const SOURCE_LABEL = { template: "your goal", ai: "AI", user: "you" };

// The gap analysis can be folded away once you're working on your path, and opened
// again any time to reorganise it.
function setGapCollapsed(collapsed) {
  $("gap-body").hidden = collapsed;
  const toggle = $("toggle-gap");
  toggle.hidden = false;
  toggle.textContent = collapsed ? "Show details" : "Hide details";
  toggle.setAttribute("aria-expanded", String(!collapsed));
}

const SENIOR_NOTE =
  "Senior covers the knowledge: needed levels go up one step, at most to advanced. The experience comes from applying it at work.";

function renderGap(report) {
  view.report = report;
  const notes = [];
  if (report.message) notes.push(report.message);
  if (report.advisor === "unavailable") notes.push("AI suggestions are unavailable, so this is the standard analysis.");
  if (notes.length) banner("warn", notes.join(" "));
  else if (report.matched_template) {
    const level = report.seniority ? ` · level: ${report.seniority}` : "";
    const area = report.area ? ` · area: ${report.area}` : "";
    const by = report.template_by_ai ? " (matched by AI)" : "";
    banner("info", `Matched goal: ${report.matched_template}${level}${area}${by}`);
  } else banner("info", "Goal analysed by AI.");

  $("gap-add").hidden = false;
  // Three groups: what goes into the path, optional AI extras, and what's already covered.
  const isGap = (i) => i.status === "missing" || i.status === "below_level";
  const toLearn = report.items.filter((i) => i.in_path);
  const recommended = report.items.filter((i) => !i.in_path && i.source === "ai" && isGap(i));
  const covered = report.items.filter((i) => !i.in_path && !isGap(i));

  const nameCell = (item) =>
    el("td", {}, item.name, item.source === "ai" ? el("span", { class: "tag ai" }, "AI") : null,
      item.note ? el("div", { class: "note-line" }, item.note) : null);
  const skipButton = (item) =>
    el("button", { type: "button", class: "remove", "aria-label": `Skip ${item.name}`, title: "I don't need this",
                   onclick: (e) => skipSkill(item, report, e.currentTarget) }, "✕");
  const knowButton = (item) =>
    el("button", { type: "button", class: "link", title: "Add this skill to your profile",
                   onclick: (e) => openKnownForm(e.target.closest("tr"), item) }, "I know this");
  const addButton = (item, label) =>
    el("button", { type: "button", class: "link", onclick: (e) => chooseForPath(item, e.currentTarget, label) }, label);
  const table = (headers, rows) =>
    el("table", {}, el("thead", {}, el("tr", {}, headers.map((h) => el("th", {}, h)))), el("tbody", {}, rows));
  const row = (item, ...cells) => el("tr", { "data-skill": String(item.skill_id) }, ...cells);

  $("gap-result").replaceChildren(...[
    report.advisor === "used"
      ? el("p", { class: "summary ai-line" },
          el("button", { type: "button", class: "link", onclick: () => analyze({ refreshAi: true }) },
            "Refresh AI suggestions"))
      : null,
    el("p", { class: "summary" },
      `${toLearn.length} to learn · ${recommended.length} recommended by AI · ${covered.length} already covered`),

    ["senior", "lead", "staff", "principal"].includes(report.seniority)
      ? el("p", { class: "hint info" }, SENIOR_NOTE)
      : null,
    el("h3", {}, "To learn"),
    el("p", { class: "hint info" }, "Only these skills go into your learning path."),
    toLearn.length
      ? table(["Skill", "Needed level", "Your level", "Status", ""], toLearn.map((item) =>
          row(item, nameCell(item),
            el("td", {}, item.required_level),
            el("td", {}, item.current_level ?? "—"),
            el("td", { class: `status ${item.status}` }, STATUS_LABEL[item.status]),
            el("td", { class: "actions" }, knowButton(item), skipButton(item)))))
      : el("p", { class: "hint info" }, "Nothing to learn for this goal. You already cover it!"),

    recommended.length ? el("h3", {}, "Recommended by AI") : null,
    recommended.length
      ? el("p", { class: "hint info" }, "Nice to have, but not needed for your goal. Want to go further? Add any of these to your path.")
      : null,
    recommended.length
      ? table(["Skill", "Suggested level", ""], recommended.map((item) =>
          row(item, nameCell(item),
            el("td", {}, item.required_level),
            el("td", { class: "actions" }, addButton(item, "Add to my path"), skipButton(item)))))
      : null,

    covered.length ? el("h3", {}, "You already have this") : null,
    covered.length
      ? el("p", { class: "hint info" }, "Not in your path. Choose “Learn it anyway” if you want to practise one.")
      : null,
    covered.length
      ? table(["Skill", "Your level", "Status", ""], covered.map((item) =>
          row(item, nameCell(item),
            el("td", {}, item.current_level ?? "—"),
            el("td", { class: `status ${item.status}` }, STATUS_LABEL[item.status]),
            el("td", { class: "actions" },
              item.status === "likely_known" ? knowButton(item) : null,
              item.status === "likely_known" ? addButton(item, "Learn it anyway") : null))))
      : null,

    renderSkipped(report.skipped),
  ].filter(Boolean));
}

// "Add to my path" / "Learn it anyway": a pending goal edit, applied with the others.
function chooseForPath(item, button, label) {
  const row = button.closest("tr");
  const choosing = !row.classList.contains("pending-add");
  if (choosing) {
    goalEdits.removed.delete(item.skill_id);
    goalEdits.added.add(item.skill_id);
  } else goalEdits.added.delete(item.skill_id);
  row.classList.toggle("pending-add", choosing);
  button.textContent = choosing ? "Undo" : label;
  notePending(`choose:${item.skill_id}`, choosing);
}

// Skipped skills stay visible with a Restore button, so removing one never loses it.
function renderSkipped(skipped) {
  if (skipped.length === 0) return null;
  const core = skipped.filter((s) => s.core).length;
  return el("div", { class: "skipped" },
    el("span", { class: "skipped-label" }, "Skipped:"),
    skipped.map((s) =>
      el("span", { class: "chip" }, s.name,
        el("button", { type: "button", class: "link",
                       onclick: (e) => restoreSkill(s.skill_id, e.currentTarget) }, "Restore"))),
    core ? el("p", { class: "hint warn-note" },
      `You skipped ${core} core skill${core > 1 ? "s" : ""} of this goal; your path will be less complete.`) : null);
}

// ---------- Pending goal edits ----------
// Edits are collected and applied in one "Update analysis" request: the server owns the
// statuses and the stored report the path is built from, and three edits mean one request,
// not three. The learning path hides while edits are pending.

const pendingChanges = new Set();
let pathHiddenBefore = true;

function notePending(key, on = true) {
  const wasEmpty = pendingChanges.size === 0;
  if (on) pendingChanges.add(key);
  else pendingChanges.delete(key);
  const count = pendingChanges.size;
  if (wasEmpty && count > 0) pathHiddenBefore = $("path-card").hidden;
  $("pending-bar").hidden = count === 0;
  $("pending-text").textContent = `${count} change${count === 1 ? "" : "s"} not applied yet.`;
  $("path-card").hidden = count > 0 ? true : pathHiddenBefore;
}

// A changed profile (skills, goal, experience) makes the old analysis and path wrong,
// so both are hidden and the user starts again from "Analyze gaps".
function noteProfileChange() {
  const shown = !$("gap-add").hidden || $("gap-result").childElementCount > 0;
  if (!shown) return;
  setGapCollapsed(false);
  clearPending();
  $("pending-adds").replaceChildren();
  $("gap-result").replaceChildren();
  $("gap-add").hidden = true;
  $("path-card").hidden = true;
  banner("info", "Your profile changed. Click “Analyze gaps” to update your gaps and learning path.");
}

function clearPending() {
  pendingChanges.clear();
  $("pending-bar").hidden = true;
}

function skipSkill(item, report, button) {
  const row = button.closest("tr");
  if (row.classList.contains("pending-skip")) {
    goalEdits.removed.delete(item.skill_id);
    row.classList.remove("pending-skip");
    button.textContent = "✕";
    return notePending(`skip:${item.skill_id}`, false);
  }
  if (item.source === "template") {
    const goal = report.matched_template ?? "this goal";
    if (!confirm(`${item.name} is a core skill for ${goal}. Skip it anyway?`)) return;
  }
  goalEdits.added.delete(item.skill_id);
  goalEdits.removed.add(item.skill_id);
  row.classList.add("pending-skip");
  button.textContent = "Undo";
  notePending(`skip:${item.skill_id}`);
}

// "I know this": move the skill into the profile at the needed level (or the inferred one).
// "I know this": a small form under the row to confirm the level and years honestly.
const LEVELS = ["beginner", "intermediate", "advanced", "expert"];

function openKnownForm(row, item) {
  document.querySelector(".known-form")?.remove();
  const existing = profile.skills.find((s) => s.skill_id === item.skill_id);
  const suggested = item.status === "likely_known" ? item.current_level : item.required_level;
  const level = el("select", { "aria-label": `Your ${item.name} level` },
    LEVELS.map((l) => el("option", { value: l, selected: l === (existing?.level ?? suggested) }, l)));
  const years = el("input", { type: "number", min: "0", max: "40", step: "0.5",
                              value: String(existing?.years ?? 1), "aria-label": "Years" });
  const form = el("tr", { class: "known-form" },
    el("td", { colspan: String(row.children.length) },
      el("form", { onsubmit: (e) => { e.preventDefault(); confirmKnown(item, level.value, Number(years.value) || 0); } },
        el("span", {}, `Add ${item.name} to your skills:`),
        level,
        el("span", { class: "suffix" }, years, " yrs"),
        el("button", { type: "submit", class: "primary" }, "Save"),
        el("button", { type: "button", class: "link", onclick: () => form.remove() }, "Cancel"))));
  row.after(form);
  level.focus();
}

function confirmKnown(item, level, years) {
  profile.skills = profile.skills.filter((s) => s.skill_id !== item.skill_id);
  profile.skills.push({ skill_id: item.skill_id, name: item.name, level, years });
  renderSkills();
  noteProfileChange();
}

function restoreSkill(skillId, button) {
  const chip = button.closest(".chip");
  const restoring = !chip.classList.contains("pending-restore");
  if (restoring) goalEdits.removed.delete(skillId);
  else goalEdits.removed.add(skillId);
  chip.classList.toggle("pending-restore", restoring);
  button.textContent = restoring ? "Undo" : "Restore";
  notePending(`restore:${skillId}`, restoring);
}

// ---------- Learning path (D7) ----------

const hoursText = (h) => (h < 1 ? `${Math.round(h * 60)} min` : `${Math.round(h * 10) / 10} h`);
const dateText = (iso) =>
  new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });

function pathBanner(kind, text) {
  const node = $("path-banner");
  node.className = `banner ${kind}`;
  node.textContent = text;
  node.hidden = !text;
}

function showPathCard(report, path) {
  const hasSteps = report.items.some((i) => i.in_path);
  $("path-card").hidden = !report.in_scope || report.items.length === 0;
  // Nothing to learn → nothing to build: hide the controls instead of offering an empty path.
  $("path-controls").hidden = !hasSteps && !path;
  if (path) {
    $("minutes").value = path.minutes_per_day;
    return loadProgress(path);
  }
  $("path-result").replaceChildren();
  const extras = report.items.some((i) => i.source === "ai" && !i.in_path);
  pathBanner("info", hasSteps
    ? "Your gap analysis is ready. Build your path to see the steps and how long they'll take."
    : `You already have every skill this goal needs. Nice! ${extras
      ? "Want to go further? Add an AI recommendation above, or try a new goal."
      : "Try a new goal to keep growing."}`);
}

// ---------- Progress check (D8) ----------

const view = { path: null, progress: null, open: new Set(), lastSession: null, currentStep: null };

async function loadProgress(path) {
  view.path = path;
  view.lastSession = null;
  try {
    view.progress = await api(`/api/profiles/${profile.id}/progress`);
  } catch {
    view.progress = null;
  }
  openCurrentStep();
  renderPath();
}

function scrollToCurrentStep() {
  const current = view.progress?.next?.skill_id;
  const target = current !== undefined ? document.querySelector(`[data-step="${current}"]`) : null;
  const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
  (target ?? $("path-card")).scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "start" });
}

// Keep the step you're learning now expanded: on load, and when "Next up" moves on.
function openCurrentStep() {
  const current = view.progress?.next?.skill_id;
  if (current !== undefined && current !== view.currentStep) {
    view.open.add(current);
    view.currentStep = current;
  }
}

// One study session of the daily minutes, counted on the next topic. The topic is
// remembered so an accidental click can be undone even if the session finished it.
async function logSession({ undo = false } = {}) {
  const target = undo ? view.lastSession : view.progress?.next;
  if (!target) return;
  try {
    view.progress = await api(`/api/profiles/${profile.id}/progress/sessions`, {
      method: "POST",
      body: JSON.stringify({ skill_id: target.skill_id, topic: target.topic, undo }),
    });
    view.lastSession = undo ? null : { skill_id: target.skill_id, topic: target.topic };
    openCurrentStep();
    renderPath();
  } catch (err) {
    pathBanner("warn", err.message);
  }
}

// Ticking ahead of an unfinished prerequisite gets an argument first (D9);
// the user always decides.
async function onTopicToggle(box, skillId, topic) {
  const done = box.checked;
  document.querySelector(".order-argument")?.remove();
  if (!done) return markTopic(skillId, topic, false);
  box.checked = false;
  box.disabled = true;
  // The AI may take a few seconds to write its argument: show that something is happening.
  const loading = el("li", { class: "order-checking", role: "status" },
    el("span", { class: "spinner", "aria-hidden": "true" }), "Checking the order…");
  box.closest("li").after(loading);
  try {
    const check = await api(`/api/profiles/${profile.id}/progress/check-order`, {
      method: "POST",
      body: JSON.stringify({ skill_id: skillId, topic }),
    });
    loading.remove();
    if (check.ok) return markTopic(skillId, topic, true);
    showOrderArgument(box.closest("li"), check, () => markTopic(skillId, topic, true));
  } catch (err) {
    pathBanner("warn", err.message);
  } finally {
    loading.remove();
    box.disabled = false;
  }
}

function showOrderArgument(topicItem, check, tickAnyway) {
  const box = el("li", { class: "order-argument", role: "alertdialog", "aria-live": "polite" },
    el("p", {},
      el("strong", {}, `Before you skip ahead: ${check.prerequisites.join(", ")} ` +
        `${check.prerequisites.length === 1 ? "isn't" : "aren't"} done yet.`)),
    el("p", {}, check.advisor === "used" ? el("span", { class: "tag ai" }, "AI") : null,
      check.advisor === "used" ? " " : null, check.argument),
    el("div", { class: "order-actions" },
      el("button", { type: "button", class: "primary", onclick: () => box.remove() }, "Keep the order"),
      el("button", { type: "button", onclick: () => { box.remove(); tickAnyway(); } }, "Tick it anyway")));
  topicItem.after(box);
  box.querySelector("button").focus();
}

async function markTopic(skillId, topic, done) {
  view.lastSession = null;
  try {
    view.progress = await api(`/api/profiles/${profile.id}/progress`, {
      method: "PUT",
      body: JSON.stringify({ skill_id: skillId, topic, done }),
    });
    openCurrentStep();
    renderPath();
  } catch (err) {
    pathBanner("warn", err.message);
  }
}

const sameDay = (a, b) => a.toDateString() === b.toDateString();

function renderProgress(progress) {
  if (!progress) return null;
  const next = progress.next;
  const minutes = view.path.minutes_per_day;
  // "Today" is the learner's own date, not the server's.
  const now = new Date();
  const today = progress.recent_sessions.filter((r) => sameDay(new Date(r.at), now));
  const studiedToday = today.length > 0;
  const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
  const todayTopics = new Set(today.map((r) => `${r.skill_id}|${r.topic}`));
  // Say where today's sessions went: "Next up" may have moved since.
  const todayText = todayTopics.size === 1
    ? `${plural(today.length, "session")} on ${today[0].topic}`
    : `${plural(today.length, "session")} on ${todayTopics.size} topics`;
  const undo = view.lastSession
    ? el("button", { type: "button", class: "link", title: "Take back the last session",
                     onclick: () => logSession({ undo: true }) }, "Undo")
    : null;

  return el("div", { class: "progress-box" },
    el("div", { class: "progress-row" },
      el("strong", {}, `${progress.percent}% done`),
      next
        ? el("span", {}, `${hoursText(progress.hours_left)} left · ${progress.sessions_left} sessions · ` +
            `finish around ${dateText(progress.finish_date)}`)
        : null),
    el("div", { class: "progress-bar", role: "progressbar", "aria-valuenow": String(progress.percent),
                "aria-valuemin": "0", "aria-valuemax": "100" },
      el("span", { style: `width: ${progress.percent}%` })),
    progress.message && next ? el("p", { class: "progress-message" }, progress.message) : null,
    renderCatchUp(progress.catch_up),
    next
      ? el("div", { class: "next-up" },
          el("p", {},
            el("span", { class: "next-label" }, "Next up"), ` ${next.step}: ${next.topic}`,
            el("span", { class: "topic-time" },
              ` · session ${Math.min(next.sessions_done + 1, next.sessions_total)} of ${next.sessions_total}`)),
          studiedToday
            ? el("span", { class: "session-actions" },
                el("span", { class: "studied" }, `✓ You studied today · ${todayText}`), undo,
                el("button", { type: "button", class: "link", onclick: () => logSession() },
                  "Log another session"))
            : el("span", { class: "session-actions" }, undo,
                el("button", { type: "button", class: "primary", onclick: () => logSession() },
                  `✓ I did today's ${minutes} min`)))
      : renderComplete(),
    next
      ? el("p", { class: "complete-all" },
          el("button", { type: "button", onclick: skipDays }, "Skip 3 days for DEMO"), " ",
          el("button", { type: "button", onclick: completeAll }, "Mark as done for DEMO"))
      : null);
}

async function skipDays() {
  view.lastSession = null;
  try {
    view.progress = await api(`/api/profiles/${profile.id}/demo/skip-days?days=3`, { method: "POST" });
    const path = await api(`/api/profiles/${profile.id}`);
    view.path = path.last_path;
    renderPath();
  } catch (err) {
    pathBanner("warn", err.message);
  }
}

async function completeAll() {
  view.lastSession = null;
  try {
    view.progress = await api(`/api/profiles/${profile.id}/progress/complete`, { method: "POST" });
    renderPath();
  } catch (err) {
    pathBanner("warn", err.message);
  }
}

// Missed days: say how far behind the plan, then let the user keep the date or move it.
function renderCatchUp(catchUp) {
  if (!catchUp) return null;
  const days = `${catchUp.days_behind} day${catchUp.days_behind === 1 ? "" : "s"}`;
  const planned = dateText(catchUp.planned_finish);
  const rebuild = (minutes) => { $("minutes").value = minutes; buildPath(); };
  return el("div", { class: "catch-up" },
    el("p", {}, el("strong", {}, `You're ${days} behind your plan`),
      ` (planned to finish around ${planned}).`),
    catchUp.minutes_per_day
      ? el("p", { class: "hint" },
          `Study ${catchUp.minutes_per_day} min a day instead of ${view.path.minutes_per_day} to still finish by ${planned}, or move your date.`)
      : el("p", { class: "hint" }, `${planned} can't be reached anymore, even at 8 hours a day. Move your date instead.`),
    el("div", { class: "order-actions" },
      catchUp.minutes_per_day
        ? el("button", { type: "button", class: "primary",
                         onclick: () => rebuild(catchUp.minutes_per_day) },
            `Keep my date: ${catchUp.minutes_per_day} min a day`)
        : null,
      el("button", { type: "button", onclick: () => rebuild(view.path.minutes_per_day) },
        `Move my date, keep ${view.path.minutes_per_day} min a day`)));
}

// Finishing the path: celebrate, then offer the natural next moves.
function renderComplete() {
  return el("div", { class: "complete" },
    el("p", {}, el("strong", {}, "🎉 Path complete!"),
      ` You've finished every step toward “${view.path.goal}”.`),
    el("p", { class: "hint info" },
      "Run the analysis again to confirm your new levels, add a recommended skill, or set your next goal."),
    el("div", { class: "order-actions" },
      el("button", { type: "button", class: "primary", onclick: reviewGap }, "Review my gap analysis"),
      el("button", { type: "button", onclick: newGoal }, "Set a new goal")));
}

function reviewGap() {
  setGapCollapsed(false);
  $("gap-h").scrollIntoView({ behavior: "smooth", block: "start" });
}

function newGoal() {
  $("goal").scrollIntoView({ behavior: "smooth", block: "center" });
  $("goal").focus();
  $("goal").select();
}

// Topics finished before this path existed say so, and say when they no longer count.
function earlierNote(tp, step) {
  if (tp?.earlier_level) {
    return el("div", { class: "note-line hint info" },
      `Done earlier at ${tp.earlier_level} level · now needed at ${step.to_level}, so it's open again.`);
  }
  if (tp?.done && tp.earlier) {
    return el("div", { class: "note-line hint info" }, "Done earlier, in a previous path.");
  }
  return null;
}

// A done topic shows what was really logged, never "33/33" for a plain tick.
function topicTime(topic, tp) {
  if (!tp) return hoursText(topic.hours);
  const plural = (n) => `${n} session${n === 1 ? "" : "s"}`;
  if (tp.done) {
    return `${hoursText(topic.hours)} · ✓ done` + (tp.sessions_logged ? ` · ${plural(tp.sessions_logged)} logged` : "");
  }
  const sessions = tp.sessions_done ? `${tp.sessions_done}/${tp.sessions_total}` : `${tp.sessions_total}`;
  return `${hoursText(topic.hours)} · ${sessions} sessions`;
}

// "922 sessions" means little; say it in calendar time, with the end date, and show
// what more daily time would change.
function durationText(days) {
  if (days < 14) return `${days} day${days === 1 ? "" : "s"}`;
  if (days < 60) return `about ${Math.round(days / 7)} weeks`;
  const months = Math.round(days / 30.4);
  if (months < 18) return `about ${months} months`;
  const years = Math.floor(months / 12);
  const rest = months % 12;
  return `about ${years} year${years === 1 ? "" : "s"}${rest ? ` ${rest} month${rest === 1 ? "" : "s"}` : ""}`;
}

// Show how a step's hours were worked out: from scratch, minus what you already know.
function renderCalculation(step) {
  if (step.base_hours == null) {
    return step.fast_track ? el("p", { class: "step-note" }, step.fast_track) : null;  // older paths
  }
  if (!step.savings.length) {
    return el("p", { class: "calc" }, `${hoursText(step.base_hours)} from ${step.from_level ?? "scratch"} to ${step.to_level}.`);
  }
  // One short line; the full calculation sits behind "?" so the step stays readable.
  const start = `${hoursText(step.base_hours)} from ${step.from_level ?? "scratch"} to ${step.to_level}`;
  const details = el("span", { class: "why-tip", role: "tooltip" },
    el("span", { class: "why-line" }, start),
    ...step.savings.map((saving) => saving.hours >= 0
      ? el("span", { class: "why-line saving" }, `− ${hoursText(saving.hours)} ${saving.reason}`)
      : el("span", { class: "why-line added" }, `+ ${hoursText(-saving.hours)} ${saving.reason}`)),
    el("strong", { class: "why-line" }, `= ${hoursText(step.hours)}`));
  return el("p", { class: "calc" },
    `${start} → `, el("strong", {}, hoursText(step.hours)), " ",
    el("span", { class: "why", tabindex: "0", "aria-label": "How this was calculated" }, "?", details));
}

function renderPathSummary(path) {
  const hours = path.required_hours;
  const days = path.required_sessions;
  const planLeft = Math.round((new Date(path.finish_date) - new Date(path.created_at.slice(0, 10))) / 86400000);
  const faster = [30, 60, 90].find((m) => m > path.minutes_per_day);
  const fromScratch = path.steps.reduce((sum, st) => sum + (st.base_hours ?? st.hours), 0);
  const saved = Math.round((fromScratch - hours) * 10) / 10;
  const senior = ["senior", "lead", "staff", "principal"].includes(view.report?.seniority);
  return el("div", { class: "path-summary" },
    el("p", { class: "path-total" }, `${hoursText(hours)} of learning`),
    saved > 0
      ? el("p", { class: "calc" },
          `${hoursText(fromScratch)} from scratch `,
          el("span", { class: "saving" }, `− ${hoursText(saved)} for what you already know`),
          " (see each step).")
      : null,
    // The planned date counts only the work left when the path was built (D8).
    el("p", {}, `At ${path.minutes_per_day} min a day: ${days} sessions, ${durationText(days)}`,
      planLeft > 0 && planLeft < days ? ` (${planLeft} left when this plan was made)` : "",
      ", ", el("strong", {}, `planned to finish around ${dateText(path.finish_date)}`), "."),
    faster && days > 0
      ? el("p", { class: "hint info" },
          `With ${faster} min a day it would take ${durationText(Math.ceil((hours * 60) / faster))}.`)
      : null,
    senior ? el("p", { class: "hint info" }, SENIOR_NOTE) : null);
}

function renderChanges(changes) {
  if (!changes) return null;
  const parts = [
    changes.kept.length ? `kept ${changes.kept.join(", ")}` : null,
    changes.added.length ? `added ${changes.added.join(", ")}` : null,
    changes.removed.length ? `removed ${changes.removed.join(", ")}` : null,
  ].filter(Boolean);
  const carried = changes.carried_topics
    ? ` Your ${changes.carried_topics} finished topic${changes.carried_topics === 1 ? "" : "s"} still count.`
    : "";
  return el("p", { class: "banner info" }, `Path updated: ${parts.join("; ")}.${carried}`);
}

function renderPath(path = view.path) {
  view.path = path;
  const progress = view.progress;
  const stepProgress = new Map((progress?.steps ?? []).map((s) => [s.skill_id, s]));
  pathBanner(path.advisor === "unavailable" ? "warn" : "",
    path.advisor === "unavailable" ? "AI tips are unavailable, so this is the standard path." : "");

  const stepItem = (step, index) => {
    const sp = stepProgress.get(step.skill_id);
    const doneTopics = new Set(sp?.done_topics ?? []);
    const topicProgress = new Map((sp?.topics ?? []).map((t) => [t.title, t]));
    const details = el("details", { ontoggle: (e) => {
        if (e.currentTarget.open) view.open.add(step.skill_id);
        else view.open.delete(step.skill_id);
      } },
      el("summary", {}, `${step.topics.length} topics`),
      el("ul", { class: "topics" }, step.topics.map((t) => {
        const done = doneTopics.has(t.title);
        return el("li", { class: [t.familiar ? "familiar" : "", done ? "done" : ""].join(" ").trim() || null },
          el("label", { class: "topic-check" },
            el("input", { type: "checkbox", checked: done,
                          onchange: (e) => onTopicToggle(e.currentTarget, step.skill_id, t.title) }),
            el("span", {}, t.title)),
          el("span", { class: "topic-time" }, topicTime(t, topicProgress.get(t.title))),
          t.note ? el("div", { class: "note-line" }, t.note) : null,
          earlierNote(topicProgress.get(t.title), step));
      })));
    details.open = view.open.has(step.skill_id);
    return el("li", { class: sp?.done ? "step done" : "step", "data-step": String(step.skill_id) },
      el("div", { class: "step-head" },
        el("span", { class: "step-num" }, sp?.done ? "✓" : String(index + 1)),
        el("span", { class: "step-name" }, step.name),
        el("span", { class: "step-level" }, `${step.from_level ?? "new"} → ${step.to_level}`),
        el("span", { class: "step-time" },
          sp ? `${sp.done_topics.length}/${sp.total_topics} topics · ${hoursText(sp.hours_left)} left`
             : `${hoursText(step.hours)} · ${step.sessions} sessions`)),
      renderCalculation(step),
      step.tip ? el("p", { class: "step-tip" }, el("span", { class: "tag ai" }, "AI tip"), " ", step.tip) : null,
      step.project ? el("p", { class: "step-tip" }, el("span", { class: "tag ai" }, "AI project idea"), " ", step.project) : null,
      details);
  };

  $("path-result").replaceChildren(...[
    renderChanges(path.changes),
    renderPathSummary(path),
    path.already_known.length
      ? el("p", { class: "hint info" },
          `Not in your path because you likely know ${path.already_known.length === 1 ? "it" : "them"} ` +
          `already: ${path.already_known.join(", ")}. Wrong? `,
          el("button", { type: "button", class: "link", onclick: reviewGap }, "Use “Learn it anyway”"),
          " in the gap analysis.")
      : null,
    renderProgress(progress),
    el("ol", { class: "steps" }, path.steps.map(stepItem)),
  ].filter(Boolean));
}

async function buildPath() {
  if (!profile.id) return pathBanner("warn", "Run the gap analysis first.");
  const minutes = Number($("minutes").value);
  if (!Number.isInteger(minutes) || minutes < 20 || minutes > 480) {
    return pathBanner("warn", "Minutes per day must be a whole number from 20 to 480 (8 hours).");
  }
  const button = $("build-path");
  button.disabled = true;
  button.textContent = "Building…";
  pathBanner("info", "");
  $("path-result").replaceChildren(
    el("p", { class: "summary loading" }, "Ordering your steps and estimating time… AI tips can take a few seconds."));
  try {
    const params = new URLSearchParams({ minutes_per_day: minutes });
    await loadProgress(await api(`/api/profiles/${profile.id}/path?${params}`, { method: "POST" }));
  } catch (err) {
    $("path-result").replaceChildren();
    pathBanner("warn", err.message);
  } finally {
    button.disabled = false;
    button.textContent = "Build my path";
  }
}

// ---------- Saving (D6) ----------

function profilePayload() {
  return {
    name: $("name").value.trim(),
    total_years: Number($("total-years").value) || 0,
    experience: $("experience").value.trim(),
    goal: $("goal").value.trim(),
    skills: profile.skills,
    added: [...goalEdits.added],
    removed: [...goalEdits.removed],
  };
}

// Create the profile on first save, update it afterwards; the id lives in the URL.
async function saveProfile() {
  const body = JSON.stringify(profilePayload());
  const saved = profile.id
    ? await api(`/api/profiles/${profile.id}`, { method: "PUT", body })
    : await api("/api/profiles", { method: "POST", body });
  if (!profile.id) {
    profile.id = saved.id;
    history.replaceState(null, "", `?profile=${saved.id}`);
  }
  remembered.set(saved.id);
  $("save-status").textContent = "Saved. Keep this page's link to share it or come back later to your progress.";
  return saved;
}

async function loadProfile() {
  if (!profile.id) return;
  try {
    const saved = await api(`/api/profiles/${profile.id}`);
    history.replaceState(null, "", `?profile=${saved.id}`);
    remembered.set(saved.id);
    $("name").value = saved.name;
    $("total-years").value = saved.total_years;
    $("experience").value = saved.experience;
    $("goal").value = saved.goal;
    profile.skills = saved.skills;
    saved.added.forEach((id) => goalEdits.added.add(id));
    saved.removed.forEach((id) => goalEdits.removed.add(id));
    renderSkills();
    if (saved.last_report) {
      renderGap(saved.last_report);
      if (saved.last_path) setGapCollapsed(true);
      await showPathCard(saved.last_report, saved.last_path);
      if (saved.last_path) scrollToCurrentStep();
    }
    $("save-status").textContent = "Profile loaded.";
  } catch {
    profile.id = null;
    remembered.clear();
    history.replaceState(null, "", location.pathname);
    banner("warn", "That saved profile wasn't found, so you're starting a new one.");
  }
}

async function analyze({ refreshAi = false, updating = false } = {}) {
  const goal = $("goal").value.trim();
  if (!goal) return banner("warn", "Enter a goal first.");
  $("analyze").disabled = true;
  $("analyze").textContent = "Analyzing…";
  // Clear the previous result so stale rows never look like the new answer.
  setGapCollapsed(false);
  clearPending();
  $("pending-adds").replaceChildren();
  banner("info", "");
  $("gap-add").hidden = true;
  $("gap-result").replaceChildren(
    el("p", { class: "summary loading" }, updating
      ? "Updating your analysis…"
      : "Analyzing your skills for this goal… AI suggestions can take a few seconds."));
  try {
    await saveProfile();
    const params = new URLSearchParams({ refresh_ai: refreshAi });
    const report = await api(`/api/profiles/${profile.id}/analysis?${params}`, { method: "POST" });
    renderGap(report);
    showPathCard(report, null);
  } catch (err) {
    $("gap-result").replaceChildren();
    banner("warn", err.message);
  } finally {
    $("analyze").disabled = false;
    $("analyze").textContent = "Analyze gaps";
  }
}

function addToGoal(selection) {
  if (goalEdits.added.has(selection.skill_id)) return;
  goalEdits.removed.delete(selection.skill_id);
  goalEdits.added.add(selection.skill_id);
  const chip = el("span", { class: "chip pending-add" }, `+ ${selection.name}`,
    el("button", { type: "button", class: "link", onclick: () => {
      goalEdits.added.delete(selection.skill_id);
      chip.remove();
      notePending(`add:${selection.skill_id}`, false);
    } }, "Undo"));
  $("pending-adds").append(chip);
  notePending(`add:${selection.skill_id}`);
}

const goalPicker = createPicker($("goal-picker"), {
  placeholder: "e.g. Docker, GraphQL",
  allowCustom: false,
  onPick: (selection) => {
    goalPicker.clear();
    addToGoal(selection);
  },
});

// ---------- Examples ----------

// Three role changes to try the app without typing. Each becomes its own saved profile.
const EXAMPLES = [
  {
    label: "PHP → Python backend",
    total_years: 9,
    experience: "Backend developer at a fintech: REST APIs and payment integrations in Laravel.",
    goal: "Backend Python developer",
    skills: [
      { skill_id: 1, name: "PHP", level: "expert", years: 8 },
      { skill_id: 4, name: "Laravel", level: "advanced", years: 6 },
      { skill_id: 5, name: "MySQL", level: "advanced", years: 6 },
    ],
  },
  {
    label: "Java backend → React frontend",
    total_years: 8,
    experience: "Built internal banking services with Spring Boot, plus a few Thymeleaf admin pages.",
    goal: "Junior React developer",
    skills: [
      { skill_id: 56, name: "Java", level: "expert", years: 7 },
      { skill_id: 80, name: "Spring Boot", level: "advanced", years: 5 },
      { skill_id: 14, name: "PostgreSQL", level: "intermediate", years: 4 },
    ],
  },
  {
    label: "Data analyst → AI engineer",
    total_years: 3,
    experience: "Data analyst: weekly reports and dashboards from SQL and Pandas.",
    goal: "AI engineer",
    skills: [
      { skill_id: 75, name: "Python", level: "intermediate", years: 3 },
      { skill_id: 173, name: "Pandas", level: "advanced", years: 3 },
      { skill_id: 92, name: "SQL", level: "intermediate", years: 3 },
    ],
  },
];

// Example profiles get a random first name, so several of them are easy to tell apart.
const EXAMPLE_NAMES = ["Aysel", "Maria", "Liam", "Kenji", "Amara", "Lucas", "Nadia", "Omar", "Elif", "Mateo"];
const randomName = () => EXAMPLE_NAMES[Math.floor(Math.random() * EXAMPLE_NAMES.length)];

async function tryExample(example, button) {
  const buttons = [...$("examples").querySelectorAll("button")];
  buttons.forEach((b) => { b.disabled = true; });
  button.textContent = "Loading…";
  try {
    const { label, ...data } = example;
    const body = JSON.stringify({ ...data, name: randomName(), added: [], removed: [] });
    const saved = await api("/api/profiles", { method: "POST", body });
    await api(`/api/profiles/${saved.id}/analysis`, { method: "POST" });
    remembered.set(saved.id);
    location.href = `${location.pathname}?profile=${saved.id}`;
  } catch (err) {
    banner("warn", err.message);
    buttons.forEach((b) => { b.disabled = false; });
    button.textContent = example.label;
  }
}

for (const example of EXAMPLES) {
  const button = el("button", { type: "button", class: "chip example",
    onclick: () => tryExample(example, button) }, example.label);
  $("examples").append(button);
}

showAiSwitch(aiSetting.get());
$("ai-on").addEventListener("change", (event) => {
  aiSetting.set(event.target.checked);
  showAiSwitch(event.target.checked);
});

$("analyze").addEventListener("click", () => analyze());
for (const id of ["total-years", "experience"]) $(id).addEventListener("input", noteProfileChange);
$("build-path").addEventListener("click", buildPath);
$("apply-changes").addEventListener("click", () => analyze({ updating: true }));
$("toggle-gap").addEventListener("click", () => setGapCollapsed(!$("gap-body").hidden));
$("new-profile").addEventListener("click", () => {
  if (!confirm("Start a new, empty profile? Your current one stays saved at its link.")) return;
  remembered.clear();
  location.href = location.pathname;
});
loadProfile();
