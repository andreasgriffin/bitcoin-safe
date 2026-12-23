#
# Bitcoin-Safe
# Copyright (C) 2026 Andreas Griffin
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of version 3 of the GNU General Public License as
# published by the Free Software Foundation.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see https://www.gnu.org/licenses/gpl-3.0.html
#
# The above copyright notice and this permission notice shall be
# included in all copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
# EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
# MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND
# NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS
# BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN
# ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN
# CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
#

"""Publish a completed, trusted workflow's untrusted screenshots to the Pages branch."""

import json
import os
import shutil
import subprocess
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from gallery import Platform, render

REPO = os.environ["GITHUB_REPOSITORY"]
TOKEN = os.environ["GITHUB_TOKEN"]
API = f"https://api.github.com/repos/{REPO}"
MARKER = "<!-- cbf-screenshot-gallery -->"


def request(path: str, method: str = "GET", data: dict | None = None) -> Any:
    payload = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(
        API + path,
        data=payload,
        method=method,
        headers={
            "Authorization": f"Bearer {TOKEN}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(req, timeout=60) as response:
        if "application/json" in response.headers.get("Content-Type", ""):
            return json.load(response)
        return response.read()


def pages(path: str, key: str | None = None) -> list[dict]:
    result = []
    for page in range(1, 101):
        separator = "&" if "?" in path else "?"
        data = request(f"{path}{separator}per_page=100&page={page}")
        batch = data[key] if key else data
        result.extend(batch)
        if len(batch) < 100:
            return result
    raise RuntimeError(f"Too many pages: {path}")


def current_run(run: dict, pr: dict, runs: list[dict]) -> bool:
    """Only the newest run for the PR branch, on its current head, may publish."""
    if pr["state"] != "open" or pr["base"]["ref"] != "main" or run["head_sha"] != pr["head"]["sha"]:
        return False
    related = [
        r
        for r in runs
        if r["head_branch"] == run["head_branch"]
        and r["head_repository"]
        and r["head_repository"]["full_name"] == run["head_repository"]["full_name"]
    ]
    return bool(related) and max(r["id"] for r in related) == run["id"] and run["conclusion"] != "cancelled"


def eligible(run: dict, pr_number: int) -> bool:
    fresh = request(f"/actions/runs/{run['id']}")
    pr = request(f"/pulls/{pr_number}")
    branch = urllib.parse.quote(run["head_branch"], safe="")
    runs = pages(
        f"/actions/workflows/merge-gate.yml/runs?event=pull_request&branch={branch}", "workflow_runs"
    )
    return fresh["run_attempt"] == run["run_attempt"] and current_run(fresh, pr, runs)


def find_pr(run: dict) -> dict | None:
    # Fork workflow_run events can have an empty pull_requests array.
    owner = run["head_repository"]["full_name"].split("/")[0]
    head = urllib.parse.quote(f"{owner}:{run['head_branch']}", safe="")
    candidates = pages(f"/pulls?state=open&head={head}&base=main")
    matches = [
        pr
        for pr in candidates
        if pr["head"]["repo"]
        and pr["head"]["repo"]["full_name"] == run["head_repository"]["full_name"]
        and pr["head"]["sha"] == run["head_sha"]
    ]
    if len(matches) > 1:
        raise RuntimeError("Ambiguous PR for workflow run")
    return matches[0] if matches else None


def platform_status(jobs: list[dict], platform: str) -> str:
    matched = [
        j
        for j in jobs
        if f"{platform}-tests" in j["name"].lower() and (platform != "linux" or "cbf" in j["name"].lower())
    ]
    if not matched:
        return "not run"
    results = [j["conclusion"] or j["status"] for j in matched]
    for result in ("failure", "cancelled", "timed_out", "action_required", "skipped"):
        if result in results:
            return "not run" if result == "skipped" else result.replace("_", " ")
    return ", ".join(sorted(set(results)))


def git(*args: str) -> None:
    subprocess.run(["git", "-C", "site", *args], check=True)


def publish(run: dict, pr: dict) -> None:
    number = pr["number"]
    if not eligible(run, number):
        print("Run is no longer the latest eligible PR run")
        return
    config = request("/pages")
    if config.get("build_type") != "legacy" or config.get("source") != {"branch": "gh-pages", "path": "/"}:
        raise RuntimeError(
            "Pages must use the dedicated gh-pages branch root; refusing to overwrite another site"
        )
    jobs = pages(f"/actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs", "jobs")
    artifacts = pages(f"/actions/runs/{run['id']}/artifacts", "artifacts")
    names = [
        ("Linux", "linux", "ubuntu-22.04"),
        ("Windows", "windows", "windows-latest"),
        ("macOS", "macos", "macos-latest"),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        platforms: list[Platform] = []
        for title, key, os_name in names:
            name = f"cbf-screenshots-3.12-{os_name}-{run['run_attempt']}"
            matches = [a for a in artifacts if a["name"] == name and not a["expired"]]
            if len(matches) > 1:
                raise RuntimeError(f"Duplicate artifact: {name}")
            archive = root / f"{key}.zip"
            if matches:
                if matches[0]["size_in_bytes"] > 500_000_000:
                    raise RuntimeError(f"Artifact too large: {name}")
                archive.write_bytes(request(f"/actions/artifacts/{matches[0]['id']}/zip"))
            platforms.append({"name": title, "status": platform_status(jobs, key), "archive": str(archive)})
        gallery = root / "gallery"
        render(gallery, number, run["head_sha"], run["html_url"], run["run_attempt"], platforms)
        git("config", "user.name", "github-actions[bot]")
        git("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
        for _ in range(8):
            git("fetch", "origin", "gh-pages")
            git("reset", "--hard", "origin/gh-pages")
            target = Path("site/pr-screenshots") / str(number)
            if target.is_symlink() or target.parent.is_symlink():
                raise RuntimeError("Refusing to write through a Pages symlink")
            if target.exists():
                index = target / "index.html"
                if (
                    index.is_symlink()
                    or not index.is_file()
                    or "<!-- cbf-pr-screenshot-gallery -->" not in index.read_text(encoding="utf-8")
                ):
                    raise RuntimeError("Refusing to replace a directory not owned by the screenshot gallery")
                shutil.rmtree(target)
            shutil.copytree(gallery, target)
            git("add", "--", f"pr-screenshots/{number}")
            git("commit", "--allow-empty", "-m", f"Update PR #{number} CBF screenshots")
            if not eligible(run, number):
                print("Run became stale before publication")
                return
            if (
                subprocess.run(
                    ["git", "-C", "site", "push", "origin", "HEAD:gh-pages"], check=False
                ).returncode
                == 0
            ):
                break
        else:
            raise RuntimeError("Could not update Pages branch after concurrent writes")
    if not eligible(run, number):
        return
    url = config["html_url"].rstrip("/") + f"/pr-screenshots/{number}/"
    body = f"{MARKER}\n### CBF GUI screenshots\n\n[Browse the screenshot gallery]({url}) for commit `{run['head_sha'][:12]}` ([Actions run]({run['html_url']}), attempt {run['run_attempt']}).\n\nPages may take a few minutes to update."
    update_comment(number, body)


def update_comment(number: int, body: str) -> None:
    comments = pages(f"/issues/{number}/comments")
    ours = [c for c in comments if c["user"]["login"] == "github-actions[bot]" and MARKER in c["body"]]
    if ours:
        if ours[0]["body"] != body:
            request(f"/issues/comments/{ours[0]['id']}", "PATCH", {"body": body})
    else:
        request(f"/issues/{number}/comments", "POST", {"body": body})


if __name__ == "__main__":
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    run = event["workflow_run"]
    if run["event"] == "pull_request" and run["conclusion"] != "cancelled" and run["head_repository"]:
        pr = find_pr(run)
        if pr:
            publish(run, pr)
