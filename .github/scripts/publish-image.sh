#!/usr/bin/env bash
set -euo pipefail

image=ghcr.io/zambaleta/repoglint
source_url=https://github.com/zambaleta/RepoGlint
license=AGPL-3.0-only
stable_pattern='^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$'
artifacts="$RUNNER_TEMP/repoglint-publish"
layout="ocidir://$RUNNER_TEMP/repoglint-index"
revision=$(git rev-parse HEAD)

[[ $GITHUB_REPOSITORY == zambaleta/RepoGlint ]]
if [[ $IMAGE_VERSION == dev ]]; then
  [[ $GITHUB_EVENT_NAME == workflow_dispatch && $GITHUB_REF == refs/heads/main ]]
else
  [[ $IMAGE_VERSION =~ $stable_pattern && $GITHUB_EVENT_NAME == push &&
     $GITHUB_REF == "refs/tags/$IMAGE_VERSION" ]]
fi

declare -A manifest_digests
for arch in amd64 arm64; do
  platform="linux/$arch"
  source_image="$layout:$arch"
  tested="$artifacts/tested-$arch/tested.json"
  archive="$artifacts/tested-$arch/image.tar"
  jq -e --arg platform "$platform" '
    .platform == $platform and (.archive_sha256 | test("^[a-f0-9]{64}$")) and
    (.manifest | test("^sha256:[a-f0-9]{64}$")) and (.config | test("^sha256:[a-f0-9]{64}$"))
  ' "$tested" > /dev/null
  expected_hash=$(jq -r '.archive_sha256' "$tested")
  printf '%s  %s\n' "$expected_hash" "$archive" | sha256sum --check
  regctl image import "$source_image" "$archive"
  manifest_digests[$arch]=$(jq -r '.manifest' "$tested")
  [[ $(regctl image digest "$source_image" --platform "$platform") == "${manifest_digests[$arch]}" ]]
  config_digest=$(regctl manifest get "$source_image" --platform "$platform" --format raw-body |
    jq -er '.config.digest')
  [[ $config_digest == "$(jq -r '.config' "$tested")" ]]
  regctl blob get "$source_image" "$config_digest" |
    jq -e --arg arch "$arch" --arg url "$source_url" --arg version "$IMAGE_VERSION" \
      --arg license "$license" --arg revision "$revision" '
        .os == "linux" and .architecture == $arch and (.config.Labels |
        .["org.opencontainers.image.source"] == $url and
        .["org.opencontainers.image.version"] == $version and
        .["org.opencontainers.image.licenses"] == $license and
        .["org.opencontainers.image.revision"] == $revision)
      ' > /dev/null
done

regctl index create "$layout:multi" --ref "$layout:amd64" --ref "$layout:arm64" \
  --annotation "org.opencontainers.image.source=$source_url" \
  --annotation "org.opencontainers.image.version=$IMAGE_VERSION" \
  --annotation "org.opencontainers.image.licenses=$license" \
  --annotation "org.opencontainers.image.revision=$revision"
regctl manifest get "$layout:multi" --format raw-body |
  jq -e --arg amd64 "${manifest_digests[amd64]}" --arg arm64 "${manifest_digests[arm64]}" '
    .manifests | length == 2 and
    any(.[]; .platform.os == "linux" and .platform.architecture == "amd64" and .digest == $amd64) and
    any(.[]; .platform.os == "linux" and .platform.architecture == "arm64" and .digest == $arm64)
  ' > /dev/null

digest=$(regctl image digest "$layout:multi")
# Copy only the combined index and its referenced content, with no staging tags.
regctl image copy "$layout:multi" "$image:$IMAGE_VERSION"
[[ $(regctl image digest "$image:$IMAGE_VERSION") == "$digest" ]]
for arch in amd64 arm64; do
  [[ $(regctl image digest "$image@$digest" --platform "linux/$arch") == "${manifest_digests[$arch]}" ]]
done
printf 'Verified %s:%s at %s\n' "$image" "$IMAGE_VERSION" "$digest"

if [[ $IMAGE_VERSION == dev ]]; then
  exit 0
fi

# Stable jobs share a queue. Only the highest published stable version can move latest.
tags=$(regctl tag ls "$image")
highest=$(printf '%s\n' "$tags" | grep -Ex "$stable_pattern" | LC_ALL=C sort -V | tail -n 1)
if [[ $IMAGE_VERSION != "$highest" ]]; then
  printf 'Keeping latest for the newer published version %s\n' "$highest"
  exit 0
fi

if grep -Fxq latest <<< "$tags"; then
  latest_manifest=$(regctl manifest get "$image:latest" --format raw-body)
  latest_version=$(jq -er '.annotations["org.opencontainers.image.version"]' <<< "$latest_manifest")
  [[ $latest_version =~ $stable_pattern ]]
  highest=$(printf '%s\n' "$latest_version" "$IMAGE_VERSION" | LC_ALL=C sort -V | tail -n 1)
  if [[ $IMAGE_VERSION != "$highest" ]]; then
    printf 'Keeping latest at %s\n' "$latest_version"
    exit 0
  fi
fi

regctl image copy "$image@$digest" "$image:latest"
[[ $(regctl image digest "$image:latest") == "$digest" ]]
printf 'Verified %s:latest at %s\n' "$image" "$digest"
