"use strict";

globalThis.repoGlintDemoData = (() => {
  const day = 86_400_000;
  const authors = [
    ["Iria Nivoral", "iria", "#6842c8"],
    ["Teo Brumal", "teo", "#097b70"],
    ["Mara Veldín", "mara", "#ab3768"],
    ["Noé Ventorio", "noe", "#2068aa"],
    ["Lúa Cendal", "lua", "#914517"],
    ["Iria N.", "i.nivoral", "#7056bb"],
  ].map(([name, email, color], index) => ({
    id: (index + 1).toString(16).padStart(24, "0"), name, email: email + "@contributors.example", color,
  }));

  const languages = {
    all: "Todos los archivos", java: "Java", python: "Python", javascript: "JavaScript",
    typescript: "TypeScript", go: "Go", rust: "Rust", shell: "Shell", sql: "SQL",
    html: "HTML", css: "CSS", markdown: "Markdown",
  };
  const suffixes = {
    java: ["java"], python: ["py"], javascript: ["js"], typescript: ["ts", "tsx"],
    go: ["go"], rust: ["rs"], shell: ["sh"], sql: ["sql"], html: ["html"],
    css: ["css"], markdown: ["md"],
  };
  const extension = path => path.split(".").at(-1)?.toLowerCase();
  const matches = (path, language) => language === "all" || suffixes[language]?.includes(extension(path));

  const projects = [
    {
      slug: "demo-workshop/atlas-planner", folder: "Demo Studio",
      files: [
        "README.md", "docs/architecture.md", "docs/shortcuts.md", "docs/upgrade.md", "scripts/demo.sh",
        "web/index.html", "web/styles/calendar.css", "web/styles/theme.css", "web/src/calendar.ts",
        "web/src/agenda.ts", "web/src/keyboard.ts", "web/src/filters.ts", "web/src/main.ts",
        "web/src/timezone.ts", "web/src/toolbar.ts", "web/src/state.ts", "web/src/labels.ts",
        "web/src/events.ts", "web/src/router.ts", "web/src/settings.ts", "web/src/analytics.ts",
        "web/src/storage.ts", "web/src/reminders.ts", "web/src/format.ts", "web/src/week.ts",
        "web/src/selection.ts", "web/src/availability.ts", "web/src/search.ts", "web/src/dialogs.ts",
        "web/src/locale.ts", "web/tests/agenda.ts", "web/tests/keyboard.ts", "web/tests/timezone.ts",
        "server/routes.py", "server/calendar.py", "server/exports.py", "server/validation.py",
        "server/tests/test_calendar.py", "server/tests/test_exports.py", "db/schema.sql", "db/queries.sql",
      ],
      features: [["feature/shared-calendars", "web/src/sharing.ts", "server/sharing.py"],
                 ["release/1.3", "docs/release-1.3.md", "scripts/package.sh"]],
    },
    {
      slug: "demo-workshop/tidepool-sensors", folder: "Demo Field Notes",
      files: [
        "README.md", "docs/calibration.md", "docs/station-layout.md", "cmd/station/main.go",
        "internal/measurements/samples.go", "internal/measurements/calibration.go",
        "internal/transport/buffer.go", "internal/transport/retry.go", "tools/plot.py",
        "tools/normalize.py", "tests/test_normalize.py", "scripts/export.sh", "db/readings.sql",
      ],
      features: [["feature/offline-buffer", "internal/transport/offline.go", "docs/offline.md"],
                 ["release/0.8", "docs/release-0.8.md", "scripts/upgrade.sh"]],
    },
    {
      slug: "demo-workshop/lantern-catalog", folder: "Demo Studio",
      files: [
        "README.md", "docs/curation.md", "src/main/java/Catalog.java", "src/main/java/Index.java",
        "src/main/java/Entry.java", "src/test/java/CatalogTest.java", "ui/index.html",
        "ui/results.js", "ui/filters.js", "ui/theme.css", "db/catalog.sql", "scripts/seed.sh",
      ],
      features: [["feature/quick-search", "ui/quick-search.js", "src/main/java/Query.java"],
                 ["release/2.1", "docs/release-2.1.md", "scripts/verify.sh"]],
    },
    {
      slug: "demo-workshop/orbit-logbook", folder: "",
      files: ["README.md", "docs/log-format.md", "src/parser.rs", "src/records.rs", "src/main.rs",
              "tests/parser.rs", "tools/report.py", "scripts/sample.sh"],
      features: [["feature/reporting", "src/report.rs", "docs/reporting.md"]],
    },
  ];

  function seeded(seed) {
    return limit => {
      seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
      return Math.floor(seed / 4294967296 * limit);
    };
  }

  function buildProject(project, index, today) {
    const random = seeded((index + 1) * 11259);
    const hashRandom = seeded((index + 1) * 5947);
    const commit = (age, author, files, subject, hour) => ({
      hash: Array.from({length: 5}, () => hashRandom(4294967296).toString(16).padStart(8, "0")).join(""),
      date: new Date(today - age * day + hour * 3600000 + random(51) * 60000).toISOString(),
      author: authors[author].id, files, subject,
    });
    const main = [];
    const size = new Map();
    const record = (target, age, author, files, subject, hour) => {
      for (const [path, added, deleted] of files) {
        size.set(path, (size.get(path) || 0) + added - deleted);
      }
      target.push(commit(age, author, files, subject, hour));
    };
    const topics = ["Refine", "Test", "Document", "Simplify", "Improve", "Review"];
    const activity = (target, age, paths, count) => {
      for (let turn = 0; turn < count; turn++) {
        const owners = age < 31 ? [1, 1, 1, 2, 2, 3, 4, 5, 0] : [0, 0, 0, 0, 1, 2, 3, 4, 5];
        const author = owners[random(owners.length)];
        const primary = paths[random(paths.length)];
        const supporting = paths[random(paths.length)];
        const files = [...new Set([primary, supporting])].slice(0, 1 + random(2)).map(path => {
          const weight = author === 1 && age < 31 ? 85 : 38;
          return [path, 4 + random(weight), Math.min(size.get(path) || 0, random(24))];
        });
        const area = primary.split("/").at(-1).split(".")[0].replaceAll("-", " ").replaceAll("_", " ");
        record(target, age, author, files, topics[random(topics.length)] + " " + area, 8 + random(12));
      }
    };
    for (let start = 0; start < project.files.length; start += 6) {
      record(main, 185 - index, 0, project.files.slice(start, start + 6).map(path => [path, 20 + random(125), 0]),
        "Set up " + project.files[start].split("/")[0], 10);
    }
    for (let age = 182 - index; age >= 1; age--) {
      // Use fixed rhythms so shifting the calendar leaves the same commit hashes and authors.
      const quiet = age % 7 > 4;
      activity(main, age, project.files, age === 1 ? 2 : quiet ? random(2) : random(index === 0 ? 6 : 4));
    }
    main.push({...commit(12, 0, [], "Merge reviewed maintenance changes", 15),
      merge: true, mergeFiles: project.files.slice(0, 3)});
    const newest = (a, b) => b.date.localeCompare(a.date) || a.hash.localeCompare(b.hash);
    main.sort(newest);
    const branches = {main};
    const all = [...main];
    project.features.forEach(([branch, ...paths], branchIndex) => {
      const fork = 18 + branchIndex * 21;
      const shared = main.filter(row => row.date < new Date(today - fork * day).toISOString());
      size.clear();
      for (const row of shared) {
        for (const [path, added, deleted] of row.files) size.set(path, (size.get(path) || 0) + added - deleted);
      }
      const changes = [];
      record(changes, fork, branchIndex + 1, paths.map(path => [path, 25 + random(74), 0]),
        branchIndex ? "Prepare release notes" : "Introduce " + branch.split("/").at(-1).replaceAll("-", " "), 10);
      for (let age = fork - 1; age >= 1 + branchIndex; age--) {
        if (age % 3 === 0) activity(changes, age, paths.concat(project.files.slice(-6)), 1 + random(3));
      }
      branches[branch] = shared.concat(changes).sort(newest);
      all.push(...changes);
    });
    return {...project, branches, all: all.sort(newest), created: new Date(today - (190 - index) * day).toISOString()};
  }

  return {day, languages, matches, authors, buildProjects: today => projects.map((project, index) => buildProject(project, index, today))};
})();
