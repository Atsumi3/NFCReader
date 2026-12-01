import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
PUBLISH_SCRIPT = ROOT / ".github/scripts/publish-release.sh"

MOCK_GH = r'''#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
state_path = Path(os.environ["GH_STATE_PATH"])
calls_path = Path(os.environ["GH_CALLS_PATH"])
state = json.loads(state_path.read_text())
with calls_path.open("a") as calls:
    calls.write(json.dumps(args) + "\n")

if len(args) < 3 or args[0] != "release":
    raise SystemExit(2)

action = args[1]
tag = args[2]
if action == "view":
    release = state.get(tag)
    if release is None:
        raise SystemExit(1)
    if "--jq" in args:
        for asset in release.get("assets", []):
            print(asset["name"])
    else:
        print(json.dumps({"tagName": release["tagName"]}))
elif action in ("create", "upload"):
    if action == "create":
        fail_once = os.environ.get("GH_FAIL_CREATE_ONCE")
        if fail_once and not Path(fail_once).exists():
            Path(fail_once).touch()
            print("simulated release creation failure", file=sys.stderr)
            raise SystemExit(1)
        apk = Path(args[3])
        target = args[args.index("--target") + 1]
        state[tag] = {"tagName": tag, "target": target, "assets": []}
    else:
        apk = Path(args[3])
        state[tag].setdefault("assets", [])
        state[tag]["assets"] = [asset for asset in state[tag]["assets"] if asset["name"] != apk.name]
    state[tag]["assets"].append({"name": apk.name, "content": apk.read_text()})
    state_path.write_text(json.dumps(state))
else:
    raise SystemExit(2)
'''

MOCK_GRADLEW = r'''#!/usr/bin/env bash
set -euo pipefail

if [[ -n "${ADVANCE_REPO:-}" && ! -e "$ADVANCE_MARKER" ]]; then
  git -C "$ADVANCE_REPO" config user.name "Concurrent test"
  git -C "$ADVANCE_REPO" config user.email "concurrent@example.invalid"
  printf 'concurrent update\n' > "$ADVANCE_REPO/concurrent-source.txt"
  git -C "$ADVANCE_REPO" add concurrent-source.txt
  git -C "$ADVANCE_REPO" commit -m "Concurrent develop update"
  git -C "$ADVANCE_REPO" push origin HEAD:refs/heads/develop
  touch "$ADVANCE_MARKER"
fi

version="$(sed -n 's/^VERSION_MAJOR=//p' gradle.properties).$(sed -n 's/^VERSION_MINOR=//p' gradle.properties).$(sed -n 's/^VERSION_PATCH=//p' gradle.properties)"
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
        self.gh_state = self.root / "gh-state.json"
        self.gh_calls_path = self.root / "gh-calls.jsonl"
        self.build_log = self.root / "builds.txt"
        self.advance_marker = self.root / "advanced"
        self.git_env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "Release test",
            "GIT_AUTHOR_EMAIL": "release-test@example.invalid",
            "GIT_COMMITTER_NAME": "Release test",
            "GIT_COMMITTER_EMAIL": "release-test@example.invalid",
        }

        self.git(None, "init", "--bare", str(self.remote))
        self.git(None, "init", "-b", "develop", str(self.seed))
        (self.seed / "gradle.properties").write_text(
            "VERSION_MAJOR=2\nVERSION_MINOR=0\nVERSION_PATCH=1\n"
        )
        self.git(self.seed, "add", "gradle.properties")
        self.git(self.seed, "commit", "-m", "Initial version")
        self.git(self.seed, "remote", "add", "origin", str(self.remote))
        self.git(self.seed, "push", "origin", "HEAD:refs/heads/develop")
        self.git(None, "--git-dir", str(self.remote), "symbolic-ref", "HEAD", "refs/heads/develop")
        self.source_sha = self.git(self.seed, "rev-parse", "HEAD").stdout.strip()

        self.git(None, "clone", str(self.remote), str(self.work))
        self.git(self.work, "checkout", "--detach", self.source_sha)
        self.git(self.work, "config", "user.name", "Release test")
        self.git(self.work, "config", "user.email", "release-test@example.invalid")
        (self.work / "gradlew").write_text(MOCK_GRADLEW)
        (self.work / "gradlew").chmod(0o755)

        gh = self.bin / "gh"
        gh.write_text(MOCK_GH)
        gh.chmod(0o755)
        self.gh_state.write_text("{}")

    def tearDown(self):
        self.temp.cleanup()

    def git(self, cwd, *args, check=True):
        return subprocess.run(
            ["git", *args],
            cwd=cwd,
            env=self.git_env,
            text=True,
            capture_output=True,
            check=check,
        )

    def remote_head(self):
        return self.git(
            None, "--git-dir", str(self.remote), "rev-parse", "refs/heads/develop"
        ).stdout.strip()

    def remote_subject(self, commit=None):
        return self.git(
            None,
            "--git-dir",
            str(self.remote),
            "show",
            "-s",
            "--format=%s",
            commit or self.remote_head(),
        ).stdout.strip()

    def set_release_state(self, state):
        self.gh_state.write_text(json.dumps(state))

    def release_state(self):
        return json.loads(self.gh_state.read_text())

    def gh_calls(self):
        if not self.gh_calls_path.exists():
            return []
        return [json.loads(line) for line in self.gh_calls_path.read_text().splitlines()]

    def build_lines(self):
        if not self.build_log.exists():
            return []
        return self.build_log.read_text().splitlines()

    def push_source_commit(self, filename="new-source.txt", message="Develop source update"):
        (self.seed / filename).write_text("newer source\n")
        self.git(self.seed, "add", filename)
        self.git(self.seed, "commit", "-m", message)
        self.git(self.seed, "push", "origin", "HEAD:refs/heads/develop")
        return self.git(self.seed, "rev-parse", "HEAD").stdout.strip()

    def push_pending_version(self, run_id="100"):
        (self.seed / "gradle.properties").write_text(
            "VERSION_MAJOR=2\nVERSION_MINOR=0\nVERSION_PATCH=2\n"
        )
        self.git(self.seed, "add", "gradle.properties")
        self.git(self.seed, "commit", "-m", f"Bump version to 2.0.2 (release run {run_id})")
        self.git(self.seed, "push", "origin", "HEAD:refs/heads/develop")
        return self.git(self.seed, "rev-parse", "HEAD").stdout.strip()

    def checkout_event(self, sha):
        self.git(self.work, "fetch", "origin", "+refs/heads/develop:refs/remotes/origin/develop")
        self.git(self.work, "checkout", "--detach", sha)

    def run_publish(self, run_id="123", sha=None, extra_env=None):
        env = {
            **os.environ,
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            "GITHUB_EVENT_NAME": "push",
            "GITHUB_SHA": sha or self.source_sha,
            "GITHUB_RUN_ID": run_id,
            "GH_TOKEN": "mock-token",
            "BUMP": "patch",
            "GH_STATE_PATH": str(self.gh_state),
            "GH_CALLS_PATH": str(self.gh_calls_path),
            "BUILD_LOG": str(self.build_log),
            "ADVANCE_MARKER": str(self.advance_marker),
            "GIT_AUTHOR_NAME": "Release test",
            "GIT_AUTHOR_EMAIL": "release-test@example.invalid",
            "GIT_COMMITTER_NAME": "Release test",
            "GIT_COMMITTER_EMAIL": "release-test@example.invalid",
        }
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            ["bash", str(PUBLISH_SCRIPT)],
            cwd=self.work,
            env=env,
            text=True,
            capture_output=True,
        )

    def assert_success(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_normal_detached_push_targets_the_new_version_commit(self):
        detached = self.git(self.work, "symbolic-ref", "-q", "HEAD", check=False)
        self.assertNotEqual(detached.returncode, 0)

        result = self.run_publish()
        self.assert_success(result)

        target = self.remote_head()
        self.assertEqual(
            self.git(None, "--git-dir", str(self.remote), "show", "-s", "--format=%P", target).stdout.strip(),
            self.source_sha,
        )
        self.assertEqual(self.remote_subject(target), "Bump version to 2.0.2 (release run 123)")
        release = self.release_state()["2.0.2"]
        self.assertEqual(release["target"], target)
        self.assertIn(f"commit={self.source_sha}", release["assets"][0]["content"])
        self.assertIn("version=2.0.2", release["assets"][0]["content"])

    def test_successful_rerun_does_not_bump_or_build_again(self):
        first = self.run_publish(run_id="234")
        self.assert_success(first)
        target = self.remote_head()
        build_count = len(self.build_lines())

        newer_repo = self.root / "newer"
        self.git(None, "clone", str(self.remote), str(newer_repo))
        (newer_repo / "new-source.txt").write_text("newer source\n")
        self.git(newer_repo, "add", "new-source.txt")
        self.git(newer_repo, "commit", "-m", "Newer develop source")
        self.git(newer_repo, "push", "origin", "HEAD:refs/heads/develop")
        newer_sha = self.git(newer_repo, "rev-parse", "HEAD").stdout.strip()
        self.checkout_event(self.source_sha)

        rerun = self.run_publish(run_id="234")
        self.assert_success(rerun)

        self.assertEqual(self.remote_head(), newer_sha)
        self.assertEqual(len(self.build_lines()), build_count)
        self.assertEqual(sum(call[1] == "create" for call in self.gh_calls()), 1)

        self.checkout_event(newer_sha)
        newer_run = self.run_publish(run_id="235", sha=newer_sha)
        self.assert_success(newer_run)
        self.assertEqual(self.remote_subject(), "Bump version to 2.0.3 (release run 235)")
        self.assertIn(f"commit={newer_sha}", self.release_state()["2.0.3"]["assets"][0]["content"])

    def test_retry_recovers_after_bump_push_and_release_create_failure(self):
        fail_once = self.root / "fail-create-once"
        failed = self.run_publish(
            run_id="345", extra_env={"GH_FAIL_CREATE_ONCE": str(fail_once)}
        )
        self.assertNotEqual(failed.returncode, 0)
        pending_commit = self.remote_head()
        self.assertEqual(self.remote_subject(pending_commit), "Bump version to 2.0.2 (release run 345)")
        self.assertNotIn("2.0.2", self.release_state())
        self.checkout_event(self.source_sha)

        recovered = self.run_publish(
            run_id="345", extra_env={"GH_FAIL_CREATE_ONCE": str(fail_once)}
        )
        self.assert_success(recovered)

        self.assertEqual(self.remote_head(), pending_commit)
        release = self.release_state()["2.0.2"]
        self.assertEqual(release["target"], pending_commit)
        self.assertIn(f"commit={pending_commit}", release["assets"][0]["content"])
        self.assertEqual(len(self.build_lines()), 2)

    def test_missing_asset_recovers_exact_commit_then_publishes_current_source(self):
        pending_commit = self.push_pending_version()
        newer_sha = self.push_source_commit()
        self.checkout_event(newer_sha)
        self.set_release_state({
            "2.0.2": {"tagName": "2.0.2", "target": pending_commit, "assets": []}
        })

        result = self.run_publish(run_id="456", sha=newer_sha)
        self.assert_success(result)

        state = self.release_state()
        self.assertEqual(state["2.0.2"]["target"], pending_commit)
        self.assertIn(f"commit={pending_commit}", state["2.0.2"]["assets"][0]["content"])
        latest_commit = self.remote_head()
        self.assertEqual(self.remote_subject(latest_commit), "Bump version to 2.0.3 (release run 456)")
        self.assertEqual(state["2.0.3"]["target"], latest_commit)
        self.assertIn(f"commit={newer_sha}", state["2.0.3"]["assets"][0]["content"])
        self.assertEqual(self.build_lines(), [f"{pending_commit} 2.0.2", f"{newer_sha} 2.0.3"])

    def test_stale_queued_source_is_refused_before_build(self):
        self.push_source_commit()

        result = self.run_publish(run_id="567", sha=self.source_sha)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("refusing to publish stale source", result.stderr)
        self.assertEqual(self.remote_subject(), "Develop source update")
        self.assertEqual(self.build_lines(), [])
        self.assertEqual(self.release_state(), {})

    def test_branch_advance_during_build_prevents_push_and_release(self):
        advance_repo = self.root / "concurrent"
        self.git(None, "clone", str(self.remote), str(advance_repo))

        result = self.run_publish(
            run_id="678", extra_env={"ADVANCE_REPO": str(advance_repo)}
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("during the build", result.stderr)
        self.assertEqual(self.remote_subject(), "Concurrent develop update")
        self.assertEqual(self.build_lines(), [f"{self.source_sha} 2.0.2"])
        self.assertEqual(self.release_state(), {})
        self.assertFalse(any(call[1] in ("create", "upload") for call in self.gh_calls()))


if __name__ == "__main__":
    unittest.main(verbosity=2)
