#!/usr/bin/env python3
"""Integration tests for tag-only release publication using local Git and CLI mocks."""

import json
import os
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".github/scripts/publish-release.sh"

MOCK_GH = r'''#!/usr/bin/env python3
import json
import os
import subprocess
import sys
from pathlib import Path

args = sys.argv[1:]
state_path = Path(os.environ["GH_STATE_PATH"])
calls_path = Path(os.environ["GH_CALLS_PATH"])
state = json.loads(state_path.read_text())
with calls_path.open("a") as calls:
    calls.write(json.dumps(args) + "\n")

if len(args) < 2 or args[0] != "release":
    print("unexpected gh invocation", file=sys.stderr)
    sys.exit(2)

action = args[1]
if action == "list":
    print("\n".join(sorted(tag for tag, release in state.items() if not release.get("isDraft", False))))
elif action == "view":
    tag = args[2]
    release = state.get(tag)
    if release is None:
        sys.exit(1)
    assets = release.get("assets", [])
    if "--jq" in args:
        query = args[args.index("--jq") + 1]
        if query == ".assets[].name":
            print("\n".join(asset["name"] for asset in assets))
        elif query == ".isDraft":
            print(str(release.get("isDraft", False)).lower())
        else:
            print(f"unexpected release view query: {query}", file=sys.stderr)
            sys.exit(2)
    else:
        print(json.dumps({"tagName": tag, "assets": assets, "isDraft": release.get("isDraft", False)}))
elif action == "edit":
    tag = args[2]
    release = state.get(tag)
    if release is None or "--draft=false" not in args:
        print("unexpected release edit", file=sys.stderr)
        sys.exit(2)
    release["isDraft"] = False
    state_path.write_text(json.dumps(state))
elif action in ("create", "upload"):
    tag = args[2]
    apk = Path(args[3])
    if action == "create":
        if "--verify-tag" not in args or "--target" in args:
            print("release creation must verify the pushed tag", file=sys.stderr)
            sys.exit(2)
        remote_tag = subprocess.run(
            ["git", "--git-dir", os.environ["GIT_REMOTE_PATH"], "rev-parse", f"refs/tags/{tag}^{{commit}}"],
            check=False,
            capture_output=True,
            text=True,
        )
        if remote_tag.returncode:
            print("release tag is missing", file=sys.stderr)
            sys.exit(1)
        if tag in state:
            print("release already exists", file=sys.stderr)
            sys.exit(1)
        fail_once = os.environ.get("GH_FAIL_CREATE_ONCE")
        if fail_once and not Path(fail_once).exists():
            Path(fail_once).touch()
            print("simulated release creation failure", file=sys.stderr)
            sys.exit(1)
        state[tag] = {
            "tagName": tag,
            "target": remote_tag.stdout.strip(),
            "isDraft": False,
            "assets": [],
        }
    else:
        if tag not in state:
            print("release does not exist", file=sys.stderr)
            sys.exit(1)
        state[tag]["assets"] = [
            asset for asset in state[tag].get("assets", []) if asset["name"] != apk.name
        ]

    state[tag]["assets"].append({"name": apk.name, "content": apk.read_text()})
    state_path.write_text(json.dumps(state))
else:
    print("unexpected gh invocation", file=sys.stderr)
    sys.exit(2)
'''

MOCK_GRADLEW = r'''#!/usr/bin/env bash
set -euo pipefail
if [[ -n "${ADVANCE_REPO:-}" && ! -e "$ADVANCE_MARKER" ]]; then
  git -C "$ADVANCE_REPO" fetch --no-tags origin +refs/heads/develop:refs/remotes/origin/develop
  git -C "$ADVANCE_REPO" checkout -B develop refs/remotes/origin/develop
  git -C "$ADVANCE_REPO" config user.name "Concurrent developer"
  git -C "$ADVANCE_REPO" config user.email "concurrent@example.invalid"
  printf 'concurrent\n' > "$ADVANCE_REPO/concurrent.txt"
  git -C "$ADVANCE_REPO" add concurrent.txt
  git -C "$ADVANCE_REPO" commit -m "Concurrent develop update"
  concurrent_sha="$(git -C "$ADVANCE_REPO" rev-parse HEAD)"
  git --git-dir "$ADVANCE_REMOTE" fetch --no-tags "$ADVANCE_REPO" refs/heads/develop
  git --git-dir "$ADVANCE_REMOTE" update-ref refs/heads/develop "$concurrent_sha"
  touch "$ADVANCE_MARKER"
fi
version="$(sed -n 's/^VERSION_MAJOR=\([0-9]*\)$/\1/p' gradle.properties).$(sed -n 's/^VERSION_MINOR=\([0-9]*\)$/\1/p' gradle.properties).$(sed -n 's/^VERSION_PATCH=\([0-9]*\)$/\1/p' gradle.properties)"
commit="$(git rev-parse HEAD)"
mkdir -p app/build/outputs/apk/release
printf 'commit=%s\nversion=%s\n' "$commit" "$version" > app/build/outputs/apk/release/app-release.apk
printf '%s %s\n' "$commit" "$version" >> "$BUILD_LOG"
'''


class PublishReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.remote = self.root / "origin.git"
        self.seed = self.root / "seed"
        self.work = self.root / "work"
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.git_env = os.environ.copy()
        self.git_env.update(
            GIT_AUTHOR_NAME="Release test",
            GIT_AUTHOR_EMAIL="release-test@example.invalid",
            GIT_COMMITTER_NAME="Release test",
            GIT_COMMITTER_EMAIL="release-test@example.invalid",
        )
        self.git(None, "init", "--bare", str(self.remote))
        self.git(None, "init", "-b", "develop", str(self.seed))
        self.git(self.seed, "config", "user.name", "Release test")
        self.git(self.seed, "config", "user.email", "release-test@example.invalid")
        (self.seed / "gradle.properties").write_text(
            "VERSION_MAJOR=2\nVERSION_MINOR=0\nVERSION_PATCH=1\n"
        )
        (self.seed / "app").mkdir()
        (self.seed / "app/build.gradle").write_text("test project\n")
        self.git(self.seed, "add", ".")
        self.git(self.seed, "commit", "-m", "Baseline version 2.0.1")
        self.baseline_sha = self.git(self.seed, "rev-parse", "HEAD").stdout.strip()
        self.git(self.seed, "tag", "2.0.1", self.baseline_sha)
        self.git(self.seed, "remote", "add", "origin", str(self.remote))
        self.git(self.seed, "push", "origin", "HEAD:refs/heads/develop")
        self.git(self.seed, "push", "origin", "refs/tags/2.0.1:refs/tags/2.0.1")
        self.git(None, "--git-dir", str(self.remote), "symbolic-ref", "HEAD", "refs/heads/develop")

        (self.seed / "source.txt").write_text("develop source\n")
        self.git(self.seed, "add", "source.txt")
        self.git(self.seed, "commit", "-m", "Develop source update")
        self.git(self.seed, "push", "origin", "HEAD:refs/heads/develop")
        self.source_sha = self.git(self.seed, "rev-parse", "HEAD").stdout.strip()

        self.git(None, "clone", str(self.remote), str(self.work))
        self.git(self.work, "checkout", "--detach", self.source_sha)
        self.git(self.work, "config", "user.name", "Release test")
        self.git(self.work, "config", "user.email", "release-test@example.invalid")

        self.state_path = self.root / "gh-state.json"
        self.calls_path = self.root / "gh-calls.jsonl"
        self.build_log = self.root / "builds.log"
        self.protected_push_log = self.root / "protected-pushes.log"
        self.gh_failure_marker = self.root / "gh-create-failed"
        self.set_release_state(
            {
                "2.0.1": {
                    "tagName": "2.0.1",
                    "target": self.baseline_sha,
                    "assets": [
                        {
                            "name": "nfcreader-2.0.1.apk",
                            "content": "previous release\n",
                        }
                    ],
                }
            }
        )

        (self.bin / "gh").write_text(MOCK_GH)
        (self.bin / "gh").chmod(0o755)
        (self.work / "gradlew").write_text(MOCK_GRADLEW)
        (self.work / "gradlew").chmod(0o755)

        hook = self.remote / "hooks/pre-receive"
        hook.write_text(
            "#!/bin/sh\n"
            "while read old new ref; do\n"
            f"  printf '%s\\n' \"$ref\" >> {shlex.quote(str(self.protected_push_log))}\n"
            "  case \"$ref\" in\n"
            "    refs/heads/*) echo 'protected develop rejects branch writes' >&2; exit 1 ;;\n"
            "  esac\n"
            "done\n"
        )
        hook.chmod(0o755)
        self.source_counter = 0
        self.tag_counter = 0

    def tearDown(self):
        self.temp.cleanup()

    def git(self, cwd, *args, check=True):
        result = subprocess.run(
            ["git", *map(str, args)],
            cwd=cwd,
            env=self.git_env,
            text=True,
            capture_output=True,
            check=False,
        )
        if check and result.returncode:
            raise AssertionError(
                f"git {' '.join(map(str, args))} failed:\n{result.stdout}\n{result.stderr}"
            )
        return result

    def set_release_state(self, state):
        self.state_path.write_text(json.dumps(state))
        self.calls_path.write_text("")

    def release_state(self):
        return json.loads(self.state_path.read_text())

    def gh_calls(self, action=None):
        calls = [json.loads(line) for line in self.calls_path.read_text().splitlines() if line]
        return [call for call in calls if action is None or (len(call) > 1 and call[1] == action)]

    def build_lines(self):
        if not self.build_log.exists():
            return []
        return self.build_log.read_text().splitlines()

    def protected_pushes(self):
        if not self.protected_push_log.exists():
            return []
        return self.protected_push_log.read_text().splitlines()

    def remote_head(self):
        return self.git(
            None, "--git-dir", str(self.remote), "rev-parse", "refs/heads/develop"
        ).stdout.strip()

    def remote_tag_commit(self, version):
        return self.git(
            None,
            "--git-dir",
            str(self.remote),
            "rev-parse",
            f"refs/tags/{version}^{{commit}}",
        ).stdout.strip()

    def commit_parent(self, commit):
        parents = self.git(self.work, "show", "-s", "--format=%P", commit).stdout.strip().split()
        self.assertEqual(len(parents), 1)
        return parents[0]

    def push_source_commit(self, message="New develop source"):
        self.source_counter += 1
        repo = self.root / f"source-{self.source_counter}"
        self.git(None, "clone", str(self.remote), str(repo))
        self.git(repo, "checkout", "-B", "develop", "refs/remotes/origin/develop")
        source_file = repo / f"source-{self.source_counter}.txt"
        source_file.write_text(f"source {self.source_counter}\n")
        self.git(repo, "add", source_file.name)
        self.git(repo, "commit", "-m", message)
        new_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        old_sha = self.remote_head()
        self.git(
            None,
            "--git-dir",
            str(self.remote),
            "fetch",
            "--no-tags",
            str(repo),
            "refs/heads/develop",
        )
        self.git(
            None,
            "--git-dir",
            str(self.remote),
            "update-ref",
            "refs/heads/develop",
            new_sha,
            old_sha,
        )
        return new_sha

    def push_source_version(self, version):
        repo = self.root / f"source-version-{self.source_counter + 1}"
        self.source_counter += 1
        self.git(None, "clone", str(self.remote), str(repo))
        self.git(repo, "checkout", "-B", "develop", "refs/remotes/origin/develop")
        major, minor, patch = version.split(".")
        (repo / "gradle.properties").write_text(
            f"VERSION_MAJOR={major}\nVERSION_MINOR={minor}\nVERSION_PATCH={patch}\n"
        )
        self.git(repo, "add", "gradle.properties")
        self.git(repo, "commit", "-m", f"Set source baseline to {version}")
        new_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        old_sha = self.remote_head()
        self.git(
            None,
            "--git-dir",
            str(self.remote),
            "fetch",
            "--no-tags",
            str(repo),
            "refs/heads/develop",
        )
        self.git(
            None,
            "--git-dir",
            str(self.remote),
            "update-ref",
            "refs/heads/develop",
            new_sha,
            old_sha,
        )
        return new_sha

    def add_plain_remote_tag(self, version, commit=None):
        self.tag_counter += 1
        repo = self.root / f"tag-{self.tag_counter}"
        self.git(None, "clone", str(self.remote), str(repo))
        self.git(repo, "tag", version, commit or self.source_sha)
        self.git(repo, "push", "origin", f"refs/tags/{version}:refs/tags/{version}")

    def add_version_tag(self, source_sha, version, run_id):
        self.tag_counter += 1
        repo = self.root / f"release-tag-{self.tag_counter}"
        self.git(None, "clone", str(self.remote), str(repo))
        self.git(repo, "checkout", "--detach", source_sha)
        self.git(repo, "config", "user.name", "Release test")
        self.git(repo, "config", "user.email", "release-test@example.invalid")
        major, minor, patch = version.split(".")
        (repo / "gradle.properties").write_text(
            f"VERSION_MAJOR={major}\nVERSION_MINOR={minor}\nVERSION_PATCH={patch}\n"
        )
        self.git(repo, "add", "gradle.properties")
        self.git(
            repo,
            "commit",
            "-m",
            f"Bump version to {version} (release run {run_id})",
            "-m",
            f"Source commit: {source_sha}",
        )
        target_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "tag", version, target_sha)
        self.git(repo, "push", "origin", f"refs/tags/{version}:refs/tags/{version}")
        return target_sha

    def add_legacy_release_tag(self):
        self.tag_counter += 1
        repo = self.root / f"legacy-release-{self.tag_counter}"
        self.git(None, "clone", str(self.remote), str(repo))
        self.git(repo, "checkout", "--orphan", f"legacy-{self.tag_counter}")
        self.git(repo, "rm", "-rf", ".", check=False)
        (repo / "legacy.txt").write_text("historical source\n")
        self.git(repo, "add", "legacy.txt")
        self.git(repo, "commit", "-m", ":cat:")
        legacy_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "tag", "1.0.0", legacy_sha)
        self.git(repo, "push", "origin", "refs/tags/1.0.0:refs/tags/1.0.0")
        return legacy_sha

    def add_unmerged_workflow_tag(self, version, run_id):
        self.tag_counter += 1
        repo = self.root / f"unmerged-release-{self.tag_counter}"
        self.git(None, "clone", str(self.remote), str(repo))
        self.git(repo, "checkout", "--orphan", f"unmerged-{self.tag_counter}")
        self.git(repo, "rm", "-rf", ".", check=False)
        (repo / "gradle.properties").write_text(
            "VERSION_MAJOR=2\nVERSION_MINOR=0\nVERSION_PATCH=1\n"
        )
        (repo / "unmerged.txt").write_text("not on develop\n")
        self.git(repo, "add", "gradle.properties", "unmerged.txt")
        self.git(repo, "commit", "-m", "Unmerged source")
        source_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        major, minor, patch = version.split(".")
        (repo / "gradle.properties").write_text(
            f"VERSION_MAJOR={major}\nVERSION_MINOR={minor}\nVERSION_PATCH={patch}\n"
        )
        self.git(repo, "add", "gradle.properties")
        self.git(
            repo,
            "commit",
            "-m",
            f"Bump version to {version} (release run {run_id})",
            "-m",
            f"Source commit: {source_sha}",
        )
        release_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "tag", version, release_sha)
        self.git(repo, "push", "origin", f"refs/tags/{version}:refs/tags/{version}")
        return source_sha, release_sha

    def checkout_event(self, sha):
        self.git(
            self.work,
            "fetch",
            "--no-tags",
            "origin",
            "+refs/heads/develop:refs/remotes/origin/develop",
        )
        self.git(
            self.work,
            "fetch",
            "--no-tags",
            "origin",
            "refs/tags/*:refs/tags/*",
        )
        self.git(self.work, "checkout", "--detach", sha)

    def run_publish(self, run_id="123", sha=None, extra_env=None):
        event_sha = sha or self.source_sha
        env = os.environ.copy()
        env.update(
            {
                "PATH": f"{self.bin}:{os.environ['PATH']}",
                "GITHUB_EVENT_NAME": "push",
                "GITHUB_SHA": event_sha,
                "GITHUB_RUN_ID": str(run_id),
                "GH_TOKEN": "test-token",
                "GH_STATE_PATH": str(self.state_path),
                "GH_CALLS_PATH": str(self.calls_path),
                "GIT_REMOTE_PATH": str(self.remote),
                "BUILD_LOG": str(self.build_log),
            }
        )
        if extra_env:
            env.update({key: str(value) for key, value in extra_env.items()})
        return subprocess.run(
            ["bash", str(SCRIPT)],
            cwd=self.work,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def assert_no_branch_pushes(self):
        self.assertFalse(any(ref.startswith("refs/heads/") for ref in self.protected_pushes()))

    def assert_release_commit(self, version, source_sha, run_id):
        target_sha = self.remote_tag_commit(version)
        self.assertEqual(self.commit_parent(target_sha), source_sha)
        subject = self.git(self.work, "show", "-s", "--format=%s", target_sha).stdout.strip()
        self.assertEqual(subject, f"Bump version to {version} (release run {run_id})")
        body = self.git(self.work, "show", "-s", "--format=%B", target_sha).stdout
        self.assertIn(f"Source commit: {source_sha}", body)
        return target_sha

    def test_detached_build_pushes_only_tag_and_leaves_develop_unchanged(self):
        self.assertNotEqual(
            self.git(self.work, "symbolic-ref", "-q", "HEAD", check=False).returncode,
            0,
        )
        result = self.run_publish()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

        target_sha = self.assert_release_commit("2.0.2", self.source_sha, "123")
        self.assertEqual(self.remote_head(), self.source_sha)
        self.assertEqual(self.protected_pushes(), ["refs/tags/2.0.2"])
        self.assert_no_branch_pushes()
        self.assertEqual(self.build_lines(), [f"{target_sha} 2.0.2"])
        self.assertEqual(
            self.release_state()["2.0.2"]["assets"][0]["content"],
            f"commit={target_sha}\nversion=2.0.2\n",
        )
        create_call = self.gh_calls("create")[0]
        self.assertIn("--verify-tag", create_call)
        self.assertNotIn("--target", create_call)
        self.assertEqual(self.release_state()["2.0.2"]["target"], target_sha)

    def test_successful_rerun_is_noop_then_newer_sources_get_successive_versions(self):
        first = self.run_publish(run_id="201")
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        first_build_count = len(self.build_lines())
        newer_sha = self.push_source_commit("First newer develop source")

        self.checkout_event(self.source_sha)
        rerun = self.run_publish(run_id="202", sha=self.source_sha)
        self.assertEqual(rerun.returncode, 0, rerun.stdout + rerun.stderr)
        self.assertIn("already complete", rerun.stdout)
        self.assertEqual(len(self.build_lines()), first_build_count)
        self.assertEqual(len(self.gh_calls("create")), 1)
        self.assertEqual(self.remote_head(), newer_sha)

        self.checkout_event(newer_sha)
        second = self.run_publish(run_id="203", sha=newer_sha)
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        second_tag = self.assert_release_commit("2.0.3", newer_sha, "203")
        self.assertEqual(self.remote_head(), newer_sha)

        third_source = self.push_source_commit("Second newer develop source")
        self.checkout_event(third_source)
        third = self.run_publish(run_id="204", sha=third_source)
        self.assertEqual(third.returncode, 0, third.stdout + third.stderr)
        third_tag = self.assert_release_commit("2.0.4", third_source, "204")
        self.assertEqual(self.remote_head(), third_source)
        self.assertEqual(len(self.gh_calls("create")), 3)
        self.assertEqual(
            self.protected_pushes(),
            ["refs/tags/2.0.2", "refs/tags/2.0.3", "refs/tags/2.0.4"],
        )
        self.assert_no_branch_pushes()
        self.assertIn(f"{second_tag} 2.0.3", self.build_lines())
        self.assertIn(f"{third_tag} 2.0.4", self.build_lines())

    def test_retry_after_tag_push_recovers_exact_tag_commit(self):
        first = self.run_publish(
            run_id="301",
            extra_env={"GH_FAIL_CREATE_ONCE": self.gh_failure_marker},
        )
        self.assertNotEqual(first.returncode, 0)
        self.assertIn("simulated release creation failure", first.stderr)
        target_sha = self.remote_tag_commit("2.0.2")
        self.assertEqual(self.commit_parent(target_sha), self.source_sha)
        self.assertNotIn("2.0.2", self.release_state())
        self.assertEqual(self.remote_head(), self.source_sha)

        self.checkout_event(self.source_sha)
        retry = self.run_publish(
            run_id="302",
            extra_env={"GH_FAIL_CREATE_ONCE": self.gh_failure_marker},
        )
        self.assertEqual(retry.returncode, 0, retry.stdout + retry.stderr)
        self.assertEqual(
            self.build_lines(), [f"{target_sha} 2.0.2", f"{target_sha} 2.0.2"]
        )
        self.assertEqual(self.remote_head(), self.source_sha)
        self.assertEqual(self.remote_tag_commit("2.0.2"), target_sha)
        self.assertEqual(self.release_state()["2.0.2"]["target"], target_sha)
        self.assertEqual(self.protected_pushes(), ["refs/tags/2.0.2"])
        self.assert_no_branch_pushes()
        create_call = self.gh_calls("create")[-1]
        self.assertIn("--verify-tag", create_call)

    def test_missing_asset_recovers_exact_tag_then_publishes_new_source(self):
        pending_sha = self.add_version_tag(self.source_sha, "2.0.2", "401")
        newer_sha = self.push_source_commit("Newer source while old asset is missing")
        state = self.release_state()
        state["2.0.2"] = {"tagName": "2.0.2", "target": pending_sha, "assets": []}
        self.set_release_state(state)

        self.checkout_event(newer_sha)
        result = self.run_publish(run_id="402", sha=newer_sha)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        new_release_sha = self.assert_release_commit("2.0.3", newer_sha, "402")
        self.assertEqual(
            self.build_lines(), [f"{pending_sha} 2.0.2", f"{new_release_sha} 2.0.3"]
        )
        self.assertEqual(self.release_state()["2.0.2"]["assets"][0]["content"],
                         f"commit={pending_sha}\nversion=2.0.2\n")
        self.assertEqual(self.remote_head(), newer_sha)
        self.assertEqual(self.release_state()["2.0.3"]["target"], new_release_sha)
        self.assertTrue(self.gh_calls("upload"))
        self.assert_no_branch_pushes()

    def test_draft_release_with_uploaded_asset_is_rebuilt_and_published_from_tag_commit(self):
        pending_sha = self.add_version_tag(self.source_sha, "2.0.2", "451")
        state = self.release_state()
        state["2.0.2"] = {
            "tagName": "2.0.2",
            "target": pending_sha,
            "isDraft": True,
            "assets": [{"name": "nfcreader-2.0.2.apk", "content": "uploaded-before-interruption"}],
        }
        self.set_release_state(state)

        self.checkout_event(self.source_sha)
        result = self.run_publish(run_id="452", sha=self.source_sha)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        release = self.release_state()["2.0.2"]
        self.assertFalse(release["isDraft"])
        self.assertEqual(release["target"], pending_sha)
        self.assertEqual(
            release["assets"],
            [{"name": "nfcreader-2.0.2.apk", "content": f"commit={pending_sha}\nversion=2.0.2\n"}],
        )
        self.assertEqual(self.build_lines(), [f"{pending_sha} 2.0.2"])
        self.assertEqual(self.gh_calls("create"), [])
        self.assertIn("--clobber", self.gh_calls("upload")[0])
        self.assertIn("--draft=false", self.gh_calls("edit")[0])
        self.assertEqual(self.remote_head(), self.source_sha)
        self.assert_no_branch_pushes()

    def test_stale_queued_source_is_rejected_before_build(self):
        newer_sha = self.push_source_commit("Newer develop commit before queued run")
        self.checkout_event(self.source_sha)
        result = self.run_publish(run_id="501", sha=self.source_sha)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("is stale against develop", result.stderr)
        self.assertEqual(self.build_lines(), [])
        self.assertEqual(self.remote_head(), newer_sha)
        self.assertNotIn("2.0.2", self.release_state())
        self.assertEqual(self.protected_pushes(), [])

    def test_develop_advance_during_build_prevents_tag_and_release(self):
        advance_repo = self.root / "advance-repo"
        self.git(None, "clone", str(self.remote), str(advance_repo))
        result = self.run_publish(
            run_id="601",
            extra_env={
                "ADVANCE_REPO": advance_repo,
                "ADVANCE_REMOTE": self.remote,
                "ADVANCE_MARKER": self.root / "advanced",
            },
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("advanced from", result.stderr)
        self.assertEqual(len(self.build_lines()), 1)
        built_sha = self.build_lines()[0].split()[0]
        self.assertEqual(self.commit_parent(built_sha), self.source_sha)
        self.assertNotIn("2.0.2", self.release_state())
        self.assertNotEqual(self.remote_head(), self.source_sha)
        self.assertEqual(
            self.git(
                None,
                "--git-dir",
                str(self.remote),
                "show",
                "-s",
                "--format=%s",
                "refs/heads/develop",
            ).stdout.strip(),
            "Concurrent develop update",
        )
        self.assertEqual(self.protected_pushes(), [])

    def test_remote_semver_tag_is_included_in_next_version(self):
        self.add_plain_remote_tag("2.3.9", self.baseline_sha)
        result = self.run_publish(run_id="701")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        target_sha = self.assert_release_commit("2.3.10", self.source_sha, "701")
        self.assertEqual(self.remote_head(), self.source_sha)
        self.assertEqual(self.build_lines(), [f"{target_sha} 2.3.10"])
        self.assert_no_branch_pushes()

    def test_published_release_tag_is_included_even_without_remote_tag_ref(self):
        state = self.release_state()
        state["3.1.7"] = {
            "tagName": "3.1.7",
            "assets": [{"name": "nfcreader-3.1.7.apk", "content": "published"}],
        }
        self.set_release_state(state)
        result = self.run_publish(run_id="801")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        target_sha = self.assert_release_commit("3.1.8", self.source_sha, "801")
        self.assertEqual(self.build_lines(), [f"{target_sha} 3.1.8"])
        remote_tag_result = self.git(
            None,
            "--git-dir",
            str(self.remote),
            "show-ref",
            "--verify",
            "refs/tags/3.1.7",
            check=False,
        )
        self.assertNotEqual(remote_tag_result.returncode, 0)
        self.assert_no_branch_pushes()

    def test_gradle_baseline_is_not_lowered_by_older_tags(self):
        source_sha = self.push_source_version("2.5.0")
        self.checkout_event(source_sha)
        result = self.run_publish(run_id="901", sha=source_sha)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        target_sha = self.assert_release_commit("2.5.1", source_sha, "901")
        self.assertEqual(self.remote_head(), source_sha)
        self.assertEqual(self.build_lines(), [f"{target_sha} 2.5.1"])
        self.assert_no_branch_pushes()

    def test_unrelated_historical_release_with_differently_named_asset_is_untouched(self):
        legacy_sha = self.add_legacy_release_tag()
        state = self.release_state()
        state["1.0.0"] = {
            "tagName": "1.0.0",
            "target": legacy_sha,
            "assets": [
                {"name": "nfcreader-debug-1_0_0.apk", "content": "historical APK"}
            ],
        }
        self.set_release_state(state)

        result = self.run_publish(run_id="1002")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        target_sha = self.assert_release_commit("2.0.2", self.source_sha, "1002")
        self.assertEqual(self.remote_head(), self.source_sha)
        self.assertEqual(self.remote_tag_commit("1.0.0"), legacy_sha)
        self.assertNotIn("gradle.properties", self.git(
            self.work, "ls-tree", "-r", "--name-only", legacy_sha
        ).stdout.splitlines())
        self.assertEqual(
            self.release_state()["1.0.0"]["assets"],
            [{"name": "nfcreader-debug-1_0_0.apk", "content": "historical APK"}],
        )
        self.assertFalse(
            any(call[:3] == ["release", "view", "1.0.0"] for call in self.gh_calls())
        )
        self.assertFalse(self.gh_calls("upload"))
        self.assertEqual(self.build_lines(), [f"{target_sha} 2.0.2"])
        self.assert_no_branch_pushes()

    def test_workflow_tag_with_source_outside_develop_is_not_recovered(self):
        outsider_source, pending_sha = self.add_unmerged_workflow_tag("2.0.2", "1101")
        self.checkout_event(self.source_sha)
        ancestry = self.git(
            self.work,
            "merge-base",
            "--is-ancestor",
            outsider_source,
            "refs/remotes/origin/develop",
            check=False,
        )
        self.assertNotEqual(ancestry.returncode, 0)

        result = self.run_publish(run_id="1102", sha=self.source_sha)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        target_sha = self.assert_release_commit("2.0.3", self.source_sha, "1102")
        self.assertEqual(self.remote_tag_commit("2.0.2"), pending_sha)
        self.assertNotIn("2.0.2", self.release_state())
        self.assertEqual(self.build_lines(), [f"{target_sha} 2.0.3"])
        self.assertEqual([call[2] for call in self.gh_calls("create")], ["2.0.3"])
        self.assert_no_branch_pushes()

    def test_manual_bump_choice_remains_supported(self):
        result = self.run_publish(
            run_id="1001",
            extra_env={"BUMP": "minor", "GITHUB_EVENT_NAME": "workflow_dispatch"},
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        target_sha = self.assert_release_commit("2.1.0", self.source_sha, "1001")
        self.assertEqual(self.remote_head(), self.source_sha)
        self.assertEqual(self.build_lines(), [f"{target_sha} 2.1.0"])
        self.assert_no_branch_pushes()

    def test_artifact_only_apk_version_uses_latest_tag_without_publishing(self):
        self.add_version_tag(self.source_sha, "2.0.2", "1201")
        self.checkout_event(self.source_sha)

        result = self.run_publish(
            run_id="1202",
            extra_env={
                "ARTIFACT_VERSION_ONLY": "true",
                "BUMP": "patch",
                "GITHUB_EVENT_NAME": "workflow_dispatch",
            },
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.strip(), "2.0.3")
        self.assertEqual(self.build_lines(), [])
        self.assertEqual(self.gh_calls("create"), [])
        self.assertEqual(self.gh_calls("upload"), [])
        self.assert_no_branch_pushes()

        workflow = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "release.yml"
        workflow_text = workflow.read_text()
        self.assertIn('ARTIFACT_VERSION_ONLY: "true"', workflow_text)
        self.assertIn("ARTIFACT_VERSION: ${{ steps.artifact-version.outputs.version }}", workflow_text)
        self.assertIn('"-PVERSION_MAJOR=$major" "-PVERSION_MINOR=$minor" "-PVERSION_PATCH=$patch"', workflow_text)

    def test_new_manual_bump_after_same_source_release_honors_bump_and_retry_is_noop(self):
        automatic = self.run_publish(run_id="1002")
        self.assertEqual(automatic.returncode, 0, automatic.stdout + automatic.stderr)
        automatic_sha = self.assert_release_commit("2.0.2", self.source_sha, "1002")

        self.checkout_event(self.source_sha)
        manual = self.run_publish(
            run_id="1003",
            extra_env={"BUMP": "minor", "GITHUB_EVENT_NAME": "workflow_dispatch"},
        )
        self.assertEqual(manual.returncode, 0, manual.stdout + manual.stderr)
        manual_sha = self.assert_release_commit("2.1.0", self.source_sha, "1003")
        self.assertEqual(self.remote_head(), self.source_sha)
        self.assertEqual(self.build_lines(), [f"{automatic_sha} 2.0.2", f"{manual_sha} 2.1.0"])

        self.checkout_event(self.source_sha)
        retry = self.run_publish(
            run_id="1003",
            extra_env={"BUMP": "minor", "GITHUB_EVENT_NAME": "workflow_dispatch"},
        )
        self.assertEqual(retry.returncode, 0, retry.stdout + retry.stderr)
        self.assertIn("already complete", retry.stdout)
        self.assertEqual(len(self.build_lines()), 2)
        self.assert_no_branch_pushes()

    def test_manual_rerun_after_newer_auto_release_does_not_create_duplicate(self):
        manual = self.run_publish(
            run_id="1301",
            extra_env={"BUMP": "minor", "GITHUB_EVENT_NAME": "workflow_dispatch"},
        )
        self.assertEqual(manual.returncode, 0, manual.stdout + manual.stderr)
        first_sha = self.assert_release_commit("2.1.0", self.source_sha, "1301")

        newer_sha = self.push_source_commit("New source after manual release")
        self.checkout_event(newer_sha)
        automatic = self.run_publish(run_id="1302", sha=newer_sha)
        self.assertEqual(automatic.returncode, 0, automatic.stdout + automatic.stderr)
        second_sha = self.assert_release_commit("2.1.1", newer_sha, "1302")

        self.checkout_event(newer_sha)
        rerun = self.run_publish(
            run_id="1301",
            sha=newer_sha,
            extra_env={"BUMP": "minor", "GITHUB_EVENT_NAME": "workflow_dispatch"},
        )
        self.assertEqual(rerun.returncode, 0, rerun.stdout + rerun.stderr)
        self.assertIn("run 1301 is already complete", rerun.stdout)
        self.assertEqual(self.build_lines(), [f"{first_sha} 2.1.0", f"{second_sha} 2.1.1"])
        self.assertEqual(len(self.gh_calls("create")), 2)
        self.assertNotIn("2.2.0", self.release_state())
        self.assertEqual(self.remote_head(), newer_sha)
        self.assert_no_branch_pushes()

    def test_pending_same_run_recovery_does_not_release_new_checkout_source(self):
        first = self.run_publish(
            run_id="1401",
            extra_env={
                "BUMP": "minor",
                "GITHUB_EVENT_NAME": "workflow_dispatch",
                "GH_FAIL_CREATE_ONCE": self.gh_failure_marker,
            },
        )
        self.assertNotEqual(first.returncode, 0)
        self.assertIn("simulated release creation failure", first.stderr)
        tag_sha = self.remote_tag_commit("2.1.0")

        newer_sha = self.push_source_commit("New source before manual release retry")
        self.checkout_event(newer_sha)
        retry = self.run_publish(
            run_id="1401",
            sha=newer_sha,
            extra_env={
                "BUMP": "minor",
                "GITHUB_EVENT_NAME": "workflow_dispatch",
                "GH_FAIL_CREATE_ONCE": self.gh_failure_marker,
            },
        )
        self.assertEqual(retry.returncode, 0, retry.stdout + retry.stderr)
        self.assertIn("Recovered release for run 1401 from tag 2.1.0", retry.stdout)
        release = self.release_state()["2.1.0"]
        self.assertEqual(release["target"], tag_sha)
        self.assertEqual(
            release["assets"][0]["content"],
            f"commit={tag_sha}\nversion=2.1.0\n",
        )
        self.assertEqual(self.build_lines(), [f"{tag_sha} 2.1.0", f"{tag_sha} 2.1.0"])
        self.assertEqual(len(self.gh_calls("create")), 2)
        self.assertNotIn("2.1.1", self.release_state())
        self.assertEqual(self.remote_head(), newer_sha)
        self.assert_no_branch_pushes()


if __name__ == "__main__":
    unittest.main(verbosity=2)
