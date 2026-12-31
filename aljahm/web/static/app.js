/* The workspace page: one compose view, and a tabbed run view (Overview, Timeline, Graph,
   Results, Artifacts, Analytics) with a contextual inspector drawer and a command palette.
   Every panel renders from the same live node/run/facts stream — no fabricated metrics. */

import { $, el, link, markdown } from "./dom.js";
import { GraphView } from "./graph.js";
import { t, getLang, setLang, onLang, initLang } from "./i18n.js";

const css = getComputedStyle(document.documentElement);
const color = (name) => css.getPropertyValue(`--${name}`).trim();
const TYPES = {
  trigger: { color: "ink" }, setup: { color: "dim" }, task: { color: "ink" }, think: { color: "model" },
  tool: { color: "soft" }, check: { color: "ok" }, trim: { color: "warn" }, finish: { color: "run" },
};
const GLYPH = { trigger: "◆", setup: "▦", task: "▣", think: "◇", tool: "▸", check: "✓", trim: "⊟", finish: "◉" };
const LEGEND_TYPES = ["task", "think", "tool", "check", "trim"];
const NUMBERS = ["context_window", "max_output_tokens", "temperature", "top_p", "max_attempts", "compact_at_percent", "max_thinking_tokens", "max_minutes", "max_turns", "max_tool_calls_per_turn", "finding_sweeps"];
const SWITCHES = ["whole_model_on_gpu", "thinking"];
const RESUMABLE = ["done", "failed", "blocked", "stopped", "interrupted"];
const statusText = (status) => t(`status.${status}`);
const ACTIVE = new Set(["queued", "running"]);
const KNOWN_RESULT = new Set(["answer", "files", "sources", "confidence", "open_questions", "risks"]);
const TABS = ["overview", "timeline", "graph", "results", "artifacts", "analytics"];
const SLOW_SECONDS = 10;
const SEV_ORDER = { critical: 0, high: 1, medium: 2, low: 3, info: 4 };

const app = {
  catalog: null, run: null, nodes: new Map(), selected: null, live: null, source: null, retry: null,
  files: [], filesKey: "", loading: false, report: null, reportChanged: null, resultKey: null, composerFiles: [],
  tab: TABS.includes(localStorage.getItem("qwen-tab")) ? localStorage.getItem("qwen-tab") : "overview", scheduled: null,
  tl: { model: [], key: "", search: "", filters: new Set(), rowH: 46, attached: false },
  drawer: { full: false },
  palette: { open: false, items: [], active: 0 },
};

const graph = new GraphView($("graph"), {
  colors: {
    ...Object.fromEntries(Object.entries(TYPES).map(([type, { color: name }]) => [type, color(name)])),
    line: color("line-strong"), path: color("run"), ground: color("void"), ink: color("ink"), soft: color("soft"), problem: color("bad"),
  },
  onSelect: (id) => select(id, false),
  onHover: showTip,
  onCamera: (zoom, following) => {
    $("zoom-level").value = `${Math.round(zoom * 100)}%`;
    $("zoom-fit").setAttribute("aria-pressed", following);
  },
  label: (type) => t(`node.${type}`),
  preview: (record) => summary(record),
});

async function api(path, body, method = "POST") {
  const options = body === undefined ? {} : { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new Error(t("err.notAnswering"));
  }
  const answer = await response.json();
  if (!response.ok) throw new Error(answer.error);
  return answer;
}

/* ---------- formatting ---------- */

const clock = (seconds) => {
  const whole = Math.max(0, Math.floor(seconds));
  const tail = String(whole % 60).padStart(2, "0");
  const minutes = Math.floor(whole / 60);
  return minutes < 60 ? `${minutes}:${tail}` : `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, "0")}:${tail}`;
};
function human(seconds) {
  const s = Math.max(0, Math.floor(seconds));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  if (h) return `${h}h ${String(m).padStart(2, "0")}m ${String(sec).padStart(2, "0")}s`;
  if (m) return `${m}m ${String(sec).padStart(2, "0")}s`;
  return `${sec}s`;
}
function agoText(ts) {
  const s = Math.max(0, Math.floor(Date.now() / 1000 - ts));
  const unit = s < 60 ? `${s}s` : s < 3600 ? `${Math.floor(s / 60)}m` : `${Math.floor(s / 3600)}h`;
  return t("ov.ago", { t: unit });
}
const when = (seconds) => new Date(seconds * 1000).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const fileUrl = (file) => `/api/runs/${app.run.id}/file?path=${encodeURIComponent(file.path)}&v=${file.changed}`;
const size = (bytes) => (bytes < 1024 ? `${bytes} B` : bytes < 1048576 ? `${Math.round(bytes / 1024)} KB` : `${(bytes / 1048576).toFixed(1)} MB`);
const compact = (n) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e4 ? `${(n / 1e3).toFixed(0)}k` : n >= 1000 ? `${(n / 1e3).toFixed(1)}k` : String(Math.round(n)));
const tail = (text) => (text.length >= 1500 ? `…${text}` : text);
const parse = (text) => { try { return JSON.parse(text); } catch { return null; } };

/* ---------- node maths (real facts only) ---------- */

const factsOf = (node) => node.facts ?? {};
const num = (value) => (typeof value === "number" && Number.isFinite(value) ? value : 0);
const nodeList = () => [...app.nodes.values()];
const thinkNodes = (nodes) => nodes.filter((node) => node.type === "think");
const toolNodes = (nodes) => nodes.filter((node) => node.type === "tool");
const durationOf = (node) => (node.ended ? node.ended - node.started : 0);
const runningNode = () => nodeList().findLast((node) => node.status === "running");
const memoryNow = (nodes) => Math.round(num(nodes.findLast((node) => factsOf(node).memory_used !== undefined)?.facts.memory_used));

function tokenTotals(nodes) {
  let prompt = 0, output = 0;
  for (const node of thinkNodes(nodes)) { prompt += num(factsOf(node).words_read); output += num(factsOf(node).words_written); }
  return { prompt, output, total: prompt + output };
}
function toolStats(nodes) {
  const done = toolNodes(nodes).filter((node) => node.status !== "running");
  const ok = done.filter((node) => node.status === "ok").length;
  return { total: toolNodes(nodes).length, done: done.length, ok, rate: done.length ? Math.round((100 * ok) / done.length) : null };
}
function avgSpeed(nodes) {
  const speeds = thinkNodes(nodes).map((node) => num(factsOf(node).speed)).filter((value) => value > 0);
  return speeds.length ? Math.round(speeds.reduce((sum, value) => sum + value, 0) / speeds.length) : null;
}

/* ---------- Views ---------- */

function show(view) {
  for (const name of ["compose", "run"]) $(`view-${name}`).hidden = name !== view;
  document.body.classList.toggle("in-run", view === "run");
  document.body.classList.remove("menu-open");
}

async function route() {
  const [page, id] = location.hash.slice(1).split("/");
  closeRun();
  if (page === "run" && id) await openRun(id);
  else {
    show("compose");
    $("steps").querySelector("textarea")?.focus();
  }
  await refreshHistory();
}

const go = (hash) => (location.hash === `#${hash}` ? route() : (location.hash = hash));

/* ---------- Left rail: job history ---------- */

const pinnedRuns = () => new Set(JSON.parse(localStorage.getItem("qwen-pins") || "[]"));
function togglePin(id) {
  const pins = pinnedRuns();
  pins.has(id) ? pins.delete(id) : pins.add(id);
  localStorage.setItem("qwen-pins", JSON.stringify([...pins]));
  refreshHistory().catch(() => {});
}

async function refreshHistory() {
  const { runs } = await api("/api/runs");
  const query = ($("history-search")?.value ?? "").trim().toLowerCase();
  const pins = pinnedRuns();
  const match = runs.filter((run) => !query || run.spec.steps[0].toLowerCase().includes(query));
  const row = (run) => el("li", { class: "hist-row" },
    el("button", { class: "hist-go", title: run.spec.steps[0], onclick: () => go(`run/${run.id}`), "aria-current": String(run.id === app.run?.id) },
      el("strong", {}, runTitle(run)),
      el("span", { "data-status": run.status }, statusText(run.status)),
      el("span", {}, ` · ${run.spec.agent} · ${agoText(run.created)}`)),
    el("button", {
      class: `pin${pins.has(run.id) ? " on" : ""}`, title: t(pins.has(run.id) ? "nav.unpin" : "nav.pin"),
      "aria-label": t(pins.has(run.id) ? "nav.unpin" : "nav.pin"), "aria-pressed": String(pins.has(run.id)),
      onclick: () => togglePin(run.id),
    }, "★"));
  const top = match.filter((run) => pins.has(run.id));
  const rest = match.filter((run) => !pins.has(run.id));
  const kids = [];
  if (top.length) { kids.push(el("li", { class: "hist-sec" }, t("nav.pinned"))); kids.push(...top.map(row)); }
  kids.push(...rest.map(row));
  if (!match.length) kids.push(el("li", { class: "hint" }, runs.length ? t("nav.noMatch") : t("nav.jobsEmpty")));
  $("history").replaceChildren(...kids);
}

function setRail(collapsed) {
  document.body.classList.toggle("rail-collapsed", collapsed);
  $("rail-expand").hidden = !collapsed;
  localStorage.setItem("qwen-rail", collapsed ? "1" : "0");
}

/* ---------- Compose form (model, agent, steps) ---------- */

const modelSettings = $("job-form").elements;
const modelQuery = () => new URLSearchParams({
  model: modelSettings.model.value, base_url: modelSettings.base_url.value.trim(),
}).toString();

let infoRequest = 0;
let reportedContext = null;

function updateLimits() {
  const context = modelSettings.context_window.valueAsNumber;
  const output = modelSettings.max_output_tokens.valueAsNumber;
  const limit = Math.floor(context / 4);
  const notice = $("model-limit");
  let problem = "";
  if (!modelSettings.context_window.validity.valid) problem = "Enter a context window from 8,192 to 1,048,576 tokens.";
  else if (!modelSettings.max_output_tokens.validity.valid || output > limit) {
    problem = `Enter 256 to ${limit.toLocaleString()} output tokens. The harness reserves three quarters of the window for context.`;
  }
  const warning = reportedContext && context > reportedContext
    ? "This exceeds the model’s reported context. Ollama may limit it." : "";
  notice.classList.toggle("bad", Boolean(problem || warning));
  notice.textContent = problem || warning || `Applies to each reply in the next job. Output limit up to ${limit.toLocaleString()} tokens.`;
  return problem;
}

const CUSTOM_MODEL = "__custom__";

/** Rebuild the model dropdown from the known names, keeping the text input as the canonical value.
 *  A trailing "Custom model…" entry reveals the free-text input for an id that is not in the list. */
function fillModelChoices(names) {
  const form = $("job-form").elements;
  const current = form.model.value;
  const unique = [...new Set([current, ...names])].filter(Boolean);
  const select = $("model-choices");
  select.replaceChildren(
    ...unique.map((name) => el("option", { value: name }, name)),
    el("option", { value: CUSTOM_MODEL, "data-i18n": "set.customModel" }, t("set.customModel")),
  );
  const custom = !current || !unique.includes(current);
  select.value = custom ? CUSTOM_MODEL : current;
  form.model.hidden = !custom;
}

async function refreshModel() {
  const request = ++infoRequest;
  reportedContext = null;
  updateLimits();
  if ($("model-info").hidden) return;
  const report = $("model-report");
  const form = $("job-form").elements;
  if (form.provider.value === "openai") {
    report.textContent = "…";
    try {
      const res = await api("/api/provider-check", {
        provider: "openai", base_url: form.base_url.value.trim(),
        model: form.model.value.trim(), api_key: form.api_key.value,
      });
      if (request !== infoRequest) return;
      const health = res.health ?? {};
      if (health.installed?.length) fillModelChoices(health.installed);
      reportedContext = res.info?.model_context ?? null;
      updateLimits();
      report.replaceChildren(
        el("strong", {}, form.model.value.trim() || "—"),
        ...(health.problems ?? []).map((text) => el("p", { class: "bad" }, text)),
        ...(health.facts ?? []).map((text) => el("p", {}, text)),
      );
    } catch (error) {
      if (request === infoRequest) report.replaceChildren(el("p", { class: "bad" }, error.message));
    }
    return;
  }
  report.textContent = "Reading model info from Ollama…";
  const query = modelQuery();
  const current = () => request === infoRequest && query === modelQuery();
  try {
    const info = await api(`/api/model-info?${query}`);
    if (!current()) return;
    reportedContext = info.model_context;
    updateLimits();
    const rows = [
      ["Family", info.family], ["Parameters", info.size], ["Quantization", info.quantization],
      ["Capabilities", info.capabilities?.join(", ")],
      ["Model context (tokens)", info.model_context?.toLocaleString()],
      ["Loaded context (tokens)", info.loaded ? info.active_context?.toLocaleString() : "Not loaded"],
    ];
    report.replaceChildren(
      el("strong", {}, info.model),
      el("dl", {}, ...rows.flatMap(([title, value]) => [el("dt", {}, title), el("dd", {}, value ?? "Not reported")])),
      el("p", { class: "hint" }, "Loaded context is a snapshot from Ollama. Start sends the settings above without rewriting the model."),
      info.parameters ? el("details", {}, el("summary", {}, "Ollama model defaults"), el("pre", {}, info.parameters)) : null,
    );
  } catch (error) {
    if (current()) report.replaceChildren(el("p", { class: "bad" }, error.message));
  }
}

const OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1";

function providerChanged() {
  const form = $("job-form").elements;
  const openai = form.provider.value === "openai";
  document.querySelector(".key-field").hidden = !openai;
  document.querySelector(".profile-field").hidden = !openai;
  document.querySelector(".topp-field").hidden = !openai;
  $("base-url-label").textContent = openai ? t("set.baseUrlApi") : t("set.baseUrl");
  // Swap in a sensible default address for the chosen provider, but never overwrite one the user typed.
  const ollamaDefault = app.catalog.defaults.base_url;
  const current = form.base_url.value.trim();
  if (openai && (current === "" || current === ollamaDefault)) form.base_url.value = OPENROUTER_BASE_URL;
  else if (!openai && (current === "" || current === OPENROUTER_BASE_URL)) form.base_url.value = ollamaDefault;
  if (openai) refreshProfiles().catch(() => {});
  modelChanged();
}

let profilesCache = [];

async function refreshProfiles() {
  const { providers } = await api("/api/providers");
  profilesCache = providers ?? [];
  const select = $("profile-choices");
  const chosen = select.value;
  select.replaceChildren(
    el("option", { value: "" }, t("set.profileNone")),
    ...profilesCache.map((p) => el("option", { value: p.name }, p.name)),
  );
  if (profilesCache.some((p) => p.name === chosen)) select.value = chosen;
  $("delete-profile").hidden = !select.value;
}

function profileChosen() {
  const form = $("job-form").elements;
  const profile = profilesCache.find((p) => p.name === $("profile-choices").value);
  $("delete-profile").hidden = !$("profile-choices").value;
  if (!profile) return;
  if (profile.base_url) form.base_url.value = profile.base_url;
  if (profile.model) { form.model.value = profile.model; fillModelChoices([profile.model]); }
  if (profile.context_window) form.context_window.value = profile.context_window;
  modelChanged();
}

async function saveProfile() {
  const form = $("job-form").elements;
  const name = (window.prompt(t("set.profileNamePrompt"), $("profile-choices").value || "") ?? "").trim();
  if (!name) return;
  try {
    await api("/api/providers", {
      name, provider: "openai", base_url: form.base_url.value.trim(),
      model: form.model.value.trim(),
      context_window: form.context_window.value === "" ? null : Number(form.context_window.value),
      api_key: form.api_key.value,
    });
    await refreshProfiles();
    $("profile-choices").value = name;
    $("delete-profile").hidden = false;
  } catch (error) {
    $("form-error").textContent = error.message;
    $("form-error").hidden = false;
  }
}

async function deleteProfile() {
  const name = $("profile-choices").value;
  if (!name || !window.confirm(t("set.profileDeleteConfirm"))) return;
  await api(`/api/providers/${encodeURIComponent(name)}`, null, "DELETE");
  await refreshProfiles();
  $("profile-choices").value = "";
  $("delete-profile").hidden = true;
}

function modelChanged() {
  refreshModel();
  refreshHealth();
}

async function refreshHealth() {
  const box = $("health");
  const form = $("job-form").elements;
  if (form.provider.value !== "ollama") {
    const where = form.base_url.value.trim();
    box.replaceChildren(el("p", {}, t("provider.openai")), el("p", { class: "hint" }, where));
    return;
  }
  try {
    const query = modelQuery();
    const health = await api(`/api/health?${query}`);
    if (query !== modelQuery() || form.provider.value !== "ollama") return;
    if (health.reachable) {
      fillModelChoices(health.installed);
    }
    const problems = [...health.problems, ...app.catalog.problems];
    box.replaceChildren(
      ...problems.map((text) => el("p", { class: "bad" }, text)),
      ...(health.facts.length ? health.facts : health.reachable ? [t("health.ready")] : []).map((text) => el("p", {}, text)),
    );
  } catch (error) {
    box.replaceChildren(el("p", { class: "bad" }, error.message));
  }
}

function currentAgent() {
  return app.catalog.agents.find((agent) => agent.name === $("job-form").elements.agent.value) ?? app.catalog.agents[0];
}

/** The form always shows what this agent will really use: the defaults with the agent's own settings on top. */
function agentChanged() {
  const form = $("job-form").elements;
  const agent = currentAgent();
  const values = { ...app.catalog.defaults, ...agent.settings };
  for (const name of NUMBERS) form[name].value = values[name] ?? "";
  for (const name of SWITCHES) form[name].checked = values[name];
  form.provider.value = values.provider ?? "ollama";
  form.base_url.value = values.base_url;
  form.model.value = values.model;
  fillModelChoices([values.model]);
  form.timeout_hours.value = values.request_timeout_seconds / 3600;
  providerChanged();
  $("tool-list").replaceChildren(...app.catalog.tools.filter((tool) => agent.tools.includes(tool.name)).map((tool) =>
    el("label", { class: "check" }, el("input", { type: "checkbox", name: "tool", value: tool.name, checked: true }), tool.title)));
  $("agent-file").textContent = agent.file;
  $("agent-limits").textContent = [
    agent.commands ? `Commands it can run: ${agent.commands.join(", ")}.` : "It can run every command installed here, inside the sandbox.",
    agent.internet ? "" : "Commands have no internet. The web tools still work.",
    agent.checks.length ? `Results are checked by: ${agent.checks.join(", ")}.` : "",
  ].filter(Boolean).join(" ");
  const task = $("steps").querySelector("textarea");
  if (task) task.placeholder = agent.example ? `For example: ${agent.example}` : "";
}

function addStep() {
  const steps = $("steps");
  const first = steps.children.length === 0;
  const area = el("textarea", {
    name: "step", "aria-label": first ? "What to do" : "Follow-up step", maxLength: 100000,
    placeholder: first ? "" : t("set.stepPlaceholder"),
    onkeydown: (event) => { if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) $("job-form").requestSubmit(); },
  });
  const step = el("div", { class: "step" },
    first ? null : el("div", { class: "step-head" }, el("span", {}, t("set.thenStep")),
      el("button", { type: "button", class: "quiet", onclick: () => step.remove() }, t("set.remove"))),
    area);
  steps.append(step);
  area.focus();
}

function buildForm() {
  const { agents } = app.catalog;
  $("agents").replaceChildren(...agents.map((agent, index) =>
    el("label", {}, el("input", { type: "radio", name: "agent", value: agent.name, checked: index === 0, onchange: agentChanged }),
      el("strong", {}, agent.title), el("span", {}, agent.description))));
  $("steps").replaceChildren();
  addStep();
  agentChanged();
}

function readForm() {
  const form = $("job-form").elements;
  const limit = (name) => (form[name].value === "" ? null : Number(form[name].value));
  const required = (name) => (form[name].value === "" ? app.catalog.defaults[name] : Number(form[name].value));
  return {
    agent: currentAgent().name,
    goal: form.goal.value.trim(),
    steps: [...$("steps").querySelectorAll("textarea")].map((area) => area.value.trim()).filter(Boolean),
    disabled_tools: [...document.querySelectorAll("input[name=tool]:not(:checked)")].map((box) => box.value),
    provider: form.provider.value,
    model: form.model.value.trim(),
    base_url: form.base_url.value.trim(),
    finding_sweeps: required("finding_sweeps"),
    ...(form.provider.value === "openai" && form.api_key.value ? { api_key: form.api_key.value } : {}),
    ...(form.provider.value === "openai" && $("profile-choices").value ? { provider_profile: $("profile-choices").value } : {}),
    ...(form.provider.value === "openai" && form.top_p.value !== "" ? { top_p: Number(form.top_p.value) } : {}),
    retry_guidance: form.retry_guidance.value,
    context_window: required("context_window"),
    max_output_tokens: required("max_output_tokens"),
    temperature: required("temperature"),
    max_attempts: required("max_attempts"),
    whole_model_on_gpu: form.whole_model_on_gpu.checked,
    thinking: form.thinking.checked,
    request_timeout_seconds: Math.round(Number(form.timeout_hours.value || 6) * 3600),
    max_thinking_tokens: limit("max_thinking_tokens"),
    max_minutes: limit("max_minutes"),
    max_turns: limit("max_turns"),
    max_tool_calls_per_turn: limit("max_tool_calls_per_turn"),
    compact_at_percent: required("compact_at_percent"),
  };
}

async function start(event) {
  event.preventDefault();
  if ($("start").disabled) return;
  $("start").disabled = true;
  $("form-error").hidden = true;
  try {
    const problem = updateLimits();
    if (problem) throw new Error(problem);
    const run = await api("/api/runs", readForm());
    $("steps").replaceChildren();
    addStep();
    agentChanged();
    go(`run/${run.id}`);
  } catch (error) {
    $("form-error").textContent = error.message;
    $("form-error").hidden = false;
  } finally {
    $("start").disabled = false;
  }
}

/* ---------- A run: open, stream, close ---------- */

function closeRun() {
  app.source?.close();
  clearTimeout(app.retry);
  Object.assign(app, { source: null, run: null, selected: null, live: null, files: [], filesKey: "", report: null, reportChanged: null, resultKey: null, cmpPin: null });
  app.graphStages?.clear();
  app.tl = { model: [], key: "", search: "", filters: new Set(), rowH: 46, attached: app.tl.attached };
  app.nodes.clear();
  closeDrawer();
  $("tip").hidden = true;
}

async function openRun(id) {
  show("run");
  try {
    app.run = await api(`/api/runs/${id}`);
  } catch (error) {
    show("compose");
    $("form-error").textContent = error.message;
    $("form-error").hidden = false;
    return;
  }
  graph.clear();
  app.loading = true;
  setTab(app.tab, true);
  renderRun();
  connect(id);
}

function connect(id) {
  const source = new EventSource(`/api/runs/${id}/events`);
  app.source = source;
  source.addEventListener("node", (event) => {
    const node = JSON.parse(event.data);
    app.nodes.set(node.id, node);
    graph.upsert(node);
    if (node.id === app.selected) renderDrawer();
    schedule();
  });
  source.addEventListener("live", (event) => {
    app.live = JSON.parse(event.data);
    if (app.live.node === app.selected) renderDrawer();
    schedule();
  });
  source.addEventListener("run", (event) => {
    app.run = JSON.parse(event.data);
    if (app.loading) {
      app.loading = false;
      graph.settle();
    }
    schedule();
    refreshHistory().catch(() => {});
  });
  source.addEventListener("end", () => source.close());
  source.onerror = () => {
    if (source.readyState === EventSource.CLOSED && app.source === source) app.retry = setTimeout(() => connect(id), 3000);
  };
}

function schedule() {
  if (app.scheduled) return;
  app.scheduled = requestAnimationFrame(() => {
    app.scheduled = null;
    if (app.run) renderRun();
  });
}

const firstUrl = (text) => (String(text ?? "").match(/https?:\/\/[^\s"'<>]+/) ?? [""])[0];

/* A distinctive, human-readable label for a run: its target host when there is one, else the first step. */
function runTitle(run) {
  const url = firstUrl(run.spec.goal || run.spec.steps.join(" "));
  if (url) return url.replace(/^https?:\/\//, "").replace(/\/$/, "");
  const first = (run.spec.steps[0] || "").trim();
  return first.length > 52 ? `${first.slice(0, 52)}…` : first || run.id;
}

function runPath() {
  const { run } = app;
  const target = app.report?.target || firstUrl(run.spec.goal || run.spec.steps.join(" "));
  return [target, run.spec.agent].filter(Boolean).join(" · ");
}

/* The model actually running this job, shown live in the run header and the left rail (D). */
function renderRunModel(run) {
  const provider = t(`provider.${run.spec.provider === "openai" ? "openai" : "ollama"}`);
  const label = `${t("run.modelLabel")} ${run.spec.model} · ${provider}`;
  const line = $("run-model");
  line.textContent = label;
  line.hidden = false;
  if (ACTIVE.has(run.status)) $("health").replaceChildren(el("p", { class: "mono" }, run.spec.model), el("p", { class: "hint" }, provider));
}

function summary(node) {
  if (node.type === "tool") {
    const input = parse(node.input) ?? {};
    const text = input.query ?? input.url ?? input.path ?? input.command ?? input.expression ?? input.name ?? input.code ?? "";
    return String(text).split("\n").map((line) => line.trim()).find((line) => line && !/^(import|from) /.test(line)) ?? "";
  }
  if (node.type === "trigger") return node.input;
  if (node.type === "finish" || node.type === "trim") return node.status === "running" ? "" : (parse(node.output)?.answer ?? node.output).split("\n")[0];
  if (node.type === "check") return node.output.split("\n")[0];
  if (node.type === "think") return node.output.replace(/^(Thinking|Says|Decides to use)\n/, "").split("\n")[0];
  return "";
}

/* ---------- Top render dispatch ---------- */

function renderRun() {
  const { run } = app;
  const nodes = nodeList();
  $("run-title").textContent = run.spec.steps[0];
  $("run-title").title = run.spec.steps.join("\n");
  $("run-path").textContent = runPath();
  renderRunModel(run);
  const totals = tokenTotals(nodes);
  $("fig-turns").textContent = thinkNodes(nodes).length;
  $("fig-tools").textContent = toolNodes(nodes).length;
  $("fig-tokens").textContent = compact(totals.total);
  const active = ACTIVE.has(run.status);
  $("status-pill").className = `status-pill s-${run.status}${active ? " live" : ""}`;
  $("status-text").textContent = statusText(run.status);
  $("stop").hidden = !active;
  $("resume").hidden = !RESUMABLE.includes(run.status) || run.status === "done";
  $("revise").hidden = run.status !== "done";
  $("fig-limit-box").hidden = !active;
  if (active && document.activeElement !== $("fig-limit")) $("fig-limit").value = run.spec.max_minutes ?? "";
  $("fig-attempts-box").hidden = !active;
  if (active && document.activeElement !== $("fig-attempts")) $("fig-attempts").value = run.spec.max_attempts ?? "";
  $("composer-bar").hidden = false;
  $("composer-send").textContent = active ? t("composer.send") : t("composer.sendContinue");
  renderClock();
  renderActiveTab();
  if (app.palette.open) renderPalette();
  const done = nodes.filter((node) => node.type === "tool" && node.status !== "running").length;
  const key = `${run.id} ${run.status} ${done}`;
  if (key !== app.filesKey) {
    app.filesKey = key;
    refreshFiles(run.id).catch(() => { app.filesKey = ""; });
  }
}

function renderClock() {
  const { run } = app;
  if (!run) return;
  $("fig-time").textContent = clock(run.started ? (run.ended ?? Date.now() / 1000) - run.started : 0);
  if (ACTIVE.has(run.status) && app.tab === "overview") renderOverview();
}

function renderActiveTab() {
  ({ overview: renderOverview, timeline: renderTimeline, graph: renderGraphTab, results: renderResults, artifacts: renderArtifacts, analytics: renderAnalytics }[app.tab])();
}

function setTab(tab, force) {
  if (!TABS.includes(tab)) tab = "overview";
  if (tab === app.tab && !force) return;
  app.tab = tab;
  localStorage.setItem("qwen-tab", tab);
  for (const name of TABS) {
    $(`tab-${name}`).hidden = name !== tab;
    $(`tabbtn-${name}`).setAttribute("aria-selected", String(name === tab));
  }
  if (app.run) renderActiveTab();
  if (tab === "graph") requestAnimationFrame(() => graph.fit());
}

async function refreshFiles(id) {
  const { files } = await api(`/api/runs/${id}/files`);
  if (app.run?.id !== id) return;
  app.files = files;
  loadReport(id).catch(() => {});
  if (app.tab === "artifacts") renderArtifacts();
}

/* The structured report.json is the source for the Findings panel and the run path target. */
async function loadReport(id) {
  const file = app.files.find((item) => /(^|\/)report\.json$/.test(item.path));
  if (!file) {
    if (app.report) { app.report = null; app.reportChanged = null; schedule(); }
    return;
  }
  if (file.changed === app.reportChanged) return;
  const response = await fetch(fileUrl(file));
  if (!response.ok || app.run?.id !== id) return;
  app.report = parse(await response.text());
  app.reportChanged = file.changed;
  $("run-path").textContent = runPath();
  schedule();
}

/* ========== OVERVIEW ========== */

function statTile(labelKey, value, sub) {
  return el("div", { class: "stat" }, el("dt", {}, t(labelKey)), el("dd", {}, value), sub ? el("span", { class: "stat-sub" }, sub) : null);
}

function renderOverview() {
  const { run } = app;
  const nodes = nodeList();
  const active = ACTIVE.has(run.status);
  const totals = tokenTotals(nodes);
  const tools = toolStats(nodes);
  const speed = avgSpeed(nodes);
  const elapsed = run.started ? (run.ended ?? Date.now() / 1000) - run.started : 0;

  const hero = active ? liveHero(nodes) : outcomeHero(run);
  const summary = el("dl", { class: "statgrid" },
    statTile("ov.status", statusText(run.status), null),
    statTile("ov.duration", human(elapsed), null),
    statTile("run.turns", String(thinkNodes(nodes).length), null),
    statTile("ov.toolCalls", String(tools.total), null),
    statTile("ov.tokens", compact(totals.total), `${compact(totals.prompt)} ${t("an.prompt").toLowerCase()} · ${compact(totals.output)} ${t("an.output").toLowerCase()}`),
    statTile("ov.toolSuccess", tools.rate === null ? "—" : `${tools.rate}%`, tools.done ? `${tools.ok}/${tools.done}` : null),
    statTile("ov.speed", speed === null ? "—" : `${speed}`, speed === null ? null : t("an.unitTps")),
    statTile("an.context", `${memoryNow(nodes)}%`, null),
  );

  $("tab-overview").replaceChildren(
    hero,
    el("section", { class: "card block" },
      el("div", { class: "card-h" }, el("h2", {}, t("ov.summary"))),
      el("div", { class: "block-body" }, summary)),
    toolBreakdownCard(nodes),
    stagesCard(nodes),
    findingsOverview(),
  );
}

/* Which tools the job used, how often, how reliably and how long — grouped live by tool name (G). */
function toolBreakdown(nodes) {
  const groups = new Map();
  for (const node of toolNodes(nodes)) {
    const name = String(factsOf(node).tool ?? node.title ?? "tool");
    const row = groups.get(name) ?? { name, total: 0, ok: 0, failed: 0, running: 0, seconds: 0, done: 0 };
    row.total += 1;
    if (node.status === "running") row.running += 1;
    else {
      row.done += 1;
      row.seconds += durationOf(node);
      if (node.status === "ok") row.ok += 1; else row.failed += 1;
    }
    groups.set(name, row);
  }
  return [...groups.values()].sort((a, b) => b.total - a.total);
}

function toolBreakdownCard(nodes) {
  const rows = toolBreakdown(nodes);
  const body = rows.length
    ? el("table", { class: "tool-table" },
        el("thead", {}, el("tr", {},
          el("th", {}, t("tool.name")), el("th", { class: "num" }, t("tool.calls")),
          el("th", { class: "num" }, t("tool.ok")), el("th", { class: "num" }, t("tool.failed")),
          el("th", { class: "num" }, t("tool.avg")))),
        el("tbody", {}, ...rows.map((row) => el("tr", {},
          el("td", { class: "mono" }, row.name, row.running ? el("span", { class: "run-badge" }, `· ${row.running} ${t("tool.live")}`) : null),
          el("td", { class: "num" }, String(row.total)),
          el("td", { class: "num" }, String(row.ok)),
          el("td", { class: "num" }, row.failed ? el("strong", {}, String(row.failed)) : "0"),
          el("td", { class: "num" }, row.done ? `${(row.seconds / row.done).toFixed(1)}s` : "—")))))
    : el("p", { class: "empty" }, t("tool.none"));
  return el("section", { class: "card block" },
    el("div", { class: "card-h" }, el("h2", {}, t("tool.title"))),
    el("div", { class: "block-body" }, body));
}

function liveHero(nodes) {
  const node = runningNode();
  const lastOk = nodes.filter((n) => n.status === "ok" && n.ended).at(-1);
  const latest = nodes.map((n) => n.ended ?? n.started).reduce((a, b) => Math.max(a, b), 0);
  const live = node && node.status === "running" && app.live?.node === node.id ? app.live : null;
  const outText = live ? tail(live.content || live.thinking || "") : "";
  const budget = app.run.spec.max_minutes != null && app.run.started
    ? Math.max(0, app.run.spec.max_minutes * 60 - (Date.now() / 1000 - app.run.started)) : null;
  const stage = node ? stageOf(node.id) : null;
  const checkpoint = nodes.filter((n) => (n.type === "trim" || n.type === "task") && n.ended).at(-1);

  return el("section", { class: "card hero live" },
    el("div", { class: "hero-top" },
      el("span", { class: "hero-eyebrow" }, el("span", { class: "sdot run" }), t("ov.live")),
      el("span", { class: "hero-turn mono" }, `${t("run.turns")} ${thinkNodes(nodes).length}`)),
    el("div", { class: "hero-op" },
      el("span", { class: "hero-glyph" }, GLYPH[node?.type] ?? "▸"),
      el("div", { class: "hero-op-text" },
        el("h2", {}, node?.title ?? t("now.working")),
        el("p", { class: "hero-sub" }, nowText()))),
    outText ? el("pre", { class: "hero-out mono", dir: "ltr" }, outText) : null,
    el("div", { class: "hero-facts" },
      heroFact("ov.stage", stage ? stage.title : "—"),
      heroFact("ov.onFor", node ? clock((app.run.ended ?? Date.now() / 1000) - node.started) : "—"),
      heroFact("ov.lastOk", lastOk ? lastOk.title : "—"),
      heroFact("ov.checkpoint", checkpoint ? agoText(checkpoint.ended) : "—"),
      heroFact("ov.lastActivity", latest ? agoText(latest) : "—"),
      budget != null ? heroFact("ov.budget", human(budget)) : null),
  );
}

function heroFact(labelKey, value) {
  return el("div", { class: "hfact" }, el("span", { class: "hfact-l" }, t(labelKey)), el("span", { class: "hfact-v" }, value));
}

function nowText() {
  const { run } = app;
  const node = runningNode();
  if (run.status === "queued") return node?.title ?? t("now.waitStart");
  if (run.status !== "running") return `${statusText(run.status)}${run.message ? `. ${run.message.split("\n")[0]}` : ""}`;
  if (!node) return t("now.working");
  if (node.type === "think") {
    const live = app.live?.node === node.id ? app.live : null;
    if (!live) return t("now.reading");
    return live.content ? t("now.writing") : t("now.thinkNext");
  }
  return `${node.title}${summary(node) ? `: ${summary(node)}` : ""}`;
}

function outcomeHero(run) {
  const nodes = nodeList();
  const finish = nodes.findLast((n) => n.type === "finish");
  const bad = run.status === "failed" || run.status === "blocked";
  const message = run.message ? run.message.split("\n")[0] : (finish ? summary(finish) : "");
  return el("section", { class: `card hero done s-${run.status}` },
    el("div", { class: "hero-top" },
      el("span", { class: `hero-eyebrow ${bad ? "bad" : "ok"}` }, el("span", { class: "sdot" }), t("ov.stopReason")),
      el("span", { class: "hero-turn mono" }, agoText(run.ended ?? run.created))),
    el("div", { class: "hero-op" },
      el("span", { class: "hero-glyph" }, GLYPH.finish),
      el("div", { class: "hero-op-text" },
        el("h2", {}, statusText(run.status)),
        message ? el("p", { class: "hero-sub" }, message) : null)),
    RESUMABLE.includes(run.status) ? el("p", { class: "hero-hint" }, t("result.continueHint")) : null,
  );
}

function stagesCard(nodes) {
  const tasks = nodes.filter((node) => node.type === "task");
  const body = tasks.length ? el("div", { class: "stages" }, ...tasks.map((task) => {
    const kids = descendants(task.id);
    const turns = kids.filter((n) => n.type === "think").length;
    const state = task.status === "running" ? "run" : kids.some((n) => n.status === "problem") ? "bad" : "done";
    return el("button", { class: `stage s-${state}`, onclick: () => { setTab("timeline"); app.tl.search = task.title.slice(0, 24); $("tl-search").value = app.tl.search; renderTimeline(); } },
      el("span", { class: "stage-dot" }),
      el("span", { class: "stage-name", title: task.title }, task.title),
      el("span", { class: "stage-n mono" }, t("prog.steps", { n: turns })));
  })) : el("p", { class: "empty" }, t("ov.noStages"));
  const wstg = [...new Set((app.report?.findings ?? []).map((f) => f.wstg).filter(Boolean))];
  return el("section", { class: "card block" },
    el("div", { class: "card-h" }, el("h2", {}, t("ov.stages")), tasks.length ? el("span", { class: "r mono" }, t("prog.steps", { n: tasks.length })) : null),
    el("div", { class: "block-body" }, body,
      wstg.length ? el("div", { class: "cov" }, el("span", { class: "cov-l" }, t("ov.coverage")), ...wstg.map((code) => el("span", { class: "cov-tag mono" }, code))) : null),
  );
}

/* Nodes reachable from a task along the parent chain, up to (not including) the next task. */
function descendants(taskId) {
  const nodes = nodeList();
  const start = nodes.findIndex((n) => n.id === taskId);
  if (start < 0) return [];
  const out = [];
  for (let i = start + 1; i < nodes.length; i++) {
    if (nodes[i].type === "task") break;
    out.push(nodes[i]);
  }
  return out;
}

function findingsOverview() {
  const findings = sortedFindings();
  const box = findings.length
    ? el("div", { class: "finds" }, ...findings.slice(0, 6).map(findingRow))
    : el("p", { class: "empty" }, t("find.none"));
  return el("section", { class: "card block" },
    el("div", { class: "card-h" }, el("h2", {}, t("find.title")), findings.length ? el("span", { class: "r mono" }, t("find.confirmed", { n: findings.length })) : null),
    el("div", { class: "block-body pad0" }, box));
}

function sortedFindings() {
  return [...(app.report?.findings ?? [])].sort((a, b) => (SEV_ORDER[a.severity] ?? 9) - (SEV_ORDER[b.severity] ?? 9));
}

function findingRow(finding) {
  const lang = getLang();
  const title = (finding.title && (finding.title[lang] || finding.title.en)) || finding.id || "";
  const sub = finding.owasp || (finding.impact && (finding.impact[lang] || finding.impact.en)) || "";
  return el("button", { class: "find", onclick: () => openDrawer("finding", finding) },
    el("span", { class: `sev s-${finding.severity}` }, t(`sev.${finding.severity}`)),
    el("div", { class: "ft" }, el("b", { title }, title), sub ? el("small", {}, sub) : null),
    finding.wstg ? el("span", { class: "tag mono" }, finding.wstg) : null);
}

/* ========== TIMELINE ========== */

const FILTERS = ["model", "tool", "check", "retry", "error", "compact", "checkpoint", "slow"];
const filterMatch = {
  model: (e) => e.type === "think",
  tool: (e) => e.type === "tool",
  check: (e) => e.type === "check",
  retry: (e) => e.count > 1,
  error: (e) => e.status === "problem",
  compact: (e) => e.type === "trim",
  checkpoint: (e) => e.type === "task" || e.type === "finish",
  slow: (e) => e.dur >= SLOW_SECONDS,
};

function toEvent(node) {
  return {
    id: node.id, type: node.type, title: node.title, sub: summary(node), status: node.status,
    dur: durationOf(node), tokens: node.type === "think" ? num(factsOf(node).words_read) + num(factsOf(node).words_written) : 0,
    tool: factsOf(node).tool ?? "", started: node.started, count: 1, ids: [node.id],
  };
}

/* Fold consecutive identical operations (same kind, tool and status) into one row with a ×N badge. */
function collapseRepeats(events) {
  const out = [];
  for (const event of events) {
    const prev = out.at(-1);
    const same = prev && prev.type === event.type && prev.status === event.status && prev.tool === event.tool && prev.title === event.title;
    if (same) { prev.count += 1; prev.dur += event.dur; prev.tokens += event.tokens; prev.ids.push(event.id); }
    else out.push({ ...event });
  }
  return out;
}

function buildTimeline() {
  const query = app.tl.search.trim().toLowerCase();
  const active = app.tl.filters;
  // Collapse the whole ordered stream first, then filter, so repeats fold even across filters.
  app.tl.model = collapseRepeats(nodeList().filter((node) => node.type !== "trigger").map(toEvent))
    .filter((event) => !active.size || [...active].some((name) => filterMatch[name](event)))
    .filter((event) => !query || `${event.title} ${event.sub}`.toLowerCase().includes(query));
}

function timelineKey(event) {
  const step = { ArrowDown: 1, ArrowUp: -1, j: 1, k: -1 }[event.key];
  if (!step || !app.tl.model.length) return;
  event.preventDefault();
  const ids = app.tl.model.map((e) => e.ids.at(-1));
  const cur = ids.indexOf(app.selected);
  const next = ids[Math.max(0, Math.min(ids.length - 1, (cur < 0 ? (step > 0 ? -1 : 0) : cur) + step))];
  select(next, false);
  const i = ids.indexOf(next);
  const scroll = $("tl-scroll");
  const top = i * app.tl.rowH;
  if (top < scroll.scrollTop) scroll.scrollTop = top;
  else if (top + app.tl.rowH > scroll.scrollTop + scroll.clientHeight) scroll.scrollTop = top + app.tl.rowH - scroll.clientHeight;
  paintTimeline();
}

function renderTimeline() {
  renderFilters();
  buildTimeline();
  $("tl-count").textContent = t("tl.count", { n: app.tl.model.length });
  const sizer = $("tl-sizer");
  sizer.style.height = `${app.tl.model.length * app.tl.rowH}px`;
  if (!app.tl.model.length) {
    $("tl-rows").replaceChildren(el("p", { class: "empty pad" }, nodeList().length > 1 ? t("tl.empty") : t("tl.none")));
    return;
  }
  if (!app.tl.attached) {
    $("tl-scroll").addEventListener("scroll", paintTimeline, { passive: true });
    app.tl.attached = true;
  }
  paintTimeline();
}

function renderFilters() {
  const box = $("tl-filters");
  if (box.childElementCount) { // only update pressed state
    for (const button of box.children) button.setAttribute("aria-pressed", String(app.tl.filters.has(button.dataset.f)));
    return;
  }
  box.replaceChildren(...FILTERS.map((name) =>
    el("button", {
      class: "chip", "data-f": name, "aria-pressed": "false",
      onclick: () => { app.tl.filters.has(name) ? app.tl.filters.delete(name) : app.tl.filters.add(name); renderTimeline(); },
    }, t(`tl.f.${name}`))));
}

const timelineState = { from: -1, to: -1 };
function paintTimeline() {
  const scroll = $("tl-scroll");
  const { rowH, model } = app.tl;
  const first = Math.max(0, Math.floor(scroll.scrollTop / rowH) - 6);
  const last = Math.min(model.length, Math.ceil((scroll.scrollTop + scroll.clientHeight) / rowH) + 6);
  if (first === timelineState.from && last === timelineState.to && $("tl-rows").childElementCount) return;
  timelineState.from = first; timelineState.to = last;
  const rows = [];
  for (let i = first; i < last; i++) rows.push(timelineRow(model[i], i));
  $("tl-rows").replaceChildren(...rows);
}

function timelineRow(event, index) {
  const anchor = event.ids.at(-1);
  const selected = app.selected && event.ids.includes(app.selected);
  return el("button", {
    class: `tlrow t-${event.type} s-${event.status}${selected ? " sel" : ""}`,
    style: `top:${index * app.tl.rowH}px;height:${app.tl.rowH}px`,
    "data-id": anchor, onclick: () => select(anchor, false),
  },
    el("span", { class: "tl-ix mono" }, String(index + 1)),
    el("span", { class: "tl-ic", "data-k": event.type }, GLYPH[event.type] ?? "•"),
    el("span", { class: "tl-kind mono" }, t(`node.${event.type}`)),
    el("span", { class: "tl-title" }, el("b", {}, event.title),
      event.count > 1 ? el("span", { class: "tl-rep mono" }, t("tl.repeat", { n: event.count })) : null,
      event.sub ? el("small", {}, event.sub) : null),
    el("span", { class: "tl-tok mono" }, event.tokens ? compact(event.tokens) : ""),
    el("span", { class: "tl-dur mono" }, event.dur >= 1 ? human(event.dur) : (event.status === "running" ? "…" : "")),
    el("span", { class: `tl-flag f-${event.status}` }),
  );
}

/* ========== GRAPH ========== */

function renderGraphTab() {
  renderLegend();
  const nodes = nodeList();
  $("jump-active").disabled = !runningNode();
  $("jump-error").disabled = !nodes.some((n) => n.status === "problem");
  $("fit-sel").disabled = !app.selected;
  const tasks = nodes.filter((n) => n.type === "task");
  app.graphStages ??= new Set();
  const stageState = (task, kids) => (task.status === "running" ? "run" : kids.some((n) => n.status === "problem") ? "bad" : "done");
  const rail = tasks.length ? [el("span", { class: "stage-rail-h mono" }, t("graph.stages"))] : [];
  tasks.forEach((task, i) => {
    const kids = descendants(task.id);
    const open = app.graphStages.has(task.id);
    rail.push(el("div", { class: `stage-grp${open ? " open" : ""}` },
      el("div", { class: `stage-chip s-${stageState(task, kids)}` },
        el("button", {
          class: "sc-caret", "aria-expanded": String(open), "aria-label": t(open ? "nav.collapse" : "nav.expand"),
          onclick: () => { open ? app.graphStages.delete(task.id) : app.graphStages.add(task.id); renderGraphTab(); },
        }, open ? "▾" : "▸"),
        el("button", { class: "sc-main", title: task.title, onclick: () => { select(task.id, true); graph.fitNodes([task.id, ...kids.map((k) => k.id)]); } },
          el("span", { class: "sc-n mono" }, String(i + 1)), el("span", { class: "sc-t" }, task.title),
          el("span", { class: "sc-count mono" }, `${kids.length} ${t(kids.length === 1 ? "graph.turn" : "graph.turns")}`))),
      open ? el("ul", { class: "stage-ops" }, ...kids.map((k) =>
        el("li", {}, el("button", { class: `stage-op f-${k.status}${k.id === app.selected ? " sel" : ""}`, onclick: () => select(k.id, true) },
          el("span", { class: "op-g" }, GLYPH[k.type] ?? "•"), el("span", { class: "op-t" }, k.title))))) : null));
  });
  $("stage-rail").replaceChildren(...rail);
}

function stageOf(id) {
  const nodes = nodeList();
  const idx = nodes.findIndex((n) => n.id === id);
  for (let i = idx; i >= 0; i--) if (nodes[i]?.type === "task") return nodes[i];
  return null;
}

function renderLegend() {
  $("legend").replaceChildren(...LEGEND_TYPES.map((type) =>
    el("li", {}, el("span", { class: "lgg", "data-k": type }, GLYPH[type]), el("span", { class: "lgk mono" }, t(`node.${type}`)))));
}

function jumpTo(predicate) {
  const match = nodeList().find(predicate) ?? nodeList().findLast(predicate);
  if (match) select(match.id, true);
}

function graphFind(query) {
  const text = query.trim().toLowerCase();
  if (!text) return;
  const match = nodeList().find((n) => `${n.title} ${summary(n)}`.toLowerCase().includes(text));
  if (match) select(match.id, true);
}

function showTip(node, point) {
  const tip = $("tip");
  tip.hidden = !node;
  if (!node) return;
  tip.replaceChildren(el("strong", {}, node.title), el("p", {}, summary(node).slice(0, 140)));
  const box = $("graph").getBoundingClientRect();
  tip.style.left = `${Math.min(point.x + 14, box.width - tip.offsetWidth - 8)}px`;
  tip.style.top = `${Math.min(point.y + 14, box.height - tip.offsetHeight - 8)}px`;
}

/* ========== RESULTS ========== */

function renderResults() {
  renderReportSlot();
  renderFindingsList();
}

function renderFindingsList() {
  const findings = sortedFindings();
  $("findings-count").textContent = findings.length ? t("find.confirmed", { n: findings.length }) : "";
  $("finds").replaceChildren(findings.length
    ? el("div", {}, ...findings.map(findingRow))
    : el("p", { class: "empty" }, t("find.none")));
}

function renderOneResult(result) {
  const extra = Object.entries(result).filter(([name]) => !KNOWN_RESULT.has(name));
  const shown = [...extra, ["confidence", result.confidence === undefined ? undefined : `${Math.round(result.confidence * 100)}%`]].filter(([, value]) => value !== undefined);
  const list = (title, items) => (items?.length ? [el("h3", {}, title), el("ul", { class: "list" }, ...items.map((item) => el("li", {}, item)))] : []);
  const sources = (result.sources ?? []).map((source) => (/^https?:\/\/\S+$/.test(source) ? link(source, source) : source));
  return [
    el("dl", { class: "numbers" }, ...shown.map(([name, value]) => el("div", {}, el("dt", {}, name.replaceAll("_", " ")), el("dd", {}, String(value))))),
    markdown(result.answer ?? JSON.stringify(result, null, 2)),
    ...list(t("result.risks"), result.risks), ...list(t("result.uncertain"), result.open_questions), ...list(t("result.sources"), sources),
  ];
}

async function downloadReport(lang, button, note) {
  const buttons = [...button.parentElement.querySelectorAll("button")];
  buttons.forEach((other) => (other.disabled = true));
  note.classList.remove("bad");
  note.textContent = t("report.building");
  try {
    const response = await fetch(`/api/runs/${app.run.id}/report?lang=${lang}`);
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      throw new Error(error.error || response.statusText);
    }
    const url = URL.createObjectURL(await response.blob());
    const anchor = el("a", { href: url, download: `pentest-report-${app.run.id}-${lang}.pdf` });
    document.body.append(anchor);
    anchor.click();
    anchor.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
    note.textContent = "";
  } catch (error) {
    note.textContent = t("report.failed") + error.message;
    note.classList.add("bad");
  } finally {
    buttons.forEach((other) => (other.disabled = false));
  }
}

function reportBar(run) {
  const ready = run.results.length > 0 || app.files.some((file) => /(^|\/)report\.json$/.test(file.path));
  if (!ready) return null;
  const note = el("p", { class: "hint report-note", role: "status" });
  const make = (lang, labelKey, cls) =>
    el("button", { type: "button", class: cls, onclick: (event) => downloadReport(lang, event.currentTarget, note) }, t(labelKey));
  return el("div", { class: "report-bar" },
    el("div", { class: "report-head" },
      el("strong", {}, t("report.title")),
      el("span", { class: "hintdot", tabindex: "0", role: "note", title: t("report.hint"), "aria-label": t("report.hint") }, "i")),
    el("div", { class: "report-actions" }, make("en", "report.en", "primary"), make("ar", "report.ar", "quiet")),
    note);
}

function renderReportSlot() {
  const { run, files } = app;
  const key = JSON.stringify([run.id, run.status, run.message, run.results, files, getLang()]);
  if (key === app.resultKey && $("report-slot").childElementCount) return;
  app.resultKey = key;
  const charts = files.filter((file) => file.chart && !/(^|\/)shots?\//.test(file.path));
  const steps = run.results.flatMap((result, index) => [
    ...(run.spec.steps.length > 1 ? [el("h2", { class: "step-title" }, t("result.step", { n: index + 1 })), el("p", { class: "step-task", title: run.spec.steps[index] }, run.spec.steps[index])] : []),
    ...renderOneResult(result),
  ]);
  const children = [
    reportBar(run),
    run.status !== "done" && run.message ? el("p", { class: "notice" }, run.message) : null,
    RESUMABLE.includes(run.status) ? el("label", { class: "answer" }, run.status === "blocked" ? t("result.yourAnswer") : t("result.optional"),
      el("textarea", { id: "answer", name: "answer", rows: 3 }), el("span", { class: "hint" }, t("result.continueHint"))) : null,
    !run.results.length && ACTIVE.has(run.status) ? el("p", { class: "hint" }, t("result.waiting")) : null,
    ...charts.map((file) => el("a", { class: "chart", href: fileUrl(file), target: "_blank" }, el("img", { src: fileUrl(file), alt: file.path.split("/").at(-1) }))),
    ...steps,
  ].filter(Boolean);
  $("report-slot").replaceChildren(...children);
  $("report-card").hidden = children.length === 0;
}

/* ========== ARTIFACTS ========== */

const ext = (path) => (path.split(".").pop() || "").toLowerCase().slice(0, 4);
function evidenceDesc(path) {
  if (/(^|\/)shots?\//.test(path)) return "screenshot";
  if (/(^|\/)pocs?\//.test(path)) return "proof-of-concept";
  if (/(^|\/)recon\//.test(path)) return "recon output";
  if (/report\.json$/.test(path)) return "structured report";
  return "";
}

function renderArtifacts() {
  const files = (app.files ?? []).filter((file) => !file.path.endsWith("/")).sort((a, b) => a.path.localeCompare(b.path));
  const box = $("evidence");
  if (!files.length) {
    box.replaceChildren(el("p", { class: "empty" }, t("ev.none")));
    $("art-preview").replaceChildren(el("p", { class: "empty" }, t("art.preview")));
    return;
  }
  box.replaceChildren(...files.map((file) => {
    const name = file.path.replace(/^\/work\//, "");
    const desc = evidenceDesc(file.path);
    const selected = app.previewPath === file.path;
    return el("button", { class: `find filebtn${selected ? " sel" : ""}`, onclick: () => previewFile(file) },
      el("span", { class: "sev ext mono" }, ext(file.path)),
      el("div", { class: "ft" }, el("b", { title: name }, name), desc ? el("small", {}, desc) : null),
      el("span", { class: "tag mono" }, size(file.size)));
  }));
  if (!app.files.some((f) => f.path === app.previewPath)) {
    app.previewPath = null;
    $("art-preview").replaceChildren(el("p", { class: "empty" }, t("art.preview")));
  }
}

async function previewFile(file) {
  app.previewPath = file.path;
  renderArtifacts();
  const pane = $("art-preview");
  const name = file.path.replace(/^\/work\//, "");
  const openLink = el("a", { class: "art-open mono", href: fileUrl(file), target: "_blank", rel: "noopener" }, t("art.open"), " ↗");
  const head = el("div", { class: "art-head" }, el("b", { title: name }, name), el("span", { class: "mono dim" }, size(file.size)), openLink);
  if (file.chart) {
    pane.replaceChildren(head, el("div", { class: "art-img" }, el("img", { src: fileUrl(file), alt: name })));
    return;
  }
  pane.replaceChildren(head, el("p", { class: "hint" }, "…"));
  try {
    const response = await fetch(fileUrl(file));
    const text = (await response.text()).slice(0, 200000);
    if (app.previewPath !== file.path) return;
    const body = /\.(md|markdown)$/i.test(file.path) ? markdown(text)
      : /\.json$/i.test(file.path) ? el("pre", { class: "mono", dir: "ltr" }, (() => { const v = parse(text); return v ? JSON.stringify(v, null, 2) : text; })())
      : el("pre", { class: "mono", dir: "ltr" }, text);
    pane.replaceChildren(head, body);
  } catch {
    pane.replaceChildren(head, el("p", { class: "bad" }, t("err.notAnswering")));
  }
}

/* ========== ANALYTICS ========== */

const SVG_NS = "http://www.w3.org/2000/svg";
function svgEl(name, attrs) {
  const node = document.createElementNS(SVG_NS, name);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  return node;
}

const CHART_W = 300, CHART_H = 96, CHART_PAD = 6;
function chartFrame() {
  const svg = svgEl("svg", { class: "chart2", viewBox: `0 0 ${CHART_W} ${CHART_H}`, preserveAspectRatio: "none", role: "img" });
  for (let i = 1; i <= 2; i++) {
    const y = CHART_PAD + (i / 3) * (CHART_H - 2 * CHART_PAD);
    svg.append(svgEl("line", { x1: 0, y1: y.toFixed(1), x2: CHART_W, y2: y.toFixed(1), class: "grid" }));
  }
  return svg;
}
function points(values, max) {
  const span = max || Math.max(1, ...values);
  const step = values.length > 1 ? CHART_W / (values.length - 1) : CHART_W;
  return values.map((value, i) => [i * step, CHART_H - CHART_PAD - (value / span) * (CHART_H - 2 * CHART_PAD)]);
}
function lineChart(values, stroke, max) {
  const svg = chartFrame();
  if (values.length >= 2) {
    const pts = points(values, max);
    const d = pts.map((p, i) => `${i ? "L" : "M"}${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join(" ");
    const area = `${d} L${CHART_W} ${CHART_H} L0 ${CHART_H} Z`;
    svg.append(svgEl("path", { d: area, class: "area", fill: stroke }));
    svg.append(svgEl("path", { d, class: "line", stroke, "vector-effect": "non-scaling-stroke" }));
  }
  return svg;
}
function barChart(values, fill, max) {
  const svg = chartFrame();
  if (values.length) {
    const span = max || Math.max(1, ...values);
    const bw = CHART_W / values.length;
    values.forEach((value, i) => {
      const h = (value / span) * (CHART_H - 2 * CHART_PAD);
      svg.append(svgEl("rect", { x: (i * bw + bw * 0.12).toFixed(1), y: (CHART_H - CHART_PAD - h).toFixed(1), width: (bw * 0.76).toFixed(1), height: Math.max(0.5, h).toFixed(1), fill, rx: 1 }));
    });
  }
  return svg;
}

function metricCard(titleKey, chart, captionNodes) {
  return el("section", { class: "metric" },
    el("div", { class: "metric-h" }, el("h3", {}, t(titleKey)), el("div", { class: "metric-cap mono" }, ...captionNodes)),
    el("div", { class: "metric-plot" }, chart));
}
const capStat = (labelKey, value) => el("span", {}, el("i", {}, t(labelKey)), " ", value);

function renderAnalytics() {
  const pane = $("tab-analytics");
  const think = thinkNodes(nodeList());
  if (think.length < 2) {
    pane.replaceChildren(el("p", { class: "empty pad" }, t("an.none")));
    return;
  }
  const outTok = think.map((n) => num(factsOf(n).words_written));
  const inTok = think.map((n) => num(factsOf(n).words_read));
  const speeds = think.map((n) => num(factsOf(n).speed));
  const mem = think.map((n) => num(factsOf(n).memory_used));
  const cum = [];
  outTok.forEach((_, i) => cum.push((cum[i - 1] ?? 0) + outTok[i] + inTok[i]));
  const peak = (arr) => Math.max(0, ...arr);
  const avg = (arr) => { const v = arr.filter((x) => x > 0); return v.length ? Math.round(v.reduce((a, b) => a + b, 0) / v.length) : 0; };

  const modelTime = think.reduce((s, n) => s + durationOf(n), 0);
  const toolTime = toolNodes(nodeList()).reduce((s, n) => s + durationOf(n), 0);
  const otherTime = nodeList().filter((n) => !["think", "tool"].includes(n.type)).reduce((s, n) => s + durationOf(n), 0);

  const gpu = think.map((n) => num(factsOf(n).gpu_percent));
  const vramPct = think.map((n) => { const f = factsOf(n); return f.vram_total_mb ? Math.round((100 * num(f.vram_used_mb)) / num(f.vram_total_mb)) : 0; });
  const hasGpu = gpu.some((x) => x > 0) || vramPct.some((x) => x > 0);

  pane.replaceChildren(
    el("div", { class: "metrics" },
      metricCard("an.tokensPerTurn", barChart(outTok, color("model")), [capStat("an.peak", `${compact(peak(outTok))} ${t("an.unitTok")}`), capStat("an.avg", `${compact(avg(outTok))}`)]),
      metricCard("an.cumTokens", lineChart(cum, color("run"), peak(cum)), [capStat("an.latest", compact(cum.at(-1)))]),
      metricCard("an.speed", lineChart(speeds, color("ok"), peak(speeds)), [capStat("an.peak", `${peak(speeds)}`), capStat("an.avg", `${avg(speeds)} ${t("an.unitTps")}`)]),
      metricCard("an.context", lineChart(mem, color("warn"), 100), [capStat("an.peak", `${Math.round(peak(mem))}%`), capStat("an.latest", `${Math.round(mem.at(-1))}%`)]),
      hasGpu
        ? metricCard("an.gpuChart", lineChart(gpu, color("bad"), 100), [capStat("an.peak", `${peak(gpu)}%`), capStat("an.latest", `${gpu.at(-1)}%`)])
        : metricCard("an.gpuChart", el("p", { class: "chart-empty" }, t("an.gpuNone")), []),
      hasGpu
        ? metricCard("an.vramChart", lineChart(vramPct, color("model"), 100), [capStat("an.peak", `${peak(vramPct)}%`), capStat("an.latest", `${vramPct.at(-1)}%`)])
        : null,
    ),
    timeSplitCard(modelTime, toolTime, otherTime),
    observabilityCard(),
    contextCompositionCard(),
  );
}

/* Every observability metric the brief lists: those the chat stream records, and those it does not. */
/* Average a per-turn fact across the thinking turns that actually recorded it, else null. */
function avgFact(nodes, key) {
  const values = thinkNodes(nodes).map((node) => num(factsOf(node)[key])).filter((value) => value > 0);
  return values.length ? values.reduce((a, b) => a + b, 0) / values.length : null;
}

/* The most recent recorded value of a fact, else null. */
function latestFact(nodes, key) {
  for (const node of [...thinkNodes(nodes)].reverse()) {
    const value = factsOf(node)[key];
    if (value !== undefined && value !== null) return num(value);
  }
  return null;
}

function observabilityCard() {
  const nodes = nodeList();
  const totals = tokenTotals(nodes);
  const speed = avgSpeed(nodes);
  const compactions = nodes.filter((node) => node.type === "trim").length;
  const cached = thinkNodes(nodes).reduce((sum, node) => sum + num(factsOf(node).cached), 0);
  const ttft = avgFact(nodes, "ttft");
  const promptTime = avgFact(nodes, "prompt_secs");
  const gpu = latestFact(nodes, "gpu_percent");
  const vramUsed = latestFact(nodes, "vram_used_mb");
  const vramTotal = latestFact(nodes, "vram_total_mb");
  const thinkTok = thinkNodes(nodes).reduce((sum, node) => sum + num(factsOf(node).think_tokens), 0);
  const secs = (value) => (value === null ? null : `${value.toFixed(2)} s`);
  const rows = [
    ["an.m.promptTok", compact(totals.prompt)],
    ["an.m.genTok", compact(totals.output)],
    ["an.m.cached", compact(cached)],
    ["an.m.thinkTok", thinkTok ? `≈ ${compact(thinkTok)}` : null],
    ["an.m.tps", speed === null ? null : String(speed)],
    ["an.m.ctxUtil", `${memoryNow(nodes)}%`],
    ["an.m.compactions", String(compactions)],
    ["an.m.ttft", secs(ttft)],
    ["an.m.promptTime", secs(promptTime)],
    ["an.m.gpu", gpu === null ? null : `${gpu}%`],
    ["an.m.vram", vramUsed === null || !vramTotal ? null : `${(vramUsed / 1024).toFixed(1)} / ${(vramTotal / 1024).toFixed(0)} GB`],
    ["an.m.kv", null],
  ];
  return el("section", { class: "card block" },
    el("div", { class: "card-h" }, el("h2", {}, t("an.obs"))),
    el("div", { class: "block-body" },
      el("dl", { class: "obsgrid" }, ...rows.map(([key, value]) =>
        el("div", { class: value === null ? "obs na" : "obs" },
          el("dt", {}, t(key)), el("dd", { class: "mono" }, value ?? t("an.notRecorded"))))),
      el("p", { class: "hint micro" }, t("an.obsNote"))));
}

function timeSplitCard(model, tool, other) {
  const total = model + tool + other || 1;
  const parts = [["an.modelTime", model, color("model")], ["an.toolTime", tool, color("soft")], ["an.otherTime", other, color("dim")]];
  const bar = el("div", { class: "splitbar" }, ...parts.map(([, value, c]) => el("span", { style: `flex:${value || 0.0001};background:${c}` })));
  const legend = el("div", { class: "splitleg" }, ...parts.map(([labelKey, value, c]) =>
    el("span", {}, el("i", { class: "swatch", style: `background:${c}` }), t(labelKey),
      el("b", { class: "mono" }, ` ${human(value)} · ${Math.round((100 * value) / total)}%`))));
  return el("section", { class: "card block" },
    el("div", { class: "card-h" }, el("h2", {}, t("an.split"))),
    el("div", { class: "block-body" }, bar, legend));
}

function contextCompositionCard() {
  const node = app.nodes.get(app.selected);
  const body = node && node.type === "think" && factsOf(node).words_read !== undefined ? contextComposition(node)
    : node && node.type === "trim" ? compactionView(node)
    : el("p", { class: "empty" }, t("an.selectTurn"));
  return el("section", { class: "card block" },
    el("div", { class: "card-h" }, el("h2", {}, t("an.contextTitle"))),
    el("div", { class: "block-body" }, body, el("p", { class: "hint micro" }, t("an.contextNote"))));
}

/* A compaction's effect: context fill of the thinking turns just before and just after it. */
function compactionView(trim) {
  const nodes = nodeList();
  const idx = nodes.findIndex((node) => node.id === trim.id);
  const has = (node) => node.type === "think" && factsOf(node).memory_used !== undefined;
  const before = [...nodes.slice(0, idx)].reverse().find(has);
  const after = nodes.slice(idx + 1).find(has);
  const pct = (node) => (node ? Math.round(num(factsOf(node).memory_used)) : null);
  const col = (labelKey, value) => el("div", { class: "ba-col" },
    el("span", { class: "ba-l" }, t(labelKey)), el("span", { class: "ba-v mono" }, value === null ? "—" : `${value}%`),
    el("div", { class: "ba-bar" }, el("i", { style: `width:${value ?? 0}%` })));
  return el("div", { class: "ba" }, col("an.beforeCompact", pct(before)), el("span", { class: "ba-arrow" }, "→"), col("an.afterCompact", pct(after)));
}

function contextComposition(node) {
  const window = num(app.run.spec.context_window) || 1;
  const prompt = num(factsOf(node).words_read);
  const output = num(factsOf(node).words_written);
  const cached = Math.min(prompt, num(factsOf(node).cached));
  const fresh = prompt - cached;
  const free = Math.max(0, window - prompt - output);
  const parts = [["an.cached", cached, color("ok")], ["an.fresh", fresh, color("run")], ["an.output", output, color("model")], ["an.free", free, color("line-strong")]];
  const bar = el("div", { class: "splitbar tall" }, ...parts.map(([, value, c]) => el("span", { style: `flex:${value || 0.0001};background:${c}` })));
  const rows = el("dl", { class: "ctx-rows" }, ...parts.map(([labelKey, value, c]) =>
    el("div", {}, el("dt", {}, el("i", { class: "swatch", style: `background:${c}` }), t(labelKey)),
      el("dd", { class: "mono" }, `${compact(value)} · ${Math.round((100 * value) / window)}%`))));
  const dup = duplicateContext(node.input);
  return el("div", {},
    el("p", { class: "ctx-turn mono" }, node.title, " · ", `${compact(window)} ${t("an.unitTok")} window`), bar, rows,
    componentBreakdown(node),
    dup.lines ? el("p", { class: "ctx-dup" }, el("i", { class: "swatch", style: `background:${color("warn")}` }),
      t("an.dupFound").replace("{lines}", dup.lines).replace("{tok}", compact(dup.tokens))) : null,
    node.input.trim() ? el("details", { class: "req" }, el("summary", {}, t("an.requestTitle")), el("pre", { class: "mono", dir: "ltr" }, tail(redactSecrets(node.input)))) : null,
    comparePanel(node));
}

/* Where the model's input for this turn came from (estimated from text length; skills fold into the system prompt). */
function componentBreakdown(node) {
  const facts = factsOf(node);
  const parts = [
    ["an.c.system", num(facts.ctx_system), color("model")],
    ["an.c.tools", num(facts.ctx_tools), color("run")],
    ["an.c.history", num(facts.ctx_history), color("ok")],
    ["an.c.results", num(facts.ctx_results), color("warn")],
    ["an.c.instruction", num(facts.ctx_instruction), color("bad")],
  ];
  const sum = parts.reduce((total, [, value]) => total + value, 0);
  if (!sum) return null;
  const bar = el("div", { class: "splitbar tall" }, ...parts.map(([, value, c]) => el("span", { style: `flex:${value || 0.0001};background:${c}` })));
  const list = el("dl", { class: "ctx-rows" }, ...parts.map(([key, value, c]) =>
    el("div", {}, el("dt", {}, el("i", { class: "swatch", style: `background:${c}` }), t(key)),
      el("dd", { class: "mono" }, `${compact(value)} · ${Math.round((100 * value) / sum)}%`))));
  return el("div", { class: "ctx-comp" },
    el("h4", {}, t("an.compTitle")), bar, list, el("p", { class: "hint micro" }, t("an.compNote")));
}

/* Count repeated non-trivial lines in a turn's context — an estimate of wasted window. */
function duplicateContext(text) {
  const seen = new Map();
  let lines = 0;
  let chars = 0;
  for (const raw of text.split("\n")) {
    const line = raw.trim();
    if (line.length < 12) continue;
    const count = (seen.get(line) ?? 0) + 1;
    seen.set(line, count);
    if (count > 1) { lines += 1; chars += line.length; }
  }
  return { lines, tokens: Math.round(chars / 4) };
}

/* Compare the context of two thinking turns: a cheap line-set diff of what each was sent. */
function diffLines(aText, bText) {
  const a = new Set(aText.split("\n").map((line) => line.trim()).filter(Boolean));
  const bLines = bText.split("\n").map((line) => line.trim()).filter(Boolean);
  const b = new Set(bLines);
  return { added: bLines.filter((line) => !a.has(line)), removed: [...a].filter((line) => !b.has(line)) };
}

function comparePanel(node) {
  const pinned = app.cmpPin ? app.nodes.get(app.cmpPin) : null;
  const toggle = el("button", { class: "quiet sm", onclick: () => { app.cmpPin = app.cmpPin === node.id ? null : node.id; renderAnalytics(); } },
    t(app.cmpPin === node.id ? "an.unpinTurn" : "an.pinTurn"));
  if (!pinned || pinned.id === node.id) {
    return el("div", { class: "cmp" }, toggle, app.cmpPin === node.id ? el("p", { class: "hint micro" }, t("an.pickSecond")) : null);
  }
  const { added, removed } = diffLines(pinned.input || "", node.input || "");
  const block = (cls, labelKey, items) => (items.length ? el("div", { class: `diff ${cls}` },
    el("h4", {}, t(labelKey), el("span", { class: "mono" }, ` ${items.length}`)),
    el("ul", {}, ...items.slice(0, 40).map((line) => el("li", { dir: "ltr" }, line.slice(0, 220))))) : null);
  return el("div", { class: "cmp" }, toggle,
    el("p", { class: "cmp-h mono" }, t("an.comparing"), ": ", pinned.title, " → ", node.title),
    added.length || removed.length ? el("div", { class: "diffs" }, block("add", "an.added", added), block("rem", "an.removed", removed)) : el("p", { class: "hint" }, t("an.noDiff")));
}

/* ========== INSPECTOR DRAWER ========== */

function select(id, center) {
  app.selected = id;
  graph.select(id, center);
  if (id) openDrawer("node", app.nodes.get(id));
  else closeDrawer();
  if (app.tab === "analytics") renderAnalytics();
  if (app.tab === "timeline") paintTimelineSelection();
  if (app.tab === "graph") renderGraphTab();
}

function paintTimelineSelection() {
  for (const row of $("tl-rows").children) {
    if (row.dataset) row.classList.toggle("sel", row.dataset.id === app.selected);
  }
}

function openDrawer(kind, item) {
  app.drawer.kind = kind;
  app.drawer.item = item;
  const drawer = $("inspector-drawer");
  drawer.hidden = false;
  requestAnimationFrame(() => drawer.classList.add("open"));
  renderDrawer();
}

function closeDrawer() {
  const drawer = $("inspector-drawer");
  drawer.classList.remove("open", "full");
  drawer.hidden = true;
  app.drawer.full = false;
  app.drawer.kind = null;
  app.drawer.item = null;
}

function renderDrawer() {
  if ($("inspector-drawer").hidden) return;
  const kind = app.drawer.kind;
  $("drawer-kind").textContent = kind === "node" ? t(`node.${app.drawer.item?.type ?? "task"}`) : kind === "finding" ? t("find.title") : t("tab.details");
  if (kind === "finding") renderFindingDetail(app.drawer.item);
  else renderNodeDetail();
}

function renderFindingDetail(finding) {
  const lang = getLang();
  const pane = $("inspector");
  const field = (value) => (value && typeof value === "object" ? value[lang] || value.en : value) || "";
  pane.replaceChildren(
    el("h2", {}, field(finding.title) || finding.id || ""),
    el("p", { class: "meta" }, [finding.severity ? t(`sev.${finding.severity}`) : "", finding.owasp, finding.wstg].filter(Boolean).join(" · ")),
    field(finding.impact) ? el("div", {}, el("h3", {}, t("result.risks")), el("p", {}, field(finding.impact))) : null,
    field(finding.remediation) ? el("div", {}, el("h3", {}, "Fix"), el("div", { class: "rich" }, markdown(field(finding.remediation)))) : null,
    finding.evidence ? el("div", {}, el("h3", {}, t("ev.title")), el("pre", { class: "mono", dir: "ltr" }, String(field(finding.evidence) || finding.evidence))) : null,
  );
}

function argumentBlocks(text) {
  const value = parse(text);
  if (value === null || typeof value !== "object" || Array.isArray(value)) return [el("pre", {}, text)];
  const names = { code: "Code it wrote", command: "Command", query: "Searched for", url: "Address", path: "File", content: "Text", answer: "Answer" };
  const entries = Object.entries(value);
  if (!entries.length) return [el("p", { class: "hint" }, "Nothing needed.")];
  return entries.flatMap(([name, item]) => [
    el("p", { class: "meta" }, names[name] ?? name.replaceAll("_", " ")),
    el("pre", {}, typeof item === "string" ? item : JSON.stringify(item, null, 2)),
  ]);
}

/* Mask anything that looks like a credential before a request is shown. */
function redactSecrets(text) {
  const hidden = "••••redacted••••";
  return String(text ?? "")
    .replace(/\b(sk|pk|ghp|ghs|xox[baprs])[-_][A-Za-z0-9]{10,}/g, hidden)
    .replace(/\bBearer\s+[A-Za-z0-9._-]{8,}/gi, `Bearer ${hidden}`)
    .replace(/\b(api[_-]?key|token|secret|password|passwd|authorization)(["']?\s*[:=]\s*["']?)([^\s"']{6,})/gi, (_m, key, sep) => `${key}${sep}${hidden}`);
}

/* Inspector for a stage (task node): aggregated execution statistics + its operations. */
function renderStageDetail(node) {
  const pane = $("inspector");
  const kids = descendants(node.id);
  const thinks = kids.filter((n) => n.type === "think");
  const tools = kids.filter((n) => n.type === "tool");
  const errors = kids.filter((n) => n.status === "problem");
  const dur = [node, ...kids].reduce((sum, n) => sum + durationOf(n), 0);
  const tokens = thinks.reduce((sum, n) => sum + num(factsOf(n).words_read) + num(factsOf(n).words_written), 0);
  const stats = [["st.turns", String(thinks.length)], ["st.tools", String(tools.length)], ["st.errors", String(errors.length)], ["st.duration", clock(dur)], ["st.tokens", compact(tokens)]];
  pane.replaceChildren(
    el("h2", {}, node.title), el("p", { class: "meta" }, t("st.stage")),
    el("dl", { class: "stage-stats" }, ...stats.map(([key, value]) => el("div", {}, el("dt", {}, t(key)), el("dd", { class: "mono" }, value)))),
    kids.length ? el("div", {}, el("h3", {}, t("st.operations")),
      el("ul", { class: "stage-ops" }, ...kids.map((n) => el("li", {}, el("button", { class: `stage-op f-${n.status}`, onclick: () => select(n.id, true) },
        el("span", { class: "op-g" }, GLYPH[n.type] ?? "•"), el("span", { class: "op-t" }, n.title)))))) : null,
  );
  pane.dataset.node = node.id;
}

/* Inspector for a checkpoint (compaction node): what durable state was saved, and when. */
function renderCheckpointDetail(node) {
  const pane = $("inspector");
  pane.replaceChildren(
    el("h2", {}, node.title),
    el("p", { class: "meta" }, `${t("cp.saved")} · ${new Date(node.started * 1000).toLocaleString()}`),
    el("p", { class: "explain" }, t("cp.note")),
    el("h3", {}, t("cp.state")),
    el("pre", {}, node.output.trim() || t("detail.nothing")),
  );
  pane.dataset.node = node.id;
}

function renderNodeDetail() {
  const pane = $("inspector");
  const node = app.nodes.get(app.selected);
  if (!node) {
    pane.replaceChildren(el("p", { class: "hint" }, t("detail.choose")));
    return;
  }
  if (node.type === "task") { renderStageDetail(node); return; }
  if (node.type === "trim") { renderCheckpointDetail(node); return; }
  const kept = pane.dataset.node === node.id ? [...pane.querySelectorAll("pre")].map((pre) => [pre.scrollTop, pre.scrollHeight - pre.scrollTop - pre.clientHeight < 30]) : [];
  const live = node.status === "running" && app.live?.node === node.id ? app.live : null;
  const { facts } = node;
  const meta = [
    { running: t("detail.running"), ok: "", problem: t("detail.problem"), stopped: t("detail.stopped") }[node.status],
    new Date(node.started * 1000).toLocaleTimeString(),
    node.ended && node.ended - node.started >= 1 ? t("detail.took", { time: clock(node.ended - node.started) }) : "",
    facts.words_written ? `read ${facts.words_read.toLocaleString()} and wrote ${facts.words_written.toLocaleString()} tokens at ${facts.speed}/s` : "",
  ].filter(Boolean).join(", ");
  const output = live ? [live.thinking && `${t("live.thinking")}\n${tail(live.thinking)}`, live.content && `${t("live.says")}\n${tail(live.content)}`].filter(Boolean).join("\n\n") : node.output;
  const result = node.type === "finish" || node.type === "check" ? null : output;
  const file = node.type === "tool" ? app.files.find((item) => item.chart && node.output.includes(item.path)) : null;
  const inputTitle = { trigger: t("in.trigger"), task: t("in.task"), think: t("in.think"), check: t("in.check") }[node.type] ?? t("in.default");
  const outputTitle = { trigger: t("out.trigger"), think: t("out.think"), check: t("out.check") }[node.type] ?? t("out.default");
  const safeInput = redactSecrets(node.input);
  const input = safeInput.trim() ? [
    el("h3", {}, inputTitle),
    ...(node.type === "tool" || node.type === "check" ? argumentBlocks(safeInput) : [el("pre", {}, safeInput)]),
    safeInput !== node.input ? el("p", { class: "hint micro" }, t("detail.redacted")) : null,
  ].filter(Boolean) : [];
  const outcome = [
    el("h3", {}, outputTitle),
    file ? el("a", { class: "chart", href: fileUrl(file), target: "_blank" }, el("img", { src: fileUrl(file), alt: "Chart made in this step" })) : null,
    output.trim() ? el("pre", {}, result ?? output) : el("p", { class: "hint" }, node.status === "running" ? t("detail.waiting") : t("detail.nothing")),
  ];
  pane.replaceChildren(
    el("h2", {}, node.title), el("p", { class: "meta" }, meta), el("p", { class: "explain" }, t(`explain.${node.type}`)),
    ...(node.type === "think" ? [...outcome.filter(Boolean), ...input] : [...input, ...outcome.filter(Boolean)]),
  );
  pane.dataset.node = node.id;
  [...pane.querySelectorAll("pre")].forEach((pre, index) => {
    if (kept[index]) pre.scrollTop = kept[index][1] && live ? pre.scrollHeight : kept[index][0];
  });
}

/* resize + fullscreen */
function initDrawerResize() {
  const grip = $("drawer-grip");
  const saved = localStorage.getItem("qwen-drawer");
  if (saved) document.documentElement.style.setProperty("--drawer-w", saved);
  let start = null;
  grip.addEventListener("pointerdown", (event) => {
    start = { x: event.clientX, w: $("inspector-drawer").offsetWidth };
    grip.setPointerCapture(event.pointerId);
  });
  grip.addEventListener("pointermove", (event) => {
    if (!start) return;
    const rtl = document.documentElement.dir === "rtl";
    const delta = (rtl ? 1 : -1) * (event.clientX - start.x);
    const width = Math.max(320, Math.min(window.innerWidth - 220, start.w + delta));
    document.documentElement.style.setProperty("--drawer-w", `${width}px`);
  });
  const end = () => {
    if (start) localStorage.setItem("qwen-drawer", getComputedStyle(document.documentElement).getPropertyValue("--drawer-w").trim());
    start = null;
  };
  grip.addEventListener("pointerup", end);
  grip.addEventListener("pointercancel", end);
}

/* ========== COMMAND PALETTE ========== */

function paletteItems() {
  const items = TABS.map((name) => ({ section: "go", label: t(`tab.${name}`), run: () => setTab(name) }));
  const actions = [
    { section: "do", label: t("graph.jumpActive"), when: () => runningNode(), run: () => { setTab("graph"); jumpTo((n) => n.status === "running"); } },
    { section: "do", label: t("graph.jumpError"), when: () => nodeList().some((n) => n.status === "problem"), run: () => { setTab("graph"); jumpTo((n) => n.status === "problem"); } },
    { section: "do", label: t("nav.newJob"), run: () => go("new") },
    { section: "do", label: t("pal.lang"), run: () => setLang(getLang() === "en" ? "ar" : "en") },
  ].filter((item) => !item.when || item.when());
  return [...items, ...actions];
}

function openPalette() {
  app.palette.open = true;
  app.palette.active = 0;
  $("palette").hidden = false;
  $("palette-input").value = "";
  renderPalette();
  $("palette-input").focus();
}
function closePalette() {
  app.palette.open = false;
  $("palette").hidden = true;
}
function renderPalette() {
  const query = $("palette-input").value.trim().toLowerCase();
  const base = paletteItems().filter((item) => !query || item.label.toLowerCase().includes(query));
  const events = query && app.run
    ? nodeList().filter((n) => `${n.title} ${summary(n)}`.toLowerCase().includes(query)).slice(0, 8)
      .map((n) => ({ section: "events", label: n.title, hint: t(`node.${n.type}`), run: () => { setTab("timeline"); select(n.id, false); } }))
    : [];
  app.palette.items = [...base, ...events];
  app.palette.active = Math.min(app.palette.active, Math.max(0, app.palette.items.length - 1));
  const list = $("palette-list");
  if (!app.palette.items.length) {
    list.replaceChildren(el("li", { class: "pal-empty" }, t("pal.none")));
    return;
  }
  let lastSection = null;
  const rows = [];
  app.palette.items.forEach((item, i) => {
    if (item.section !== lastSection) { rows.push(el("li", { class: "pal-sec mono" }, t(`pal.section.${item.section}`))); lastSection = item.section; }
    rows.push(el("li", {
      class: `pal-row${i === app.palette.active ? " active" : ""}`, role: "option", "aria-selected": String(i === app.palette.active),
      onmousemove: () => { app.palette.active = i; markPalette(); }, onclick: () => runPalette(i),
    }, el("span", {}, item.label), item.hint ? el("span", { class: "pal-hint mono" }, item.hint) : null));
  });
  list.replaceChildren(...rows);
}
function markPalette() {
  [...$("palette-list").querySelectorAll(".pal-row")].forEach((row, i) => {
    row.classList.toggle("active", i === app.palette.active);
    row.setAttribute("aria-selected", String(i === app.palette.active));
  });
}
function runPalette(index) {
  const item = app.palette.items[index];
  if (!item) return;
  closePalette();
  item.run();
}

/* ========== actions (stop / resume / limit) ========== */

async function act(action) {
  const button = $(action);
  button.disabled = true;
  try {
    const { id } = app.run;
    await api(`/api/runs/${id}/${action}`, action === "resume" ? { answer: $("answer")?.value ?? "" } : {});
    if (action === "resume") {
      app.source?.close();
      connect(id);
    }
  } catch (error) {
    $("status-text").textContent = error.message;
  } finally {
    button.disabled = false;
  }
}

async function setLimit() {
  const input = $("fig-limit");
  const raw = input.value.trim();
  const minutes = raw === "" ? null : Number(raw);
  if (minutes !== null && (!Number.isInteger(minutes) || minutes < 1)) {
    input.value = app.run.spec.max_minutes ?? "";
    return;
  }
  try {
    const updated = await api(`/api/runs/${app.run.id}`, { max_minutes: minutes }, "PATCH");
    app.run.spec = updated.spec;
  } catch {
    input.value = app.run.spec.max_minutes ?? "";
  }
}

async function setAttempts() {
  const input = $("fig-attempts");
  const raw = input.value.trim();
  const attempts = Number(raw);
  if (raw === "" || !Number.isInteger(attempts) || attempts < 1 || attempts > 100) {
    input.value = app.run.spec.max_attempts ?? "";
    return;
  }
  try {
    const updated = await api(`/api/runs/${app.run.id}`, { max_attempts: attempts }, "PATCH");
    app.run.spec = updated.spec;
  } catch {
    input.value = app.run.spec.max_attempts ?? "";
  }
}

/* ========== composer: chat with the running job, attach files, revise a finished report (B, C, H) ========== */

function renderComposerFiles() {
  $("composer-files").replaceChildren(...app.composerFiles.map((path) =>
    el("span", { class: "chip file-chip" }, path.split("/").pop(),
      el("button", {
        type: "button", class: "chip-x", "aria-label": t("composer.remove"),
        onclick: () => { app.composerFiles = app.composerFiles.filter((other) => other !== path); renderComposerFiles(); },
      }, "✕"))));
}

async function uploadOne(file) {
  const response = await fetch(`/api/runs/${app.run.id}/upload?name=${encodeURIComponent(file.name)}`, { method: "POST", body: file });
  const answer = await response.json();
  if (!response.ok) throw new Error(answer.error);
  return answer.path;
}

async function attachFiles(event) {
  const files = [...event.target.files];
  event.target.value = "";
  if (!files.length) return;
  $("composer-hint").textContent = t("composer.uploading");
  try {
    for (const file of files) app.composerFiles.push(await uploadOne(file));
    renderComposerFiles();
    $("composer-hint").textContent = "";
  } catch (error) {
    $("composer-hint").textContent = error.message;
  }
}

async function sendComposer(event) {
  event?.preventDefault();
  if (!app.run) return;
  const text = $("composer-text").value.trim();
  const files = [...app.composerFiles];
  if (!text && !files.length) return;
  $("composer-send").disabled = true;
  try {
    if (ACTIVE.has(app.run.status)) {
      await api(`/api/runs/${app.run.id}/message`, { text, files });
      $("composer-hint").textContent = t("composer.sent");
    } else {
      const note = files.length ? `${text}\n\nAttached files under /work: ${files.join(", ")}`.trim() : text;
      await api(`/api/runs/${app.run.id}/resume`, { answer: note });
      app.source?.close();
      connect(app.run.id);
      $("composer-hint").textContent = "";
    }
    $("composer-text").value = "";
    app.composerFiles = [];
    renderComposerFiles();
  } catch (error) {
    $("composer-hint").textContent = error.message;
  } finally {
    $("composer-send").disabled = false;
  }
}

function startRevise() {
  if (!$("composer-text").value.trim()) $("composer-text").value = t("run.reviseHint");
  $("composer-text").focus();
}

/* ========== Wiring ========== */

function markLang() {
  for (const code of ["en", "ar"]) $(`lang-${code}`).setAttribute("aria-pressed", String(getLang() === code));
}
$("lang-en").onclick = () => setLang("en");
$("lang-ar").onclick = () => setLang("ar");
onLang(() => {
  markLang();
  if (app.run) {
    app.resultKey = null;
    $("tl-filters").replaceChildren();
    renderRun();
    renderDrawer();
    graph.render();
  }
  refreshHistory().catch(() => {});
});
$("new-job").onclick = () => go("new");
$("add-step").onclick = addStep;
$("job-form").onsubmit = start;
modelSettings.provider.onchange = providerChanged;
modelSettings.base_url.onchange = modelChanged;
modelSettings.model.onchange = modelChanged;
$("model-choices").onchange = () => {
  const select = $("model-choices");
  if (select.value === CUSTOM_MODEL) {
    modelSettings.model.hidden = false;
    modelSettings.model.focus();
    return;
  }
  modelSettings.model.value = select.value;
  modelSettings.model.hidden = true;
  modelChanged();
};
modelSettings.context_window.oninput = updateLimits;
modelSettings.max_output_tokens.oninput = updateLimits;
$("test-provider").onclick = () => {
  $("model-info").hidden = !$("model-info").hidden;
  $("test-provider").setAttribute("aria-expanded", String(!$("model-info").hidden));
  refreshModel();
};
$("refresh-model").onclick = refreshModel;
$("menu").onclick = () => document.body.classList.toggle("menu-open");
$("view-run").addEventListener("pointerdown", (event) => { if (!event.target.closest("#menu")) document.body.classList.remove("menu-open"); });
$("stop").onclick = () => act("stop");
$("resume").onclick = () => act("resume");
$("revise").onclick = startRevise;
$("fig-limit").onchange = setLimit;
$("fig-limit").onkeydown = (event) => { if (event.key === "Enter") $("fig-limit").blur(); };
$("fig-attempts").onchange = setAttempts;
$("fig-attempts").onkeydown = (event) => { if (event.key === "Enter") $("fig-attempts").blur(); };
$("profile-choices").onchange = profileChosen;
$("save-profile").onclick = saveProfile;
$("delete-profile").onclick = deleteProfile;
$("composer-bar").onsubmit = sendComposer;
$("composer-attach").onclick = () => $("composer-file-input").click();
$("composer-file-input").onchange = attachFiles;
$("composer-text").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) sendComposer();
});

$("tabbar").addEventListener("click", (event) => {
  const tab = event.target.closest("[data-tab]");
  if (tab) setTab(tab.dataset.tab);
});
$("tl-search").addEventListener("input", (event) => { app.tl.search = event.target.value; renderTimeline(); });
$("tl-scroll").addEventListener("keydown", timelineKey);
$("graph-find").addEventListener("change", (event) => graphFind(event.target.value));
$("jump-active").onclick = () => jumpTo((n) => n.status === "running");
$("jump-error").onclick = () => jumpTo((n) => n.status === "problem");
$("graph-hide").onclick = () => {
  const on = $("graph-hide").getAttribute("aria-pressed") !== "true";
  $("graph-hide").setAttribute("aria-pressed", String(on));
  graph.setHideDone(on);
};
$("graph-fold").onclick = () => {
  const on = $("graph-fold").getAttribute("aria-pressed") !== "true";
  $("graph-fold").setAttribute("aria-pressed", String(on));
  graph.setFoldRepeats(on);
};
$("fit-sel").onclick = () => {
  if (!app.selected) return;
  const stage = stageOf(app.selected);
  const ids = stage ? [stage.id, ...descendants(stage.id).map((n) => n.id)] : [app.selected];
  graph.fitNodes(ids);
};
$("graph-path").onclick = () => {
  const on = $("graph-path").getAttribute("aria-pressed") !== "true";
  $("graph-path").setAttribute("aria-pressed", String(on));
  const nodes = nodeList();
  const tip = runningNode() ?? nodes.findLast((n) => n.status === "problem") ?? nodes.at(-1);
  graph.traceTo(on && tip ? tip.id : null);
};
$("rail-collapse").onclick = () => setRail(true);
$("rail-expand").onclick = () => setRail(false);
$("history-search").addEventListener("input", () => refreshHistory().catch(() => {}));
$("zoom-in").onclick = () => graph.zoomBy(1.3);
$("zoom-out").onclick = () => graph.zoomBy(1 / 1.3);
$("zoom-fit").onclick = () => graph.fit();

$("drawer-close").onclick = () => { app.selected = null; graph.select(null, false); closeDrawer(); };
$("drawer-full").onclick = () => {
  app.drawer.full = !app.drawer.full;
  $("inspector-drawer").classList.toggle("full", app.drawer.full);
  $("drawer-full").title = t(app.drawer.full ? "insp.exitFull" : "insp.fullscreen");
};
initDrawerResize();

$("palette-open").onclick = openPalette;
$("palette").addEventListener("pointerdown", (event) => { if (event.target === $("palette")) closePalette(); });
$("palette-input").addEventListener("input", renderPalette);
$("palette-input").addEventListener("keydown", (event) => {
  const n = app.palette.items.length;
  if (event.key === "ArrowDown") { app.palette.active = (app.palette.active + 1) % n; markPalette(); event.preventDefault(); }
  else if (event.key === "ArrowUp") { app.palette.active = (app.palette.active - 1 + n) % n; markPalette(); event.preventDefault(); }
  else if (event.key === "Enter") { runPalette(app.palette.active); event.preventDefault(); }
  else if (event.key === "Escape") closePalette();
});

addEventListener("keydown", (event) => {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
    if (!document.body.classList.contains("in-run")) return;
    event.preventDefault();
    app.palette.open ? closePalette() : openPalette();
  } else if (event.key === "Escape") {
    if (app.palette.open) closePalette();
    else if (!$("inspector-drawer").hidden) { app.selected = null; graph.select(null, false); closeDrawer(); }
  }
});

addEventListener("hashchange", route);
setInterval(renderClock, 1000);
setInterval(refreshHealth, 20000);

initLang();
markLang();
setRail(localStorage.getItem("qwen-rail") === "1");

try {
  app.catalog = await api("/api/catalog");
  buildForm();
  await route();
} catch (error) {
  $("form-error").textContent = error.message;
  $("form-error").hidden = false;
}
