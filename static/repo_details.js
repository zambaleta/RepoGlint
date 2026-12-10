"use strict";

function profilePicture(name, identity, repo = state.repoId) {
  const initials = name.trim().split(/\s+/).slice(0, 2).map(word => [...word][0]).join("").toUpperCase();
  const badge = el("span", initials || "?","rank-avatar");
  badge.setAttribute("aria-hidden", "true");
  if (identity) {
    const image = el("img");
    image.alt = "";
    image.loading = "lazy";
    image.onerror = () => image.remove();
    image.src = "/api/avatars/" + encodeURIComponent(identity) + "?" + new URLSearchParams({repo});
    badge.append(image);
  }
  return badge;
}

function overviewDate(value) {
  if (!value) return "—";
  return new Intl.DateTimeFormat(uiLocale, {
    dateStyle: "medium", timeZone: state.data?.timezone || "Europe/Madrid",
  }).format(new Date(value));
}

function renderRepositoryOverview(result) {
  const info = result.overview;
  if (!info) return;
  $("repo-facts").replaceChildren(...[
    [t("Creado en GitHub"), overviewDate(info.created)],
    [t("Primer commit"), overviewDate(info.first)],
    [t("Último commit"), overviewDate(info.last)],
    [t("Commits · ramas"), fmt(info.commits) + " · " + fmt(info.branches)],
  ].map(([label, value]) => {
    const fact = el("div", undefined, "repo-fact");
    fact.append(el("dt", label), el("dd", value));
    return fact;
  }));
  $("open-repo-link").href = "https://github.com/" + state.data.repo;
  $("repo-team-language").textContent = t(state.data.languages[result.language]);
  const cards = standings(result.members).map(person => {
    const card = el("li", undefined, "repo-person");
    const info = el("div", undefined, "repo-person-ident");
    info.append(profilePicture(person.name, Object.hasOwn(result.profiles, person.identity) && person.identity),
      el("strong", person.name));
    const numbers = el("p", fmt(person.commits) + " commits · " + churnTotal(person.churn), "repo-person-count");
    const dates = el("dl", undefined, "repo-person-dates");
    for (const [label, stamp] of [[t("Primero"), person.first], [t("Último"), person.last]]) {
      const pair = el("div");
      pair.append(el("dt", label), el("dd", overviewDate(stamp)));
      dates.append(pair);
    }
    card.append(info, numbers, dates);
    return card;
  });
  $("repo-people").replaceChildren(...(cards.length ? cards : [el("li", t("Sin contribuciones con este lenguaje."), "muted")]));
}

const treeState = {repo: null, branch: "", updated: null, epoch: 0, search: 0};
const treeSizes = new Intl.NumberFormat(uiLocale, {maximumFractionDigits: 1});
let treeTimer;

function scopeTree(data) {
  const branch = data.branch || data.default;
  const changed = treeState.repo !== state.repoId || treeState.branch !== branch;
  if (!changed && treeState.updated === data.updated) return;
  treeState.repo = state.repoId;
  treeState.branch = branch;
  treeState.updated = data.updated;
  treeState.epoch++;
  clearTimeout(treeTimer);
  if (changed) $("tree-search").value = "";
  $("repo-tree-branch").textContent = branch ? t("Rama ") + branch : t("Pendiente de sincronizar");
  $("tree-entries").replaceChildren();
  $("tree-results").replaceChildren();
  $("tree-message").textContent = "";
  updateTreeSearch();
}

function treeRequest(directory, query, page) {
  const params = {branch: treeState.branch, q: query, page};
  if (directory?.directory_hex) params.directory_hex = directory.directory_hex;
  else if (directory) params.directory = directory.path;
  return api(repositoryUrl("/api/tree", params));
}

function isCurrentTree(epoch) {
  return epoch === treeState.epoch && treeState.repo === state.repoId;
}

function treeEntry(entry, ref, searching = false) {
  const item = el("li", undefined, "tree-entry");
  const icon = el("span", undefined, entry.folder ? "tree-icon tree-icon-folder" : "tree-icon tree-icon-file");
  icon.setAttribute("aria-hidden", "true");
  if (entry.folder) {
    const button = el("button", undefined, "secondary tree-folder");
    button.type = "button";
    button.setAttribute("aria-expanded", "false");
    const arrow = el("span", undefined, "tree-arrow");
    arrow.setAttribute("aria-hidden", "true");
    button.append(arrow, icon, el("span", entry.name, "tree-folder-name"));
    const children = el("ul", undefined, "tree-entries tree-children");
    children.hidden = true;
    button.onclick = () => {
      children.hidden = !children.hidden;
      button.setAttribute("aria-expanded", String(!children.hidden));
      if (!children.hidden && !children.hasChildNodes()) void loadTreePage(children, entry);
    };
    item.append(button, children);
  } else {
    const link = el("a", undefined, "tree-file");
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.href = "https://github.com/" + state.data.repo + "/blob/" + ref + "/" +
      (entry.encoded_path || entry.path.split("/").map(encodeURIComponent).join("/"));
    const description = el("span", undefined, "tree-file-label");
    const filename = fileNameWithTag(entry.name);
    description.append(...filename.childNodes);
    if (searching && entry.path !== entry.name) {
      description.append(el("small", entry.path.slice(0, -entry.name.length - 1), "tree-file-path"));
    }
    link.append(icon, description);
    if (entry.size !== null) link.append(el("small",
      entry.size >= 1024 ? treeSizes.format(entry.size / 1024) + " KiB" : fmt(entry.size) + " B"));
    item.append(link);
  }
  return item;
}

async function loadTreePage(list, directory, page = 0, previous) {
  const epoch = treeState.epoch;
  const status = previous || el("li", undefined, "tree-list-status");
  status.textContent = t("Cargando…");
  if (!previous) list.append(status);
  try {
    const {entries, ref, pages} = await treeRequest(directory, "", page);
    if (!isCurrentTree(epoch) || !status.isConnected) return;
    if (!entries.length) {
      status.textContent = ref ? t("Esta carpeta está vacía.") : t("Pendiente de sincronizar.");
      return;
    }
    const rows = entries.map(entry => treeEntry(entry, ref));
    status.replaceWith(...rows);
    if (previous) rows[0].firstChild.focus();
    if (page + 1 < pages) treePageAction(list, directory, page + 1, t("Ver más"));
  } catch (error) {
    if (!isCurrentTree(epoch) || !status.isConnected) return;
    status.textContent = error.message;
    treePageAction(list, directory, page, t("Reintentar"), status);
  }
}

function treePageAction(list, directory, page, label, row = el("li", undefined, "tree-list-status")) {
  const button = el("button", label, "secondary");
  button.type = "button";
  button.onclick = () => { void loadTreePage(list, directory, page, row); };
  row.append(button);
  list.append(row);
}

function updateTreeSearch() {
  const query = $("tree-search").value.trim();
  $("tree-entries").hidden = Boolean(query);
  $("tree-results").hidden = !query;
  $("tree-pagination").hidden = true;
  $("tree-message").textContent = "";
  if (query) void searchTree(query, 0);
  else if (!$("tree-entries").hasChildNodes()) void loadTreePage($("tree-entries"), null);
}

async function searchTree(query, page) {
  const epoch = treeState.epoch;
  const request = ++treeState.search;
  $("tree-prev").disabled = $("tree-next").disabled = true;
  $("tree-results").replaceChildren();
  $("tree-message").textContent = t("Buscando…");
  try {
    const data = await treeRequest(null, query, page);
    if (!isCurrentTree(epoch) || request !== treeState.search) return;
    $("tree-results").replaceChildren(...data.entries.map(entry => treeEntry(entry, data.ref, true)));
    $("tree-message").textContent = data.total ? "" : t("No se encontraron archivos.");
    $("tree-pagination").hidden = data.pages < 2;
    $("tree-page").textContent = fmt(data.page + 1) + t(" de ") + fmt(data.pages) + " · " + fmt(data.total) + t(" archivos");
    $("tree-prev").disabled = data.page <= 0;
    $("tree-next").disabled = data.page + 1 >= data.pages;
    $("tree-prev").onclick = () => { void searchTree(query, data.page - 1); };
    $("tree-next").onclick = () => { void searchTree(query, data.page + 1); };
  } catch (error) {
    if (isCurrentTree(epoch) && request === treeState.search) $("tree-message").textContent = error.message;
  }
}

$("tree-search").oninput = () => {
  clearTimeout(treeTimer);
  treeState.search++;
  $("tree-prev").disabled = $("tree-next").disabled = true;
  treeTimer = setTimeout(updateTreeSearch, 200);
};

const treeDialog = $("tree-dialog");
const treePanel = $("repo-tree");
const treeExpand = $("tree-expand");
const treeViewport = treePanel.querySelector(".tree-viewport");
const treePlaceholder = el("div", undefined, "tree-placeholder");
treePlaceholder.setAttribute("aria-hidden", "true");
let compactTreeScroll = 0;

treeExpand.onclick = () => {
  if (treeDialog.open) {
    treeDialog.close();
    return;
  }
  compactTreeScroll = treeViewport.scrollTop;
  treePlaceholder.style.height = treePanel.offsetHeight + "px";
  treePanel.replaceWith(treePlaceholder);
  treeDialog.append(treePanel);
  treeExpand.removeAttribute("aria-haspopup");
  $("tree-expand-label").textContent = t("Salir");
  $("tree-expand-icon").textContent = "×";
  treeDialog.showModal();
  treeExpand.focus({preventScroll: true});
  treeViewport.scrollTop = compactTreeScroll;
};

treeDialog.addEventListener("keydown", event => {
  if (event.key === "Escape") {
    event.preventDefault();
    treeDialog.close();
  }
});

treeDialog.addEventListener("close", () => {
  // The dialog is hidden by the time this event runs.
  treePlaceholder.replaceWith(treePanel);
  treeViewport.scrollTop = compactTreeScroll;
  treeExpand.setAttribute("aria-haspopup", "dialog");
  $("tree-expand-label").textContent = t("Ampliar");
  $("tree-expand-icon").textContent = "⛶";
  treeExpand.focus({preventScroll: true});
});
