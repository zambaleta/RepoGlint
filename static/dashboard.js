"use strict";

const demo = globalThis.repoGlintDemo;
const $ = id => document.getElementById(id);
const number = new Intl.NumberFormat(uiLocale);
const percent = new Intl.NumberFormat(uiLocale, {style: "percent", maximumFractionDigits: 2});
const shortDay = new Intl.DateTimeFormat(uiLocale, {day: "numeric", month: "short", timeZone: "UTC"});
const monthName = new Intl.DateTimeFormat(uiLocale, {month: "long", year: "numeric", timeZone: "UTC"});
const fullDay = new Intl.DateTimeFormat(uiLocale, {dateStyle: "long", timeZone: "UTC"});
const dayLength = 86400000;
const weekdays = [t("Lu"), t("Ma"), t("Mi"), t("Ju"), t("Vi"), t("Sá"), t("Do")];
const weekdayNames = [t("Lunes"), t("Martes"), t("Miércoles"), t("Jueves"), t("Viernes"), t("Sábado"), t("Domingo")];
const totals = ["added", "deleted", "modified", "net"];
const pageSize = 25;
for (const suffix of ["theme", "repository", "daily-metric", "team-metric"]) {
  const legacy = "gitpulse-" + suffix;
  const saved = preferences.getItem(legacy);
  if (saved !== null) {
    const key = "repoglint-" + suffix;
    if (preferences.getItem(key) === null) preferences.setItem(key, saved);
    preferences.removeItem(legacy);
  }
}
const state = {
  data: null, rows: [], authors: null, selected: null, page: 0, calendarMonth: null, detailScope: "period",
  hiddenSeries: new Set(), charts: [], revision: null, dataRequest: 0,
  language: "all", rankingVersion: null, repoId: null,
};
const tableRequests = {files: null, history: null};
let syncTimer;
let connectionError = "";
let syncError = "";
let allSyncRequested = false;
let allSyncNoticeTimer;
const syncAction = {method: "POST", headers: {"X-RepoGlint-Action": "sync"}};
const guest = document.documentElement.hasAttribute("data-guest");
let sessionCsrf;

function el(tag, label, cls) {
  const node = document.createElement(tag);
  if (label !== undefined) node.textContent = label;
  if (cls) node.className = cls;
  return node;
}

const fmt = value => number.format(value);
const churnUnit = value => value === 1 ? t("línea de churn") : t("líneas de churn");
const churnTotal = value => fmt(value) + " " + churnUnit(value);
const signed = value => value > 0 ? "+" + fmt(value) : fmt(value);
const millis = day => Date.parse(day + "T00:00:00Z");
const isoDay = time => new Date(time).toISOString().slice(0, 10);
const offset = (day, count) => isoDay(millis(day) + count * dayLength);
const formatDate = day => shortDay.format(millis(day));

function metrics(rows) {
  const values = {commits: rows.length, added: 0, deleted: 0, modified: 0, net: 0};
  for (const row of rows) for (const key of totals) values[key] += row[key];
  return values;
}

function group(rows, key) {
  const result = new Map();
  for (const row of rows) {
    const value = typeof key === "function" ? key(row) : row[key];
    if (!result.has(value)) result.set(value, []);
    result.get(value).push(row);
  }
  return result;
}

function color(index) {
  const lightness = document.documentElement.dataset.theme === "dark" ? 74 : 43;
  const hues = [266, 176, 322, 211, 26, 148, 48, 350];
  return "hsl(" + (hues[index] ?? (266 + index * 137.5) % 360) + " 76% " + lightness + "%)";
}

function asDateTime(date) {
  return new Intl.DateTimeFormat(uiLocale, {
    dateStyle: "short", timeStyle: "short", timeZone: state.data?.timezone || "Europe/Madrid",
  }).format(new Date(date));
}

function showError() {
  $("error").textContent = [connectionError, syncError].filter(Boolean).join(" ");
  $("error").hidden = !$("error").textContent;
}

async function api(path, options) {
  const headers = new Headers(options?.headers);
  headers.set("Accept-Language", uiLanguage);
  if (!demo && !guest && options?.method && options.method !== "GET") {
    sessionCsrf ??= (await api("/api/session")).csrf;
    headers.set("X-RepoGlint-CSRF", sessionCsrf);
  }
  let response;
  try {
    const request = {...options, headers};
    response = await (demo ? demo.request(path, request) : fetch(path, request));
  } catch {
    throw Error(t("No se pudo completar la petición."));
  }
  if (response.status === 401) {
    if (!demo) location.replace("/login");
    throw Error(t("La sesión ha caducado. Vuelve a iniciar sesión."));
  }
  const data = await response.json().catch(() => null);
  if (!response.ok || data === null) {
    throw Object.assign(Error(t(data?.error || "No se pudo completar la petición.")), {status: response.status});
  }
  return data;
}

if (guest) {
  const login = el("a", t("Iniciar sesión"), "security-link");
  login.href = "/login";
  $("manage-open").after(login);
  $("empty-repositories").querySelector("p").textContent = t("No hay repositorios compartidos.");
}
if (!demo && !guest) {
  $("manage-open").textContent = t("Ajustes");
  $("manage-title").textContent = t("Ajustes");
  const securityLink = $("security-link");
  securityLink.href = "/security";
  securityLink.hidden = false;
  document.querySelector(".manage-tabs").append(securityLink);
  let lastActivity = 0;
  function recordActivity(event) {
    const now = Date.now();
    if (!event.isTrusted || now - lastActivity < 60_000) return;
    lastActivity = now;
    void api("/api/session/activity", {method: "POST"}).catch(() => {});
  }
  document.addEventListener("pointerdown", recordActivity, {passive: true});
  document.addEventListener("wheel", recordActivity, {passive: true});
  document.addEventListener("keydown", recordActivity);
}

function avatarUrl(identity, repo = state.repoId) {
  return demo ? demo.avatar(identity, repo) :
    "/api/avatars/" + encodeURIComponent(identity) + "?" + new URLSearchParams({repo});
}

function githubLink(label, path, cls) {
  if (demo) return el("span", label, cls);
  const link = el("a", label, cls);
  link.href = "https://github.com/" + path;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  return link;
}

function repositoryUrl(path, query = {}) {
  return path + "?" + new URLSearchParams({repo: state.repoId, ...query});
}

function repositoryLanguageKey(id) {
  return "repoglint-language-" + id;
}

async function openRepository(id) {
  ++state.dataRequest;
  clearTimeout(syncTimer);
  state.repoId = id;
  state.language = (id && preferences.getItem(repositoryLanguageKey(id))) || "all";
  $("repo-select").value = id;
  state.data = state.authors = state.selected = state.calendarMonth = null;
  state.rankingVersion = state.rankingLanguage = null;
  tableRequests.files = tableRequests.history = null;
  state.changedBranch = false;
  state.detailScope = "period";
  state.hiddenSeries.clear();
  state.charts = [];
  state.page = 0;
  connectionError = syncError = "";
  hideTooltip();
  $("active-dashboard").hidden = true;
  $("repo-facts").replaceChildren();
  $("repo-people").replaceChildren();
  $("repo-team-language").textContent = "";
  $("open-repo-link").removeAttribute("href");
  $("empty-repositories").hidden = Boolean(id);
  $("repository-loading").hidden = !id;
  $("sync-state").hidden = !id;
  $("sync-state").textContent = t("Conectando…");
  $("refresh").disabled = true;
  $("refresh-all").disabled = !id || allSyncRequested;
  if (!id) {
    preferences.removeItem("repoglint-repository");
    return;
  }
  $("repository-loading").textContent = t("Cargando repositorio…");
  preferences.setItem("repoglint-repository", id);
  await loadData();
  if (state.repoId === id) await loadStatus();
}

async function loadData(branch) {
  const requestId = ++state.dataRequest;
  const {repoId, language} = state;
  try {
    const get = (selected, filter) => {
      const query = {repo: repoId, language: filter, compact: "1"};
      if (selected !== undefined) query.branch = selected;
      return api(repositoryUrl("/api/data", query));
    };
    const getForLanguage = async filter => {
      try {
        return await get(branch, filter);
      } catch (error) {
        if (error.status !== 404 || branch === undefined || requestId !== state.dataRequest) throw error;
        return get(undefined, filter);
      }
    };
    let data;
    try {
      data = await getForLanguage(language);
    } catch (error) {
      if (error.status !== 400 || language === "all" || requestId !== state.dataRequest) throw error;
      data = await getForLanguage("all");
    }
    if (requestId !== state.dataRequest) return;
    state.data = data;
    state.language = data.language;
    if (language !== data.language) preferences.setItem(repositoryLanguageKey(repoId), data.language);
    const available = Object.entries(data.languages).map(([key, label]) => [key, t(label)]);
    available.sort(([a, first], [b, second]) => {
      if (a === "all" || b === "all") return a === "all" ? -1 : 1;
      if (a === "java" || b === "java") return a === "java" ? -1 : 1;
      return first.localeCompare(second, uiLocale);
    });
    $("language").replaceChildren(...available.map(([key, label]) => new Option(label, key)));
    $("language").value = state.language;
    state.revision = data.updated;
    state.avatarRevision = data.avatar_revision;
    $("repo").textContent = data.repo;
    $("timezone").textContent = data.timezone.replaceAll("_", " ");
    $("footer-zone").textContent = $("timezone").textContent;
    $("branch").replaceChildren(new Option(t("Todas las ramas"), ""),
      ...data.branches.map(name => new Option(name === data.default ? name + t(" · predeterminada") : name, name)));
    $("branch").value = data.branch;
    $("branch").disabled = !data.branches.length;
    renderAuthorOptions();
    connectionError = "";
    $("repository-loading").hidden = true;
    $("active-dashboard").hidden = false;
    render();
    void loadRanking(data);
    scopeTree(data);
  } catch (error) {
    if (requestId === state.dataRequest) {
      connectionError = error.message;
      $("repository-loading").textContent = error.message;
    }
  }
  showError();
}

function scheduleStatus(delay) {
  clearTimeout(syncTimer);
  if (state.repoId && !document.hidden) syncTimer = setTimeout(loadStatus, delay);
}

async function loadStatus(manual = false) {
  clearTimeout(syncTimer);
  const id = state.repoId;
  if (!id) return;
  if (manual) $("refresh").disabled = true;
  try {
    const status = await api(repositoryUrl(manual ? "/api/refresh" : "/api/status"), manual ? syncAction : undefined);
    if (id !== state.repoId) return;
    const indicator = $("sync-state");
    indicator.dataset.state = status.error ? "error" : "ok";
    const timestamp = status.checked || state.revision;
    indicator.textContent = status.running ? t("Sincronizando…") :
      status.error ? t("Error de sincronización") : timestamp ? t("Última consulta · ") + asDateTime(timestamp) : t("Pendiente de sincronizar");
    if (status.error && timestamp) indicator.textContent += " · " + asDateTime(timestamp);
    indicator.title = state.revision ? t("Último cambio guardado: ") + asDateTime(state.revision) : "";
    syncError = t(status.error || "");
    $("refresh").disabled = status.running;
    if (!status.running && (!state.data || status.updated !== state.revision
        || status.avatar_revision !== state.avatarRevision)) {
      const selection = state.changedBranch ? $("branch").value : undefined;
      await loadData(selection);
    }
    if (id !== state.repoId) return;
    if (state.data && status.today && status.today > state.data.today) {
      state.data.today = status.today;
      render();
      void loadRanking(state.data);
    }
    if (!status.running && state.data && state.rankingVersion === null) void loadRanking(state.data);
    scheduleStatus(status.running ? 1500 : 30000);
  } catch (error) {
    if (id !== state.repoId) return;
    syncError = error.message;
    $("refresh").disabled = false;
    scheduleStatus(30000);
  }
  showError();
}

async function syncAll() {
  const button = $("refresh-all");
  const notice = $("sync-all-result");
  clearTimeout(allSyncNoticeTimer);
  allSyncRequested = button.disabled = true;
  notice.classList.add("empty");
  notice.textContent = t("Solicitando sincronización…");
  notice.hidden = false;
  try {
    const {count} = await api("/api/refresh/all", syncAction);
    notice.textContent = count === 0 ? t("No hay repositorios que sincronizar.") :
      count === 1 ? t("Sincronización solicitada para 1 repositorio.") :
        t("Sincronización solicitada para ") + fmt(count) + t(" repositorios.");
    allSyncNoticeTimer = setTimeout(() => { notice.hidden = true; }, 8000);
    void loadStatus();
  } catch (error) {
    notice.classList.remove("empty");
    notice.textContent = error.message;
  } finally {
    allSyncRequested = false;
    button.disabled = !state.repoId;
  }
}

function renderAuthorOptions() {
  const contacts = Array.from(group(state.data.commits, "identity"), ([key, rows]) => [key, rows[0].author]);
  contacts.sort((a, b) => a[1].localeCompare(b[1], uiLocale));
  $("authors").replaceChildren();
  if (state.authors) {
    const available = new Set(contacts.map(([key]) => key));
    const remaining = new Set([...state.authors].filter(key => available.has(key)));
    if (state.authors.size) {
      state.authors = remaining.size && remaining.size < contacts.length ? remaining : null;
    }
  }
  for (const [key, name] of contacts) {
    const label = el("label"), box = el("input");
    box.type = "checkbox";
    box.value = key;
    box.checked = !state.authors || state.authors.has(key);
    box.addEventListener("change", () => {
      const boxes = [...$("authors").querySelectorAll("input")];
      const selected = boxes.filter(item => item.checked);
      state.authors = selected.length === boxes.length ? null : new Set(selected.map(item => item.value));
      resetView(false);
    });
    label.append(box, el("span", name));
    $("authors").append(label);
  }
}

function selection() {
  const {commits, today} = state.data;
  const period = $("period").value;
  let to = today;
  let from = offset(today, -29);
  if (period === "all" && commits.length) {
    from = commits.reduce((min, row) => row.day < min ? row.day : min, commits[0].day);
    to = commits.reduce((max, row) => row.day > max ? row.day : max, commits[0].day);
  } else if (period === "custom") {
    [from, to] = [$("from").value, $("to").value];
  } else if (period !== "all") {
    from = offset(today, 1 - Number(period));
  }
  const valid = Boolean(from && to && from <= to && from >= "0001-01-01" && to <= "9999-12-31");
  const rows = valid ? commits.filter(row => row.day >= from && row.day <= to &&
    (!state.authors || state.authors.has(row.identity))) : [];
  return {from, to, rows, valid};
}

function buckets(from, to) {
  const days = Math.round((millis(to) - millis(from)) / dayLength) + 1;
  const size = days <= 90 ? 1 : days <= 630 ? 7 : Math.ceil(days / 90);
  return Array.from({length: Math.ceil(days / size)}, (_, i) => {
    const start = offset(from, i * size);
    const end = offset(from, Math.min(days - 1, (i + 1) * size - 1));
    return {start, end, label: start === end ? formatDate(start) : formatDate(start) + " – " + formatDate(end)};
  });
}

function collectBuckets(rows, from, dates) {
  const size = dates.length > 1 ? (millis(dates[1].start) - millis(from)) / dayLength : Infinity;
  const output = dates.map(() => []);
  for (const row of rows) {
    const index = Math.floor((millis(row.day) - millis(from)) / dayLength / size);
    output[index].push(row);
  }
  return output;
}

let tooltipOwner = null;
let tooltipKey = null;

function hideTooltip(owner) {
  if (owner && owner !== tooltipOwner) return;
  $("chart-tooltip").hidden = true;
  tooltipOwner = tooltipKey = null;
}

function showTooltip(owner, key, title, entries, x, y) {
  const box = $("chart-tooltip");
  if (tooltipOwner !== owner || tooltipKey !== key) {
    const list = el("dl", undefined, "tooltip-rows");
    for (const [label, value, paint] of entries) {
      const row = el("div", undefined, "tooltip-row"), name = el("dt");
      if (paint) {
        const swatch = el("i", undefined, "series-key");
        swatch.style.color = paint;
        name.append(swatch);
      }
      name.append(document.createTextNode(label));
      row.append(name, el("dd", fmt(value)));
      list.append(row);
    }
    box.replaceChildren(el("p", title, "tooltip-title"), list);
    tooltipOwner = owner;
    tooltipKey = key;
    box.hidden = false;
  }
  const gap = 14, margin = 8;
  const left = Math.max(margin, Math.min(x + gap, innerWidth - box.offsetWidth - margin));
  const below = y + gap;
  const top = below + box.offsetHeight <= innerHeight - margin ? below : y - box.offsetHeight - gap;
  box.style.transform = "translate3d(" + left + "px," + Math.max(margin, top) + "px,0)";
}

function bindCellTooltip(cell, title, entries) {
  cell.setAttribute("aria-label", title + " · " + entries.map(([label, value]) => label + " " + fmt(value)).join(" · "));
  cell.onpointermove = event => showTooltip(cell, title, title, entries, event.clientX, event.clientY);
  cell.onpointerleave = () => hideTooltip(cell);
  cell.onfocus = () => {
    const rect = cell.getBoundingClientRect();
    showTooltip(cell, title, title, entries, rect.left + rect.width / 2, rect.top);
  };
  cell.onblur = () => hideTooltip(cell);
  cell.onpointerdown = event => {
    if (event.pointerType === "touch") showTooltip(cell, title, title, entries, event.clientX, event.clientY);
  };
}

function chart(id, labels, series, options = {}) {
  const canvas = $(id);
  canvas.setAttribute("aria-label", options.description || id);
  state.charts.push({canvas, labels, series, options});
}

function draw({canvas, labels, series, options}) {
  const width = canvas.clientWidth, height = canvas.clientHeight;
  if (!width || !height) return;
  const context = canvas.getContext("2d");
  const output = $(canvas.id + "-detail");
  const scale = window.devicePixelRatio || 1;
  canvas.width = width * scale;
  canvas.height = height * scale;
  context.scale(scale, scale);

  const css = getComputedStyle(canvas);
  const paint = value => value?.startsWith("--") ? css.getPropertyValue(value).trim() : value;
  const ink = paint("--muted");
  const grid = paint("--grid");
  let max = 1, min = 0;
  for (const item of series) for (const value of item.values) {
    max = Math.max(max, value);
    min = Math.min(min, value);
  }

  const rawStep = (max - min) / 4;
  const magnitude = 10 ** Math.floor(Math.log10(rawStep));
  const step = Math.max(1, ([1, 2, 2.5, 5, 10].find(candidate => candidate * magnitude >= rawStep) || 10) * magnitude);
  max = Math.ceil(max / step) * step;
  min = Math.floor(min / step) * step;
  context.font = "11px system-ui, sans-serif";
  const labelWidth = Math.max(context.measureText(fmt(max)).width, context.measureText(fmt(min)).width);
  const left = labelWidth + 18, right = width - 12, top = 14, bottom = height - 27;
  const plotWidth = right - left;
  const y = value => bottom - (value - min) / (max - min) * (bottom - top);
  const stride = plotWidth / Math.max(1, labels.length);
  const x = index => left + stride * (index + .5);
  context.textAlign = "right";
  context.textBaseline = "middle";
  for (let tick = min; tick <= max; tick += step) {
    context.fillStyle = ink;
    context.fillText(fmt(tick), left - 7, y(tick));
    context.strokeStyle = grid;
    context.setLineDash(tick === 0 ? [] : [3, 4]);
    context.beginPath();
    context.moveTo(left, y(tick));
    context.lineTo(right, y(tick));
    context.stroke();
  }
  context.setLineDash([]);

  const labelStep = Math.max(1, Math.ceil(labels.length / Math.max(1, Math.floor(plotWidth / 82))));
  context.textAlign = "center";
  context.fillStyle = ink;
  labels.forEach((label, index) => {
    if (index % labelStep !== Math.floor(labelStep / 2)) return;
    const displayed = label.split(" – ")[0];
    const half = context.measureText(displayed).width / 2;
    context.fillText(displayed, Math.min(width - half - 4, Math.max(half + 4, x(index))), height - 11);
  });

  const barWidth = Math.min(stride * .79 / Math.max(1, series.length), 32);
  series.forEach((item, index) => {
    const color = paint(item.paint);
    context.strokeStyle = color;
    context.fillStyle = color;
    if (options.bars) {
      const gradient = context.createLinearGradient(0, top, 0, bottom);
      gradient.addColorStop(0, color);
      gradient.addColorStop(1, paint(item.end) || color);
      context.fillStyle = gradient;
      item.values.forEach((value, i) => {
        if (!value) return;
        const height = y(0) - y(value);
        const width = Math.max(1, barWidth - 1.5);
        const start = x(i) + barWidth * (index - series.length / 2);
        context.beginPath();
        context.roundRect(start, y(value), width, height, Math.min(5, width / 2, height / 2));
        context.fill();
      });
      return;
    }
    if (!item.values.length) return;
    context.beginPath();
    context.moveTo(x(0), y(item.values[0]));
    for (let i = 1; i < item.values.length; i++) {
      const middle = (x(i - 1) + x(i)) / 2;
      context.bezierCurveTo(middle, y(item.values[i - 1]), middle, y(item.values[i]), x(i), y(item.values[i]));
    }
    context.lineWidth = 2.4;
    context.stroke();
    if (options.area && item.values.length > 1) {
      context.lineTo(x(item.values.length - 1), y(0));
      context.lineTo(x(0), y(0));
      context.closePath();
      context.globalAlpha = .15;
      context.fill();
      context.globalAlpha = 1;
    }
    if (item.values.length <= 31) {
      item.values.forEach((value, i) => {
        if (!value && item.values.length > 1) return;
        context.beginPath();
        context.arc(x(i), y(value), 2.5, 0, Math.PI * 2);
        context.fill();
      });
    }
  });

  let guide = canvas.parentElement.querySelector(".plot-guide");
  if (!guide) {
    guide = el("span", undefined, "plot-guide");
    guide.setAttribute("aria-hidden", "true");
    canvas.after(guide);
  }
  guide.hidden = true;
  guide.style.height = (bottom - top) + "px";
  guide.style.top = top + "px";
  guide.style.setProperty("--band", Math.min(42, stride * .9) + "px");
  const active = labels.length > 0 && series.length > 0;
  const hint = active ? t("Pasa el puntero o usa las flechas del teclado para ver los valores.") : "";
  let keyboardIndex = 0;
  canvas.tabIndex = active ? 0 : -1;
  canvas.setAttribute("aria-describedby", output.id);
  output.textContent = hint;

  function clear() {
    guide.hidden = true;
    output.textContent = hint;
    hideTooltip(canvas);
  }

  function details(index, clientX, clientY) {
    if (!active || index < 0 || index >= labels.length) {
      clear();
      return;
    }
    const title = options.titles?.[index] || labels[index];
    const entries = options.entries?.[index]
      || series.map(item => [item.label, item.values[index], item.paint]);
    const colored = entries.map(([label, value, color]) => [label, value, paint(color)]);
    output.textContent = title + " · " + entries.map(([label, value]) => label + " " + fmt(value)).join(" · ");
    guide.style.transform = "translateX(" + x(index) + "px)";
    guide.hidden = false;
    showTooltip(canvas, index, title, colored, clientX, clientY);
  }

  function fromPointer(event) {
    details(Math.floor((event.offsetX - left) / stride), event.clientX, event.clientY);
  }
  function fromKeyboard() {
    const rect = canvas.getBoundingClientRect();
    details(keyboardIndex, rect.left + x(keyboardIndex), rect.top + 16);
  }
  canvas.onpointermove = fromPointer;
  canvas.onpointerdown = event => { if (event.pointerType === "touch") fromPointer(event); };
  canvas.onpointerleave = canvas.onpointercancel = canvas.onblur = clear;
  canvas.onfocus = fromKeyboard;
  canvas.onkeydown = event => {
    const changes = {ArrowLeft: -1, ArrowRight: 1, Home: -labels.length, End: labels.length};
    if (event.key === "Escape") clear();
    if (!(event.key in changes)) return;
    event.preventDefault();
    keyboardIndex = Math.max(0, Math.min(labels.length - 1, keyboardIndex + changes[event.key]));
    fromKeyboard();
  };
}

function activityChart(id, labels, groups, description, titles) {
  const values = groups.map(metrics);
  chart(id, labels, [
    {label: t("Añadidas"), paint: "--add-chart", end: "--add-end", values: values.map(item => item.added)},
    {label: t("Borradas"), paint: "--del-chart", end: "--del-end", values: values.map(item => item.deleted)},
  ], {
    bars: true, description, titles,
    entries: values.map(item => [
      [t("Añadidas"), item.added, "--add-chart"], [t("Borradas"), item.deleted, "--del-chart"], ["Commits", item.commits],
    ]),
  });
}

function level(value, max) {
  return value ? Math.min(4, Math.ceil(Math.sqrt(value / Math.max(1, max)) * 4)) : 0;
}

function mondayOf(day) {
  return offset(day, -(new Date(millis(day)).getUTCDay() + 6) % 7);
}

function shiftMonth(day, months) {
  const date = new Date(millis(day.slice(0, 7) + "-01"));
  date.setUTCMonth(date.getUTCMonth() + months);
  return isoDay(date.getTime());
}

function detailSelection(from, to, rows) {
  const available = Boolean(from && to);
  const scope = available ? state.detailScope : "period";
  const anchor = state.selected >= from && state.selected <= to ? state.selected : to;
  let start = from, end = to;
  let label = t("Todos los días del periodo");
  if (scope === "week") {
    const monday = mondayOf(anchor), sunday = offset(monday, 6);
    start = monday < from ? from : monday;
    end = sunday > to ? to : sunday;
    label = t("Semana · ") + formatDate(start) + " – " + formatDate(end);
  } else if (scope === "day") {
    start = end = anchor;
    label = fullDay.format(millis(anchor));
  }
  $("detail-scope").disabled = !available;
  $("detail-scope").value = scope;
  $("detail-date-label").hidden = scope === "period";
  $("detail-date").min = from || "";
  $("detail-date").max = to || "";
  $("detail-date").value = anchor || "";
  $("detail-range").textContent = available ? label : t("Selecciona un periodo válido.");
  $("clear-day").hidden = scope === "period";
  return {
    scope, start, end, label,
    rows: rows.filter(row => row.day >= start && row.day <= end),
  };
}

function selectDetail(scope, date, focusId) {
  state.detailScope = scope;
  state.selected = date;
  if (date) state.calendarMonth = shiftMonth(date, 0);
  render();
  if (focusId) $(focusId)?.focus();
}

function renderCalendar(from, to, byDay, detail) {
  const grid = $("calendar");
  grid.replaceChildren();
  if (!from) {
    $("calendar-range").textContent = "";
    $("older").disabled = $("newer").disabled = true;
    return;
  }
  const firstMonth = shiftMonth(from, 0), lastMonth = shiftMonth(to, 0);
  const requested = state.calendarMonth || lastMonth;
  const month = requested < firstMonth ? firstMonth : requested > lastMonth ? lastMonth : requested;
  state.calendarMonth = month;
  const next = shiftMonth(month, 1);
  $("calendar-range").textContent = monthName.format(millis(month));
  $("older").disabled = month === firstMonth;
  $("newer").disabled = month === lastMonth;
  grid.append(el("span", t("Semana"), "calendar-weekday"),
    ...weekdays.map(day => el("span", day, "calendar-weekday")));
  let max = 0;
  for (const commits of byDay.values()) max = Math.max(max, commits.length);

  for (let week = mondayOf(month); week < next; week = offset(week, 7)) {
    const sunday = offset(week, 6);
    const anchor = [week, month, from].sort().at(-1);
    const weekButton = el("button", t("Ver semana"), "secondary calendar-week");
    weekButton.type = "button";
    weekButton.id = "week-" + week;
    weekButton.disabled = anchor > to || sunday < from;
    weekButton.setAttribute("aria-label", t("Ver semana del ") + formatDate(week) + t(" al ") + formatDate(sunday));
    weekButton.setAttribute("aria-pressed", String(detail.scope === "week" && detail.start <= sunday && detail.end >= week));
    weekButton.onclick = () => selectDetail("week", anchor, weekButton.id);
    grid.append(weekButton);
    for (let i = 0; i < 7; i++) {
      const date = offset(week, i);
      const item = metrics(byDay.get(date) || []);
      const day = el("button", undefined, "cal-day");
      day.type = "button";
      day.id = "day-" + date;
      day.disabled = date < month || date >= next || date < from || date > to;
      day.dataset.level = level(item.commits, max);
      day.dataset.inWeek = String(detail.scope === "week" && date >= detail.start && date <= detail.end);
      day.setAttribute("aria-pressed", String(detail.scope === "day" && detail.start === date));
      day.append(el("span", String(Number(date.slice(-2))), "calendar-number"));
      if (item.commits) day.append(el("small", fmt(item.commits), "calendar-count"));
      bindCellTooltip(day, fullDay.format(millis(date)), [
        ["Commits", item.commits], [t("Añadidas"), item.added], [t("Borradas"), item.deleted],
      ]);
      day.onclick = () => selectDetail("day", date, day.id);
      grid.append(day);
    }
  }
}

function renderHeat(detail) {
  const cells = Array.from({length: 168}, () => []);
  for (const row of detail.rows) cells[row.weekday * 24 + row.hour].push(row);
  const max = Math.max(...cells.map(items => items.length));
  const grid = $("heat");
  grid.setAttribute("aria-label", t("Mapa semanal de commits"));
  grid.replaceChildren(el("span"));
  for (let hour = 0; hour < 24; hour++) grid.append(el("span", hour % 3 === 0 ? hour : ""));
  const buttons = [];
  const days = detail.scope === "day" ? [(new Date(millis(detail.start)).getUTCDay() + 6) % 7] : [0, 1, 2, 3, 4, 5, 6];
  for (const day of days) {
    grid.append(el("span", weekdays[day]));
    for (let hour = 0; hour < 24; hour++) {
      const position = day * 24 + hour;
      const item = metrics(cells[position]);
      const cell = el("button", undefined, "heat-cell");
      cell.type = "button";
      cell.tabIndex = !buttons.some(Boolean) ? 0 : -1;
      cell.dataset.level = level(item.commits, max);
      const label = weekdayNames[day] + " · " + String(hour).padStart(2, "0") + ":00";
      bindCellTooltip(cell, label, [
        ["Commits", item.commits], [t("Añadidas"), item.added], [t("Borradas"), item.deleted],
      ]);
      cell.onkeydown = event => {
        const changes = {ArrowLeft: -1, ArrowRight: 1, ArrowUp: -24, ArrowDown: 24};
        if (!(event.key in changes)) return;
        event.preventDefault();
        const next = buttons[position + changes[event.key]];
        if (next) {
          cell.tabIndex = -1;
          next.tabIndex = 0;
          next.focus();
        }
      };
      grid.append(cell);
      buttons[position] = cell;
    }
  }
}

function tableRow(fields) {
  const row = el("tr");
  for (const field of fields) {
    const cell = el("td");
    if (field instanceof Node) cell.append(field);
    else cell.textContent = field;
    row.append(cell);
  }
  return row;
}

function table(id, rows, width, message = t("Sin resultados en el periodo.")) {
  const empty = el("tr"), cell = el("td", message);
  cell.colSpan = width;
  empty.append(cell);
  $(id).replaceChildren(...(rows.length ? rows : [empty]));
}

const fileColors = new Map([
  ["java", "orange"], ["kt", "violet"], ["kts", "violet"], ["scala", "rose"],
  ["r", "blue"], ["py", "blue"], ["pyi", "blue"], ["rb", "rose"],
  ["js", "gold"], ["jsx", "gold"], ["mjs", "gold"], ["ts", "blue"], ["tsx", "blue"],
  ["html", "orange"], ["css", "violet"], ["scss", "rose"], ["sql", "cyan"],
  ["md", "violet"], ["markdown", "violet"], ["rmd", "violet"], ["txt", "gray"],
  ["json", "gold"], ["yaml", "rose"], ["yml", "rose"], ["xml", "orange"], ["toml", "violet"],
  ["c", "blue"], ["cpp", "blue"], ["h", "blue"], ["cs", "green"], ["rs", "orange"], ["go", "cyan"],
  ["png", "green"], ["jpg", "green"], ["jpeg", "green"], ["webp", "green"], ["svg", "cyan"],
  ["sh", "green"], ["fish", "green"], ["docker", "cyan"], ["dockerignore", "cyan"], ["gitignore", "gray"],
]);
const namedFileTypes = new Map([
  ["dockerfile", "docker"], [".dockerignore", "dockerignore"], [".gitignore", "gitignore"],
  ["makefile", "make"],
]);

function fileType(path) {
  const name = path.slice(path.lastIndexOf("/") + 1).toLowerCase();
  const dot = name.lastIndexOf(".");
  return namedFileTypes.get(name) || (dot > 0 && dot < name.length - 1 ? name.slice(dot + 1) : "");
}

function fileTag(type) {
  const label = el("span", type || t("sin ext."), "file-tag");
  const fallback = ["blue", "orange", "violet", "green", "rose", "cyan"];
  let hash = 0;
  for (const char of type) hash = (hash * 31 + char.codePointAt(0)) >>> 0;
  label.dataset.tone = type ? fileColors.get(type) || fallback[hash % fallback.length] : "gray";
  label.title = type || t("Archivo sin extensión");
  return label;
}

function fileNameWithTag(path) {
  const file = el("div", undefined, "file-name");
  file.append(el("span", path), fileTag(fileType(path)));
  return file;
}

function commitFileTags(files) {
  if (!files.length) {
    const empty = el("span", "—", "neutral");
    empty.setAttribute("aria-label", t("Sin archivos incluidos"));
    return empty;
  }
  const types = [...new Set(files.map(([path]) => fileType(path)))].sort((a, b) => a.localeCompare(b, uiLocale));
  const stack = el("div", undefined, "file-tag-list");
  stack.append(...types.map(fileTag));
  return stack;
}

async function loadTable(id, width, url, options, renderRows) {
  const key = JSON.stringify([url, options?.body, state.revision, state.avatarRevision]);
  const current = tableRequests[id];
  if (current?.key === key) {
    if (current.result) renderRows(current.result);
    return;
  }
  const request = {key};
  tableRequests[id] = request;
  table(id, [], width, t("Cargando…"));
  try {
    request.result = await api(url, options);
    if (tableRequests[id] === request) renderRows(request.result);
  } catch (error) {
    if (tableRequests[id] === request) {
      tableRequests[id] = null;
      table(id, [], width, error.message);
    }
  }
}

function renderFiles({from, to, rows}) {
  if (!rows.length) {
    tableRequests.files = null;
    table("files", [], 4);
    return;
  }
  const url = repositoryUrl("/api/files", {branch: state.data.branch, language: state.data.language, from, to});
  const options = {method: "POST", headers: {"Content-Type": "application/json", "X-RepoGlint-Action": "query"},
    body: JSON.stringify({authors: state.authors ? [...state.authors].sort() : null})};
  void loadTable("files", 4, url, options, ranks => {
    const rank = ranks[$("file-sort").value];
    table("files", rank.map(file => tableRow([fileNameWithTag(file.path), el("span", fmt(file.added), "added"),
      el("span", fmt(file.deleted), "deleted"), el("span", fmt(file.commits), "count")])), 4);
  });
}

function renderHistory() {
  const rows = state.rows;
  const pages = Math.ceil(rows.length / pageSize);
  $("prev").disabled = state.page === 0;
  $("next").disabled = state.page + 1 >= pages;
  $("page").textContent = pages ? t("Página ") + (state.page + 1) + t(" de ") + pages : "0 commits";
  const start = state.page * pageSize;
  const page = rows.slice(start, start + pageSize);
  if (!page.length) {
    tableRequests.history = null;
    table("history", [], 6);
    return;
  }
  const url = repositoryUrl("/api/history", {branch: state.data.branch, language: state.data.language});
  const hashes = new URLSearchParams(page.map(row => ["sha", row.hash]));
  void loadTable("history", 6, url + "&" + hashes, undefined, ({commits}) => {
    const authors = new Map(page.map(row => [row.hash, row.author]));
    table("history", commits.map(row => {
      const link = githubLink(row.subject || row.hash.slice(0, 8), state.data.repo + "/commit/" + row.hash);
      const commit = el("div");
      commit.append(link, el("small", row.hash.slice(0, 8) + (row.merge ? " · merge" : "")));
      return tableRow([asDateTime(row.date), authors.get(row.hash), commit, commitFileTags(row.files),
        el("span", fmt(row.added), "added"), el("span", fmt(row.deleted), "deleted")]);
    }), 6);
  });
}

function teamMembers(rows) {
  return Array.from(group(rows, "identity"), ([identity, items]) => ({
    identity, name: items[0].author, ...metrics(items),
  }));
}

function standings(people, metric = "churn") {
  const sorted = [...people].sort((a, b) => b[metric] - a[metric] || a.name.localeCompare(b.name, uiLocale));
  let position = 0;
  return sorted.map((person, i) => {
    if (!i || person[metric] !== sorted[i - 1][metric]) position = i + 1;
    return {...person, position};
  });
}
 
function netColor(value) {
  return value > 0 ? "added" : value < 0 ? "deleted" : "neutral";
}

function rankMovement(person, previous) {
  const marker = el("span", "—", "rank-move neutral");
  marker.title = t("Sin datos con los que comparar");
  if (!previous.size) return marker;
  const old = previous.get(person.identity);
  if (old === undefined) {
    marker.textContent = t("Nuevo");
    marker.className = "rank-move rank-new";
    marker.title = t("Sin actividad en el periodo anterior");
    return marker;
  }
  const change = old - person.position;
  marker.textContent = change ? (change > 0 ? "↑ " : "↓ ") + fmt(Math.abs(change)) : "→";
  marker.classList.add(change > 0 ? "added" : change < 0 ? "deleted" : "neutral");
  if (change) marker.classList.remove("neutral");
  marker.title = t("Antes: puesto ") + old + t(" · Ahora: puesto ") + person.position;
  marker.setAttribute("aria-label", change
    ? (change > 0 ? t("Sube ") : t("Baja ")) + fmt(Math.abs(change)) + (Math.abs(change) === 1 ? t(" puesto") : t(" puestos"))
    : t("Mismo puesto"));
  return marker;
}

function rankEntry(person, previous, total, profiles) {
  const entry = el("li", undefined, "rank-entry");
  entry.dataset.place = person.position;
  const position = el("span", "#" + fmt(person.position), "rank-position");
  position.setAttribute("aria-label", t("Puesto ") + person.position);

  const profile = el("div", undefined, "rank-person");
  const initials = person.name.trim().split(/\s+/).slice(0, 2).map(word => [...word][0]).join("").toUpperCase();
  const avatar = el("span", initials, "rank-avatar");
  avatar.setAttribute("aria-hidden", "true");
  const names = el("div", undefined, "rank-names");
  names.append(el("strong", person.name));
  if (Object.hasOwn(profiles, person.identity)) {
    const image = el("img");
    image.alt = "";
    image.loading = "lazy";
    image.onerror = () => image.remove();
    image.src = avatarUrl(person.identity);
    avatar.append(image);
    const handle = profiles[person.identity];
    if (handle) names.append(githubLink("@" + handle, encodeURIComponent(handle)));
  }
  profile.append(avatar, names);

  const score = el("div", undefined, "rank-score");
  score.append(el("span", "Code churn"),
    el("strong", fmt(person.churn)));
  const share = total ? person.churn / total : 0;
  const indicator = el("div", undefined, "rank-share");
  const caption = el("p", undefined, "rank-share-caption");
  caption.append(el("span", t("Parte del total")), el("strong", percent.format(share)));
  const bar = el("span", undefined, "rank-track"), fill = el("span", undefined, "rank-fill");
  bar.setAttribute("role", "progressbar");
  bar.setAttribute("aria-label", t("Porcentaje del code churn del repositorio"));
  bar.setAttribute("aria-valuenow", (100 * share).toFixed(2));
  fill.style.width = (100 * share) + "%";
  bar.append(fill);
  indicator.append(caption, bar);

  const metrics = el("dl", undefined, "rank-metrics");
  for (const [label, value, tone] of [
    [t("Añadidas"), person.added, "added"], [t("Borradas"), person.deleted, "deleted"],
    ["Commits", person.commits, "count"],
    [t("Archivos"), person.files, "neutral"],
  ]) {
    const metric = el("div");
    metric.append(el("dt", label), el("dd", fmt(value), tone));
    metrics.append(metric);
  }

  const change = rankMovement(person, previous);
  entry.append(position, profile, score, indicator, change, metrics);
  return entry;
}

async function loadRanking(data) {
  const version = JSON.stringify([state.repoId, data.language, data.updated, data.avatar_revision, data.today]);
  if (state.rankingVersion === version) return;
  state.rankingVersion = version;
  if (state.rankingLanguage !== data.language) {
    $("ranking-podium").replaceChildren();
    $("ranking-list").replaceChildren();
    $("ranking-empty").hidden = false;
    $("ranking-empty").textContent = t("Cargando ranking…");
    $("rank-scope").textContent = t("Historial completo de todas las ramas · ") + t(data.languages[data.language]);
    $("rank-total").textContent = "";
    $("ranking-period").textContent = "";
  }
  try {
    const result = await api(repositoryUrl("/api/ranking", {language: data.language}));
    if (state.rankingVersion === version && state.language === result.language) renderRanking(result);
  } catch {
    if (state.rankingVersion !== version) return;
    state.rankingVersion = null;
    $("ranking-empty").hidden = false;
    $("ranking-empty").textContent = t("No se pudo cargar el ranking.");
  }
}

function renderRanking(result) {
  renderRepositoryOverview(result);
  const ranked = standings(result.members);
  const previous = new Map(standings(result.members.filter(person => person.prior_commits), "prior_churn")
    .map(person => [person.identity, person.position]));
  const note = $("ranking-period");
  note.textContent = previous.size
    ? t("Movimiento respecto al ranking acumulado hasta el ") + fullDay.format(millis(result.before)) + "."
    : t("Sin actividad de hace 30 días para comparar puestos.");
  $("rank-total").textContent = churnTotal(result.total);
  state.rankingLanguage = result.language;
  const entries = ranked.map(person => rankEntry(person, previous, result.total, result.profiles));
  $("ranking-podium").replaceChildren(...entries.slice(0, 3));
  $("ranking-list").replaceChildren(...entries.slice(3));
  $("ranking-empty").hidden = entries.length > 0;
  $("ranking-empty").textContent = t("Sin contribuciones en este lenguaje.");
  $("ranking-podium").hidden = !entries.length;
  $("ranking-list").hidden = entries.length <= 3;
}

function render() {
  if (!state.data) return;
  hideTooltip();
  state.charts = [];
  const {from, to, rows, valid} = selection();
  state.rows = rows;
  state.page = Math.min(state.page, Math.max(0, Math.ceil(rows.length / pageSize) - 1));
  const hasAuthors = $("authors").childElementCount > 0;
  const authorToggle = $("all-authors");
  authorToggle.disabled = !hasAuthors;
  authorToggle.textContent = hasAuthors && state.authors === null ? t("Deseleccionar todos") : t("Seleccionar todos");
  $("author-summary-text").textContent = !hasAuthors ? t("Sin autores") :
    state.authors === null ? t("Todos") : state.authors.size ? fmt(state.authors.size) + t(" seleccionados") : t("Ninguno");
  $("range").textContent = valid ? formatDate(from) + " – " + formatDate(to) : "";
  $("empty").hidden = valid && rows.length > 0;
  $("empty").textContent = !valid ? t("Elige un rango de fechas válido.") :
    !state.revision ? t("Los datos aparecerán cuando termine la primera sincronización.") : t("No hay commits con estos filtros.");
  const summary = metrics(rows);
  const labels = [
    ["Commits", fmt(summary.commits), "count"], [t("Añadidas"), fmt(summary.added), "added"],
    [t("Borradas"), fmt(summary.deleted), "deleted"], [t("Líneas del proyecto"), state.data.project_lines === null ? "—" : fmt(state.data.project_lines), "modified"],
    [t("Saldo neto"), signed(summary.net), netColor(summary.net)],
  ];
  $("metrics").replaceChildren(...labels.map(([label, value, cls]) => {
    const metric = el("div", undefined, "metric");
    metric.append(el("p", label), el("strong", value, cls));
    if (label === t("Líneas del proyecto") && state.data.project_branch) {
      metric.append(el("small", state.data.project_branch));
    }
    return metric;
  }));

  const dates = valid ? buckets(from, to) : [];
  const aggregates = dates.length ? collectBuckets(rows, from, dates) : [];
  const dateLabels = dates.map(date => date.label);
  const dateTitles = dates.map(({start, end}) => {
    const first = fullDay.format(millis(start));
    return start === end ? first : first + " – " + fullDay.format(millis(end));
  });
  const byCommits = $("daily-metric").value === "commits";
  const churnLabel = "Code churn";
  const label = byCommits ? "Commits" : churnLabel;
  const overall = byCommits ? summary.commits : summary.added + summary.deleted;
  const unit = byCommits ? (overall === 1 ? "commit" : "commits")
    : (overall === 1 ? t("línea de código modificado") : t("líneas de código modificado"));
  $("daily-title").textContent = label + (dates.some(date => date.start !== date.end) ? t(" por periodo") : t(" por día"));
  $("daily-total").replaceChildren(el("strong", fmt(overall)), document.createTextNode(" " + unit));
  const dailyMetrics = aggregates.map(metrics);
  const values = dailyMetrics.map(item => byCommits ? item.commits : item.added + item.deleted);
  const mainPaint = byCommits ? "--commits" : "--chart";
  chart("daily-activity", dateLabels, [
    {label, paint: mainPaint, end: byCommits ? "--commits-end" : "--chart-end", values},
  ], {
    bars: true, description: label + t(" por fecha o intervalo"), titles: dateTitles,
    entries: dailyMetrics.map((item, i) => [
      [label, values[i], mainPaint],
      [t("Añadidas"), item.added, "--add-chart"],
      [t("Borradas"), item.deleted, "--del-chart"],
      byCommits ? [churnLabel, item.added + item.deleted] : ["Commits", item.commits],
    ]),
  });
  activityChart("daily", dateLabels, aggregates, t("Líneas añadidas y eliminadas por periodo"), dateTitles);
  const detail = detailSelection(valid ? from : null, valid ? to : null, rows);
  renderCalendar(valid ? from : null, valid ? to : null, group(rows, "day"), detail);
  const byHour = group(detail.rows, "hour");
  const hours = Array.from({length: 24}, (_, hour) => String(hour).padStart(2, "0") + ":00");
  const hourSummary = {
    day: t("Cada hora muestra las líneas añadidas y borradas de ese día."),
    week: t("Cada hora suma las líneas añadidas y borradas a esa hora en todos los días incluidos de la semana."),
    period: t("Cada hora suma las líneas añadidas y borradas a esa hora en todos los días del periodo."),
  };
  $("hour-subtitle").textContent = detail.label + ". " + hourSummary[detail.scope];
  const heatSummary = detail.scope === "day"
    ? t("Cada celda cuenta los commits de esa hora.")
    : t("Cada celda cuenta los commits del día de la semana y la hora indicados.");
  $("heat-subtitle").textContent = detail.label + ". " + heatSummary;
  const hourTitles = detail.scope === "period" ? hours : hours.map(hour => detail.label + " · " + hour);
  activityChart("hourly", hours, hours.map((_, hour) => byHour.get(hour) || []),
    t("Líneas añadidas y borradas por hora"), hourTitles);
  renderHeat(detail);

  const balance = $("balance-total");
  balance.textContent = signed(summary.net);
  balance.className = netColor(summary.net);
  let net = 0;
  chart("balance", dateLabels, [{label: t("Saldo acumulado"), paint: "--balance", values: dailyMetrics.map(item => net += item.net)}],
    {description: t("Saldo neto acumulado por periodo"), titles: dateTitles, area: true});
  const people = teamMembers(rows);
  const byCommitsTeam = $("team-metric").value === "commits";
  const contribution = items => byCommitsTeam ? items.length : items.reduce((count, row) => count + row.added + row.deleted, 0);
  const byIdentity = aggregates.map(items => group(items, "identity"));
  $("team-subtitle").textContent = byCommitsTeam ? t("Commits de cada integrante.") : t("Code churn de cada integrante.");
  people.sort((a, b) => (byCommitsTeam ? b.commits - a.commits : (b.added + b.deleted) - (a.added + a.deleted))
    || a.name.localeCompare(b.name, uiLocale));
  const series = people.map((person, i) => ({
    ...person, label: person.name, paint: color(i), values: byIdentity.map(map => contribution(map.get(person.identity) || [])),
  }));
  $("team-legend").replaceChildren(...series.map(item => {
    const button = el("button", undefined, "secondary");
    const key = el("i", undefined, "series-key");
    key.style.color = item.paint;
    button.append(key, el("span", item.label));
    button.setAttribute("aria-pressed", String(!state.hiddenSeries.has(item.identity)));
    button.onclick = () => {
      if (!state.hiddenSeries.delete(item.identity)) state.hiddenSeries.add(item.identity);
      render();
      [...$("team-legend").children][series.indexOf(item)]?.focus();
    };
    return button;
  }));
  chart("timeline", dateLabels, series.filter(item => !state.hiddenSeries.has(item.identity)),
    {description: t("Evolución del equipo por ") + (byCommitsTeam ? "commits" : "code churn"), titles: dateTitles});
  renderFiles({from, to, rows});
  renderHistory();
  state.charts.forEach(draw);
}

function resetView(clearDetail = true) {
  state.page = 0;
  if (clearDetail) {
    state.calendarMonth = state.selected = null;
    state.detailScope = "period";
  }
  render();
}

setTheme();
for (const id of ["daily-metric", "team-metric"]) {
  const select = $(id);
  const key = "repoglint-" + id;
  select.value = preferences.getItem(key) === "commits" ? "commits" : "lines";
  select.onchange = () => {
    preferences.setItem(key, select.value);
    render();
  };
}
$("theme").onclick = () => {
  preferences.setItem("repoglint-theme", document.documentElement.dataset.theme === "dark" ? "light" : "dark");
  setTheme();
  render();
};
$("language").onchange = () => {
  if (!state.repoId) return;
  state.language = $("language").value;
  preferences.setItem(repositoryLanguageKey(state.repoId), state.language);
  state.rankingVersion = null;
  state.rankingLanguage = null;
  state.page = 0;
  void loadData(state.changedBranch ? $("branch").value : undefined);
};
$("branch").onchange = () => {
  state.changedBranch = true;
  state.calendarMonth = state.selected = null;
  state.detailScope = "period";
  state.page = 0;
  loadData($("branch").value);
};
$("all-authors").onclick = () => {
  state.authors = state.authors === null ? new Set() : null;
  renderAuthorOptions();
  resetView(false);
};
$("period").onchange = () => {
  const custom = $("period").value === "custom";
  if (custom && !$("from").value && state.data) {
    $("to").value = state.data.today;
    $("from").value = offset(state.data.today, -29);
  }
  document.querySelectorAll(".custom").forEach(field => { field.hidden = !custom; });
  resetView();
};
for (const id of ["from", "to"]) $(id).onchange = resetView;
$("clear-day").onclick = () => selectDetail("period", null);
$("detail-scope").onchange = () => selectDetail($("detail-scope").value, $("detail-date").value || null);
$("detail-date").onchange = () => {
  const input = $("detail-date");
  if (input.value && input.checkValidity()) selectDetail(state.detailScope, input.value);
};
$("older").onclick = () => { state.calendarMonth = shiftMonth(state.calendarMonth, -1); render(); };
$("newer").onclick = () => { state.calendarMonth = shiftMonth(state.calendarMonth, 1); render(); };
$("file-sort").onchange = () => { if (state.data) renderFiles(selection()); };
$("prev").onclick = () => { state.page--; renderHistory(); };
$("next").onclick = () => { state.page++; renderHistory(); };
$("refresh").onclick = () => loadStatus(true);
$("refresh-all").onclick = syncAll;
window.addEventListener("resize", () => { hideTooltip(); state.charts.forEach(draw); });
window.addEventListener("scroll", () => hideTooltip(), {capture: true, passive: true});
document.addEventListener("keydown", event => { if (event.key === "Escape") hideTooltip(); });
document.addEventListener("visibilitychange", () => scheduleStatus(0));
