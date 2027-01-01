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

import plistlib
import subprocess
from pathlib import Path

import pytest

from bitcoin_safe.app_metadata import APP_METADATA
from bitcoin_safe.install_method import HOMEBREW_MAIN, HOMEBREW_STABLE, InstallMethod, detect_installation
from bitcoin_safe.update_applier import UpdateApplier, UpdateApplierAction


def test_homebrew_marker_requires_macos(tmp_path: Path) -> None:
    env = {"BITCOIN_SAFE_INSTALL_METHOD": "homebrew"}
    assert detect_installation("Darwin", tmp_path / "python", env).method == InstallMethod.homebrew
    assert detect_installation("Linux", tmp_path / "python", env).method == InstallMethod.unknown
    assert detect_installation("Darwin", tmp_path / "Cellar" / "python", {}).method == InstallMethod.unknown


def test_flatpak_identity_and_conflict(tmp_path: Path) -> None:
    info = tmp_path / "info"
    info.write_text(f"[Application]\nname={APP_METADATA.flatpak_app_id}\n")
    assert (
        detect_installation("Linux", tmp_path / "python", {}, flatpak_info=info).method
        == InstallMethod.flatpak
    )
    assert (
        detect_installation(
            "Linux", tmp_path / "python", {"FLATPAK_ID": "other.app"}, flatpak_info=info
        ).method
        == InstallMethod.unknown
    )


def test_deb_marker_overrides_appimage_and_requires_runtime_containment(tmp_path: Path) -> None:
    root = tmp_path / "root"
    binary = root / "usr" / "bin" / "python"
    binary.parent.mkdir(parents=True)
    binary.touch()
    (root / "bitcoin-safe-install-method").write_text("deb\n")
    appimage = tmp_path / "Bitcoin-Safe.AppImage"
    appimage.touch()
    env = {"APPDIR": str(root), "APPIMAGE": str(appimage)}
    assert detect_installation("Linux", binary, env).method == InstallMethod.deb
    assert detect_installation("Linux", tmp_path / "elsewhere", env).method == InstallMethod.unknown


def test_dpkg_ownership_exact_and_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    binary = tmp_path / "AppRun"
    binary.touch()
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0], 0, f"bitcoin-safe:amd64: {binary}\n", ""
        ),
    )
    assert detect_installation("Linux", binary, {}, binary).method == InstallMethod.deb
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0], 0, f"bitcoin-safe-extra: {binary}\n", ""
        ),
    )
    assert detect_installation("Linux", binary, {}, binary).method == InstallMethod.unknown

    def timeout(*args: object, **kwargs: object) -> None:
        raise subprocess.TimeoutExpired("dpkg-query", 1)

    monkeypatch.setattr(subprocess, "run", timeout)
    assert detect_installation("Linux", binary, {}, binary).method == InstallMethod.unknown


@pytest.mark.parametrize(
    "channel", [InstallMethod.winget, InstallMethod.chocolatey, InstallMethod.windows_setup]
)
def test_windows_local_marker_and_guard(tmp_path: Path, channel: InstallMethod) -> None:
    binary = tmp_path / "bitcoin_safe-2.0.exe"
    binary.touch()
    (tmp_path / "bitcoin-safe-install-method").write_text(channel.value)
    artifact = tmp_path / "bitcoin_safe-3.0-setup.exe"
    artifact.touch()
    applier = UpdateApplier("Windows", binary, {})
    assert applier.installation.method == channel
    if channel != InstallMethod.windows_setup:
        assert not applier.can_apply(artifact)
        result = applier.apply(artifact)
        assert not result.was_applied and result.action == UpdateApplierAction.none


def test_scoop_custom_root_and_temp_runtime(tmp_path: Path) -> None:
    package = tmp_path / "custom" / "apps" / "bitcoin-safe" / "1.0"
    package.mkdir(parents=True)
    binary = package / "bitcoin_safe-portable.exe"
    binary.touch()
    (package / "manifest.json").touch()
    (package / "bitcoin-safe-install-method").write_text("windows_setup")
    runtime = tmp_path / "_MEI1234" / "bitcoin_safe-portable.exe"
    runtime.parent.mkdir()
    runtime.touch()
    env = {"SCOOP": str(tmp_path / "custom"), "_MEIPASS2": str(runtime.parent)}
    assert detect_installation("Windows", runtime, env, binary).method == InstallMethod.scoop


def test_mac_bundle_and_unknown_source(tmp_path: Path) -> None:
    contents = tmp_path / "Bitcoin-Safe.app" / "Contents"
    (contents / "MacOS").mkdir(parents=True)
    binary = contents / "MacOS" / "run"
    binary.touch()
    with (contents / "Info.plist").open("wb") as file:
        plistlib.dump({"CFBundleIdentifier": APP_METADATA.macos_bundle_identifier}, file)
    assert detect_installation("Darwin", binary, {}).method == InstallMethod.mac_dmg
    assert detect_installation("Darwin", tmp_path / "venv" / "python", {}).method == InstallMethod.unknown


@pytest.mark.parametrize(
    ("formula", "expected"),
    [
        (None, HOMEBREW_STABLE),
        (HOMEBREW_STABLE, HOMEBREW_STABLE),
        (HOMEBREW_MAIN, HOMEBREW_MAIN),
        ("other/formula", None),
        ("", None),
    ],
)
def test_homebrew_formula_identity(tmp_path: Path, formula: str | None, expected: str | None) -> None:
    env = {"BITCOIN_SAFE_INSTALL_METHOD": "homebrew"}
    if formula is not None:
        env["BITCOIN_SAFE_HOMEBREW_FORMULA"] = formula
    installation = detect_installation("Darwin", tmp_path / "python", env)
    assert installation.method == InstallMethod.homebrew
    assert installation.package_id == expected


@pytest.mark.parametrize(
    ("env_id", "metadata_id", "expected"),
    [
        (APP_METADATA.flatpak_app_id, APP_METADATA.flatpak_app_id, InstallMethod.flatpak),
        ("other.app", APP_METADATA.flatpak_app_id, InstallMethod.unknown),
        (APP_METADATA.flatpak_app_id, "other.app", InstallMethod.unknown),
        (APP_METADATA.flatpak_app_id, "", InstallMethod.flatpak),
        ("", APP_METADATA.flatpak_app_id, InstallMethod.flatpak),
        ("other.app", "other.app", InstallMethod.unknown),
    ],
)
def test_flatpak_conflicting_identity(
    tmp_path: Path, env_id: str, metadata_id: str, expected: InstallMethod
) -> None:
    info = tmp_path / "flatpak-info"
    if metadata_id:
        info.write_text(f"[Application]\nname={metadata_id}\n")
    assert (
        detect_installation("Linux", tmp_path / "python", {"FLATPAK_ID": env_id}, flatpak_info=info).method
        == expected
    )


@pytest.mark.parametrize("marker", ["invalid", "flatpak", ""])
def test_invalid_windows_marker_does_not_fall_back_to_installer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, marker: str
) -> None:
    binary = tmp_path / "bitcoin_safe-2.0.exe"
    binary.touch()
    (tmp_path / "bitcoin-safe-install-method").write_text(marker)
    monkeypatch.setattr("bitcoin_safe.install_method._windows_installed_directory", lambda: tmp_path)
    assert detect_installation("Windows", binary, {}).method == InstallMethod.unknown
    artifact = tmp_path / "bitcoin-safe-setup.exe"
    artifact.touch()
    applier = UpdateApplier("Windows", binary, {})
    assert not applier.can_apply(artifact)
    assert not applier.apply(artifact).was_applied


def test_unknown_windows_installer_marker_uses_standalone_update(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binary = tmp_path / "bitcoin_safe-2.0.exe"
    binary.touch()
    (tmp_path / "bitcoin-safe-install-method").write_text("unknown\n")
    monkeypatch.setattr("bitcoin_safe.install_method._windows_installed_directory", lambda: tmp_path)
    artifact = tmp_path / "bitcoin-safe-setup.exe"
    artifact.touch()
    applier = UpdateApplier("Windows", binary, {})
    assert applier.installation.method == InstallMethod.windows_setup
    assert applier.can_apply(artifact)


def test_unknown_marker_without_matching_windows_registration_stays_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binary = tmp_path / "bitcoin_safe-2.0.exe"
    binary.touch()
    (tmp_path / "bitcoin-safe-install-method").write_text("unknown\n")
    monkeypatch.setattr("bitcoin_safe.install_method._windows_installed_directory", lambda: None)
    assert detect_installation("Windows", binary, {}).method == InstallMethod.unknown


@pytest.mark.parametrize("method", [InstallMethod.winget, InstallMethod.chocolatey])
def test_explicit_managed_marker_overrides_unknown_windows_setup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, method: InstallMethod
) -> None:
    binary = tmp_path / "bitcoin_safe-2.0.exe"
    binary.touch()
    marker = tmp_path / "bitcoin-safe-install-method"
    marker.write_text("unknown\n")
    monkeypatch.setattr("bitcoin_safe.install_method._windows_installed_directory", lambda: tmp_path)
    assert detect_installation("Windows", binary, {}).method == InstallMethod.windows_setup

    marker.write_text(method.value + "\n")
    artifact = tmp_path / "bitcoin-safe-setup.exe"
    artifact.touch()
    applier = UpdateApplier("Windows", binary, {})
    assert applier.installation.method == method
    assert applier.installation.managed
    assert not applier.can_apply(artifact)
