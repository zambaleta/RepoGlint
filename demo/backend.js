"use strict";

globalThis.repoGlintDemo = (() => {
  const {day, languages, matches, authors, buildProjects} = globalThis.repoGlintDemoData;
  const epoch = Math.floor(Date.now() / day) * day;
  const today = new Date(epoch).toISOString().slice(0, 10);
  const before = new Date(epoch - 30 * day).toISOString().slice(0, 10);
  const projects = new Map(buildProjects(epoch).map(project => [project.slug, project]));
  const people = new Map(authors.map(author => [author.id, author]));
  const memory = new Map();
  const preferences = {
    getItem(key) {
      try { return localStorage.getItem("repoglint-pages-v1:" + key); }
      catch { return memory.get(key) ?? null; }
    },
    setItem(key, value) {
      try { localStorage.setItem("repoglint-pages-v1:" + key, value); }
      catch { memory.set(key, value); }
    },
    removeItem(key) {
      memory.delete(key);
      try { localStorage.removeItem("repoglint-pages-v1:" + key); }
      catch { /* The demo can run without browser storage. */ }
    },
  };
  const initial = () => ({
    folders: ["Demo Studio", "Demo Field Notes"],
    repositories: [...projects.values()].slice(0, 3).map(({slug, folder}) => ({id: slug, slug, folder, token_id: null})),
    groups: {}, revisions: {}, checked: {},
  });
  const load = () => {
    try {
      const current = JSON.parse(preferences.getItem("data"));
      if (current && Array.isArray(current.repositories) && Array.isArray(current.folders) &&
          current.repositories.every(repo => projects.has(repo.id)) && current.groups && current.revisions && current.checked) {
        return current;
      }
    } catch { /* Restore the examples if the stored data cannot be read. */ }
    return initial();
  };
  const state = load();
  const save = () => preferences.setItem("data", JSON.stringify(state));
  const pending = new Map();
  const groupList = repo => state.groups[repo] ?? [];
  const groupFor = (repo, author) => groupList(repo).find(group => group.members.includes(author));
  const revision = repo => String(state.revisions[repo] ?? 0);
  const lastChange = (repo, project) => {
    const newest = project.all[0].date;
    return state.checked[repo] > newest ? state.checked[repo] : newest;
  };
  const response = (data, status = 200) => Response.json(data, {status});
  const error = (message, status = 400) => response({error: message}, status);

  function queue(repo) {
    if (pending.has(repo)) return;
    pending.set(repo, setTimeout(() => {
      pending.delete(repo);
      state.checked[repo] = new Date().toISOString();
      save();
    }, 650));
  }

  function status(repo, project) {
    return {running: pending.has(repo), error: null, interval: 300, today,
      checked: lastChange(repo, project), updated: lastChange(repo, project), avatar_revision: revision(repo)};
  }

  function projectFiles(commits) {
    const lines = new Map();
    for (const row of commits) {
      for (const [path, added, deleted] of row.files) lines.set(path, (lines.get(path) || 0) + added - deleted);
    }
    return lines;
  }

  function snapshot(repo, source, language) {
    const commits = [];
    for (const row of source) {
      const files = row.files.filter(([path]) => matches(path, language));
      if (!files.length && language !== "all" && !row.mergeFiles?.some(path => matches(path, language))) continue;
      const group = groupFor(repo, row.author);
      const added = files.reduce((total, [, count]) => total + count, 0);
      const deleted = files.reduce((total, [, , count]) => total + count, 0);
      const modified = files.reduce((total, [, a, d]) => total + Math.min(a, d), 0);
      const instant = new Date(row.date);
      commits.push({hash: row.hash, date: row.date, subject: row.subject, files,
        identity: group?.id ?? row.author, author: group?.name ?? people.get(row.author).name,
        day: row.date.slice(0, 10), hour: instant.getUTCHours(), weekday: (instant.getUTCDay() + 6) % 7,
        timestamp: instant.getTime() / 1000, added, deleted, modified, net: added - deleted, merge: Boolean(row.merge)});
    }
    return commits;
  }

  function fileRanking(commits, query, authorsFilter) {
    const files = new Map();
    for (const row of commits) {
      if (row.day < query.get("from") || row.day > query.get("to") ||
          authorsFilter && !authorsFilter.includes(row.identity)) continue;
      for (const [path, added, deleted] of row.files) {
        const file = files.get(path) ?? {path, added: 0, deleted: 0, commits: 0, churn: 0};
        file.added += added;
        file.deleted += deleted;
        file.commits++;
        file.churn += added + deleted;
        files.set(path, file);
      }
    }
    const top = key => [...files.values()].sort((a, b) => b[key] - a[key] || a.path.localeCompare(b.path)).slice(0, 10);
    return {churn: top("churn"), commits: top("commits")};
  }

  function ranking(repo, project, language) {
    const members = new Map();
    const profiles = {};
    for (const row of snapshot(repo, project.all, language)) {
      if (!members.has(row.identity)) {
        const group = groupList(repo).find(item => item.id === row.identity);
        const author = people.get(group ? group.avatar : row.identity);
        if (author) profiles[row.identity] = author.email.split("@")[0];
        members.set(row.identity, {identity: row.identity, name: row.author, first: row.date, last: row.date,
          added: 0, deleted: 0, modified: 0, churn: 0, commits: 0, prior_churn: 0, prior_commits: 0, paths: new Set()});
      }
      const person = members.get(row.identity);
      person.first = row.date;
      person.commits++;
      person.added += row.added;
      person.deleted += row.deleted;
      person.modified += row.modified;
      person.churn += row.added + row.deleted;
      for (const [path] of row.files) person.paths.add(path);
      if (row.day <= before) {
        person.prior_commits++;
        person.prior_churn += row.added + row.deleted;
      }
    }
    const result = [...members.values()].map(({paths, ...person}) => ({...person, files: paths.size}));
    return {members: result, profiles, before, language, total: result.reduce((sum, member) => sum + member.churn, 0),
      overview: {created: project.created, first: project.all.at(-1).date, last: project.all[0].date,
        commits: project.all.length, branches: Object.keys(project.branches).length}};
  }

  function tree(project, requestedBranch, query) {
    const branch = requestedBranch || "main";
    const commits = project.branches[branch];
    const selected = query.get("directory") ?? "";
    const prefix = selected ? selected + "/" : "";
    const search = (query.get("q") || "").trim().toLowerCase();
    const entries = new Map();
    for (const [path, lines] of projectFiles(commits)) {
      if (search ? !path.toLowerCase().includes(search) : !path.startsWith(prefix)) continue;
      const relative = path.slice(prefix.length);
      const folder = !search && relative.includes("/");
      const entry = search || !folder ? path : prefix + relative.split("/")[0];
      entries.set(entry, {path: entry, name: entry.split("/").at(-1), folder, size: folder ? null : lines * 37});
    }
    const sorted = [...entries.values()].sort((a, b) => Number(b.folder) - Number(a.folder) || a.path.localeCompare(b.path));
    const pages = Math.ceil(sorted.length / 12);
    const page = Math.max(0, Math.min(pages - 1, Number.parseInt(query.get("page"), 10) || 0));
    return {branch, ref: commits[0].hash, directory: selected, total: sorted.length, page, pages,
      entries: sorted.slice(page * 12, (page + 1) * 12)};
  }

  function authorship(repo, project) {
    const counts = new Map();
    for (const row of project.all) counts.set(row.author, (counts.get(row.author) || 0) + 1);
    const identities = authors.filter(author => counts.has(author.id)).map(({id, name, email}) => (
      {id, name, avatar: id, login: null, aliases: [email.slice(0, 2) + "•••@contributors.example"], commits: counts.get(id)}));
    return {identities, groups: groupList(repo)};
  }

  function editAuthorship(repo, project, method, id, body) {
    const groups = groupList(repo);
    const previous = groups.find(group => group.id === id);
    if (id && !previous) return error("Esa agrupación ya no existe.", 404);
    if (method === "DELETE") {
      state.groups[repo] = groups.filter(group => group !== previous);
    } else {
      const {name, members, avatar} = body;
      if (typeof name !== "string" || !name.trim() || name.trim().length > 80 || name.includes("@")) {
        return error("Escribe un nombre visible de hasta 80 caracteres, sin dirección de correo.");
      }
      const valid = new Set(authorship(repo, project).identities.map(author => author.id));
      if (!Array.isArray(members) || members.length < 2 || new Set(members).size !== members.length ||
          members.some(member => !valid.has(member)) || avatar && !members.includes(avatar)) {
        return error("Selecciona entre dos y ochenta identidades distintas.");
      }
      if (groups.some(group => group !== previous && group.members.some(member => members.includes(member)))) {
        return error("Alguna identidad pertenece a otro grupo. Edítalo o deshazlo primero.", 409);
      }
      const group = {id: id ?? crypto.randomUUID().replaceAll("-", "").slice(0, 24), name: name.trim(), members, avatar: avatar || null};
      state.groups[repo] = groups.filter(item => item !== previous).concat(group);
    }
    state.revisions[repo] = (state.revisions[repo] ?? 0) + 1;
    save();
    return response(authorship(repo, project));
  }

  function manage(path, method, body) {
    if (path === "/api/folders" && method === "POST") {
      const name = typeof body.name === "string" ? body.name.trim() : "";
      if (!name || name.length > 60) return error("Escribe un nombre de carpeta de entre 1 y 60 caracteres.");
      if (state.folders.some(folder => folder.toLowerCase() === name.toLowerCase())) {
        return error("Ya existe una carpeta con ese nombre.", 409);
      }
      state.folders.push(name);
      save();
      return response({name}, 201);
    }
    if (!path.startsWith("/api/repositories")) return null;
    if (path === "/api/repositories" && method === "GET") {
      return response({repositories: state.repositories, tokens: [], folders: state.folders});
    }
    const id = decodeURIComponent(path.slice("/api/repositories/".length));
    if (method === "POST" && path === "/api/repositories") {
      if (!projects.has(body.slug)) return error("Selecciona un repositorio de demostración.");
      if (state.repositories.some(repo => repo.id === body.slug)) return error("Ese repositorio ya está en RepoGlint.", 409);
      if (body.folder && !state.folders.includes(body.folder)) return error("Selecciona una carpeta existente.");
      state.repositories.push({id: body.slug, slug: body.slug, folder: body.folder || "", token_id: null});
      queue(body.slug);
      save();
      return response({id: body.slug}, 201);
    }
    const repo = state.repositories.find(item => item.id === id);
    if (!repo) return error("No hay ningún repositorio seleccionado.", 404);
    if (method === "PATCH") {
      if (body.folder && !state.folders.includes(body.folder)) return error("Selecciona una carpeta existente.");
      repo.folder = body.folder || "";
    } else if (method === "DELETE") {
      state.repositories = state.repositories.filter(item => item !== repo);
      delete state.groups[id];
      delete state.revisions[id];
      delete state.checked[id];
      clearTimeout(pending.get(id));
      pending.delete(id);
    } else return error("Solicitud no válida.");
    save();
    return response({ok: true});
  }

  function request(input, {method = "GET", body} = {}) {
    const {pathname: path, searchParams: query} = new URL(input, location.href);
    const data = body ? JSON.parse(body) : {};
    const managementResponse = manage(path, method, data);
    if (managementResponse) return managementResponse;
    if (path === "/api/refresh/all" && method === "POST") {
      for (const {id} of state.repositories) queue(id);
      return response({count: state.repositories.length}, 202);
    }
    const repo = query.get("repo");
    const project = state.repositories.some(item => item.id === repo) && projects.get(repo);
    if (!project) return error("No hay ningún repositorio seleccionado.", 404);
    if (path === "/api/status") return response(status(repo, project));
    if (path === "/api/refresh" && method === "POST") {
      queue(repo);
      return response(status(repo, project), 202);
    }
    if (path === "/api/authorship" || path.startsWith("/api/authorship/")) {
      return method === "GET" ? response(authorship(repo, project)) :
        editAuthorship(repo, project, method, path.split("/")[3], data);
    }
    const language = query.get("language") ?? "all";
    if (!Object.hasOwn(languages, language)) return error("Lenguaje de archivos no disponible.");
    if (path === "/api/ranking") return response(ranking(repo, project, language));
    const branch = query.get("branch") ?? "main";
    if (branch && !Object.hasOwn(project.branches, branch)) return error("Esa rama ya no está disponible.", 404);
    if (path === "/api/tree") return response(tree(project, branch, query));
    const commits = snapshot(repo, branch ? project.branches[branch] : project.all, language);
    if (path === "/api/history") {
      const byId = new Map(commits.map(row => [row.hash, row]));
      return response({commits: query.getAll("sha").map(id => byId.get(id)).filter(Boolean)});
    }
    if (path === "/api/files" && method === "POST") return response(fileRanking(commits, query, data.authors));
    if (path === "/api/data") {
      const projectBranch = branch || "main";
      const size = [...projectFiles(project.branches[projectBranch])]
        .reduce((sum, [path, lines]) => sum + (matches(path, language) ? lines : 0), 0);
      const rows = query.get("compact") === "1" ?
        commits.map(({files, subject, date, timestamp, merge, ...row}) => row) : commits;
      return response({repo, branches: Object.keys(project.branches), default: "main", branch,
        timezone: "UTC", today, updated: lastChange(repo, project), avatar_revision: revision(repo),
        project_lines: size, project_branch: projectBranch, commits: rows, language, languages});
    }
    return error("Esta función no está disponible en la demo.", 404);
  }

  function avatar(identity, repo) {
    const group = groupList(repo).find(item => item.id === identity);
    const author = people.get(group ? group.avatar : identity);
    if (!author) return "";
    const initials = author.name.split(" ").slice(0, 2).map(part => part[0]).join("");
    const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 64 64">' +
      '<rect width="64" height="64" rx="18" fill="' + author.color + '"/>' +
      '<path d="M0 49 24 22 64 46v18H0z" fill="#fff" opacity=".14"/>' +
      '<circle cx="51" cy="12" r="13" fill="#fff" opacity=".16"/>' +
      '<text x="32" y="39" text-anchor="middle" fill="#fff" font-family="sans-serif" font-size="21" font-weight="700">' +
      initials + "</text></svg>";
    return "data:image/svg+xml," + encodeURIComponent(svg);
  }

  const english = {
    "Estás usando una demostración. Todos los datos son ficticios.": "You are using a demo. All data is fictional.",
    "Obtener la aplicación en GitHub": "Get the full app on GitHub",
    "Restablecer datos": "Reset demo data",
    "¿Restablecer los repositorios, carpetas y autorías de la demo?": "Reset the demo repositories, folders and author identities?",
    "Repositorio de demostración": "Demo repository",
    "Selecciona un repositorio de demostración.": "Select a demo repository.",
    "Creado en la demo": "Created in the demo",
    "Repositorio ficticio": "Fictional repository",
    "Añade un repositorio de demostración para consultar su actividad.": "Add a demo repository to explore its activity.",
    " de esta demostración?": " from this demo?",
    "Esta función no está disponible en la demo.": "This feature is unavailable in the demo.",
  };
  return {request, avatar, english, preferences, slugs: [...projects.keys()], reset() {
    preferences.removeItem("data");
    preferences.removeItem("repoglint-repository");
    for (const slug of projects.keys()) preferences.removeItem("repoglint-language-" + slug);
  }};
})();
