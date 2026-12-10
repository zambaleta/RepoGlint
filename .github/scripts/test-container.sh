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

export REPOGLINT_IMAGE_TAG=ci REPOGLINT_BIND_ADDRESS=127.0.0.1 REPOGLINT_PORT=0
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
regctl image export "$local_image" "$work/docker-image.tar" --platform "$platform" --name "$test_image"
docker image load --input "$work/docker-image.tar"
[[ $(docker image inspect --format '{{.Id}} {{.Os}}/{{.Architecture}}' "$test_image") == "$config_digest $platform" ]]

umask 077
mkdir "$work/data" "$work/private"
cp config.example.json "$work/private/config.json"
printf '%s\n' 'synthetic-repoglint-password' > "$work/private/dashboard-password"
fake_token='synthetic_fixture_token'
credentials='repoglint:synthetic-repoglint-password'

check_container() {
  local id
  id=$("${compose[@]}" ps --quiet repoglint)
  docker inspect "$id" | jq -e --arg image "$config_digest" \
    --arg user "$REPOGLINT_UID:$REPOGLINT_GID" '
      .[0] |
      .Image == $image and .Config.User == $user and
      .HostConfig.ReadonlyRootfs and (.HostConfig.CapDrop | index("ALL") != null) and
      any(.HostConfig.SecurityOpt[]; startswith("no-new-privileges")) and
      (.HostConfig.Tmpfs["/tmp"] | contains("noexec") and contains("nosuid")) and
      any(.Mounts[]; .Destination == "/run/repoglint" and .RW == false) and
      any(.Mounts[]; .Destination == "/data" and .RW == true) and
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
                  --write-out '%{http_code}' "$url/" || true) == 401 ]]; then
      return
    fi
    sleep 1
  done
  printf 'Dashboard did not start or did not challenge for authentication\n' >&2
  return 1
}

request() {
  curl --noproxy '*' --silent --show-error --max-time 10 "$@"
}

"${compose[@]}" up --detach --no-build --pull never
wait_for_dashboard
first_container=$(check_container)
[[ $(request --user 'repoglint:wrong-fixture-password' --output /dev/null \
              --write-out '%{http_code}' "$url/") == 401 ]]
request --fail --user "$credentials" --output "$work/dashboard.html" "$url/"
grep -q '<title>RepoGlint' "$work/dashboard.html"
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
[[ $(request --user "$credentials" --header 'Content-Type: application/json' --data "$data" \
              --output /dev/null --write-out '%{http_code}' "$url/api/folders") == 403 ]]
[[ $(request --user "$credentials" --header 'Content-Type: application/json' \
              --header 'X-RepoGlint-Action: manage' --data "$data" \
              --output /dev/null --write-out '%{http_code}' "$url/api/folders") == 201 ]]
[[ $(request --user "$credentials" --header 'Content-Type: application/json' \
              --header 'X-RepoGlint-Action: manage' \
              --data "{\"label\":\"Fictional CI token\",\"token\":\"$fake_token\"}" \
              --output "$work/token.json" --write-out '%{http_code}' "$url/api/tokens") == 201 ]]
token_id=$(jq -er .id "$work/token.json")
[[ $(stat --format '%a:%u:%g' "$work/data/repositories.sqlite3") == "600:$REPOGLINT_UID:$REPOGLINT_GID" ]]

"${compose[@]}" up --detach --no-build --pull never --force-recreate
wait_for_dashboard
[[ $(check_container) != "$first_container" ]]
request --fail --user "$credentials" "$url/api/repositories" |
  jq -e --arg id "$token_id" '
    .folders == ["Fictional CI folder"] and .repositories == [] and
    .tokens == [{"id": $id, "label": "Fictional CI token", "uses": 0}]
  ' > /dev/null

request --fail --user "$credentials" --output "$work/export.zip" "$url/api/export?ui=en"
python -B - "$work" "$fake_token" <<'PY'
from pathlib import Path
from runpy import run_path
import sys
from zipfile import ZipFile

work = Path(sys.argv[1])
allowlist = run_path("export_package.py")["PACKAGE_FILES"]
expected = {"repoglint/" + name for name in allowlist} | {"repoglint/data/", "repoglint/private/"}
private_values = (
    sys.argv[2].encode(), b"synthetic-repoglint-password", b"Fictional CI folder", b"Fictional CI token",
)
with ZipFile(work / "export.zip") as archive:
    assert archive.testzip() is None
    assert set(archive.namelist()) == expected and len(archive.namelist()) == len(expected)
    for name in archive.namelist():
        content = archive.read(name)
        assert not any(value in content for value in private_values), name
    assert archive.read("repoglint/LICENSE") == Path("LICENSE").read_bytes()
    assert archive.read("repoglint/static/logo.svg") == Path("static/logo.svg").read_bytes()
    assert b"REPOGLINT_BIND_ADDRESS:-127.0.0.1" in archive.read("repoglint/docker-compose.yaml")
    archive.extractall(work / "extracted")
PY
docker compose --project-directory "$work/extracted/repoglint" \
  -f "$work/extracted/repoglint/docker-compose.yaml" config --format json |
  jq -e '.services.repoglint.build.context != null and .services.repoglint.image == null' > /dev/null

archive_hash=$(sha256sum "$artifact/image.tar" | cut -d ' ' -f 1)
jq -n --arg platform "$platform" --arg archive_sha256 "$archive_hash" \
  --arg manifest "$manifest_digest" --arg config "$config_digest" \
  '{platform: $platform, archive_sha256: $archive_sha256, manifest: $manifest, config: $config}' \
  > "$artifact/tested.json"
