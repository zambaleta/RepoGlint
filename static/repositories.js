"use strict";

const management = {repositories: [], folders: [], tokens: [], editRepo: null, editToken: null};

function managementMessage(message, error = false) {
  const box = $("manage-message");
  box.textContent = message;
  box.classList.toggle("empty", !error);
  box.hidden = !message;
}

function manageRequest(path, method, data) {
  return api(path, {
    method,
    headers: {"Content-Type": "application/json", "X-RepoGlint-Action": "manage"},
    body: data === undefined ? undefined : JSON.stringify(data),
  });
}

function actionButton(text, handler, label = text) {
  const button = el("button", text, "secondary");
  button.type = "button";
  button.setAttribute("aria-label", label);
  button.onclick = handler;
  return button;
}

function showManagementTab(tab, repo) {
  const tabs = {repos: ["tab-repositories", "manage-repositories"], tokens: ["tab-tokens", "manage-tokens"],
    authors: ["tab-authors", "manage-authors"]};
  if ($("sharing-panel")) tabs.sharing = ["access-settings", "sharing-panel"];
  for (const [key, [button, panel]] of Object.entries(tabs)) {
    $(button).setAttribute("aria-pressed", String(key === tab));
    $(panel).hidden = key !== tab;
  }
  managementMessage("");
  if (tab === "authors") {
    const selected = repo || management.repositories.find(item => item.id === (authorEditor.repo?.id || state.repoId))
      || management.repositories[0];
    renderAuthorshipRepositories();
    void openAuthorship(selected);
  }
}

function resetRepoForm() {
  const form = $("repo-form");
  management.editRepo = null;
  form.reset();
  form.elements.slug.disabled = false;
  $("repo-form-title").textContent = $("repo-save").textContent = t("Añadir repositorio");
  $("repo-cancel").hidden = true;
}

function resetTokenForm() {
  const form = $("token-form");
  management.editToken = null;
  form.reset();
  form.elements.token.required = true;
  $("token-form-title").textContent = $("token-save").textContent = t("Guardar token");
  $("token-cancel").hidden = true;
  $("token-help").textContent = t("Usa un PAT con acceso de solo lectura al contenido. Puedes asignarlo a varios repositorios.");
}

function listEntry(name, detail, actions) {
  const item = el("li", undefined, "managed-row");
  const info = el("div", undefined, "managed-info");
  info.append(el("strong", name), el("small", detail));
  const buttons = el("div", undefined, "managed-actions");
  buttons.append(...actions);
  item.append(info, buttons);
  return item;
}

async function changeManagement(button, operation) {
  button.disabled = true;
  managementMessage("");
  try {
    await operation();
  } catch (error) {
    managementMessage(error.message, true);
  } finally {
    button.disabled = false;
  }
}

function renderRepositorySections(container, repositories, createRow) {
  const closed = new Set([...container.querySelectorAll("details:not([open])")].map(item => item.dataset.folder));
  const groups = group(repositories, repo => repo.folder);
  const makeList = repos => {
    const list = el("ul", undefined, "managed-list");
    list.append(...repos.map(createRow));
    return list;
  };
  const sections = [];
  if (groups.has("")) sections.push(makeList(groups.get("")));
  for (const folder of management.folders) {
    const repos = groups.get(folder) || [];
    const details = el("details");
    details.dataset.folder = folder;
    details.open = !closed.has(folder);
    const heading = el("summary");
    heading.append(el("span", folder), el("span", fmt(repos.length), "folder-count"));
    details.append(heading, repos.length ? makeList(repos) : el("p", t("Carpeta vacía"), "folder-empty"));
    sections.push(details);
  }
  container.replaceChildren(...sections);
}

function renderAuthorshipRepositories() {
  renderRepositorySections($("authorship-repositories"), management.repositories, repo => {
    const item = el("li");
    const choose = actionButton(repo.slug, () => { void openAuthorship(repo); });
    choose.dataset.repo = repo.id;
    choose.setAttribute("aria-pressed", String(repo.id === authorEditor.repo?.id));
    item.append(choose);
    return item;
  });
}

function renderManagement() {
  const {repositories, tokens} = management;
  const repoList = $("managed-repos"), tokenList = $("managed-tokens");
  const selector = $("repo-form").elements.token_id;
  const saved = selector.value;
  selector.replaceChildren(new Option(t("Público · sin token"), ""),
    ...tokens.map(token => new Option(token.label, token.id)));
  selector.value = tokens.some(token => token.id === saved) ? saved : "";
  const folderSelector = $("repo-form").elements.folder;
  const selectedFolder = folderSelector.value;
  folderSelector.replaceChildren(new Option(t("Sin carpeta"), ""),
    ...management.folders.map(folder => new Option(folder)));
  folderSelector.value = management.folders.includes(selectedFolder) ? selectedFolder : "";
  renderRepositorySections(repoList, repositories, repo => {
    const label = tokens.find(token => token.id === repo.token_id)?.label;
    const open = actionButton(state.repoId === repo.id ? t("Abierto") : t("Abrir"), () => {
      $("manage-dialog").close();
      void openRepository(repo.id);
    }, t("Abrir ") + repo.slug);
    open.disabled = state.repoId === repo.id;
    const edit = actionButton(t("Editar"), () => {
      const form = $("repo-form");
      management.editRepo = repo.id;
      form.elements.slug.value = repo.slug;
      form.elements.slug.disabled = true;
      form.elements.token_id.value = repo.token_id || "";
      form.elements.folder.value = repo.folder || "";
      $("repo-form-title").textContent = t("Editar repositorio");
      $("repo-save").textContent = t("Guardar cambios");
      $("repo-cancel").hidden = false;
      (demo ? form.elements.folder : form.elements.token_id).focus();
    }, t("Editar ") + repo.slug);
    const author = actionButton(t("Autoría"), () => showManagementTab("authors", repo), t("Autoría de ") + repo.slug);
    const remove = actionButton(t("Quitar"), event => {
      if (!confirm(t("¿Quitar ") + repo.slug + t(demo ? " de esta demostración?" : " y sus datos locales de RepoGlint? El repositorio de GitHub se conserva."))) return;
      void changeManagement(event.currentTarget, async () => {
        await manageRequest("/api/repositories/" + repo.id, "DELETE");
        if (management.editRepo === repo.id) resetRepoForm();
        await refreshRepositories();
        managementMessage(t("Repositorio quitado."));
      });
    }, t("Quitar ") + repo.slug);
    remove.classList.add("danger-text");
    return listEntry(repo.slug, label || t(demo ? "Repositorio ficticio" : "Público · sin token"), [open, edit, author, remove]);
  });
  renderAuthorshipRepositories();
  tokenList.replaceChildren(...tokens.map(token => {
    const edit = actionButton(t("Editar"), () => {
      const form = $("token-form");
      management.editToken = token.id;
      form.elements.label.value = token.label;
      form.elements.token.value = "";
      form.elements.token.required = Boolean(token.needs_replacement);
      $("token-form-title").textContent = t("Editar token");
      $("token-save").textContent = t("Guardar cambios");
      $("token-help").textContent = t(token.needs_replacement ? "Introduce un PAT nuevo para los repositorios asociados." :
        "Deja el token en blanco si solo quieres cambiar el nombre.");
      $("token-cancel").hidden = false;
      form.elements.label.focus();
    }, t("Editar ") + token.label);
    const remove = actionButton(t("Quitar"), event => {
      if (!confirm(t("¿Quitar el token guardado «") + token.label + t("» de RepoGlint?"))) return;
      void changeManagement(event.currentTarget, async () => {
        await manageRequest("/api/tokens/" + token.id, "DELETE");
        if (management.editToken === token.id) resetTokenForm();
        await refreshRepositories();
        managementMessage(t("Token quitado."));
      });
    }, t("Quitar token ") + token.label);
    remove.classList.add("danger-text");
    remove.disabled = token.uses > 0;
    if (remove.disabled) remove.title = t("Cambia el token en los repositorios que lo usan antes de quitarlo.");
    const uses = token.uses === 1 ? t("1 repositorio") : fmt(token.uses) + t(" repositorios");
    const detail = token.needs_replacement ? t("Pendiente de sustitución") + " · " + uses : uses;
    return listEntry(token.label, detail, [edit, remove]);
  }));
}

async function refreshRepositories(preferred) {
  const data = await api("/api/repositories");
  management.repositories = data.repositories;
  management.tokens = data.tokens || [];
  management.folders = data.folders || [];
  const vaultMessage = $("token-vault-message");
  vaultMessage.textContent = [
    data.token_warning && t(data.token_warning),
    data.token_cleanup_pending && t("La limpieza de SQLite está pendiente. Reinicia RepoGlint cuando haya espacio disponible."),
  ].filter(Boolean).join(" ");
  vaultMessage.hidden = !vaultMessage.textContent;
  const selector = $("repo-select");
  const repos = management.repositories;
  const options = [];
  for (const [folder, items] of group(repos, repo => repo.folder || "")) {
    const choices = items.map(repo => new Option(repo.slug, repo.id));
    if (folder) {
      const set = el("optgroup");
      set.label = folder;
      set.append(...choices);
      options.push(set);
    } else options.push(...choices);
  }
  selector.replaceChildren(...(options.length ? options : [new Option(t("Sin repositorios"), "")]));
  selector.disabled = !repos.length;
  const linked = guest ? new URLSearchParams(location.search).get("repo") : null;
  const next = [preferred, state.repoId, linked, preferences.getItem("repoglint-repository")]
    .find(id => repos.some(repo => repo.id === id)) || repos[0]?.id || "";
  selector.value = next;
  if (!guest) renderManagement();
  if (!guest && !$("manage-authors").hidden && !repos.some(repo => repo.id === authorEditor.repo?.id)) {
    void openAuthorship(repos.find(repo => repo.id === next));
  }
  if (state.repoId !== next || !next) await openRepository(next);
}

function installAccountActions() {
  const panel = el("section");
  panel.id = "sharing-panel";
  panel.hidden = true;
  $("manage-dialog").append(panel);
  const tab = actionButton(t("Compartir"), () => {
    showManagementTab("sharing");
    void loadSharing();
  });
  tab.id = "access-settings";
  tab.setAttribute("aria-controls", panel.id);
  $("security-link").before(tab);
  const url = "/access?lang=" + document.documentElement.lang;
  let generation = 0;
  async function loadSharing(options) {
    const current = ++generation;
    try {
      const response = await fetch(url, {...options, headers: {"X-RepoGlint-Panel": "sharing"}});
      if (current !== generation) return;
      if (new URL(response.url).pathname === "/login") {
        location.assign(response.url);
        return;
      }
      if (!response.ok) throw Error();
      const html = new DOMParser().parseFromString(await response.text(), "text/html");
      const content = html.getElementById("sharing-content");
      if (!content) throw Error();
      if (current !== generation) return;
      panel.replaceChildren(content);
      if (options) panel.querySelector("button")?.focus();
    } catch {
      managementMessage(t("No se pudo completar la petición."), true);
    }
  }
  panel.onsubmit = event => {
    event.preventDefault();
    const form = event.target;
    const body = new URLSearchParams(new FormData(form, event.submitter));
    form.querySelectorAll("button").forEach(button => { button.disabled = true; });
    void loadSharing({method: "POST", body}).finally(() => {
      form.querySelectorAll("button").forEach(button => { button.disabled = false; });
    });
  };
  panel.onclick = event => {
    if (event.target.closest("a")) {
      event.preventDefault();
      void loadSharing();
    }
  };
  api("/api/session").then(session => {
    if (!session.authenticated) return;
    const logout = actionButton(uiLanguage === "en" ? "Log out" : "Cerrar sesión", () =>
      changeManagement(logout, async () => {
        const response = await fetch("/logout", {method: "POST", body: new URLSearchParams({csrf: session.csrf})});
        if (!response.ok || !response.redirected) throw Error(t("No se pudo completar la petición."));
        location.assign(response.url);
      }));
    $("manage-close").before(logout);
  }).catch(error => managementMessage(error.message, true));
}

function showManagement(tab = "repos") {
  if (!demo && !$("access-settings")) installAccountActions();
  showManagementTab(tab);
  if (!$("manage-dialog").open) $("manage-dialog").showModal();
  refreshRepositories().catch(error => managementMessage(error.message, true));
}

$("repo-select").onchange = () => { void openRepository($("repo-select").value); };
$("manage-open").onclick = () => showManagement();
$("empty-add").onclick = () => showManagement();
$("manage-close").onclick = () => $("manage-dialog").close();
$("manage-dialog").onclose = () => {
  resetRepoForm();
  resetTokenForm();
  showFolderForm(false);
};
$("tab-repositories").onclick = () => showManagementTab("repos");
$("tab-tokens").onclick = () => showManagementTab("tokens");
$("tab-authors").onclick = () => showManagementTab("authors");
$("repo-cancel").onclick = resetRepoForm;
$("token-cancel").onclick = resetTokenForm;

function showFolderForm(open) {
  const form = $("folder-form");
  form.hidden = !open;
  $("folder-new").setAttribute("aria-expanded", String(open));
  if (open) form.elements.name.focus();
  else form.reset();
}

$("folder-new").onclick = () => showFolderForm($("folder-form").hidden);
$("folder-cancel").onclick = () => {
  showFolderForm(false);
  $("folder-new").focus();
};
$("folder-form").onsubmit = event => {
  event.preventDefault();
  const name = $("folder-form").elements.name.value.trim();
  void changeManagement($("folder-save"), async () => {
    const result = await manageRequest("/api/folders", "POST", {name});
    showFolderForm(false);
    await refreshRepositories();
    $("folder-new").focus();
    managementMessage(t("Carpeta «") + result.name + t("» creada."));
  });
};

$("repo-form").onsubmit = event => {
  event.preventDefault();
  const values = $("repo-form").elements;
  const data = {slug: values.slug.value.trim(), token_id: values.token_id.value || null, folder: values.folder.value.trim()};
  const editing = management.editRepo;
  void changeManagement($("repo-save"), async () => {
    const result = await manageRequest("/api/repositories" + (editing ? "/" + editing : ""), editing ? "PATCH" : "POST", data);
    resetRepoForm();
    await refreshRepositories(editing ? undefined : result.id);
    if (editing === state.repoId) void loadStatus();
    managementMessage(editing ? t("Cambios guardados.") : t("Repositorio añadido. La primera sincronización ya está en cola."));
  });
};

$("token-form").onsubmit = event => {
  event.preventDefault();
  const values = $("token-form").elements;
  const data = {label: values.label.value.trim()};
  const editing = management.editToken;
  if (values.token.value.trim()) data.token = values.token.value.trim();
  values.token.value = "";
  void changeManagement($("token-save"), async () => {
    await manageRequest("/api/tokens" + (editing ? "/" + editing : ""), editing ? "PATCH" : "POST", data);
    resetTokenForm();
    await refreshRepositories();
    managementMessage(t("Token guardado."));
  });
};

refreshRepositories().catch(error => { $("repository-loading").textContent = error.message; });

if (!demo && !guest && location.hash === "#sharing") {
  showManagement();
  $("access-settings").click();
}
