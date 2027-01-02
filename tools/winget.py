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
"""Prepare the initial WinGet manifest or submit updates with WinGetCreate.

Initial manifest: poetry run python tools/winget.py prepare
After the package is merged: poetry run python tools/winget.py update --submit
Install WinGetCreate before submitting. It starts GitHub sign-in when no token is
present. To replace an expired cached token, add --reauthenticate. For CI, set
WINGET_CREATE_GITHUB_TOKEN instead of using interactive sign-in.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from bitcoin_safe.constants import APP_NAME

PACKAGE_ID = "org.bitcoin_safe.BitcoinSafe"
RELEASES = "https://api.github.com/repos/andreasgriffin/bitcoin-safe/releases"
SCHEMA = "1.28.0"


def latest_release() -> tuple[str, str, str]:
    request = Request(
        f"{RELEASES}/latest",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "bitcoin-safe-winget"},
    )
    with urlopen(request, timeout=30) as response:
        release = json.load(response)
    version = release["tag_name"]
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError(f"Unexpected release version: {version}")
    name = f"{APP_NAME}-{version}-setup.exe"
    assets = [asset for asset in release["assets"] if asset["name"] == name]
    if len(assets) != 1:
        raise ValueError(f"Expected one release asset named {name}")
    asset = assets[0]
    expected = asset["digest"]
    if not isinstance(expected, str) or not re.fullmatch(r"sha256:[a-fA-F0-9]{64}", expected):
        raise ValueError(f"Missing or invalid SHA-256 digest for {name}")
    url = asset["browser_download_url"]
    expected_url = f"https://github.com/andreasgriffin/bitcoin-safe/releases/download/{version}/{name}"
    if url != expected_url:
        raise ValueError(f"Unexpected installer URL: {url}")
    digest = hashlib.sha256()
    with urlopen(Request(url, headers={"User-Agent": "bitcoin-safe-winget"}), timeout=60) as response:
        while chunk := response.read(1024 * 1024):
            digest.update(chunk)
    if digest.hexdigest().lower() != expected.removeprefix("sha256:").lower():
        raise ValueError(f"Downloaded installer hash does not match the release digest: {name}")
    return version, url, digest.hexdigest().upper()


def prepare(version: str, url: str, digest: str, output: Path) -> None:
    directory = output.joinpath("manifests", PACKAGE_ID[0].lower(), *PACKAGE_ID.split("."), version)
    common = f"PackageIdentifier: {PACKAGE_ID}\nPackageVersion: {version}\n"
    suffix = f"ManifestVersion: {SCHEMA}\n"
    metainfo = Path(__file__).parent / "build_linux/flathub_flatpak/org.bitcoin_safe.BitcoinSafe.metainfo.xml"
    summary = ElementTree.parse(metainfo).getroot().findtext("summary")
    if not summary or not summary.strip():
        raise ValueError(f"Missing summary in {metainfo}")
    short_description = json.dumps(summary.strip(), ensure_ascii=False)
    files = {
        f"{PACKAGE_ID}.yaml": (
            f"# yaml-language-server: $schema=https://aka.ms/winget-manifest.version.{SCHEMA}.schema.json\n"
            + common
            + "DefaultLocale: en-US\nManifestType: version\n"
            + suffix
        ),
        f"{PACKAGE_ID}.locale.en-US.yaml": (
            f"# yaml-language-server: $schema=https://aka.ms/winget-manifest.defaultLocale.{SCHEMA}.schema.json\n"
            + common
            + f"PackageLocale: en-US\nPublisher: Andreas Griffin\nPackageName: {APP_NAME}\n"
            + "PackageUrl: https://bitcoin-safe.org/\nLicense: GPL-3.0-only\n"
            + "LicenseUrl: https://github.com/andreasgriffin/bitcoin-safe/blob/main/LICENSE.md\n"
            + f"ShortDescription: {short_description}\n"
            + "Tags:\n  - bitcoin\n  - cryptocurrency\n  - wallet\n  - multisig\n  - cold-storage\n"
            + "ManifestType: defaultLocale\n"
            + suffix
        ),
        f"{PACKAGE_ID}.installer.yaml": (
            f"# yaml-language-server: $schema=https://aka.ms/winget-manifest.installer.{SCHEMA}.schema.json\n"
            + common
            + "InstallerType: nullsoft\nScope: user\nElevationRequirement: elevationRequired\n"
            + f"Installers:\n  - Architecture: x64\n    InstallerUrl: {url}\n    InstallerSha256: {digest}\n"
            + "ManifestType: installer\n"
            + suffix
        ),
    }
    directory.mkdir(parents=True, exist_ok=False)
    for name, contents in files.items():
        (directory / name).write_text(contents, encoding="utf-8")
    print(f'Created {directory}. Validate with: winget validate --manifest "{directory}"')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "update"))
    parser.add_argument(
        "--output", type=Path, default=Path("tools/winget"), help="Initial manifest output directory"
    )
    parser.add_argument("--submit", action="store_true", help="Submit the update using WinGetCreate")
    parser.add_argument(
        "--reauthenticate",
        action="store_true",
        help="Replace the cached GitHub token via OAuth before updating",
    )
    args = parser.parse_args()
    if args.action == "prepare" and (args.submit or args.reauthenticate):
        parser.error("--submit and --reauthenticate are only supported for updates")
    if args.reauthenticate and os.environ.get("WINGET_CREATE_GITHUB_TOKEN"):
        parser.error("Unset WINGET_CREATE_GITHUB_TOKEN before interactive reauthentication")
    version, url, digest = latest_release()
    print(f"Verified {version}: {url}\nSHA-256: {digest}")
    if args.action == "prepare":
        prepare(version, url, digest, args.output)
    else:
        if args.reauthenticate:
            subprocess.run(["wingetcreate", "token", "--store"], check=True)
        command = ["wingetcreate", "update", PACKAGE_ID, "-u", url, "-v", version]
        if args.submit:
            command.append("--submit")
        subprocess.run(command, check=True)


if __name__ == "__main__":
    main()
