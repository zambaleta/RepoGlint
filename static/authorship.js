"use strict";

const authorEditor = {repo: null, identities: [], groups: [], editing: null, request: 0};

function authorNotice(message, error = false) {
  const status = $("authorship-status");
  status.textContent = message;
  status.hidden = !message;
  status.classList.toggle("empty", !error);
}

function authorshipPath(group) {
  return "/api/authorship" + (group ? "/" + encodeURIComponent(group) : "") + "?" +
    new URLSearchParams({repo: authorEditor.repo?.id || ""});
}

async function openAuthorship(repo) {
  const request = ++authorEditor.request;
  authorEditor.repo = repo;
  for (const button of $("authorship-repositories").querySelectorAll("[data-repo]")) {
    button.setAttribute("aria-pressed", String(button.dataset.repo === repo?.id));
  }
  $("authorship-form").hidden = true;
  $("authorship-groups").replaceChildren();
  $("authorship-new").disabled = true;
  $("authorship-repo").textContent = repo?.slug || t("Selecciona un repositorio");
  authorNotice(repo ? t("Cargando identidades…") : t("Añade un repositorio para gestionar su autoría."));
  if (!repo) return;
  try {
    const data = await api(authorshipPath());
    if (request === authorEditor.request) updateAuthorship(data);
  } catch (error) {
    if (request === authorEditor.request) authorNotice(error.message, true);
  }
}

function updateAuthorship(data) {
  authorEditor.identities = data.identities;
  authorEditor.groups = data.groups;
  $("authorship-form").hidden = true;
  $("authorship-new").disabled = data.identities.length < 2;
  authorNotice(data.identities.length < 2 ? t("La agrupación necesita dos identidades de Git.") : "");
  const rows = data.groups.map(group => listEntry(group.name, fmt(group.members.length) + t(" identidades reunidas"), [
    actionButton(t("Editar"), () => editAuthorship(group), t("Editar ") + group.name),
    actionButton(t("Separar"), () => {
      if (confirm(t("¿Deshacer la agrupación de ") + group.name + t("? Sus commits seguirán en RepoGlint."))) {
        void saveAuthorship("DELETE", undefined, group.id);
      }
    }, t("Separar ") + group.name),
  ]));
  $("authorship-groups").replaceChildren(...rows);
}

function editAuthorship(group) {
  authorEditor.editing = group?.id || null;
  $("authorship-form-title").textContent = group ? t("Editar agrupación") : t("Unir identidades");
  $("authorship-name").value = group?.name || "";
  const selected = new Set(group?.members || []);
  const used = new Set(authorEditor.groups.filter(item => item.id !== group?.id).flatMap(item => item.members));
  const candidates = $("author-candidates");
  candidates.replaceChildren(...authorEditor.identities.map(item => {
    const label = el("label", undefined, "author-candidate");
    const input = el("input");
    input.type = "checkbox";
    input.value = item.id;
    input.checked = selected.has(item.id);
    input.disabled = used.has(item.id);
    input.onchange = () => updateAuthorPreview();
    const meta = el("div");
    meta.append(el("strong", item.name),
      el("small", [item.login ? "@" + item.login : "", ...item.aliases, fmt(item.commits) + " commits"].filter(Boolean).join(" · ")));
    label.append(input, profilePicture(item.name, item.avatar, authorEditor.repo.id), meta);
    return label;
  }));
  $("authorship-form").hidden = false;
  updateAuthorPreview(group?.avatar || "");
}

function selectedAuthors() {
  const ids = new Set([...$("author-candidates").querySelectorAll(":checked")].map(input => input.value));
  return authorEditor.identities.filter(item => ids.has(item.id));
}

function updateAuthorPreview(preferred = $("authorship-avatar").value) {
  const chosen = selectedAuthors();
  $("authorship-names").replaceChildren(...[...new Set(chosen.map(item => item.name))].map(name => new Option(name)));
  const select = $("authorship-avatar");
  select.replaceChildren(new Option(t("Mostrar iniciales"), ""), ...chosen.filter(item => item.avatar)
    .map(item => new Option(item.login ? "@" + item.login : item.name, item.id)));
  select.value = chosen.some(item => item.avatar && item.id === preferred) ? preferred : "";
  const photo = chosen.find(item => item.id === select.value)?.avatar;
  const name = $("authorship-name").value.trim() || chosen[0]?.name || t("Nombre visible");
  const preview = profilePicture(name, photo, authorEditor.repo.id);
  $("authorship-preview-avatar").replaceChildren(...preview.childNodes);
  $("authorship-preview-name").textContent = name;
  $("authorship-preview-count").textContent = fmt(chosen.reduce((sum, item) => sum + item.commits, 0)) + " commits";
  $("authorship-save").disabled = chosen.length < 2;
}

async function saveAuthorship(method, values, group) {
  const repo = authorEditor.repo.id, request = authorEditor.request, submit = $("authorship-save");
  submit.disabled = true;
  try {
    const response = await manageRequest(authorshipPath(group), method, values);
    if (request === authorEditor.request) {
      updateAuthorship(response);
      authorNotice(method === "DELETE" ? t("Agrupación separada.") : t("Agrupación guardada."));
    } else if (authorEditor.repo?.id === repo) {
      void openAuthorship(authorEditor.repo);
    }
    if (repo === state.repoId) {
      state.authors = null;
      state.rankingVersion = null;
      void loadData(state.changedBranch ? $("branch").value : undefined);
    }
  } catch (error) {
    if (request === authorEditor.request) {
      authorNotice(error.message, true);
      submit.disabled = selectedAuthors().length < 2;
    }
  }
}

$("authorship-new").onclick = () => editAuthorship();
$("authorship-cancel").onclick = () => { $("authorship-form").hidden = true; };
$("authorship-name").oninput = () => updateAuthorPreview();
$("authorship-avatar").onchange = () => updateAuthorPreview();
$("authorship-form").onsubmit = event => {
  event.preventDefault();
  void saveAuthorship(authorEditor.editing ? "PATCH" : "POST", {
    name: $("authorship-name").value.trim(), avatar: $("authorship-avatar").value || null,
    members: selectedAuthors().map(item => item.id),
  }, authorEditor.editing);
};
