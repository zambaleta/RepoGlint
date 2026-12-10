#!/usr/bin/env bash
set -euo pipefail

case "$(uname -m)" in
  x86_64)
    binary=regctl-linux-amd64
    checksum=5d29de7d03b04b50e03d7504bf57430d0d0cb434ffa126989b09960f1b0180e4
    ;;
  aarch64)
    binary=regctl-linux-arm64
    checksum=e9fff169d2e659241f04d385306d1c2bf057d2e0de607367c9f7506c9787014d
    ;;
  *) printf 'Unsupported runner architecture\n' >&2; exit 1 ;;
esac

curl --fail --silent --show-error --location --retry 3 --proto '=https' \
  "https://github.com/regclient/regclient/releases/download/v0.12.0/$binary" \
  --output "$RUNNER_TEMP/regctl"
printf '%s  %s\n' "$checksum" "$RUNNER_TEMP/regctl" | sha256sum --check
chmod +x "$RUNNER_TEMP/regctl"
printf '%s\n' "$RUNNER_TEMP" >> "$GITHUB_PATH"
