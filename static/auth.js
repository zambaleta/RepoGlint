"use strict";

const themeButton = document.getElementById("theme");

themeButton.addEventListener("click", () => {
  preferences.setItem("repoglint-theme", document.documentElement.dataset.theme === "dark" ? "light" : "dark");
  setTheme();
});
setTheme();

for (const toggle of document.querySelectorAll("[data-password-toggle]")) {
  const field = document.getElementById(toggle.dataset.passwordToggle);
  toggle.hidden = false;
  toggle.addEventListener("click", () => {
    const show = field.type === "password";
    field.type = show ? "text" : "password";
    toggle.textContent = t(show ? "Ocultar" : "Mostrar");
    toggle.setAttribute("aria-pressed", String(show));
  });
  field.form.addEventListener("submit", () => { field.type = "password"; });
}

const accessSettings = document.getElementById("account-access-settings");
if (accessSettings) accessSettings.href = "/access?lang=" + uiLanguage;
