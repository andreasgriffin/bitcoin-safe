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

"""Capture the update bar and available instructions for each installation method."""

from pathlib import Path

import bdkpython as bdk
import pytest
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QApplication, QDialog
from pytestqt.qtbot import QtBot

from bitcoin_safe.config import UserConfig
from bitcoin_safe.gui.qt.package_update_dialog import PackageUpdateDialog
from bitcoin_safe.gui.qt.update_notification_bar import CheckState, UpdateNotificationBar
from bitcoin_safe.install_method import HOMEBREW_STABLE, Installation, InstallMethod
from bitcoin_safe.signature_manager import Asset
from bitcoin_safe.theme import ThemeMode
from tests.gui.qt.helpers import Shutter, main_window_context


def test_update_screenshots(qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(UserConfig, "config_dir", tmp_path)
    monkeypatch.setattr(UserConfig, "config_file", tmp_path / "config.conf")
    monkeypatch.setattr(UserConfig, "window_properties_config_file", tmp_path / "window.conf")
    monkeypatch.setattr(UpdateNotificationBar, "check", lambda self: None)
    config = UserConfig()
    config.network = bdk.Network.BITCOIN
    config.theme_mode = ThemeMode.LIGHT

    standalone_assets = {
        InstallMethod.unknown: "update.AppImage",
        InstallMethod.appimage: "update.AppImage",
        InstallMethod.windows_setup: "update-setup.exe",
        InstallMethod.windows_portable: "update-portable.exe",
        InstallMethod.mac_dmg: "update.dmg",
    }
    with main_window_context(config) as window:
        window.resize(1200, 800)
        bar = window.update_notification_bar
        for method in InstallMethod:
            formula = HOMEBREW_STABLE if method == InstallMethod.homebrew else None
            bar.installation = Installation(method, "test", formula)
            bar.upstream_version = "99.0.0"
            asset = standalone_assets.get(method)
            bar.assets = (
                [Asset(tag="99.0.0", name=asset, url=f"https://example.invalid/{asset}")] if asset else []
            )
            bar.check_state = CheckState.checked
            bar.refresh()
            bar.show()
            qtbot.waitUntil(lambda: bar.isVisible(), timeout=5000)
            shutter = Shutter(qtbot, name=f"update_light_full-window-{method.value}")
            shutter.save(window, delay=0)

            if bar.installation.managed or method == InstallMethod.source:
                captured: list[bool] = []

                def capture_instructions(
                    method: InstallMethod = method, captured: list[bool] = captured
                ) -> None:
                    dialog = QApplication.activeModalWidget()
                    if isinstance(dialog, PackageUpdateDialog):
                        Shutter(qtbot, name=f"update_light_dialog-{method.value}").save(dialog, delay=0)
                        captured.append(True)
                    if isinstance(dialog, QDialog):
                        dialog.reject()

                QTimer.singleShot(0, capture_instructions)
                button = bar.other_button if not bar.other_button.isHidden() else bar.optionalButton
                qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
                assert captured, f"No update dialog for {method.value}"
