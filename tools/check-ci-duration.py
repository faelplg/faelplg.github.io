"""Wall clock of the CI workflow against the caps of issue #33.

    python3 tools/check-ci-duration.py               # the current branch's pull request
    python3 tools/check-ci-duration.py --pr 34       # a pull request by number
    python3 tools/check-ci-duration.py --run 123456  # one run by id

Wall clock is updated_at minus run_started_at of a run of the "CI" workflow
(.github/workflows/ci.yml), from the GitHub Actions API. Caps: 155 s for a
pull_request run (35 s baseline + 120 s) and 136 s for a push to master (16 s
baseline + 120 s).

For a pull request it reads the latest completed pull_request run of its head
commit; a run of an older commit never counts, so a new push with no finished
run yet cannot be measured. Once the pull request is merged it also reads the first successful push
run on master created after the merge. The API is read through `gh api` when the
GitHub CLI is installed, otherwise with GITHUB_TOKEN. The repository comes from
--repo, GITHUB_REPOSITORY or the origin remote. The workflow is found by its file
path in that repository, so a fork or another clone is measured by its own
numeric workflow id; a run of any other workflow is refused (exit 2).

Exit codes: 0 every run read is successful and within its cap; 1 a run is over
its cap or did not succeed; 2 there is nothing to measure yet (no pull request,
no completed run, no master run after the merge) or the API could not be read.
"""
import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request

WORKFLOW = "CI"
# Only runs of this workflow file are measured. Its numeric id differs between
# repositories (374755327 in faelplg/faelplg.github.io), so it is looked up by path.
WORKFLOW_PATH = ".github/workflows/ci.yml"
MASTER = "master"
CAPS = {"pull_request": 155, "push": 136}


class Unmeasurable(Exception):
    """Nothing to measure yet, or the API could not be read (exit 2)."""


def parse_time(value):
    return datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))


def wall_clock(run):
    """Seconds from run_started_at to updated_at."""
    return (parse_time(run["updated_at"]) - parse_time(run["run_started_at"])).total_seconds()


def ci_workflow(api):
    """The workflow defined in WORKFLOW_PATH in the chosen repository."""
    for workflow in api.get("actions/workflows", per_page=100)["workflows"]:
        if workflow["path"] == WORKFLOW_PATH:
            return workflow
    raise Unmeasurable(f"no workflow {WORKFLOW_PATH} in {api.repo}")


def require_ci(run, workflow):
    """Refuses a run of any other workflow: its duration says nothing about CI."""
    if run.get("workflow_id") != workflow["id"]:
        raise Unmeasurable(f"run {run['id']} belongs to workflow {run.get('workflow_id')} "
                           f"({run.get('path', '?')}), not {WORKFLOW} ({workflow['id']}, {WORKFLOW_PATH})")
    return run


def cap_for(run):
    """The cap of a run, or None when issue #33 sets none for its event and branch."""
    if run["event"] == "push" and run["head_branch"] != MASTER:
        return None
    return CAPS.get(run["event"])


def verdict(run):
    """(passed, line to print) for one run."""
    cap = cap_for(run)
    seconds = wall_clock(run)
    where = f"run {run['id']} ({run['event']} on {run['head_branch']}, {run['conclusion'] or run['status']})"
    if cap is None:
        return False, f"FAIL {where}: {seconds:.0f} s, but no cap for this event and branch"
    if run["conclusion"] != "success":
        return False, f"FAIL {where}: {seconds:.0f} s, the run did not succeed"
    ok = seconds <= cap
    return ok, f"{'PASS' if ok else 'FAIL'} {where}: {seconds:.0f} s wall clock (cap {cap} s) {run['html_url']}"


def latest_pr_run(runs, head_sha):
    """Latest completed pull_request run of the head commit, or None."""
    on_head = [r for r in runs if r["event"] == "pull_request" and r["status"] == "completed"
               and r["head_sha"] == head_sha]
    return max(on_head, key=lambda r: r["run_started_at"]) if on_head else None


def first_master_run_after(runs, merged_at):
    """First successful push run on master created after the merge."""
    after = [r for r in runs if r["event"] == "push" and r["head_branch"] == MASTER
             and r["conclusion"] == "success" and parse_time(r["created_at"]) >= parse_time(merged_at)]
    return min(after, key=lambda r: r["created_at"]) if after else None


class Api:
    def __init__(self, repo):
        self.repo = repo
        self.gh = shutil.which("gh")
        self.token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        if not self.gh and not self.token:
            raise Unmeasurable("no GitHub CLI and no GITHUB_TOKEN: cannot read the Actions API")

    def get(self, path, **params):
        query = f"?{urllib.parse.urlencode(params)}" if params else ""
        url = f"repos/{self.repo}/{path}{query}"
        if self.gh:
            out = subprocess.run([self.gh, "api", url], capture_output=True, text=True)
            if out.returncode:
                raise Unmeasurable(f"gh api {url}: {out.stderr.strip()}")
            return json.loads(out.stdout)
        request = urllib.request.Request(f"https://api.github.com/{url}", headers={
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "ci-duration-check",
        })
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)
        except OSError as error:
            raise Unmeasurable(f"GET {url}: {error}") from error

    def runs(self, workflow_id, **params):
        return self.get(f"actions/workflows/{workflow_id}/runs", per_page=100, **params)["workflow_runs"]


def git(*args):
    out = subprocess.run(["git", *args], capture_output=True, text=True)
    return out.stdout.strip() if out.returncode == 0 else ""


def default_repo():
    if os.environ.get("GITHUB_REPOSITORY"):
        return os.environ["GITHUB_REPOSITORY"]
    m = re.search(r"github\.com[:/]([^/]+/[^/]+?)(\.git)?$", git("remote", "get-url", "origin"))
    if not m:
        raise Unmeasurable("cannot tell the repository: pass --repo owner/name")
    return m.group(1)


def find_pr(api, number, branch):
    if number:
        return api.get(f"pulls/{number}")
    owner = api.repo.split("/")[0]
    pulls = api.get("pulls", state="all", head=f"{owner}:{branch}", sort="created", direction="desc")
    if not pulls:
        raise Unmeasurable(f"no pull request for branch {branch} yet: push it and open the pull request first")
    return pulls[0]


def runs_to_check(api, args):
    """The runs that decide the exit code, with a heading line for each."""
    workflow = ci_workflow(api)
    if args.run:
        return [("run", require_ci(api.get(f"actions/runs/{args.run}"), workflow))]
    branch = args.branch or git("rev-parse", "--abbrev-ref", "HEAD")
    if not args.pr and branch == MASTER:
        raise Unmeasurable("on master: pass --pr <number> of the merged pull request, or --run <id>")
    pr = find_pr(api, args.pr, branch)
    print(f"pull request #{pr['number']} ({pr['head']['ref']}), {'merged' if pr.get('merged_at') else pr['state']}")
    head = pr["head"]["sha"]
    run = latest_pr_run(api.runs(workflow["id"], event="pull_request", branch=pr["head"]["ref"]), head)
    if not run:
        raise Unmeasurable(f"no completed {WORKFLOW} run for pull request #{pr['number']} "
                           f"at its head {head[:12]} yet")
    found = [("pull request", require_ci(run, workflow))]
    if pr.get("merged_at"):
        master = first_master_run_after(api.runs(workflow["id"], event="push", branch=MASTER), pr["merged_at"])
        if not master:
            print(f"  merged at {pr['merged_at']}: no successful {WORKFLOW} run on {MASTER} after the merge yet")
            raise Unmeasurable("master run not available yet")
        found.append(("first master run after the merge", require_ci(master, workflow)))
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--run", type=int, help="check this run id only")
    parser.add_argument("--pr", type=int, help="pull request number (default: the current branch's)")
    parser.add_argument("--branch", help="head branch (default: the current git branch)")
    parser.add_argument("--repo", help="owner/name (default: GITHUB_REPOSITORY or the origin remote)")
    args = parser.parse_args(argv)
    try:
        api = Api(args.repo or default_repo())
        found = runs_to_check(api, args)
    except Unmeasurable as error:
        print(f"cannot measure: {error}")
        return 2
    passed = True
    for heading, run in found:
        ok, line = verdict(run)
        print(f"{heading}: {line}")
        passed = passed and ok
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
