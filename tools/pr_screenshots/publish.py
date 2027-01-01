#
# Bitcoin-Safe
# Copyright (C) 2026-2027 Andreas Griffin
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

"""Prepare untrusted screenshots for a trusted Cloudflare Pages deployment."""

import json
import os
import re
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

REPO = os.environ["GITHUB_REPOSITORY"]
TOKEN = os.environ["GITHUB_TOKEN"]
API = f"https://api.github.com/repos/{REPO}"
MARKER = "<!-- cbf-screenshot-gallery -->"


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self, req: urllib.request.Request, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> urllib.request.Request | None:
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        old = urllib.parse.urlsplit(req.full_url)
        new = urllib.parse.urlsplit(newurl)
        # A signed artifact URL does not need the GitHub bearer token.
        if redirected and (old.scheme, old.hostname, old.port) != (new.scheme, new.hostname, new.port):
            redirected.remove_header("Authorization")
        return redirected


def request(path: str, method: str = "GET", data: dict | None = None, max_bytes: int | None = None) -> Any:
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
    with urllib.request.build_opener(SafeRedirect()).open(req, timeout=60) as response:
        if "application/json" in response.headers.get("Content-Type", ""):
            return json.load(response)
        data_bytes = response.read(max_bytes + 1 if max_bytes is not None else -1)
        if max_bytes is not None and len(data_bytes) > max_bytes:
            raise RuntimeError("Gallery artifact download limit exceeded")
        return data_bytes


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


def latest_artifact(artifacts: list[dict], prefix: str, attempt: int) -> tuple[int, dict] | None:
    """Reuse earlier successful uploads when a later attempt reruns only failed jobs."""
    matches = []
    for artifact in artifacts:
        match = re.fullmatch(re.escape(prefix) + r"-([1-9][0-9]*)", artifact["name"])
        if match and not artifact["expired"] and (number := int(match[1])) <= attempt:
            matches.append((number, artifact))
    if not matches:
        return None
    latest = max(number for number, _ in matches)
    selected = [artifact for number, artifact in matches if number == latest]
    if len(selected) > 1:
        raise RuntimeError(f"Duplicate artifact: {prefix}-{latest}")
    return latest, selected[0]


def prepare(run: dict, pr: dict, destination: Path) -> None:
    from gallery import Platform, render
    from limits import GalleryLimits

    limits = GalleryLimits.from_environment()
    downloaded = 0
    jobs = pages(f"/actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs", "jobs")
    jobs_by_attempt = {run["run_attempt"]: jobs}

    def matching_jobs(attempt: int, pattern: str) -> list[dict]:
        if attempt not in jobs_by_attempt:
            jobs_by_attempt[attempt] = pages(f"/actions/runs/{run['id']}/attempts/{attempt}/jobs", "jobs")
        return [job for job in jobs_by_attempt[attempt] if re.fullmatch(pattern, job["name"], re.IGNORECASE)]

    artifacts = pages(f"/actions/runs/{run['id']}/artifacts", "artifacts")
    names = [
        ("Linux", "linux", "ubuntu-22.04"),
        ("Windows", "windows", "windows-latest"),
        ("macOS", "macos", "macos-latest"),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        platforms: list[Platform] = []
        sources = [
            (
                title,
                key,
                f"cbf-screenshots-3.12-{os_name}",
                platform_status(jobs, key),
                rf"tests / {key}-tests \(cbf(?:, 3\.12)?\) / test",
            )
            for title, key, os_name in names
        ]
        for key, title, job_pattern in (
            ("appimage", "AppImage", r"builds / linux / test \(appimage\)"),
            ("deb", "Debian", r"builds / linux / test \(deb\)"),
            ("flatpak", "Flatpak", r"builds / flatpak / test"),
            ("win-portable", "Windows portable", r"builds / windows / test-windows \(portable\)"),
            ("win-setup", "Windows installer", r"builds / windows / test-windows \(setup\)"),
            ("mac-arm64", "macOS Apple Silicon", r"builds / mac / test \(arm64, [^)]+\)"),
            ("mac-x86_64", "macOS Intel", r"builds / mac / test \(x86_64, [^)]+\)"),
        ):
            sources.append((title, key, f"wallet-tour-{key}", "captured", job_pattern))
        for title, key, prefix, status, job_pattern in sources:
            match = latest_artifact(artifacts, prefix, run["run_attempt"])
            if match and match[0] < run["run_attempt"]:
                # An attempt 1 artifact is stale if its job ran again in attempt 2,
                # even when attempt 3 reran only unrelated jobs.
                if len(matching_jobs(match[0], job_pattern)) != 1 or any(
                    matching_jobs(later_attempt, job_pattern)
                    for later_attempt in range(match[0] + 1, run["run_attempt"] + 1)
                ):
                    match = None
            if not match and prefix.startswith("wallet-tour-"):
                continue
            archive = root / f"{key}.zip"
            platform: Platform = {"name": title, "status": status, "archive": str(archive)}
            if match:
                artifact_attempt, artifact = match
                remaining = limits.max_download_bytes - downloaded
                if artifact["size_in_bytes"] > remaining:
                    raise RuntimeError("Gallery artifact download limit exceeded")
                data = request(f"/actions/artifacts/{artifact['id']}/zip", max_bytes=remaining)
                downloaded += len(data)
                archive.write_bytes(data)
                platform["artifact_attempt"] = artifact_attempt
            platforms.append(platform)
        render(
            destination, pr["number"], run["head_sha"], run["html_url"], run["run_attempt"], platforms, limits
        )


def cloudflare_project(project: dict, name: str, branch: str) -> str:
    """Reject projects that could publish to an existing website or production branch."""
    subdomain = project.get("subdomain", "")
    if (
        project.get("name") != name
        or not isinstance(subdomain, str)
        or not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.pages\.dev", subdomain)
        or project.get("production_branch") != "main"
        or branch == project.get("production_branch")
        or project.get("source")
        or not isinstance(project.get("domains"), list)
        or any(domain != subdomain for domain in project["domains"])
    ):
        raise RuntimeError(
            "Cloudflare project is not an isolated direct-upload gallery with no custom domains"
        )
    return subdomain


def verify_project(name: str, branch: str) -> str:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,57}[a-z0-9]", name):
        raise RuntimeError("Invalid Cloudflare Pages project name")
    account = os.environ["CLOUDFLARE_ACCOUNT_ID"]
    if not re.fullmatch(r"[a-f0-9]{32}", account):
        raise RuntimeError("Invalid Cloudflare account ID")
    req = urllib.request.Request(
        f"https://api.cloudflare.com/client/v4/accounts/{account}/pages/projects/{name}",
        headers={"Authorization": f"Bearer {os.environ['CLOUDFLARE_API_TOKEN']}"},
    )
    with urllib.request.build_opener(SafeRedirect()).open(req, timeout=60) as response:
        result = json.load(response)
    if not result.get("success"):
        raise RuntimeError("Could not verify Cloudflare project")
    return cloudflare_project(result["result"], name, branch)


def verify_alias(url: str, number: int, subdomain: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.netloc != f"pr-{number}.{subdomain}"
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        raise RuntimeError("Cloudflare returned an unexpected preview alias")
    return url.rstrip("/") + "/"


def output(**values: str) -> None:
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as stream:
        for key, value in values.items():
            print(f"{key}={value}", file=stream)


def update_comment(number: int, body: str) -> None:
    comments = pages(f"/issues/{number}/comments")
    ours = [c for c in comments if c["user"]["login"] == "github-actions[bot]" and MARKER in c["body"]]
    if ours:
        if ours[0]["body"] != body:
            request(f"/issues/comments/{ours[0]['id']}", "PATCH", {"body": body})
    else:
        request(f"/issues/{number}/comments", "POST", {"body": body})


def main() -> None:
    import sys

    run = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())["workflow_run"]
    if run["event"] != "pull_request" or run["conclusion"] == "cancelled" or not run["head_repository"]:
        return
    action = sys.argv[1]
    if action == "prepare":
        pr = find_pr(run)
        if not pr or not eligible(run, pr["number"]):
            print("Run is not the latest eligible PR run")
            return
        prepare(run, pr, Path("gallery-work/public"))
        output(ready="true")
    elif action == "verify":
        from bundle import validate_workspace

        pr = find_pr(run)
        if not pr or not eligible(run, pr["number"]):
            print("Run became stale before publication")
            return
        validate_workspace(Path("gallery-work"))
        number = pr["number"]
        subdomain = verify_project(os.environ["CLOUDFLARE_SCREENSHOT_PROJECT"], f"pr-{number}")
        if eligible(run, number):
            if not re.fullmatch(r"[0-9a-f]{40}", run["head_sha"]):
                raise RuntimeError("Invalid commit SHA")
            output(
                ready="true",
                pr=str(number),
                sha=run["head_sha"],
                project=os.environ["CLOUDFLARE_SCREENSHOT_PROJECT"],
                subdomain=subdomain,
            )
        else:
            print("Run became stale before publication")
    elif action == "comment":
        pr = find_pr(run)
        if not pr or not eligible(run, pr["number"]):
            return
        number = pr["number"]
        subdomain = os.environ["PAGES_SUBDOMAIN"]
        url = verify_alias(os.environ["PREVIEW_URL"], number, subdomain)
        deployment = urllib.parse.urlsplit(os.environ["DEPLOYMENT_URL"])
        if (
            deployment.scheme != "https"
            or not re.fullmatch(r"[a-f0-9]{8}\." + re.escape(subdomain), deployment.netloc)
            or deployment.path not in ("", "/")
            or deployment.query
            or deployment.fragment
        ):
            raise RuntimeError("Unexpected Cloudflare deployment URL")
        sha = run["head_sha"]
        entries = {}
        for comment in pages(f"/issues/{number}/comments"):
            if comment["user"]["login"] != "github-actions[bot]" or MARKER not in comment["body"]:
                continue
            if f"<!-- gallery-commit: {sha} -->" not in comment["body"]:
                continue
            pattern = (
                r"^- \[Run (\d+), attempt (\d+)\]"
                r"\((https://[a-f0-9]{8}\." + re.escape(subdomain) + r"/)\)$"
            )
            for match in re.finditer(pattern, comment["body"], re.MULTILINE):
                entries[int(match[1]), int(match[2])] = match[3]
        entries[run["id"], run["run_attempt"]] = deployment.geturl().rstrip("/") + "/"
        body = (
            f"{MARKER}\n<!-- gallery-commit: {sha} -->\n### CBF GUI screenshots\n\n"
            f"Commit `{sha[:12]}` · [Latest gallery]({url})\n\n"
            + "\n".join(
                f"- [Run {run_id}, attempt {attempt}]({link})"
                for (run_id, attempt), link in sorted(entries.items(), reverse=True)
            )
        )
        update_comment(number, body)
    else:
        raise ValueError(f"Unknown action: {action}")


if __name__ == "__main__":
    main()
