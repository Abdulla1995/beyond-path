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

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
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
                     onclick: () => { profile.skills.splice(i, 1); renderSkills(); } }, "✕"))));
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
});

// Goal box: suggests template goals but accepts any text (a native <datalist> can't be styled).
function setupGoalBox() {
  const input = $("goal");
  const list = $("goal-options");
  const titles = JSON.parse($("goal-titles").textContent);
  let shown = [];
  let active = -1;

  const close = () => { list.hidden = true; active = -1; input.setAttribute("aria-expanded", "false"); };
  const choose = (title) => { input.value = title; close(); resetGoalEdits(); };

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

  input.addEventListener("input", () => { active = -1; open(); resetGoalEdits(); });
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

// AI suggestions you don't have yet are recommendations, not requirements.
const displayStatus = (item) =>
  item.optional && (item.status === "missing" || item.status === "below_level") ? "recommended" : item.status;
STATUS_LABEL.recommended = "recommended";
const SOURCE_LABEL = { template: "your goal", ai: "AI", user: "you" };

function renderGap(report) {
  const notes = [];
  if (report.message) notes.push(report.message);
  if (report.advisor === "unavailable") notes.push("AI suggestions are unavailable, so this is the standard analysis.");
  if (notes.length) banner("warn", notes.join(" "));
  else if (report.matched_template) {
    const level = report.seniority ? ` · level: ${report.seniority}` : "";
    const area = report.area ? ` · area: ${report.area}` : "";
    banner("info", `Matched goal: ${report.matched_template}${level}${area}`);
  } else banner("info", "Goal analysed by AI.");

  $("gap-add").hidden = false;
  if (report.items.length === 0) {
    $("gap-result").replaceChildren(...[renderSkipped(report.skipped)].filter(Boolean));
    return;
  }
  const count = (status) => report.items.filter((i) => displayStatus(i) === status).length;
  $("gap-result").replaceChildren(...[
    report.advisor === "used"
      ? el("p", { class: "summary ai-line" },
          el("button", { type: "button", class: "link", onclick: () => analyze({ refreshAi: true }) },
            "Refresh AI suggestions"))
      : null,
    el("p", { class: "summary" },
      `${count("missing")} to learn · ${count("below_level")} to level up · ` +
      `${count("likely_known")} likely known · ${count("has")} you already have` +
      (count("recommended") ? ` · ${count("recommended")} recommended by AI` : "")),
    el("table", {},
      el("thead", {}, el("tr", {}, ["Skill", "Needed level", "Your level", "Status", "Suggested by", ""].map((h) => el("th", {}, h)))),
      el("tbody", {}, report.items.map((item) =>
        el("tr", {},
          el("td", {}, item.name, item.note ? el("div", { class: "note-line" }, item.note) : null),
          el("td", {}, item.required_level),
          el("td", {}, item.current_level ?? "—"),
          el("td", { class: `status ${displayStatus(item)}` }, STATUS_LABEL[displayStatus(item)]),
          el("td", {}, el("span", { class: item.source === "ai" ? "tag ai" : "tag" }, SOURCE_LABEL[item.source])),
          el("td", { class: "actions" },
            item.status === "has" ? null
              : el("button", { type: "button", class: "link", title: "Add this skill to your profile",
                               onclick: (e) => openKnownForm(e.target.closest("tr"), item) }, "I know this"),
            el("button", { type: "button", class: "remove", "aria-label": `Skip ${item.name}`, title: "I don't need this",
                           onclick: () => skipSkill(item, report) }, "✕")))))),
    renderSkipped(report.skipped),
  ].filter(Boolean));
}

// Skipped skills stay visible with a Restore button, so removing one never loses it.
function renderSkipped(skipped) {
  if (skipped.length === 0) return null;
  const core = skipped.filter((s) => s.core).length;
  return el("div", { class: "skipped" },
    el("span", { class: "skipped-label" }, "Skipped:"),
    skipped.map((s) =>
      el("span", { class: "chip" }, s.name,
        el("button", { type: "button", class: "link", onclick: () => restoreSkill(s.skill_id) }, "Restore"))),
    core ? el("p", { class: "hint" },
      `You skipped ${core} core skill${core > 1 ? "s" : ""} of this goal; your path will be less complete.`) : null);
}

function skipSkill(item, report) {
  if (item.source === "template") {
    const goal = report.matched_template ?? "this goal";
    if (!confirm(`${item.name} is a core skill for ${goal}. Skip it anyway?`)) return;
  }
  editGoal("removed", item.skill_id);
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
    el("td", { colspan: "6" },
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
  analyze();
}

function restoreSkill(skillId) {
  goalEdits.removed.delete(skillId);
  analyze();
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
    if (saved.last_report) renderGap(saved.last_report);
    $("save-status").textContent = "Profile loaded.";
  } catch {
    profile.id = null;
    remembered.clear();
    history.replaceState(null, "", location.pathname);
    banner("warn", "That saved profile wasn't found, so you're starting a new one.");
  }
}

async function analyze({ refreshAi = false } = {}) {
  const goal = $("goal").value.trim();
  if (!goal) return banner("warn", "Enter a goal first.");
  $("analyze").disabled = true;
  $("analyze").textContent = "Analyzing…";
  // Clear the previous result so stale rows never look like the new answer.
  banner("info", "");
  $("gap-add").hidden = true;
  $("gap-result").replaceChildren(
    el("p", { class: "summary loading" }, "Analyzing your skills for this goal… AI suggestions can take a few seconds."));
  try {
    await saveProfile();
    const params = new URLSearchParams({ refresh_ai: refreshAi });
    const report = await api(`/api/profiles/${profile.id}/analysis?${params}`, { method: "POST" });
    renderGap(report);
  } catch (err) {
    $("gap-result").replaceChildren();
    banner("warn", err.message);
  } finally {
    $("analyze").disabled = false;
    $("analyze").textContent = "Analyze gaps";
  }
}

function editGoal(kind, skillId) {
  const other = kind === "added" ? "removed" : "added";
  goalEdits[other].delete(skillId);
  goalEdits[kind].add(skillId);
  analyze();
}

const goalPicker = createPicker($("goal-picker"), {
  placeholder: "e.g. Docker, GraphQL",
  allowCustom: false,
  onPick: (selection) => {
    goalPicker.clear();
    editGoal("added", selection.skill_id);
  },
});

$("analyze").addEventListener("click", () => analyze());
$("new-profile").addEventListener("click", () => {
  if (!confirm("Start a new, empty profile? Your current one stays saved at its link.")) return;
  remembered.clear();
  location.href = location.pathname;
});
loadProfile();
