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

"""Identify the running installation without contacting a package repository."""

from __future__ import annotations

import configparser
import enum
import logging
import os
import platform
import plistlib
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from bitcoin_safe.app_metadata import APP_METADATA
from bitcoin_safe.constants import WINDOWS_INSTALL_IDENTITY
from bitcoin_safe.runtime_paths import resolve_windows_runtime_executable

logger = logging.getLogger(__name__)
MARKER = "bitcoin-safe-install-method"
HOMEBREW_STABLE = "andreasgriffin/bitcoin-safe/bitcoin-safe"
HOMEBREW_MAIN = "andreasgriffin/bitcoin-safe/bitcoin-safe-main"
HOMEBREW_FORMULAS = frozenset({HOMEBREW_STABLE, HOMEBREW_MAIN})


class InstallMethod(enum.Enum):
    homebrew = "homebrew"
    flatpak = "flatpak"
    deb = "deb"
    winget = "winget"
    scoop = "scoop"
    chocolatey = "chocolatey"
    appimage = "appimage"
    windows_setup = "windows_setup"
    windows_portable = "windows_portable"
    mac_dmg = "mac_dmg"
    source = "source"
    unknown = "unknown"


@dataclass(frozen=True)
class Installation:
    method: InstallMethod
    evidence: str
    package_id: str | None = None

    @property
    def managed(self) -> bool:
        return self.method in {
            InstallMethod.homebrew,
            InstallMethod.flatpak,
            InstallMethod.deb,
            InstallMethod.winget,
            InstallMethod.scoop,
            InstallMethod.chocolatey,
        }


def _read_marker(path: Path) -> str:
    try:
        with path.open("rb") as marker:
            data = marker.read(65)
            return data.decode("ascii").strip() if len(data) <= 64 else ""
    except (OSError, UnicodeError):
        return ""


def _flatpak_id(path: Path) -> str:
    try:
        parser = configparser.ConfigParser()
        with path.open(encoding="utf-8") as info:
            parser.read_file(info)
        return parser.get("Application", "name", fallback="")
    except (OSError, UnicodeError, configparser.Error):
        return ""


def _owned_by_deb(path: Path) -> bool:
    try:
        result = subprocess.run(
            ["dpkg-query", "-S", str(path)], capture_output=True, text=True, timeout=1, check=False
        )
        return result.returncode == 0 and any(
            line.partition(": ")[0].split(":")[0] == "bitcoin-safe" for line in result.stdout.splitlines()
        )
    except (OSError, subprocess.TimeoutExpired):
        return False


def _windows_installed_directory() -> Path | None:
    try:
        import winreg

        registry = cast(Any, winreg)
        with registry.OpenKey(registry.HKEY_CURRENT_USER, rf"Software\{WINDOWS_INSTALL_IDENTITY}") as key:
            value, _ = registry.QueryValueEx(key, "")
        return Path(value).resolve(strict=False) if isinstance(value, str) and value else None
    except (ImportError, OSError, ValueError):
        return None


def _is_windows_setup(binary: Path) -> bool:
    installed_dir = _windows_installed_directory()
    return bool(
        installed_dir and binary.parent == installed_dir and binary.name.lower().startswith("bitcoin_safe-")
    )


def detect_installation(
    system: str | None = None,
    current_binary: Path | None = None,
    env: Mapping[str, str] | None = None,
    runtime_entrypoint: Path | None = None,
    flatpak_info: Path = Path("/.flatpak-info"),
) -> Installation:
    system = system or platform.system()
    environment = dict(os.environ) if env is None else dict(env)
    binary = (current_binary or Path(sys.executable)).resolve(strict=False)
    entrypoint = (runtime_entrypoint or Path(sys.argv[0])).resolve(strict=False)
    if system == "Windows":
        binary = resolve_windows_runtime_executable(binary, entrypoint, environment, os_name="nt")

    def result(method: InstallMethod, evidence: str, package_id: str | None = None) -> Installation:
        logger.debug("Installation method=%s evidence=%s", method.value, evidence)
        return Installation(method, evidence, package_id)

    if system == "Linux":
        env_id = environment.get("FLATPAK_ID", "")
        metadata_id = _flatpak_id(flatpak_info)
        if env_id and metadata_id and env_id != metadata_id:
            return result(InstallMethod.unknown, "conflicting flatpak identity")
        flatpak_id = env_id or metadata_id
        if flatpak_id == APP_METADATA.flatpak_app_id:
            return result(InstallMethod.flatpak, "flatpak identity")
        # A different sandbox is not evidence that this application is a Flatpak.
        if flatpak_id:
            return result(InstallMethod.unknown, "other sandbox")

    allowed = {
        "Linux": {InstallMethod.deb, InstallMethod.flatpak},
        "Windows": {
            InstallMethod.winget,
            InstallMethod.scoop,
            InstallMethod.chocolatey,
            InstallMethod.windows_setup,
        },
        "Darwin": {InstallMethod.homebrew},
    }.get(system, set())
    marker_value = environment.get("BITCOIN_SAFE_INSTALL_METHOD", "")
    try:
        marker = InstallMethod(marker_value)
    except ValueError:
        marker = InstallMethod.unknown
    # Only launchers with an established contract may set the environment hint.
    if marker == InstallMethod.homebrew and system == "Darwin":
        formula = environment.get("BITCOIN_SAFE_HOMEBREW_FORMULA", HOMEBREW_STABLE)
        return result(marker, "launcher marker", formula if formula in HOMEBREW_FORMULAS else None)

    if system == "Windows":
        for scoop_root in filter(
            None,
            (
                environment.get("SCOOP"),
                environment.get("SCOOP_GLOBAL"),
                str(Path(environment.get("USERPROFILE", "~")) / "scoop"),
                str(Path(environment.get("PROGRAMDATA", "~")) / "scoop"),
            ),
        ):
            package = (Path(scoop_root) / "apps" / "bitcoin-safe").resolve(strict=False)
            if package in binary.parents:
                relative = binary.relative_to(package)
                version_dir = package / relative.parts[0]
                if (version_dir / "manifest.json").is_file() or (version_dir / "install.json").is_file():
                    return result(InstallMethod.scoop, "scoop package layout")

    roots = [binary.parent] if system == "Windows" else []
    if system == "Linux" and environment.get("APPDIR"):
        root = Path(environment["APPDIR"]).resolve(strict=False)
        if root in binary.parents or root == binary.parent:
            roots.append(root)
    for root in roots:
        marker_path = root / MARKER
        try:
            marker = InstallMethod(_read_marker(marker_path))
        except ValueError:
            if system == "Windows" and marker_path.exists():
                return result(InstallMethod.unknown, "invalid package marker")
            continue
        if marker in allowed:
            return result(marker, "package marker")
        if system == "Windows":
            if marker == InstallMethod.unknown and _is_windows_setup(binary):
                return result(InstallMethod.windows_setup, "unconfirmed installer marker")
            return result(InstallMethod.unknown, "invalid package marker")

    if system == "Linux":
        candidates = [binary, entrypoint]
        if environment.get("APPDIR"):
            root = Path(environment["APPDIR"]).resolve(strict=False)
            if root in binary.parents:
                candidates.append(root / "AppRun")
        if any(path.is_file() and _owned_by_deb(path) for path in candidates):
            return result(InstallMethod.deb, "dpkg ownership")
        appimage = Path(environment["APPIMAGE"]) if environment.get("APPIMAGE") else None
        if (
            appimage
            and appimage.is_file()
            and appimage.suffix.lower() == ".appimage"
            and (
                binary == appimage.resolve(strict=False)
                or any(part.startswith(".mount_") for part in binary.parts)
            )
        ):
            return result(InstallMethod.appimage, "appimage runtime")
        if binary.is_file() and binary.suffix.lower() == ".appimage":
            return result(InstallMethod.appimage, "appimage executable")
    elif system == "Windows":
        if _is_windows_setup(binary):
            return result(InstallMethod.windows_setup, "windows install registration")
        if (
            binary.is_file()
            and binary.suffix.lower() == ".exe"
            and binary.name.lower().replace("_", "-").startswith("bitcoin-safe")
            and "portable" in binary.name.lower()
        ):
            return result(InstallMethod.windows_portable, "portable executable")
    elif system == "Darwin":
        for parent in binary.parents:
            if parent.suffix.lower() != ".app":
                continue
            try:
                with (parent / "Contents" / "Info.plist").open("rb") as plist:
                    if plistlib.load(plist).get("CFBundleIdentifier") == APP_METADATA.macos_bundle_identifier:
                        return result(InstallMethod.mac_dmg, "application bundle")
            except (OSError, ValueError, plistlib.InvalidFileException):
                pass
            break
    return result(InstallMethod.unknown, "unconfirmed")
