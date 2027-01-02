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

"""Create package pull requests for a GitHub draft release from a manual workflow."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from bitcoin_safe.constants import APP_NAME
from tools.winget import PACKAGE_ID, prepare

SOURCE_REPO = "andreasgriffin/bitcoin-safe"
TARGETS = {"flathub": "flathub/org.bitcoin_safe.BitcoinSafe", "winget": "microsoft/winget-pkgs"}


def run(*command: str, cwd: Path | None = None) -> str:
    return subprocess.run(command, cwd=cwd, check=True, text=True, stdout=subprocess.PIPE).stdout.strip()


def api(path: str, *options: str) -> Any:
    return json.loads(run("gh", "api", path, *options))


def pages(path: str, *options: str) -> list[Any]:
    return [item for page in api(path, "--paginate", "--slurp", *options) for item in page]


def release(version: str) -> dict[str, Any]:
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("Version must have the form 1.2.3")
    matches = [r for r in pages(f"repos/{SOURCE_REPO}/releases?per_page=100") if r["tag_name"] == version]
    if len(matches) != 1 or not matches[0]["draft"] or matches[0]["prerelease"]:
        raise ValueError(f"Expected one stable draft release for {version}")
    return matches[0]


def installer(release_data: dict[str, Any], version: str) -> dict[str, Any]:
    name = f"{APP_NAME}-{version}-setup.exe"
    assets = [a for a in release_data["assets"] if a["name"] == name and a["state"] == "uploaded"]
    if len(assets) != 1 or not re.fullmatch(r"sha256:[a-fA-F0-9]{64}", assets[0].get("digest") or ""):
        raise ValueError(f"Upload {name} and wait for its SHA-256 digest before running this workflow")
    expected_url = f"https://github.com/{SOURCE_REPO}/releases/download/{version}/{name}"
    if assets[0]["browser_download_url"] != expected_url:
        raise ValueError("Unexpected installer URL")
    return assets[0]


def has_version(text: str, version: str) -> bool:
    # 2.4.1 must not match 2.4.10.
    return bool(re.search(rf"(?<![\d.]){re.escape(version)}(?!\d|\.\d)", text))


def existing_pr(target: str, version: str, commit: str) -> str | None:
    repo = TARGETS[target]
    if target == "flathub":
        pulls = pages(f"repos/{repo}/pulls?state=open&per_page=100")
    else:
        # Search by package identifier first, then inspect every matching PR for the version.
        result = api(
            "search/issues",
            "-X",
            "GET",
            "-f",
            f'q=repo:{repo} is:pr is:open "{PACKAGE_ID}"',
            "-f",
            "per_page=100",
            "--paginate",
            "--slurp",
        )
        if any(page.get("incomplete_results") or page["total_count"] > 1000 for page in result):
            raise RuntimeError("GitHub returned incomplete WinGet pull request search results")
        pulls = [item for page in result for item in page["items"]]
    for pr in pulls:
        details = f"{pr['title']}\n{pr.get('body') or ''}"
        if has_version(details, version):
            return str(pr["html_url"])
        files = pages(f"repos/{repo}/pulls/{pr['number']}/files?per_page=100")
        for file in files:
            if target == "winget" and f"/{PACKAGE_ID.split('.')[-1]}/{version}/" in file["filename"]:
                return str(pr["html_url"])
            if target == "flathub" and commit in (file.get("patch") or ""):
                return str(pr["html_url"])
    return None


def check(version: str) -> None:
    release_data = release(version)
    installer(release_data, version)
    commit = run("git", "rev-parse", "--verify", f"refs/tags/{version}^{{commit}}")
    subprocess.run(["git", "merge-base", "--is-ancestor", commit, "origin/main"], check=True)
    version_file = run("git", "show", f"{commit}:bitcoin_safe/__init__.py")
    if not re.search(rf'^__version__\s*=\s*["\']{re.escape(version)}["\']\s*$', version_file, re.MULTILINE):
        raise ValueError("The release tag does not contain the requested application version")
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
        output.write(f"commit={commit}\n")
        for target in TARGETS:
            existing = existing_pr(target, version, commit)
            print(f"{target}: {existing or 'no existing pull request'}")
            output.write(f"{target}={'false' if existing else 'true'}\n")


def prepare_winget(checkout: Path, version: str, url: str, digest: str) -> None:
    package_dir = checkout / "manifests" / PACKAGE_ID[0].lower() / Path(*PACKAGE_ID.split("."))
    destination = package_dir / version
    if destination.exists():
        print(f"WinGet version {version} already exists in the target repository")
        return
    versions = [
        path for path in package_dir.glob("*") if path.is_dir() and re.fullmatch(r"\d+\.\d+\.\d+", path.name)
    ]
    if not versions:
        prepare(version, url, digest, checkout)
        return
    previous = max(versions, key=lambda path: tuple(int(part) for part in path.name.split(".")))
    if tuple(map(int, previous.name.split("."))) >= tuple(map(int, version.split("."))):
        raise ValueError(f"WinGet already has version {previous.name}; refusing to submit an older version")
    destination.mkdir(parents=True)
    installers = 0
    for source in previous.glob("*.yaml"):
        content, count = re.subn(
            r"(?m)^PackageVersion:.*$", f"PackageVersion: {version}", source.read_text(encoding="utf-8")
        )
        if count != 1:
            raise ValueError(f"Expected one PackageVersion in {source}")
        if source.name.endswith(".installer.yaml"):
            content, urls = re.subn(r"(?m)^(\s*InstallerUrl:)\s*.*$", rf"\g<1> {url}", content)
            content, hashes = re.subn(r"(?m)^(\s*InstallerSha256:)\s*.*$", rf"\g<1> {digest}", content)
            if urls != 1 or hashes != 1:
                raise ValueError("Expected a single WinGet installer URL and hash")
            installers += 1
        (destination / source.name).write_text(content, encoding="utf-8")
    if installers != 1:
        raise ValueError(f"Expected one installer manifest in {previous}")


def submit(target: str, version: str, commit: str) -> None:
    release_data = release(version)
    asset = installer(release_data, version)
    actual_commit = api(f"repos/{SOURCE_REPO}/commits/{version}")["sha"]
    if commit != actual_commit:
        raise ValueError("Release tag moved since the workflow started")
    if existing := existing_pr(target, version, commit):
        print(f"Pull request already exists: {existing}")
        return
    repo = TARGETS[target]
    owner = str(api("user")["login"])
    fork = f"{owner}/{repo.split('/')[1]}"
    run("gh", "repo", "fork", repo, "--clone=false")
    run("gh", "auth", "setup-git")
    with tempfile.TemporaryDirectory(prefix="package-release-") as temporary:
        checkout = Path(temporary) / "checkout"
        run(
            "git",
            "clone",
            "--depth=1",
            "--filter=blob:none",
            "--no-checkout",
            f"https://github.com/{repo}.git",
            str(checkout),
        )
        if target == "winget":
            run("git", "sparse-checkout", "init", "--no-cone", cwd=checkout)
            run(
                "git",
                "sparse-checkout",
                "set",
                "--no-cone",
                f"/manifests/{PACKAGE_ID[0].lower()}/{PACKAGE_ID.replace('.', '/')}/",
                cwd=checkout,
            )
        run("git", "checkout", "HEAD", cwd=checkout)
        branch = f"release/{version}-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"
        run("git", "switch", "-c", branch, cwd=checkout)
        title = f"{PACKAGE_ID}: {version}"
        body = f"Update {APP_NAME} to {version} (source commit {commit})."
        if target == "flathub":
            for path in Path("flathub-output").iterdir():
                if path.is_file():
                    shutil.copy2(path, checkout / path.name)
        else:
            download = Path(temporary) / "installer.exe"
            with download.open("wb") as output:
                subprocess.run(
                    [
                        "gh",
                        "api",
                        "-H",
                        "Accept: application/octet-stream",
                        f"repos/{SOURCE_REPO}/releases/assets/{asset['id']}",
                    ],
                    stdout=output,
                    check=True,
                )
            with download.open("rb") as downloaded:
                digest = hashlib.file_digest(downloaded, "sha256").hexdigest()
            if digest.lower() != asset["digest"].removeprefix("sha256:").lower():
                raise ValueError("Downloaded installer does not match the release digest")
            package_dir = checkout / "manifests" / PACKAGE_ID[0].lower() / Path(*PACKAGE_ID.split("."))
            title = (
                f"Update: {PACKAGE_ID} to {version}"
                if package_dir.exists()
                else f"New package: {PACKAGE_ID} version {version}"
            )
            body += (
                "\n\n## Checklist\n"
                "- [ ] Signed the Microsoft Contributor License Agreement\n"
                "- [x] Checked for other open pull requests for this manifest\n"
                "- [x] This pull request only modifies one manifest version\n"
                "- [ ] Validated the manifest with winget validate\n"
                "- [ ] Tested the manifest with winget install\n"
                "\nThe installer becomes publicly available after the draft release is published."
            )
            prepare_winget(checkout, version, asset["browser_download_url"], digest.upper())
        run("git", "add", "--all", cwd=checkout)
        if not run("git", "diff", "--cached", "--name-only", cwd=checkout):
            print(f"No {target} changes for {version}")
            return
        run(
            "git",
            "-c",
            "user.name=github-actions[bot]",
            "-c",
            "user.email=41898282+github-actions[bot]@users.noreply.github.com",
            "commit",
            "-m",
            f"Update {PACKAGE_ID} to {version}",
            cwd=checkout,
        )
        run("git", "push", f"https://github.com/{fork}.git", branch, cwd=checkout)
        args = [
            "gh",
            "pr",
            "create",
            "--repo",
            repo,
            "--head",
            f"{owner}:{branch}",
            "--title",
            title,
            "--body",
            body,
        ]
        if target == "winget":
            args += ["--draft"]
        print(run(*args, cwd=checkout))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="action", required=True)
    check_parser = subparsers.add_parser("check")
    check_parser.add_argument("version")
    submit_parser = subparsers.add_parser("submit")
    submit_parser.add_argument("target", choices=TARGETS)
    submit_parser.add_argument("version")
    submit_parser.add_argument("commit")
    args = parser.parse_args()
    if args.action == "check":
        check(args.version)
    else:
        submit(args.target, args.version, args.commit)


if __name__ == "__main__":
    main()
