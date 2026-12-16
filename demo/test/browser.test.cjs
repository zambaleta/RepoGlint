"use strict";

const assert = require("node:assert/strict");
const {spawn, execFileSync} = require("node:child_process");
const {once} = require("node:events");
const {mkdtempSync, readFileSync, rmSync, writeFileSync} = require("node:fs");
const http = require("node:http");
const {tmpdir} = require("node:os");
const path = require("node:path");
const {before, after, test} = require("node:test");
const {chromium, devices} = require("playwright-core");

const root = path.resolve(__dirname, "../..");
const python = process.env.PYTHON || "python3";
const firstRepo = "demo-workshop/atlas-planner";
const extraRepo = "demo-workshop/orbit-logbook";
const types = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml"};
let work, site, browser, server, pagesUrl, flask, flaskUrl;

before(async () => {
  work = mkdtempSync(path.join(tmpdir(), "repoglint-browser-test-"));
  site = process.env.DEMO_SITE ? path.resolve(process.env.DEMO_SITE) : path.join(work, "site");
  if (!process.env.DEMO_SITE) execFileSync(python, ["-B", "demo/build.py", site], {cwd: root});
  server = http.createServer((request, response) => {
    const url = new URL(request.url, "http://127.0.0.1");
    if (!url.pathname.startsWith("/RepoGlint/")) return response.writeHead(404).end();
    const relative = url.pathname.slice("/RepoGlint/".length) || "index.html";
    try {
      const file = path.join(site, relative);
      const content = readFileSync(file);
      response.writeHead(200, {"Content-Type": types[path.extname(file)] || "text/plain"}).end(content);
    } catch { response.writeHead(404).end(); }
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  pagesUrl = "http://127.0.0.1:" + server.address().port + "/RepoGlint/";
  browser = await chromium.launch({executablePath: process.env.CHROMIUM_EXECUTABLE, env: {...process.env, TMPDIR: work,
    XDG_CACHE_HOME: work, XDG_CONFIG_HOME: work, XDG_DATA_HOME: work}});
});

after(async () => {
  if (browser) await browser.close();
  if (server) await new Promise(resolve => server.close(resolve));
  if (flask && flask.exitCode === null && flask.signalCode === null) {
    flask.kill();
    await once(flask, "exit");
  }
  if (work) rmSync(work, {recursive: true, force: true});
});

async function demoPage(options = {}) {
  const context = await browser.newContext(options);
  context.setDefaultTimeout(7000);
  const external = [], errors = [];
  await context.route("**/*", route => {
    const url = route.request().url();
    if (url.startsWith(pagesUrl) || url.startsWith("data:")) return route.continue();
    external.push(url);
    return route.abort();
  });
  const page = await context.newPage();
  page.on("pageerror", error => errors.push(error.message));
  page.on("response", response => {
    if (response.status() >= 400) errors.push(response.status() + " " + response.url());
  });
  await page.goto(pagesUrl);
  await page.locator("#active-dashboard").waitFor({state: "visible"});
  return {context, page, external, errors};
}

const valueIs = (page, selector, text) => page.waitForFunction(([selector, text]) =>
  document.querySelector(selector)?.value === text, [selector, text]);
const contains = (page, selector, text) => page.waitForFunction(([selector, text]) =>
  document.querySelector(selector)?.textContent.includes(text), [selector, text]);

const headerControls = [".brand", ".demo-badge", "#repo-select", "#manage-open", "#sync-state",
  "#ui-language", "#theme", "#refresh", "#refresh-all"];

for (const colorScheme of ["light", "dark"]) {
  test("Spanish demo header fits one row at 1326px in " + colorScheme, async () => {
    const {context, page} = await demoPage({viewport: {width: 1326, height: 900}, colorScheme});
    try {
      assert.equal(await page.locator("html").getAttribute("lang"), "es");
      assert.equal(await page.locator("html").getAttribute("data-theme"), colorScheme);
      await page.locator("#sync-state").waitFor();
      const bar = await page.locator(".topbar-inner").boundingBox();
      for (const selector of headerControls) {
        const box = await page.locator(selector).boundingBox();
        assert.ok(box && box.width > 0 && box.height > 0, selector);
        assert.ok(Math.abs(box.y + box.height / 2 - bar.y - bar.height / 2) <= 1,
          selector + " should be centered in the header row");
      }
      const padding = await page.locator(".topbar-inner").evaluate(el => parseFloat(getComputedStyle(el).paddingTop));
      assert.ok(padding >= 10 && padding <= 14);
    } finally { await context.close(); }
  });
}

test("desktop dashboard, coherent data and shared visualization controls", async () => {
  const {context, page, external, errors} = await demoPage({viewport: {width: 1440, height: 900}, colorScheme: "light"});
  try {
    assert.match(await page.title(), /RepoGlint.*DEMO/);
    assert.equal(await page.locator("html").getAttribute("lang"), "es");
    assert.equal(await page.locator("html").getAttribute("data-theme"), "light");
    assert.equal(await page.locator(".demo-badge").innerText(), "DEMO");
    assert.match(await page.locator(".demo-notice").innerText(), /Todos los datos son ficticios/);
    assert.equal(await page.locator(".demo-download").getAttribute("href"), "https://github.com/zambaleta/RepoGlint");
    assert.equal(await page.locator(".demo-notice button").count(), 1);
    assert.equal(await page.locator("#repo").innerText(), firstRepo);
    await page.locator("#ranking-podium li").first().waitFor();
    await page.locator("#history tr").first().waitFor();
    await page.waitForFunction(() => document.querySelector("#daily-activity").getAttribute("aria-label") && document.querySelectorAll(".cal-day").length > 20);
    assert.equal(await page.locator("#history a, #open-repo-link[href], .tree-file[href]").count(), 0);
    assert.ok(await page.locator("#ranking-podium img").first().getAttribute("src").then(url => url.startsWith("data:image/svg+xml")));

    const calculations = await page.evaluate(async () => {
      const repo = document.querySelector("#repo-select").value;
      const api = async (endpoint, query = {}, options) => {
        const response = await globalThis.repoGlintDemo.request("/api/" + endpoint + "?" + new URLSearchParams({repo, ...query}), options);
        if (!response.ok) throw new Error("Demo API error " + response.status);
        return response.json();
      };
      const main = await api("data", {branch: "main"});
      const all = await api("data", {branch: ""});
      const feature = await api("data", {branch: "feature/shared-calendars"});
      const python = await api("data", {branch: "main", language: "python"});
      const ranking = await api("ranking");
      const history = await api("history", {branch: "main", sha: main.commits[0].hash});
      const author = main.commits[0].identity;
      const files = await api("files", {branch: "main", from: main.commits[0].day, to: main.commits[0].day},
        {method: "POST", body: JSON.stringify({authors: [author]})});
      const fileTotals = new Map();
      for (const row of main.commits.filter(row => row.day === main.commits[0].day && row.identity === author)) {
        for (const [file, added, deleted] of row.files) fileTotals.set(file, (fileTotals.get(file) || 0) + added + deleted);
      }
      const mainHashes = new Set(main.commits.map(row => row.hash));
      const churn = all.commits.reduce((n, row) => n + row.added + row.deleted, 0);
      const oldOrder = [...ranking.members].sort((a, b) => b.prior_churn - a.prior_churn).map(row => row.identity);
      const currentOrder = [...ranking.members].sort((a, b) => b.churn - a.churn).map(row => row.identity);
      return {
        all: all.commits.length, unique: new Set(all.commits.map(row => row.hash)).size, overview: ranking.overview.commits,
        main: main.commits.length, shared: feature.commits.filter(row => mainHashes.has(row.hash)).length,
        feature: feature.commits.length, churn, ranked: ranking.total, moved: oldOrder.some((id, index) => id !== currentOrder[index]),
        lines: main.project_lines, net: main.commits.reduce((total, row) => total + row.net, 0),
        fileFilter: files.churn.every(row => fileTotals.get(row.path) === row.churn),
        python: python.commits.length > 10 && python.commits.every(row => row.files.every(([file]) => file.endsWith(".py"))),
        merge: main.commits.some(row => row.merge && row.files.length === 0),
        history: JSON.stringify(history.commits[0]) === JSON.stringify(main.commits[0]),
      };
    });
    assert.ok(calculations.main > 200 && calculations.all > calculations.main);
    assert.ok(calculations.shared > 100 && calculations.feature > calculations.shared);
    assert.equal(calculations.all, calculations.unique);
    assert.equal(calculations.all, calculations.overview);
    assert.equal(calculations.churn, calculations.ranked);
    assert.equal(calculations.lines, calculations.net);
    for (const key of ["moved", "python", "history", "fileFilter", "merge"]) assert.equal(calculations[key], true, key);

    await page.locator(".cal-day:not([disabled])").first().click();
    await valueIs(page, "#detail-scope", "day");
    await page.locator(".calendar-week:not([disabled])").first().click();
    await valueIs(page, "#detail-scope", "week");
    await contains(page, "#detail-range", "Semana");
    await page.locator("#clear-day").click();
    await valueIs(page, "#detail-scope", "period");
    await page.selectOption("#team-metric", "commits");
    await page.selectOption("#branch", "feature/shared-calendars");
    await contains(page, "#repo-tree-branch", "feature/shared-calendars");
    await page.selectOption("#language", "python");
    await valueIs(page, "#language", "python");
    await page.selectOption("#period", "7");
    const authorToggle = page.locator("#author-picker summary");
    await authorToggle.click();
    await page.locator("#authors input").first().uncheck();
    await authorToggle.click();
    await page.selectOption("#daily-metric", "commits");
    await contains(page, "#daily-title", "Commits");
    await page.selectOption("#period", "custom");
    await page.locator("#from:visible").waitFor();
    await page.locator("#tree-search").fill("sharing");
    await page.locator("#tree-results").getByText("sharing.py").waitFor();
    await page.locator("#tree-expand").click();
    await page.locator("#tree-dialog[open]").waitFor();
    await page.keyboard.press("Escape");
    await page.locator("#tree-dialog").waitFor({state: "hidden"});
    assert.deepEqual(external, []);
    assert.deepEqual(errors, []);
  } finally { await context.close(); }
});

test("mobile English and dark theme, simulation persists and can be reset", async () => {
  const {context, page, external, errors} = await demoPage({...devices["iPhone 13"], colorScheme: "dark"});
  try {
    await page.locator("#ui-language").click();
    await page.waitForFunction(() => document.documentElement.lang === "en");
    await page.locator("#active-dashboard").waitFor();
    await contains(page, ".demo-notice", "All data is fictional.");
    assert.equal(await page.locator("html").getAttribute("data-theme"), "dark");
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), "mobile viewport overflows");
    const boxes = [];
    for (const selector of headerControls.filter(selector => selector !== ".demo-badge")) {
      const box = await page.locator(selector).boundingBox();
      assert.ok(box && box.width > 0 && box.height > 0 && box.x >= 0 && box.x + box.width <= 390, selector);
      assert.ok(boxes.every(other => box.x >= other.x + other.width || other.x >= box.x + box.width ||
        box.y >= other.y + other.height || other.y >= box.y + box.height), selector + " overlaps another control");
      boxes.push(box);
    }
    await page.setViewportSize({width: 320, height: 740});
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), "320px viewport overflows");
    await page.locator("#theme").click();
    assert.equal(await page.locator("html").getAttribute("data-theme"), "light");
    await page.locator("#manage-open").click();
    assert.equal(await page.locator("#tab-tokens").isVisible(), false);
    assert.equal(await page.locator("#security-link").isVisible(), false);
    assert.equal(await page.locator("input[type=password]").count(), 0);
    assert.equal(await page.locator("#export-zip").count(), 0);
    await page.locator("#folder-new").click();
    await page.locator("#folder-form input").fill("Fictional field team");
    await page.locator("#folder-save").click();
    await page.waitForFunction(() => [...document.querySelector("#repo-form select[name=folder]").options]
      .some(option => option.value === "Fictional field team"));
    await page.selectOption("#repo-form select[name=slug]", extraRepo);
    await page.selectOption("#repo-form select[name=folder]", "Fictional field team");
    await page.locator("#repo-save").click();
    await contains(page, "#repo", extraRepo);
    await page.getByRole("button", {name: "Edit " + extraRepo}).click();
    await page.selectOption("#repo-form select[name=folder]", "");
    await page.locator("#repo-save").click();
    await page.getByRole("button", {name: "Edit " + extraRepo}).click();
    assert.equal(await page.locator("#repo-form select[name=folder]").inputValue(), "");
    await page.locator("#repo-cancel").click();

    await page.locator("#tab-authors").click();
    await page.locator("#authorship-new").click();
    await page.locator("#author-candidates input").nth(0).check();
    await page.locator("#author-candidates input").nth(1).check();
    await page.locator("#authorship-name").fill("Fictional author group");
    await page.locator("#authorship-avatar").selectOption({index: 1});
    await page.locator("#authorship-save").click();
    await contains(page, "#authorship-groups", "Fictional author group");
    const grouped = await page.evaluate(async () => {
      const repo = document.querySelector("#repo-select").value;
      const query = new URLSearchParams({repo, branch: ""});
      const api = async path => (await globalThis.repoGlintDemo.request(path + "?" + query)).json();
      const authorship = await api("/api/authorship");
      const [group] = authorship.groups;
      const snapshot = await api("/api/data");
      const ranking = await api("/api/ranking");
      return {
        expected: authorship.identities.filter(author => group.members.includes(author.id))
          .reduce((sum, author) => sum + author.commits, 0),
        dashboard: snapshot.commits.filter(row => row.identity === group.id && row.author === group.name).length,
        ranking: ranking.members.find(person => person.identity === group.id).commits,
      };
    });
    assert.ok(grouped.expected > 0);
    assert.equal(grouped.expected, grouped.dashboard);
    assert.equal(grouped.expected, grouped.ranking);
    await page.locator("#manage-close").click();
    await page.locator("#refresh").click();
    await contains(page, "#sync-state", "Syncing");
    await page.waitForFunction(() => !document.querySelector("#refresh").disabled);
    await page.locator("#refresh-all").click();
    await contains(page, "#sync-all-result", "4");

    await page.reload();
    await contains(page, "#repo", extraRepo);
    await page.locator("#manage-open").click();
    await page.locator("#tab-authors").click();
    await contains(page, "#authorship-groups", "Fictional author group");
    await page.locator("#tab-repositories").click();
    const isolated = await demoPage();
    try {
      assert.equal(await isolated.page.locator("#repo").innerText(), firstRepo);
      assert.equal(await isolated.page.locator("#repo-select option").count(), 3);
      assert.equal(await isolated.page.locator("html").getAttribute("lang"), "es");
    } finally { await isolated.context.close(); }

    const initialRepo = "demo-workshop/lantern-catalog";
    page.once("dialog", dialog => dialog.accept());
    await page.getByRole("button", {name: "Remove " + initialRepo}).click();
    await page.locator('#repo-select option[value="' + initialRepo + '"]').waitFor({state: "detached"});
    assert.equal(await page.locator("#repo").innerText(), extraRepo);
    await page.locator("#manage-close").click();
    page.once("dialog", dialog => dialog.accept());
    await page.getByRole("button", {name: "Reset demo data"}).click();
    await contains(page, "#repo", firstRepo);
    const restored = await page.evaluate(async () => (await globalThis.repoGlintDemo.request("/api/repositories")).json());
    assert.equal(restored.repositories.length, 3);
    assert.ok(!restored.repositories.some(repo => repo.id === extraRepo));
    assert.ok(restored.repositories.some(repo => repo.id === initialRepo));
    assert.ok(!restored.folders.includes("Fictional field team"));
    assert.equal(await page.locator("html").getAttribute("lang"), "en");
    assert.equal(await page.locator("html").getAttribute("data-theme"), "light");
    assert.deepEqual(external, []);
    assert.deepEqual(errors, []);
  } finally { await context.close(); }
});

test("Flask retains authentication, full management and clean ZIP", async () => {
  flask = spawn(python, ["-B", "demo/test/self_hosted.py", path.join(work, "flask-data")], {cwd: root});
  let errorLog = "";
  flask.stderr.on("data", bytes => { errorLog += bytes; });
  try {
    const port = await Promise.race([
      once(flask.stdout, "data").then(([bytes]) => Number(bytes.toString().trim())),
      once(flask, "exit").then(code => { throw Error("Flask exited " + code + "\n" + errorLog); }),
    ]);
    assert.ok(port > 0);
    flaskUrl = "http://127.0.0.1:" + port;
    const unauthorized = await fetch(flaskUrl + "/api/export");
    assert.equal(unauthorized.status, 401);
    const context = await browser.newContext({viewport: {width: 320, height: 740}, colorScheme: "dark"});
    context.setDefaultTimeout(7000);
    try {
      const page = await context.newPage();
      await page.goto(flaskUrl + "/");
      await page.waitForURL("**/login");
      assert.equal(await page.locator("#auth-title").textContent(), "Iniciar sesión");
      assert.equal(await page.locator("html").getAttribute("data-theme"), "dark");
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
      await page.locator("#ui-language").click();
      await contains(page, "#auth-title", "Sign in");
      const field = page.locator("#password");
      assert.equal(await page.locator("#username").getAttribute("autocomplete"), "username");
      assert.equal(await field.getAttribute("autocomplete"), "current-password");
      await field.fill("synthetic-browser-test-password");
      await page.getByRole("button", {name: "Show", exact: true}).click();
      assert.equal(await field.getAttribute("type"), "text");
      await page.getByRole("button", {name: "Hide", exact: true}).click();
      assert.equal(await field.getAttribute("type"), "password");
      await page.getByLabel("Remember me").check();
      await page.getByRole("button", {name: "Sign in"}).click();
      await page.locator("#empty-repositories").waitFor();
      const session = (await context.cookies()).find(cookie => cookie.name === "local-repoglint-session");
      assert.ok(session?.httpOnly && !session.secure && session.expires > Date.now() / 1000 + 29 * 86400);
      assert.equal(await page.locator(".demo-notice, .demo-badge").count(), 0);
      assert.doesNotMatch(await page.title(), /DEMO/);
      await page.locator("#manage-open").click();
      await page.locator("#folder-new").click();
      await page.locator("#folder-form input").fill("Authentication test folder");
      await page.locator("#folder-save").click();
      await page.waitForFunction(() => [...document.querySelector("#repo-form select[name=folder]").options]
        .some(option => option.value === "Authentication test folder"));
      await page.goto(flaskUrl + "/access");
      await page.waitForURL("**/#sharing");
      await page.locator("#manage-dialog[open] .sharing-form").waitFor();
      assert.equal(await page.locator("#access-settings + #security-link").count(), 1);
      await page.getByLabel("Access mode").selectOption("shared");
      await page.getByRole("button", {name: "Save"}).click();
      await page.getByText("Settings saved.").waitFor();
      const visitor = await browser.newContext();
      try {
        const shared = await visitor.newPage();
        await shared.goto(flaskUrl + "/?lang=en");
        await shared.locator("html[data-guest] #empty-repositories").waitFor();
        await page.getByLabel("Access mode").selectOption("open");
        await page.getByRole("button", {name: "Save"}).click();
        await page.getByRole("button", {name: "Allow anyone to administer"}).click();
        await page.getByText("Settings saved.").waitFor();
        await shared.reload();
        await shared.locator("#manage-open").click();
        await shared.locator("#manage-dialog[open]").waitFor();
        await page.getByLabel("Access mode").selectOption("protected");
        await page.getByRole("button", {name: "Save"}).click();
        await page.getByText("Settings saved.").waitFor();
        await shared.reload();
        await shared.waitForURL("**/login");
      } finally { await visitor.close(); }
      await page.goto(flaskUrl);
      await page.locator("#manage-open").click();
      await page.locator("#tab-tokens").click();
      await page.locator("input[type=password]").waitFor();
      const zip = await page.request.get(flaskUrl + "/api/export");
      assert.equal(zip.status(), 200);
      const output = path.join(work, "export.zip");
      writeFileSync(output, await zip.body());
      execFileSync(python, ["-B", "-c", [
        "from zipfile import ZipFile",
        "from export_package import PACKAGE_FILES",
        "import sys",
        "with ZipFile(sys.argv[1]) as archive:",
        "    expected={f'repoglint/{name}' for name in PACKAGE_FILES} | {'repoglint/data/', 'repoglint/private/'}",
        "    assert archive.testzip() is None and set(archive.namelist()) == expected",
        "    html=archive.read('repoglint/static/index.html')",
        "    assert b'/static/dashboard.js' in html and b'./demo/' not in html",
      ].join("\n"), output], {cwd: root});
      await page.keyboard.press("Escape");
      await page.locator("#manage-open").click();
      await page.getByRole("link", {name: "Security"}).click();
      assert.equal(await page.locator("#new_password").getAttribute("autocomplete"), "new-password");
      await page.getByRole("button", {name: "Sign out", exact: true}).click();
      await page.waitForURL("**/login");
      assert.equal((await page.request.get(flaskUrl + "/api/export")).status(), 401);
    } finally { await context.close(); }
  } catch (error) {
    error.message += "\n" + errorLog;
    throw error;
  }
});

test("authenticated Spanish header fits desktop and wraps on mobile", async () => {
  const fixture = mkdtempSync(path.join(work, "header-"));
  const server = spawn(python, ["-B", "demo/test/self_hosted.py", path.join(fixture, "data"), "--header"], {cwd: root});
  const context = await browser.newContext({colorScheme: "dark"});
  try {
    const [port] = await Promise.race([once(server.stdout, "data"), once(server, "exit").then(() => {
      throw Error("Header fixture exited before listening");
    })]);
    const page = await context.newPage();
    await page.goto("http://127.0.0.1:" + port.toString().trim());
    await page.locator("#password").fill("synthetic-browser-test-password");
    await page.getByRole("button", {name: "Iniciar sesión", exact: true}).click();
    await contains(page, "#sync-state", "Última consulta");
    assert.equal(await page.locator("#repo-select option:checked").innerText(), "owner-name/RepositoryAnalytics");
    for (const width of [2048, 1326, 390]) {
      await page.setViewportSize({width, height: 850});
      const bar = await page.locator(".topbar-inner").boundingBox();
      const boxes = [];
      for (const selector of [".brand", "#repo-select", "#manage-open", "#sync-state", "#ui-language",
        "#theme", "#refresh", "#refresh-all"]) {
        const box = await page.locator(selector).boundingBox();
        assert.ok(box && box.width > 0 && box.height > 0 && box.x >= 0 && box.x + box.width <= width, selector);
        assert.ok(boxes.every(b => box.x >= b.x + b.width || b.x >= box.x + box.width ||
          box.y >= b.y + b.height || b.y >= box.y + box.height), selector);
        boxes.push(box);
      }
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      if (width > 390) {
        assert.ok(boxes.every(b => Math.abs(b.y + b.height / 2 - bar.y - bar.height / 2) <= 1));
        const top = Math.min(...boxes.map(b => b.y)) - bar.y;
        assert.ok(top >= 12 && top <= 16);
      }
    }
    await page.setViewportSize({width: 1326, height: 850});
    for (const [running, error, label] of [[true, null, "Sincronizando"], [false, null, "Última consulta"],
      [false, "Error de sincronización", "Error de sincronización"]]) {
      await page.route("**/api/status?*", async route => {
        const response = await route.fetch();
        await route.fulfill({response, json: {...await response.json(), running, error}});
      });
      await page.evaluate(() => loadStatus());
      await contains(page, "#sync-state", label);
      const state = await page.locator("#sync-state").boundingBox();
      const brand = await page.locator(".brand").boundingBox();
      assert.ok(Math.abs(state.y + state.height / 2 - brand.y - brand.height / 2) <= 1);
      await page.unroute("**/api/status?*");
    }
    await page.locator("#manage-open").click();
    await page.getByRole("button", {name: "Compartir"}).click();
    await page.locator("select[name=mode]").selectOption("shared");
    for (const choice of await page.locator("input[name=shared]").all()) await choice.check();
    await page.getByRole("button", {name: "Guardar"}).click();
    await page.getByText("Ajustes guardados.").waitFor();
    assert.equal(new URL(page.url()).pathname, "/");
    const visitor = await browser.newContext({viewport: {width: 390, height: 850}, colorScheme: "dark"});
    try {
      const shared = await visitor.newPage();
      await shared.goto(new URL("/", page.url()).href);
      await shared.locator("#active-dashboard").waitFor();
      await shared.locator("#daily-activity").waitFor();
      assert.equal(await shared.locator("#manage-open").isVisible(), false);
      for (const name of ["team/private-fixture", "owner-name/RepositoryAnalytics"]) {
        await shared.selectOption("#repo-select", {label: name});
        await contains(shared, "#repo", name);
        await shared.selectOption("#period", "7");
        await shared.locator("#daily-activity").waitFor();
      }
      assert.ok(await shared.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      await page.locator("input[name=shared]:checked").first().uncheck();
      await page.getByRole("button", {name: "Guardar"}).click();
      await page.waitForFunction(() => !document.querySelector(".sharing-form button").disabled);
      assert.equal((await shared.request.get(new URL("/api/repositories", page.url()).href)).status(), 200);
      assert.equal((await (await shared.request.get(new URL("/api/repositories", page.url()).href)).json()).repositories.length, 1);
      await page.getByRole("button", {name: "Cerrar sesión"}).click();
      await page.waitForURL("**/login");
      assert.equal((await page.request.get(new URL("/api/session", page.url()).href)).status(), 401);
    } finally { await visitor.close(); }
  } finally {
    await context.close();
    if (server.exitCode === null && server.signalCode === null) server.kill();
  }
});
