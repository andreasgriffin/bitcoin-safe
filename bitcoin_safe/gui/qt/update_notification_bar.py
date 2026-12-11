#
# Bitcoin-Safe
# Copyright (C) 2024-2026 Andreas Griffin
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

from __future__ import annotations

import enum
import logging
import platform
import re
import shutil
import tarfile
import tempfile
from pathlib import Path
from typing import cast

from bitcoin_safe_lib.async_tools.loop_in_thread import ExcInfo, LoopInThread, MultipleStrategy
from bitcoin_safe_lib.gui.qt.signal_tracker import SignalProtocol
from bitcoin_safe_lib.gui.qt.util import question_dialog
from bitcoin_safe_lib.util import fast_version
from packaging.version import InvalidVersion
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QHBoxLayout, QPushButton, QWidget

from bitcoin_safe.constants import APP_NAME
from bitcoin_safe.gui.qt.downloader import Downloader, DownloadWorker
from bitcoin_safe.gui.qt.notification_bar import NotificationBar
from bitcoin_safe.gui.qt.package_update_dialog import PackageUpdateDialog, open_software_center
from bitcoin_safe.gui.qt.util import svg_tools
from bitcoin_safe.install_method import InstallMethod
from bitcoin_safe.signals import SignalsMin
from bitcoin_safe.update_applier import (
    UpdateApplier,
    UpdateApplierAction,
)

from ... import __version__
from ...html_utils import html_f
from ...signature_manager import (
    Asset,
    GitHubAssetDownloader,
    GitHubRelease,
    KnownGPGKeys,
    SignatureVerifyer,
)
from ...util_os import xdg_open_file
from .util import Message, MessageType, set_margins

logger = logging.getLogger(__name__)

SHOW_PRERELEASE_UPDATES = False
SOFTWARE_CENTER_METHODS = {InstallMethod.flatpak, InstallMethod.deb}


class CheckState(enum.Enum):
    not_checked = "not_checked"
    checking = "checking"
    checked = "checked"
    error = "error"


class UpdateNotificationBar(NotificationBar):
    Linux_Recognized_endings = [
        "AppImage",
        "deb",
        "rpm",
        "flatpak",
        "snap",
        "pkg.tar.zst",  # Arch
        "apk",  # Alpine
        "eopkg",  # Solus
        "tar.gz",
        "tar.xz",
        "tar.bz2",
    ]
    Mac_Recognized_endings = [
        "dmg",
        "pkg",
    ]
    Win_Recognized_endings = [
        "exe",
        "msi",
        "msix",
        "appx",
        "zip",  # common for portable apps
    ]

    signal_check_finished = cast(SignalProtocol[[]], pyqtSignal())
    signal_restart_requested = cast(SignalProtocol[[list[str]]], pyqtSignal(list))
    signal_close_requested = cast(SignalProtocol[[]], pyqtSignal())

    key = KnownGPGKeys.andreasgriffin

    def __init__(
        self,
        signals_min: SignalsMin,
        loop_in_thread: LoopInThread,
        proxies: dict | None,
        parent=None,
    ) -> None:
        """Initialize instance."""
        self.proxies = proxies
        super().__init__(
            text="",
            optional_button_text="",
            callback_optional_button=self._update_action,
            has_close_button=True,
            parent=parent,
        )
        self.loop_in_thread = loop_in_thread
        self.signals_min = signals_min
        self.update_applier = UpdateApplier()
        self.installation = self.update_applier.installation
        logger.debug("Installation method: %s", self.installation.method.value)
        self.check_state = CheckState.not_checked
        self.upstream_version: str | None = None
        self.refresh_icon = svg_tools.get_QIcon("bi--arrow-clockwise.svg")
        self.optionalButton.setIcon(self.refresh_icon)

        self.verifyer = SignatureVerifyer(list_of_known_keys=[self.key], proxies=self.proxies)
        self.assets: list[Asset] = []
        self.setVisible(False)

        self.download_container = QWidget(self)
        self.download_container_layout = QHBoxLayout(self.download_container)

        set_margins(
            self.download_container_layout,
            {
                Qt.Edge.TopEdge: 1,
                Qt.Edge.BottomEdge: 5,
            },
        )
        self.download_container_layout.setSpacing(self.download_container_layout.spacing() // 2)
        self.add_styled_widget(self.download_container)

        self.other_button = QPushButton(self)
        self.other_button.clicked.connect(self.show_update_instructions)
        self.add_styled_widget(self.other_button)

        self.refresh()
        self.signals_min.language_switch.connect(self.refresh)

    def get_asset_tag(self) -> str | None:
        """Get asset tag."""
        if self.upstream_version:
            return self.upstream_version
        if self.assets:
            tag = self.assets[-1].tag
            return tag
        return None

    @staticmethod
    def should_include_prerelease_updates(current_version: str, show_prerelease_updates: bool) -> bool:
        """Return whether prerelease updates are eligible."""
        try:
            current = fast_version(current_version)
        except InvalidVersion:
            return show_prerelease_updates
        return current.is_prerelease or show_prerelease_updates

    @classmethod
    def select_newest_eligible_release(
        cls,
        releases: list[GitHubRelease],
        current_version: str,
        show_prerelease_updates: bool,
    ) -> GitHubRelease | None:
        """Return the newest eligible release newer than the current version."""
        try:
            current = fast_version(current_version)
        except InvalidVersion:
            return None

        include_prerelease_updates = cls.should_include_prerelease_updates(
            current_version=current_version,
            show_prerelease_updates=show_prerelease_updates,
        )
        newest_release: GitHubRelease | None = None
        newest_version = current

        for release in releases:
            if release.prerelease and not include_prerelease_updates:
                continue
            try:
                release_version = fast_version(release.tag)
            except InvalidVersion:
                continue
            if release_version <= current or release_version <= newest_version:
                continue
            newest_release = release
            newest_version = release_version

        return newest_release

    def is_new_version_available(self) -> bool:
        """Is new version available."""
        tag = self.get_asset_tag()
        if not tag:
            return False
        return fast_version(tag) > fast_version(__version__)

    def is_update_available(self) -> bool:
        if not self.is_new_version_available():
            return False
        if self.installation.managed or self.installation.method == InstallMethod.source:
            return True
        return bool(self.assets)

    def refresh(self) -> None:
        """Refresh."""
        while self.download_container_layout.count():
            if (layout_item := self.download_container_layout.takeAt(0)) and (widget := layout_item.widget()):
                widget.close()

        if self.installation.managed or self.installation.method == InstallMethod.source:
            self.download_container.setVisible(False)
            has_software_center = self.installation.method in SOFTWARE_CENTER_METHODS
            if has_software_center:
                button_text = self.tr("Update via package manager")
                guidance = ""
            elif self.installation.managed:
                button_text = self.tr("Update instructions")
                guidance = self.tr("Update using your original package manager.")
            else:
                button_text = self.tr("Manage updates")
                guidance = self.tr("Update {app_name} using its original installation method.").format(
                    app_name=APP_NAME
                )
            self.optionalButton.setText(button_text)
            self.optionalButton.setIcon(QIcon())
            self.optionalButton.setVisible(True)
            self.other_button.setText(self.tr("Other method"))
            self.other_button.setVisible(has_software_center)
            if self.check_state == CheckState.error:
                self.icon_label.setText(
                    self.tr("Update check failed. Check your package manager.")
                    if self.installation.managed
                    else self.tr("Update check failed. Use your original installation method.")
                )
            elif self.is_new_version_available():
                message = self.tr("A new {app_name} release is available ({version}).").format(
                    app_name=APP_NAME, version=self.upstream_version
                )
                if guidance:
                    message += " " + guidance
                self.icon_label.setText(message)
                self.setVisible(True)
            else:
                self.icon_label.setText(
                    self.tr("Check your package manager for updates")
                    if self.installation.managed
                    else self.tr("Update {app_name} using its original installation method.").format(
                        app_name=APP_NAME
                    )
                )
            return

        self.optionalButton.setText(self.tr("Check for Update"))
        self.optionalButton.setIcon(self.refresh_icon)
        self.other_button.setVisible(False)
        self.download_container.setVisible(bool(self.assets))
        if self.check_state == CheckState.error:
            self.icon_label.setText(self.tr("Update check failed. Try again."))
            self.optionalButton.setVisible(True)
        elif self.assets:
            if self.is_new_version_available():
                self.icon_label.setText(
                    self.tr("New version available {tag}").format(tag=self.get_asset_tag())
                )
                self.optionalButton.setVisible(False)
                self.setVisible(True)

                for asset in self.assets:
                    downloader = Downloader(
                        url=asset.url, destination_dir=tempfile.gettempdir(), proxies=self.proxies
                    )
                    downloader.finished.connect(self._verify_and_apply_update)
                    self.download_container_layout.addWidget(downloader)
            else:
                self.icon_label.setText(self.tr("No new release found."))
                self.optionalButton.setVisible(True)
        else:
            self.icon_label.setText(
                self.tr("No compatible update found.")
                if self.is_new_version_available()
                else self.tr("No update found")
            )
            self.optionalButton.setVisible(True)

    def _verify_and_apply_update(self, download_thread: DownloadWorker) -> None:
        if self.installation.managed or self.installation.method == InstallMethod.source:
            return
        artifact_path = download_thread.filename
        if not artifact_path.exists():
            Message(self.tr("Selected update file does not exist."), type=MessageType.Error, parent=self)
            return

        signature_file = self.verifyer.get_signature_from_web(artifact_path)
        if not signature_file:
            Message(self.tr("Could not verify the download. Try again later."), parent=self)
            self.refresh()
            self.setVisible(False)
            return

        was_signature_verified = self.verifyer.verify_signature(artifact_path, expected_public_key=self.key)
        if not was_signature_verified:
            Message(
                self.tr("Signature does not match."),
                type=MessageType.Error,
                parent=self,
            )
            self.refresh()
            self.setVisible(False)
            return

        self.icon_label.setText(html_f(self.tr("Signature verified."), color="green", bf=True))

        destination = self.get_download_folder()
        moved_artifact_path = self.move_and_overwrite(artifact_path, destination)
        download_thread.filename = moved_artifact_path

        if signature_file.exists():
            self.move_and_overwrite(signature_file, destination)

        # extract
        extracted_artifact_path = self.extract_artifact(moved_artifact_path)
        download_thread.highlight_filename = extracted_artifact_path

        # apply if possible
        if not self.update_applier.can_apply(extracted_artifact_path):
            self.icon_label.setText(self.tr("Signature verified. Update downloaded."))
            return

        self._ask_and_apply_verified_update(extracted_artifact_path)

    def _ask_and_apply_verified_update(self, prepared_path: Path) -> None:
        if not self.update_applier.can_apply(prepared_path):
            return
        dialog_texts = self.update_applier.get_apply_dialog_texts(prepared_path)
        selection = question_dialog(
            text=dialog_texts.text,
            title=dialog_texts.title,
            true_button=dialog_texts.true_button,
            false_button=dialog_texts.false_button,
        )
        if selection is True:
            self._apply_binary_replacement(prepared_path)
            return
        if selection is False:
            xdg_open_file(prepared_path.parent)

    def _apply_binary_replacement(self, prepared_path: Path) -> None:
        if not self.update_applier.can_apply(prepared_path):
            return
        replace_result = self.update_applier.apply(prepared_path)
        logger.info("Update applier result: %s", replace_result.message)

        if not replace_result.was_applied:
            Message(
                self.tr("Update verified. Could not install:\n{reason}").format(
                    reason=replace_result.message
                ),
                type=MessageType.Warning,
                parent=self,
            )
            return

        if replace_result.action == UpdateApplierAction.restart:
            self.icon_label.setText(
                self.tr("Update applied. Restarting {app_name}...").format(app_name=APP_NAME)
            )
            self.signal_restart_requested.emit(replace_result.launch_command or [])
            return

        if replace_result.action == UpdateApplierAction.close:
            self.icon_label.setText(
                self.tr("Installer started. Closing {app_name}...").format(app_name=APP_NAME)
            )
            self.signal_close_requested.emit()
            return

        self.icon_label.setText(self.tr("Update applied."))

    @staticmethod
    def move_and_overwrite(source: Path, destination: Path) -> Path:
        """Move and overwrite."""
        if destination.is_dir():
            destination = destination / source.name

        if destination.exists():
            destination.unlink()
        shutil.move(source, destination)
        return destination

    @staticmethod
    def get_download_folder() -> Path:
        """Get download folder."""
        return Path.home() / "Downloads"

    def extract_artifact(self, download_path: Path) -> Path:
        """Post-download action after successful verification."""
        if not self._is_appimage_tarball(download_path):
            return download_path

        try:
            extracted_files = self._extract_tarball(download_path, download_path.parent)
            extracted_appimage = self._select_appimage_file(extracted_files)
            if extracted_appimage and extracted_appimage.exists():
                return extracted_appimage
        except (tarfile.TarError, OSError, ValueError) as exc:
            logger.error("Failed to extract update archive %s: %s", download_path, exc)
            Message(self.tr("Failed to extract update archive."), type=MessageType.Error, parent=self)
        return download_path

    @staticmethod
    def _is_appimage_tarball(download_path: Path) -> bool:
        return download_path.name.lower().endswith("appimage.tar.gz")

    @staticmethod
    def _is_within_directory(base_dir: Path, target_path: Path) -> bool:
        base_dir_resolved = base_dir.resolve()
        target_path_resolved = target_path.resolve(strict=False)
        return base_dir_resolved == target_path_resolved or base_dir_resolved in target_path_resolved.parents

    @staticmethod
    def _select_appimage_file(paths: list[Path]) -> Path | None:
        appimage_paths = [path for path in paths if path.name.lower().endswith(".appimage")]
        if not appimage_paths:
            return None
        return max(appimage_paths, key=lambda path: path.stat().st_size)

    def _extract_tarball(self, archive_path: Path, destination: Path) -> list[Path]:
        destination.mkdir(parents=True, exist_ok=True)
        with tarfile.open(archive_path, "r:*") as tar:
            members = tar.getmembers()
            for member in members:
                member_path = destination / member.name
                if not self._is_within_directory(destination, member_path):
                    raise ValueError(f"Unsafe tar entry: {member.name}")
            tar.extractall(destination)
        return [(destination / member.name).resolve() for member in members if member.isfile()]

    def get_filtered_assets(self, assets: list[Asset]) -> list[Asset]:
        """Get filtered assets."""
        filtered_assets: list[Asset] = []

        system = platform.system()
        machine = platform.machine().lower()

        current_arch_aliases = ["arm64", "aarch64"] if "arm" in machine else ["x86_64", "amd64"]

        method_formats = {
            InstallMethod.appimage: (".appimage", ".appimage.tar.gz"),
            InstallMethod.windows_setup: ("setup.exe",),
            InstallMethod.windows_portable: ("portable.exe",),
            InstallMethod.mac_dmg: (".dmg",),
        }
        if self.installation.method == InstallMethod.unknown:
            methods_by_system = {
                "Linux": (InstallMethod.appimage,),
                "Windows": (InstallMethod.windows_setup, InstallMethod.windows_portable),
                "Darwin": (InstallMethod.mac_dmg,),
            }
            endings = tuple(
                ending for method in methods_by_system.get(system, ()) for ending in method_formats[method]
            )
        else:
            endings = method_formats.get(self.installation.method, ())

        for asset in assets:
            if system == "Windows" and not any(
                asset.name.endswith(ending) for ending in self.Win_Recognized_endings
            ):
                continue

            if system == "Linux" and not any(
                asset.name.endswith(ending) for ending in self.Linux_Recognized_endings
            ):
                continue

            if system == "Darwin":
                if not any(asset.name.endswith(ending) for ending in self.Mac_Recognized_endings):
                    continue

                lower_name = asset.name.lower()
                arch_tags = re.findall(r"(arm64|aarch64|x86_64|amd64)", lower_name)
                if (
                    arch_tags
                    and current_arch_aliases
                    and not any(tag in current_arch_aliases for tag in arch_tags)
                ):
                    continue

            if not self.key.get_tag_if_mine(asset.name):
                continue

            if not asset.name.lower().endswith(endings):
                continue
            filtered_assets.append(asset)

        return filtered_assets

    def _update_action(self) -> None:
        if self.installation.method in SOFTWARE_CENTER_METHODS:
            if not open_software_center():
                self.show_update_instructions()
        elif self.installation.managed or self.installation.method == InstallMethod.source:
            self.show_update_instructions()
        else:
            self.check()

    def show_update_instructions(self) -> None:
        PackageUpdateDialog(self.installation, self.is_new_version_available(), self).exec()

    def check(self) -> None:
        """Check."""

        self.check_state = CheckState.checking

        async def do() -> list[GitHubRelease]:
            """Do."""
            downloader = GitHubAssetDownloader(self.key.repository, proxies=self.proxies)
            if self.installation.method == InstallMethod.homebrew:
                release = downloader.get_latest_release(raise_errors=True)
                return [release] if release else []
            return downloader.get_releases(raise_errors=True)

        def on_success(releases: list[GitHubRelease] | None) -> None:
            """On success."""
            eligible = (
                [release for release in releases or [] if not release.prerelease]
                if self.installation.managed
                else releases or []
            )
            release = self.select_newest_eligible_release(
                releases=eligible,
                current_version=__version__,
                show_prerelease_updates=SHOW_PRERELEASE_UPDATES,
            )
            if (
                release
                and self.installation.method == InstallMethod.homebrew
                and fast_version(release.tag) < fast_version("2.5.0")
            ):
                release = None
            self.check_state = CheckState.checked
            self.upstream_version = release.tag if release else None
            self.assets = (
                self.get_filtered_assets(release.assets if release else [])
                if not self.installation.managed and self.installation.method != InstallMethod.source
                else []
            )
            self.refresh()
            self.signal_check_finished.emit()

        def on_error(packed_error_info: ExcInfo | None) -> None:
            """On error."""
            self.check_state = CheckState.error
            self.upstream_version = None
            self.assets = []
            self.refresh()
            self.signal_check_finished.emit()
            logger.error(f"error in fetching update info {packed_error_info}")

        self.loop_in_thread.run_task(
            do(),
            on_success=on_success,
            on_error=on_error,
            key=f"{id(self)}notificationbar",
            multiple_strategy=MultipleStrategy.CANCEL_OLD_TASK,
        )

    def check_and_make_visible(self) -> None:
        """Check and make visible."""
        self.check()
        self.setVisible(True)
