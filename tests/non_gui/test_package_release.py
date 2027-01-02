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

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tools import package_release
from tools.winget import PACKAGE_ID

from bitcoin_safe.constants import APP_NAME


def test_installer_requires_uploaded_asset_with_digest() -> None:
    name = f"{APP_NAME}-2.4.1-setup.exe"
    asset: dict[str, Any] = {
        "name": name,
        "state": "uploaded",
        "digest": "sha256:" + "a" * 64,
        "browser_download_url": f"https://github.com/{package_release.SOURCE_REPO}/releases/download/2.4.1/{name}",
    }
    assert package_release.installer({"assets": [asset]}, "2.4.1") == asset
    asset["digest"] = None
    with pytest.raises(ValueError, match="SHA-256 digest"):
        package_release.installer({"assets": [asset]}, "2.4.1")


def test_existing_flathub_pr_detected_by_commit() -> None:
    commit = "a" * 40

    def pages(path: str, *options: str) -> list[Any]:
        if "/pulls?" in path:
            return [{"number": 1, "title": "Update", "body": "", "html_url": "https://example.org/pr/1"}]
        return [{"filename": "manifest.yml", "patch": f"+commit: {commit}"}]

    with patch("tools.package_release.pages", side_effect=pages):
        assert package_release.existing_pr("flathub", "2.4.1", commit) == "https://example.org/pr/1"


def test_winget_search_detects_version_in_changed_path() -> None:
    def api(path: str, *options: str) -> list[dict[str, Any]]:
        assert "GET" in options
        return [
            {
                "total_count": 1,
                "items": [
                    {"number": 1, "title": PACKAGE_ID, "body": "", "html_url": "https://example.org/pr/1"}
                ],
            }
        ]

    def pages(path: str, *options: str) -> list[Any]:
        return [{"filename": "manifests/o/org/bitcoin_safe/BitcoinSafe/2.4.1/manifest.yaml"}]

    with (
        patch("tools.package_release.api", side_effect=api),
        patch("tools.package_release.pages", side_effect=pages),
    ):
        assert package_release.existing_pr("winget", "2.4.1", "a" * 40) == "https://example.org/pr/1"
    assert not package_release.has_version("2.4.10", "2.4.1")


def test_winget_update_preserves_existing_metadata(tmp_path: Path) -> None:
    package_dir = tmp_path / "manifests" / PACKAGE_ID[0].lower() / Path(*PACKAGE_ID.split("."))
    previous = package_dir / "2.4.1"
    previous.mkdir(parents=True)
    (previous / f"{PACKAGE_ID}.yaml").write_text("PackageVersion: 2.4.1\nManifestType: version\n")
    (previous / f"{PACKAGE_ID}.locale.en-US.yaml").write_text(
        "PackageVersion: 2.4.1\nPublisher: Custom publisher\n"
    )
    (previous / f"{PACKAGE_ID}.installer.yaml").write_text(
        "PackageVersion: 2.4.1\nInstallers:\n  - Architecture: x64\n    InstallerUrl: https://old.example/setup.exe\n    InstallerSha256: OLD\n"
    )
    package_release.prepare_winget(tmp_path, "2.4.2", "https://example.org/setup.exe", "NEW")
    output = package_dir / "2.4.2"
    assert "Publisher: Custom publisher" in (output / f"{PACKAGE_ID}.locale.en-US.yaml").read_text()
    installer = (output / f"{PACKAGE_ID}.installer.yaml").read_text()
    assert "PackageVersion: 2.4.2" in installer
    assert "InstallerUrl: https://example.org/setup.exe" in installer
    assert "InstallerSha256: NEW" in installer


def test_winget_rejects_multiple_installers(tmp_path: Path) -> None:
    previous = tmp_path / "manifests" / PACKAGE_ID[0].lower() / Path(*PACKAGE_ID.split(".")) / "2.4.1"
    previous.mkdir(parents=True)
    (previous / f"{PACKAGE_ID}.installer.yaml").write_text(
        "PackageVersion: 2.4.1\nInstallerUrl: one\nInstallerSha256: one\nInstallerUrl: two\nInstallerSha256: two\n"
    )
    with pytest.raises(ValueError, match="single WinGet installer"):
        package_release.prepare_winget(tmp_path, "2.4.2", "https://example.org/setup.exe", "NEW")
