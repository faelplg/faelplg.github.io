"""Tests for check-ci-duration.py (no network).

    python3 -m unittest discover -s tools -v
"""
import importlib.util
import pathlib
import unittest

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("check_ci_duration", HERE / "check-ci-duration.py")
ci = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ci)


# Workflow ids of the upstream repository and of a fork with the same ci.yml
UPSTREAM_CI = 374755327
FORK_CI = 555000111
PR_LINK = 440307672


def run(id=1, event="pull_request", branch="feat/x", conclusion="success", status="completed",
        started="2026-12-03T21:00:00Z", updated="2026-12-03T21:00:35Z", created=None, sha="abc",
        workflow_id=UPSTREAM_CI, path=".github/workflows/ci.yml"):
    return {"id": id, "event": event, "head_branch": branch, "conclusion": conclusion, "status": status,
            "run_started_at": started, "updated_at": updated, "created_at": created or started,
            "head_sha": sha, "workflow_id": workflow_id, "path": path,
            "html_url": f"https://github.com/o/r/actions/runs/{id}"}


class FakeApi:
    """Answers runs_to_check with fixed data, like Api without the network.
    `ci_id` is the numeric id of .github/workflows/ci.yml in this repository."""
    def __init__(self, pr, pr_runs, master_runs=(), by_id=None, ci_id=UPSTREAM_CI, repo="o/r"):
        self.pr, self.pr_runs, self.master_runs = pr, list(pr_runs), list(master_runs)
        self.by_id = by_id or {}
        self.repo = repo
        self.workflows = [{"id": PR_LINK, "name": "pr-link", "path": ".github/workflows/pr-link.yml"}]
        if ci_id is not None:
            self.workflows.append({"id": ci_id, "name": "CI", "path": ".github/workflows/ci.yml"})
        self.asked_runs_of = set()

    def get(self, path, **params):
        if path == "actions/workflows":
            return {"workflows": self.workflows}
        if path.startswith("actions/runs/"):
            return self.by_id[int(path.rsplit("/", 1)[1])]
        if path.startswith("pulls"):
            return self.pr if path.startswith("pulls/") else ([self.pr] if self.pr else [])
        raise AssertionError(path)

    def runs(self, workflow_id, event, branch):
        self.asked_runs_of.add(workflow_id)
        return self.pr_runs if event == "pull_request" else self.master_runs


PR = {"number": 34, "state": "open", "merged_at": None, "head": {"ref": "feat/x", "sha": "abc"}}


class Args:
    def __init__(self, run=None, pr=34, branch="feat/x"):
        self.run, self.pr, self.branch = run, pr, branch


class VerdictTest(unittest.TestCase):
    def test_wall_clock_is_updated_minus_started(self):
        self.assertEqual(ci.wall_clock(run(updated="2026-12-03T21:02:35Z")), 155)

    def test_pull_request_at_cap_passes(self):
        self.assertTrue(ci.verdict(run(updated="2026-12-03T21:02:35Z"))[0])

    def test_pull_request_over_cap_fails(self):
        ok, line = ci.verdict(run(updated="2026-12-03T21:02:36Z"))
        self.assertFalse(ok)
        self.assertIn("156 s wall clock (cap 155 s)", line)

    def test_master_push_cap_is_136(self):
        self.assertTrue(ci.verdict(run(event="push", branch="master", updated="2026-12-03T21:02:16Z"))[0])
        self.assertFalse(ci.verdict(run(event="push", branch="master", updated="2026-12-03T21:02:17Z"))[0])

    def test_push_to_other_branch_has_no_cap(self):
        self.assertFalse(ci.verdict(run(event="push", branch="feat/x"))[0])

    def test_failed_run_fails_even_when_fast(self):
        ok, line = ci.verdict(run(conclusion="failure"))
        self.assertFalse(ok)
        self.assertIn("did not succeed", line)


class SelectionTest(unittest.TestCase):
    def test_latest_pr_run_takes_the_head_commit(self):
        runs = [run(id=1, sha="abc", started="2026-12-03T20:00:00Z"),
                run(id=2, sha="old", started="2026-12-03T21:00:00Z")]
        self.assertEqual(ci.latest_pr_run(runs, "abc")["id"], 1)

    def test_latest_pr_run_ignores_older_commits(self):
        # Regression: head "new" with only a successful run of "old" used to PASS at 35 s
        self.assertIsNone(ci.latest_pr_run([run(sha="old")], "new"))

    def test_latest_pr_run_skips_runs_in_progress(self):
        self.assertIsNone(ci.latest_pr_run([run(status="in_progress", conclusion=None)], "abc"))

    def test_first_master_run_after_merge(self):
        runs = [run(id=1, event="push", branch="master", created="2026-12-03T20:00:00Z"),
                run(id=2, event="push", branch="master", created="2026-12-04T10:05:00Z"),
                run(id=3, event="push", branch="master", created="2026-12-04T10:01:00Z", conclusion="failure"),
                run(id=4, event="push", branch="master", created="2026-12-04T11:00:00Z")]
        self.assertEqual(ci.first_master_run_after(runs, "2026-12-04T10:00:00Z")["id"], 2)


class NoRunYetTest(unittest.TestCase):
    def test_no_pull_request_is_unmeasurable(self):
        api = FakeApi(None, [])
        with self.assertRaisesRegex(ci.Unmeasurable, "no pull request for branch feat/x yet"):
            ci.runs_to_check(api, Args(pr=None))

    def test_no_completed_run_is_unmeasurable(self):
        api = FakeApi(PR, [run(status="queued", conclusion=None)])
        with self.assertRaisesRegex(ci.Unmeasurable, "no completed CI run for pull request #34 at its head abc yet"):
            ci.runs_to_check(api, Args())

    def test_stale_run_of_an_older_commit_is_unmeasurable(self):
        api = FakeApi({**PR, "head": {"ref": "feat/x", "sha": "new"}}, [run(sha="old")])
        with self.assertRaisesRegex(ci.Unmeasurable, "at its head new yet"):
            ci.runs_to_check(api, Args())

    def test_merged_without_master_run_is_unmeasurable(self):
        merged = {**PR, "state": "closed", "merged_at": "2026-12-04T10:00:00Z"}
        with self.assertRaisesRegex(ci.Unmeasurable, "master run not available yet"):
            ci.runs_to_check(FakeApi(merged, [run()]), Args())

    def test_merged_checks_both_runs(self):
        merged = {**PR, "state": "closed", "merged_at": "2026-12-04T10:00:00Z"}
        master = run(id=9, event="push", branch="master", created="2026-12-04T10:01:00Z")
        found = ci.runs_to_check(FakeApi(merged, [run()], [master]), Args())
        self.assertEqual([r["id"] for _, r in found], [1, 9])

    def test_run_id_of_the_ci_workflow_is_checked(self):
        found = ci.runs_to_check(FakeApi(PR, [], by_id={7: run(id=7)}), Args(run=7))
        self.assertEqual(found[0][1]["id"], 7)

    def test_run_id_of_another_workflow_is_rejected(self):
        other = run(id=8, workflow_id=PR_LINK, path=".github/workflows/pr-link.yml")
        with self.assertRaisesRegex(ci.Unmeasurable, "belongs to workflow 440307672"):
            ci.runs_to_check(FakeApi(PR, [], by_id={8: other}), Args(run=8))

    def test_on_master_without_pr_is_unmeasurable(self):
        with self.assertRaisesRegex(ci.Unmeasurable, "on master"):
            ci.runs_to_check(FakeApi(PR, []), Args(pr=None, branch="master"))


class OtherRepositoryTest(unittest.TestCase):
    """The CI workflow is found by path, so a fork with its own workflow id works."""

    def test_fork_run_id_of_ci_yml_is_accepted(self):
        api = FakeApi(PR, [], by_id={7: run(id=7, workflow_id=FORK_CI)}, ci_id=FORK_CI, repo="someone/fork")
        found = ci.runs_to_check(api, Args(run=7))
        self.assertEqual(found[0][1]["id"], 7)
        self.assertTrue(ci.verdict(found[0][1])[0])

    def test_fork_pull_request_lists_runs_of_its_own_ci_workflow(self):
        api = FakeApi(PR, [run(workflow_id=FORK_CI)], ci_id=FORK_CI, repo="someone/fork")
        found = ci.runs_to_check(api, Args())
        self.assertEqual([r["id"] for _, r in found], [1])
        self.assertEqual(api.asked_runs_of, {FORK_CI})

    def test_fork_rejects_a_run_of_another_workflow_path(self):
        other = run(id=8, workflow_id=PR_LINK, path=".github/workflows/pr-link.yml")
        api = FakeApi(PR, [], by_id={8: other}, ci_id=FORK_CI, repo="someone/fork")
        with self.assertRaisesRegex(ci.Unmeasurable, f"belongs to workflow {PR_LINK}"):
            ci.runs_to_check(api, Args(run=8))

    def test_fork_rejects_the_upstream_ci_id(self):
        # The upstream id is not the CI workflow of the fork
        api = FakeApi(PR, [], by_id={9: run(id=9, workflow_id=UPSTREAM_CI)}, ci_id=FORK_CI, repo="someone/fork")
        with self.assertRaisesRegex(ci.Unmeasurable, f"not CI \\({FORK_CI}"):
            ci.runs_to_check(api, Args(run=9))

    def test_fork_stale_run_is_still_unmeasurable(self):
        api = FakeApi({**PR, "head": {"ref": "feat/x", "sha": "new"}}, [run(sha="old", workflow_id=FORK_CI)],
                      ci_id=FORK_CI, repo="someone/fork")
        with self.assertRaisesRegex(ci.Unmeasurable, "at its head new yet"):
            ci.runs_to_check(api, Args())

    def test_repository_without_ci_yml_is_unmeasurable(self):
        with self.assertRaisesRegex(ci.Unmeasurable, "no workflow .github/workflows/ci.yml in someone/fork"):
            ci.runs_to_check(FakeApi(PR, [], ci_id=None, repo="someone/fork"), Args(run=7))


if __name__ == "__main__":
    unittest.main()
