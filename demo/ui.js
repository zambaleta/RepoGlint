"use strict";

(() => {
  const repository = "https://github.com/zambaleta/RepoGlint";
  document.title += " · DEMO";
  document.documentElement.dataset.demo = "";
  const badge = document.createElement("span");
  badge.className = "demo-badge";
  badge.textContent = "DEMO";
  const brand = document.querySelector(".brand");
  brand.append(badge);
  brand.setAttribute("aria-label", brand.getAttribute("aria-label") + " · DEMO");

  const notice = document.createElement("aside");
  notice.className = "demo-notice";
  const inner = document.createElement("div");
  inner.className = "demo-notice-inner";
  const text = document.createElement("p");
  text.textContent = t("Estás usando una demostración. Todos los datos son ficticios.");
  const actions = document.createElement("div");
  actions.className = "demo-actions";
  const download = document.createElement("a");
  download.className = "demo-download";
  download.href = repository;
  download.target = "_blank";
  download.rel = "noopener noreferrer";
  download.textContent = t("Obtener la aplicación en GitHub");
  const reset = document.createElement("button");
  reset.type = "button";
  reset.className = "secondary";
  reset.textContent = t("Restablecer datos");
  reset.onclick = () => {
    if (!confirm(t("¿Restablecer los repositorios, carpetas y autorías de la demo?"))) return;
    globalThis.repoGlintDemo.reset();
    location.reload();
  };
  actions.append(download, reset);
  inner.append(text, actions);
  notice.append(inner);
  document.querySelector(".topbar").after(notice);

  document.querySelector("#empty-repositories p").textContent =
    t("Añade un repositorio de demostración para consultar su actividad.");
  document.getElementById("export-zip").remove();
  document.getElementById("open-repo-link").hidden = true;
  document.getElementById("tab-tokens").hidden = true;
  document.getElementById("manage-tokens").inert = true;
  const tokenInput = document.getElementById("token-form").elements.token;
  tokenInput.type = "hidden";
  tokenInput.disabled = true;

  const form = document.getElementById("repo-form");
  form.elements.token_id.closest("label").hidden = true;
  const slugInput = form.elements.slug;
  const label = slugInput.closest("label");
  const select = document.createElement("select");
  select.name = "slug";
  select.required = true;
  select.append(new Option(t("Selecciona un repositorio de demostración."), "", true, true));
  for (const slug of globalThis.repoGlintDemo.slugs) select.append(new Option(slug, slug));
  label.replaceChildren(t("Repositorio de demostración"), select);
})();
