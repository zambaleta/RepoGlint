# RepoGlint demo development

The Pages build reuses the application entry point and the public frontend assets from `static/`. Keep new shared assets in the Docker and ZIP allowlists where applicable. Demo data, browser storage, navigation, and the notice live in this directory.

## Preview

Choose an empty output directory and serve its parent so the demo runs under the same path as GitHub Pages.

```sh
python3 -B demo/build.py .cache/pages-preview/RepoGlint
python3 -m http.server 8090 --bind 127.0.0.1 --directory .cache/pages-preview
```

Open <http://127.0.0.1:8090/RepoGlint/>.

## Test

Install the Python dependencies in a virtual environment and use Node.js 24 for the browser checks. Run these commands from the repository root with the virtual environment active.

```sh
python3 -m pip install -r requirements.txt
npm ci --prefix demo
node demo/node_modules/playwright-core/cli.js install chromium --only-shell
npm --prefix demo test
```

The tests build a disposable artifact unless `DEMO_SITE` points to one already assembled. They also start an authenticated Flask instance with a fictional password and temporary storage. GitHub Pages deploys the artifact that passed these checks.
