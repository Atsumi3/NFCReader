#!/usr/bin/env bash
set -euo pipefail

fail() {
  echo "::error::$*" >&2
  exit 1
}

fetch_release_refs() {
  git fetch --no-tags origin +refs/heads/develop:refs/remotes/origin/develop
  git fetch --no-tags origin 'refs/tags/*:refs/tags/*'
}

is_semver() {
  [[ "$1" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]]
}

version_greater() {
  local left_major left_minor left_patch right_major right_minor right_patch
  IFS=. read -r left_major left_minor left_patch <<< "$1"
  IFS=. read -r right_major right_minor right_patch <<< "$2"

  if (( left_major != right_major )); then
    (( left_major > right_major ))
  elif (( left_minor != right_minor )); then
    (( left_minor > right_minor ))
  else
    (( left_patch > right_patch ))
  fi
}

read_version_from_commit() {
  local commit="$1"
  local properties major minor patch version
  properties="$(git show "$commit:gradle.properties")" || return 1
  major="$(printf '%s\n' "$properties" | sed -n 's/^VERSION_MAJOR=//p')"
  minor="$(printf '%s\n' "$properties" | sed -n 's/^VERSION_MINOR=//p')"
  patch="$(printf '%s\n' "$properties" | sed -n 's/^VERSION_PATCH=//p')"
  version="$major.$minor.$patch"
  is_semver "$version" || return 1
  printf '%s\n' "$version"
}

next_version() {
  local current="$1"
  local bump="$2"
  local major minor patch
  is_semver "$current" || fail "Invalid release version: $current"
  IFS=. read -r major minor patch <<< "$current"
  case "$bump" in
    major) major=$((major + 1)); minor=0; patch=0 ;;
    minor) minor=$((minor + 1)); patch=0 ;;
    patch) patch=$((patch + 1)) ;;
    *) fail "Unsupported version bump: $bump" ;;
  esac
  printf '%s.%s.%s\n' "$major" "$minor" "$patch"
}

highest_version() {
  local baseline="$1"
  local latest="$baseline"
  local release_tags tag
  release_tags="$(gh release list --exclude-drafts --exclude-pre-releases --limit 1000 --json tagName --jq '.[].tagName')"

  while IFS= read -r tag; do
    [[ -n "$tag" ]] || continue
    is_semver "$tag" || continue
    if version_greater "$tag" "$latest"; then
      latest="$tag"
    fi
  done < <(
    {
      git for-each-ref --sort=version:refname --format='%(refname:strip=2)' refs/tags
      printf '%s\n' "$release_tags"
    }
  )

  printf '%s\n' "$latest"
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

load_release_assets() {
  local version="$1"
  if release_assets="$(gh release view "$version" --json assets --jq '.assets[].name' 2>/dev/null)"; then
    release_exists=true
    release_is_draft="$(gh release view "$version" --json isDraft --jq '.isDraft')"
  else
    release_exists=false
    release_assets=""
    release_is_draft=false
  fi
}

has_release_asset() {
  printf '%s\n' "$release_assets" | grep -Fxq "$1"
}

workflow_tag_info() {
  local tag="$1"
  local commit subject tagged_version tagged_run parents parent body actual_version
  commit="$(git rev-parse --verify "refs/tags/$tag^{commit}" 2>/dev/null)" || return 1
  subject="$(git show -s --format=%s "$commit")" || return 1
  [[ "$subject" =~ ^Bump\ version\ to\ ([0-9]+\.[0-9]+\.[0-9]+)\ \(release\ run\ ([0-9]+)\)$ ]] || return 1
  tagged_version="${BASH_REMATCH[1]}"
  tagged_run="${BASH_REMATCH[2]}"
  [[ "$tagged_version" == "$tag" ]] || return 1
  actual_version="$(read_version_from_commit "$commit")" || return 1
  [[ "$actual_version" == "$tag" ]] || return 1
  parents="$(git show -s --format=%P "$commit")" || return 1
  [[ -n "$parents" && "$parents" != *" "* ]] || return 1
  parent="$parents"
  body="$(git show -s --format=%B "$commit")" || return 1
  grep -Fxq "Source commit: $parent" <<< "$body" || return 1
  printf '%s %s %s\n' "$commit" "$parent" "$tagged_run"
}

publish_apk() {
  local version="$1"
  local release_already_exists="$2"
  local release_is_draft="${3:-false}"

  if [[ "$release_already_exists" == true ]]; then
    gh release upload "$version" "nfcreader-$version.apk" --clobber
    if [[ "$release_is_draft" == true ]]; then
      gh release edit "$version" --draft=false
    fi
  else
    gh release create "$version" "nfcreader-$version.apk" \
      --verify-tag \
      --title "$version" \
      --generate-notes
  fi
}

recover_release() {
  local version="$1"
  local tag_commit="$2"
  local release_already_exists="$3"
  local release_is_draft="$4"
  local tagged_version
  tagged_version="$(read_version_from_commit "$tag_commit")" || fail "Tag $version does not contain a valid gradle.properties version."
  [[ "$tagged_version" == "$version" ]] || fail "Tag $version points to a commit with version $tagged_version."
  git checkout --detach "$tag_commit"
  build_apk "$version" "$tag_commit"
  publish_apk "$version" "$release_already_exists" "$release_is_draft"
}

source_sha="$(git rev-parse --verify HEAD^{commit})"
run_id="${GITHUB_RUN_ID:?GITHUB_RUN_ID is required}"
bump="${BUMP:-patch}"

if [[ "${GITHUB_EVENT_NAME:-}" == push && "$source_sha" != "${GITHUB_SHA:-}" ]]; then
  fail "Checkout $source_sha does not match push commit ${GITHUB_SHA:-unset}."
fi

baseline_version="$(read_version_from_commit "$source_sha")" || fail "Source commit $source_sha has an invalid gradle.properties version."
fetch_release_refs

if [[ "${ARTIFACT_VERSION_ONLY:-false}" == true ]]; then
  latest_version="$(highest_version "$baseline_version")"
  next_version "$latest_version" "$bump"
  exit 0
fi

source_release_found=false
while IFS= read -r tag; do
  [[ -n "$tag" ]] || continue
  is_semver "$tag" || continue
  tag_commit="$(git rev-parse --verify "refs/tags/$tag^{commit}" 2>/dev/null)" || continue
  workflow_tag=false
  tag_parent=""
  tag_run_id=""
  if tag_info="$(workflow_tag_info "$tag")"; then
    workflow_tag=true
    read -r tag_commit tag_parent tag_run_id <<< "$tag_info"
  fi

  if [[ "$workflow_tag" != true && "$tag_commit" != "$source_sha" ]]; then
    continue
  fi

  load_release_assets "$tag"
  asset_exists=false
  if [[ "$release_exists" == true ]] && has_release_asset "nfcreader-$tag.apk"; then
    asset_exists=true
  fi

  if [[ "$asset_exists" == true && "$release_is_draft" != true ]]; then
    if [[ "$workflow_tag" == true && "$tag_run_id" == "$run_id" ]]; then
      echo "A release for run $run_id is already complete."
      exit 0
    fi
    if [[ "$tag_commit" == "$source_sha" || ( "$workflow_tag" == true && "$tag_parent" == "$source_sha" ) ]]; then
      if [[ "${GITHUB_EVENT_NAME:-}" != workflow_dispatch || "$tag_run_id" == "$run_id" ]]; then
        source_release_found=true
      fi
    fi
    continue
  fi

  [[ "$workflow_tag" == true ]] || continue
  if ! git merge-base --is-ancestor "$tag_parent" refs/remotes/origin/develop; then
    if [[ "$tag_run_id" == "$run_id" ]]; then
      fail "Release tag $tag for run $run_id cannot be recovered because source $tag_parent is not on develop."
    fi
    echo "Skipping recovery for $tag: source $tag_parent is not on develop."
    continue
  fi

  recover_release "$tag" "$tag_commit" "$release_exists" "$release_is_draft"
  if [[ "$tag_run_id" == "$run_id" ]]; then
    echo "Recovered release for run $run_id from tag $tag."
    exit 0
  fi
  if [[ "$tag_parent" == "$source_sha" ]]; then
    if [[ "${GITHUB_EVENT_NAME:-}" != workflow_dispatch || "$tag_run_id" == "$run_id" ]]; then
      source_release_found=true
    fi
  fi
done < <(git for-each-ref --sort=version:refname --format='%(refname:strip=2)' refs/tags)

if [[ "$source_release_found" == true ]]; then
  echo "A release for source $source_sha is already complete."
  exit 0
fi

fetch_release_refs
develop_sha="$(git rev-parse refs/remotes/origin/develop)"
[[ "$source_sha" == "$develop_sha" ]] || fail "Source $source_sha is stale against develop $develop_sha; refusing to publish stale source."

latest_version="$(highest_version "$baseline_version")"
version="$(next_version "$latest_version" "$bump")"
git checkout --detach "$source_sha"
IFS=. read -r major minor patch <<< "$version"
sed -i "s/^VERSION_MAJOR=.*/VERSION_MAJOR=$major/" gradle.properties
sed -i "s/^VERSION_MINOR=.*/VERSION_MINOR=$minor/" gradle.properties
sed -i "s/^VERSION_PATCH=.*/VERSION_PATCH=$patch/" gradle.properties

git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git add gradle.properties
git commit -m "Bump version to $version (release run $run_id)" -m "Source commit: $source_sha"
target_sha="$(git rev-parse HEAD)"
[[ "$(git rev-parse "$target_sha^")" == "$source_sha" ]] || fail "Release commit $target_sha does not have source $source_sha as its parent."

build_apk "$version" "$target_sha"
fetch_release_refs
develop_sha="$(git rev-parse refs/remotes/origin/develop)"
[[ "$source_sha" == "$develop_sha" ]] || fail "develop advanced from $source_sha to $develop_sha during the build; refusing to tag or publish this stale build."
latest_version_after_build="$(highest_version "$baseline_version")"
version_after_build="$(next_version "$latest_version_after_build" "$bump")"
[[ "$version_after_build" == "$version" ]] || fail "Release tags advanced during the build; expected $version_after_build, not $version."
git fetch --no-tags origin +refs/heads/develop:refs/remotes/origin/develop
develop_sha="$(git rev-parse refs/remotes/origin/develop)"
[[ "$source_sha" == "$develop_sha" ]] || fail "develop advanced from $source_sha to $develop_sha before the release tag was pushed."

git tag "$version" "$target_sha"
git push origin "refs/tags/$version:refs/tags/$version"
publish_apk "$version" false
