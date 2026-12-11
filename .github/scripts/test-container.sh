#!/usr/bin/env bash
set -euo pipefail

root=$(pwd)
artifact="$RUNNER_TEMP/repoglint-test"
work=$(mktemp -d "$RUNNER_TEMP/repoglint-smoke.XXXXXX")
platform="linux/$IMAGE_ARCH"
local_image="ocidir://$work/layout:native"
test_image=ghcr.io/zambaleta/repoglint:ci
compose=(docker compose --project-name "repoglint-smoke-$$" --project-directory "$work"
  -f "$root/docker-compose.yaml" -f "$root/docker-compose.ghcr.yaml")

export REPOGLINT_IMAGE_TAG=ci REPOGLINT_BIND_ADDRESS=0.0.0.0 REPOGLINT_PORT=0
export REPOGLINT_UID REPOGLINT_GID
REPOGLINT_UID=$(id -u)
REPOGLINT_GID=$(id -g)

cleanup() {
  local status=$?
  if (( status != 0 )); then
    "${compose[@]}" logs --no-color --tail=80 >&2 || true
  fi
  "${compose[@]}" down --timeout 5 || true
}
trap cleanup EXIT

regctl image import "$local_image" "$artifact/image.tar"
manifest=$(regctl manifest get "$local_image" --platform "$platform" --format raw-body)
config_digest=$(jq -er '.config.digest | select(test("^sha256:[a-f0-9]{64}$"))' <<< "$manifest")
manifest_digest=$(regctl image digest "$local_image" --platform "$platform")
regctl image export "$local_image" "$artifact/docker-image.tar" --platform "$platform" --name "$test_image"
docker image load --input "$artifact/docker-image.tar"
read -r image_id image_platform < <(docker image inspect --format '{{.Id}} {{.Os}}/{{.Architecture}}' "$test_image")
[[ "$image_platform" == "$platform" && ( "$image_id" == "$config_digest" || "$image_id" == "$manifest_digest" ) ]]
docker run --rm --volume "$root/tests:/tests:ro" "$test_image" python -B -m unittest discover -s /tests

umask 077
mkdir "$work/data" "$work/private" "$work/secrets"
cp config.example.json "$work/private/config.json"
printf '%s\n' 'synthetic-repoglint-password' > "$work/private/dashboard-password"
fake_token='synthetic_fixture_token'
password='synthetic-repoglint-password'

check_container() {
  local id
  id=$("${compose[@]}" ps --quiet repoglint)
  docker inspect "$id" | jq -e --arg config "$config_digest" --arg manifest "$manifest_digest" \
    --arg user "$REPOGLINT_UID:$REPOGLINT_GID" '
      .[0] |
      (.Image == $config or .Image == $manifest) and .Config.User == $user and
      .HostConfig.ReadonlyRootfs and (.HostConfig.CapDrop | index("ALL") != null) and
      any(.HostConfig.SecurityOpt[]; startswith("no-new-privileges")) and
      (.HostConfig.Tmpfs["/tmp"] | contains("noexec") and contains("nosuid")) and
      any(.Mounts[]; .Destination == "/run/repoglint" and .RW == false) and
      any(.Mounts[]; .Destination == "/data" and .RW == true) and
      any(.Mounts[]; .Destination == "/run/repoglint-secrets" and .RW == true) and
      (.NetworkSettings.Ports["8000/tcp"] | length == 1 and .[0].HostIp == "127.0.0.1")
    ' > /dev/null
  printf '%s\n' "$id"
}

wait_for_dashboard() {
  local address
  address=$("${compose[@]}" port repoglint 8000)
  url="http://$address"
  for _ in {1..30}; do
    if [[ $(curl --noproxy '*' --silent --max-time 2 --output /dev/null \
                  --write-out '%{http_code}' "$url/login" || true) == 200 ]]; then
      return
    fi
    sleep 1
  done
  printf 'Dashboard did not start or did not serve its login page\n' >&2
  return 1
}

request() {
  curl --noproxy '*' --silent --show-error --max-time 10 "${tls[@]}" "$@"
}

form_token() {
  sed -n 's/.*name="csrf" value="\([0-9a-f]*\)".*/\1/p' "$1" | head -n 1
}

sign_in() {
  local challenge
  request --fail --cookie-jar "$work/cookies" --output "$work/login.html" "$url/login"
  challenge=$(form_token "$work/login.html")
  [[ ${#challenge} == 64 ]]
  [[ $(request --cookie "$work/cookies" --cookie-jar "$work/cookies" --dump-header "$work/login.headers" \
      --header "Origin: $url" --data-urlencode "csrf=$challenge" --data-urlencode 'username=repoglint' \
      --data-urlencode "password=$1" --data-urlencode 'remember=1' --output /dev/null \
      --write-out '%{http_code}' "$url/login") == "$2" ]]
}

session_request() {
  request --cookie "$work/cookies" "$@"
}

tls=()
"${compose[@]}" up --detach --no-build --pull never
wait_for_dashboard
first_container=$(check_container)
sign_in 'wrong-fixture-password' 401
sign_in "$password" 303
grep -qi '^Set-Cookie: local-repoglint-session=.*HttpOnly.*SameSite=Lax' "$work/login.headers"
session_request --fail --output "$work/dashboard.html" "$url/"
grep -q '<title>RepoGlint' "$work/dashboard.html"
[[ $(session_request --header 'Host: untrusted.invalid' \
              --output /dev/null --write-out '%{http_code}' "$url/") == 400 ]]
[[ $(request --output /dev/null --write-out '%{http_code}' "$url/api/export") == 401 ]]

"${compose[@]}" exec -T repoglint python - "$REPOGLINT_UID" "$REPOGLINT_GID" <<'PY'
from errno import EACCES, EPERM, EROFS
from pathlib import Path
import os
import sys

assert (os.getuid(), os.getgid()) == tuple(map(int, sys.argv[1:]))
assert os.getuid() != 0
for directory in (Path("/app"), Path("/run/repoglint")):
    try:
        (directory / "ci-write-check").touch(exist_ok=False)
    except OSError as error:
        assert error.errno in (EACCES, EPERM, EROFS)
    else:
        raise AssertionError(f"Unexpected write to {directory}")
for directory in (Path("/data"), Path("/tmp")):
    probe = directory / "ci-write-check"
    probe.write_text("synthetic")
    assert probe.read_text() == "synthetic"
    probe.unlink()
PY

data='{"name":"Fictional CI folder"}'
csrf=$(session_request --fail "$url/api/session" | jq -er .csrf)
[[ $(session_request --header 'Content-Type: application/json' --data "$data" \
              --header 'X-RepoGlint-Action: manage' \
              --output /dev/null --write-out '%{http_code}' "$url/api/folders") == 403 ]]
[[ $(session_request --header 'Content-Type: application/json' --header "X-RepoGlint-CSRF: $csrf" \
              --header 'X-RepoGlint-Action: manage' --data "$data" \
              --output /dev/null --write-out '%{http_code}' "$url/api/folders") == 201 ]]
[[ $(session_request --header 'Content-Type: application/json' --header "X-RepoGlint-CSRF: $csrf" \
              --header 'X-RepoGlint-Action: manage' \
              --data "{\"label\":\"Fictional CI token\",\"token\":\"$fake_token\"}" \
              --output "$work/token.json" --write-out '%{http_code}' "$url/api/tokens") == 201 ]]
token_id=$(jq -er .id "$work/token.json")
[[ $(stat --format '%a:%u:%g' "$work/data/repositories.sqlite3") == "600:$REPOGLINT_UID:$REPOGLINT_GID" ]]
[[ $(stat --format '%a:%u:%g' "$work/data/auth.sqlite3") == "600:$REPOGLINT_UID:$REPOGLINT_GID" ]]
[[ $(stat --format '%a:%u:%g' "$work/secrets/github-token.key") == "600:$REPOGLINT_UID:$REPOGLINT_GID" ]]
if grep -aFq -- "$fake_token" "$work/data/repositories.sqlite3"; then
  printf 'Plaintext fixture in token registry\n' >&2
  exit 1
fi
[[ -s "$work/private/dashboard-password" ]]

"${compose[@]}" up --detach --no-build --pull never --force-recreate
wait_for_dashboard
[[ $(check_container) != "$first_container" ]]
session_request --fail "$url/api/repositories" |
  jq -e --arg id "$token_id" '
    .folders == ["Fictional CI folder"] and .repositories == [] and
    .tokens == [{"id": $id, "label": "Fictional CI token", "uses": 0}]
  ' > /dev/null

session_request --fail --output "$work/export.zip" "$url/api/export?ui=en"
python -B - "$work" "$fake_token" <<'PY'
from pathlib import Path
from runpy import run_path
import json
import sys
from zipfile import ZipFile

work = Path(sys.argv[1])
allowlist = run_path("export_package.py")["PACKAGE_FILES"]
expected = {"repoglint/" + name for name in allowlist} | {"repoglint/data/", "repoglint/private/"}
private_values = (
    sys.argv[2].encode(), b"synthetic-repoglint-password", b"Fictional CI folder", b"Fictional CI token",
    json.loads((work / "secrets/github-token.key").read_text())["key"].encode(),
)
with ZipFile(work / "export.zip") as archive:
    assert archive.testzip() is None
    assert set(archive.namelist()) == expected and len(archive.namelist()) == len(expected)
    for name in archive.namelist():
        content = archive.read(name)
        assert not any(value in content for value in private_values), name
    assert archive.read("repoglint/LICENSE") == Path("LICENSE").read_bytes()
    assert archive.read("repoglint/static/logo.svg") == Path("static/logo.svg").read_bytes()
    assert b'"127.0.0.1:${REPOGLINT_PORT:-8088}:8000"' in archive.read("repoglint/docker-compose.yaml")
    archive.extractall(work / "extracted")
PY
docker compose --project-directory "$work/extracted/repoglint" \
  -f "$work/extracted/repoglint/docker-compose.yaml" config --format json |
  jq -e '.services.repoglint.build.context != null and .services.repoglint.image == null' > /dev/null

mkdir "$work/caddy-state"
export REPOGLINT_IMAGE="$test_image" REPOGLINT_HTTPS_HOST=127.0.0.1 REPOGLINT_HTTPS_PORT=0
compose=(docker compose --project-name "repoglint-smoke-$$" --project-directory "$work"
  -f "$work/extracted/repoglint/docker-compose.https.yaml")
"${compose[@]}" pull caddy
"${compose[@]}" up --detach --no-build --pull never

backend=$("${compose[@]}" ps --quiet repoglint)
docker inspect "$backend" | jq -e --arg config "$config_digest" --arg manifest "$manifest_digest" '
  .[0] | (.Image == $config or .Image == $manifest) and (.HostConfig.PortBindings | length == 0) and
    ([.Mounts[] | .Destination] | sort) == ["/data", "/run/repoglint", "/run/repoglint-secrets"]
' > /dev/null
address=$("${compose[@]}" port caddy 8443)
[[ "$address" == 127.0.0.1:* ]]
url="https://$address"
root_cert="$work/caddy-state/caddy/pki/authorities/local/root.crt"
for _ in {1..30}; do
  if [[ -s "$root_cert" ]] && [[ $(curl --noproxy '*' --silent --max-time 2 \
      --cacert "$root_cert" --output /dev/null --write-out '%{http_code}' "$url/api/session" || true) == 401 ]]; then
    break
  fi
  sleep 1
done
[[ $(request --cacert "$root_cert" --output /dev/null --write-out '%{http_code}' "$url/api/session") == 401 ]]
status=0
curl --noproxy '*' --silent --max-time 5 --output /dev/null "$url/" || status=$?
[[ "$status" == 60 ]]
status=0
curl --noproxy '*' --silent --max-time 5 --output /dev/null "http://$address/" || status=$?
# Caddy may refuse HTTP or return an error explaining that this port requires TLS.
(( status != 0 )) || [[ $(request --output /dev/null --write-out '%{http_code}' "http://$address/") == 400 ]]
tls=(--cacert "$root_cert")
sign_in "$password" 303
grep -qi '^Set-Cookie: __Host-repoglint-session=.*Secure.*HttpOnly.*SameSite=Lax' "$work/login.headers"
session_request --fail "$url/api/repositories" |
  jq -e --arg id "$token_id" '
    .folders == ["Fictional CI folder"] and .tokens == [{id: $id, label: "Fictional CI token", uses: 0}]
  ' > /dev/null
session_request --fail --output /dev/null "$url/api/export"

touch "$work/data/auth-recovery-request"
"${compose[@]}" restart repoglint
recovery_file="$work/data/auth-codes/recovery-code"
for _ in {1..15}; do
  if [[ -s "$recovery_file" ]] && request --fail --cookie-jar "$work/recovery-cookies" \
      --output "$work/recovery.html" "$url/recover"; then
    break
  fi
  sleep 1
done
challenge=$(form_token "$work/recovery.html")
[[ ${#challenge} == 64 && -s "$recovery_file" && ! -e "$work/data/auth-recovery-request" ]]
new_password='synthetic recovered password'
[[ $(request --cookie "$work/recovery-cookies" --header "Origin: $url" \
      --data-urlencode "csrf=$challenge" --data-urlencode "code@$recovery_file" \
      --data-urlencode "new_password=$new_password" --data-urlencode "confirm=$new_password" \
      --output /dev/null --write-out '%{http_code}' "$url/recover") == 303 ]]
[[ ! -e "$recovery_file" ]]
[[ $(session_request --output /dev/null --write-out '%{http_code}' "$url/api/session") == 401 ]]
sign_in "$password" 401
sign_in "$new_password" 303

archive_hash=$(sha256sum "$artifact/image.tar" | cut -d ' ' -f 1)
jq -n --arg platform "$platform" --arg archive_sha256 "$archive_hash" \
  --arg manifest "$manifest_digest" --arg config "$config_digest" \
  '{platform: $platform, archive_sha256: $archive_sha256, manifest: $manifest, config: $config}' \
  > "$artifact/tested.json"
