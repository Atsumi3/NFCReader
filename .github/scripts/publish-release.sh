#!/usr/bin/env bash
set -euo pipefail

fail() {
  echo "::error::$*" >&2
  exit 1
}

fetch_develop() {
  git fetch --no-tags origin +refs/heads/develop:refs/remotes/origin/develop
}

read_version() {
  local major minor patch
  major="$(sed -n 's/^VERSION_MAJOR=//p' gradle.properties)"
  minor="$(sed -n 's/^VERSION_MINOR=//p' gradle.properties)"
  patch="$(sed -n 's/^VERSION_PATCH=//p' gradle.properties)"
  [[ "$major" =~ ^[0-9]+$ && "$minor" =~ ^[0-9]+$ && "$patch" =~ ^[0-9]+$ ]] || fail "gradle.properties contains an invalid version."
  printf '%s.%s.%s\n' "$major" "$minor" "$patch"
}

build_apk() {
  local version="$1"
  local expected_sha="$2"
  local apk_source=app/build/outputs/apk/release/app-release.apk

  [[ "$(git rev-parse HEAD)" == "$expected_sha" ]] || fail "Refusing to build $version from an unexpected commit."
  rm -f "$apk_source"
  ./gradlew testDebugUnitTest assembleRelease
  [[ -f "$apk_source" ]] || fail "The release APK was not produced."
  cp "$apk_source" "nfcreader-$version.apk"
}

publish_apk() {
  local version="$1"
  local target_sha="$2"
  local release_exists="$3"

  if [[ "$release_exists" == true ]]; then
    gh release upload "$version" "nfcreader-$version.apk" --clobber
  else
    gh release create "$version" "nfcreader-$version.apk" \
      --title "$version" \
      --target "$target_sha" \
      --generate-notes
  fi
}

source_sha="$(git rev-parse --verify HEAD^{commit})"
run_id="${GITHUB_RUN_ID:?GITHUB_RUN_ID is required}"
bump="${BUMP:-patch}"

if [[ "${GITHUB_EVENT_NAME:-}" == push && "$source_sha" != "${GITHUB_SHA:-}" ]]; then
  fail "Checkout $source_sha does not match push commit ${GITHUB_SHA:-unset}."
fi

fetch_develop
develop_sha="$(git rev-parse refs/remotes/origin/develop)"
latest_version_commit="$(git log "$develop_sha" -1 --format='%H' -- gradle.properties)"

if [[ -n "$latest_version_commit" ]]; then
  subject="$(git show -s --format=%s "$latest_version_commit")"
  if [[ "$subject" =~ ^Bump\ version\ to\ ([0-9]+\.[0-9]+\.[0-9]+)\ \(release\ run\ ([0-9]+)\)$ ]]; then
    pending_version="${BASH_REMATCH[1]}"
    pending_run="${BASH_REMATCH[2]}"
    release_exists=false
    asset_exists=false

    if gh release view "$pending_version" --json tagName >/dev/null 2>&1; then
      release_exists=true
      pending_assets="$(gh release view "$pending_version" --json assets --jq '.assets[].name')"
      if printf '%s\n' "$pending_assets" | grep -Fxq "nfcreader-$pending_version.apk"; then
        asset_exists=true
      fi
    fi

    if [[ "$asset_exists" == true && "$pending_run" == "$run_id" ]]; then
      echo "Release $pending_version already exists for run $run_id."
      exit 0
    fi

    if [[ "$asset_exists" != true ]]; then
      git merge-base --is-ancestor "$latest_version_commit" "$develop_sha" || fail "Pending version commit is not on develop."
      git checkout --detach "$latest_version_commit"
      [[ "$(read_version)" == "$pending_version" ]] || fail "Pending version commit does not contain version $pending_version."
      build_apk "$pending_version" "$latest_version_commit"
      publish_apk "$pending_version" "$latest_version_commit" "$release_exists"

      if [[ "$pending_run" == "$run_id" ]]; then
        echo "Recovered release $pending_version for run $run_id."
        exit 0
      fi

      fetch_develop
      develop_sha="$(git rev-parse refs/remotes/origin/develop)"
      [[ "$source_sha" == "$develop_sha" ]] || fail "Recovered $pending_version from its exact commit; source $source_sha is stale against develop $develop_sha, so no newer source was published."
    fi
  fi
fi

fetch_develop
develop_sha="$(git rev-parse refs/remotes/origin/develop)"
[[ "$source_sha" == "$develop_sha" ]] || fail "Source $source_sha is stale against develop $develop_sha; refusing to publish stale source."
git checkout --detach "$source_sha"

version="$(read_version)"
IFS=. read -r major minor patch <<< "$version"
case "$bump" in
  major) major=$((major + 1)); minor=0; patch=0 ;;
  minor) minor=$((minor + 1)); patch=0 ;;
  patch) patch=$((patch + 1)) ;;
  *) fail "Unsupported version bump: $bump" ;;
esac
version="$major.$minor.$patch"
sed -i "s/^VERSION_MAJOR=.*/VERSION_MAJOR=$major/" gradle.properties
sed -i "s/^VERSION_MINOR=.*/VERSION_MINOR=$minor/" gradle.properties
sed -i "s/^VERSION_PATCH=.*/VERSION_PATCH=$patch/" gradle.properties

build_apk "$version" "$source_sha"
fetch_develop
develop_sha="$(git rev-parse refs/remotes/origin/develop)"
[[ "$source_sha" == "$develop_sha" ]] || fail "develop advanced from $source_sha to $develop_sha during the build; refusing to push or publish this stale build."

git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git add gradle.properties
git commit -m "Bump version to $version (release run $run_id)"
target_sha="$(git rev-parse HEAD)"
git push origin HEAD:refs/heads/develop
publish_apk "$version" "$target_sha" false
