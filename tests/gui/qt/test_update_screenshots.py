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

"""Capture update screens for visual review without network or package managers."""

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from bitcoin_safe_lib.gui.qt.util import question_dialog
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QApplication, QDialog, QPushButton, QWidget
from pytestqt.qtbot import QtBot

from bitcoin_safe.gui.qt.about_tab import AboutTab, UpdateStatus
from bitcoin_safe.gui.qt.package_update_dialog import PackageUpdateDialog
from bitcoin_safe.gui.qt.update_notification_bar import CheckState, UpdateNotificationBar
from bitcoin_safe.install_method import HOMEBREW_STABLE, Installation, InstallMethod
from bitcoin_safe.signals import SignalsMin
from bitcoin_safe.signature_manager import Asset
from bitcoin_safe.update_applier import UpdateApplier, UpdateApplierAction, UpdateApplierResult
from tests.gui.qt.helpers import Shutter


@pytest.fixture(params=["light", "dark"])
def update_theme(qapp: QApplication, request: pytest.FixtureRequest) -> Iterator[str]:
    original = QPalette(qapp.palette())
    palette = QPalette(original)
    if request.param == "dark":
        for role, color in (
            (QPalette.ColorRole.Window, "#202020"),
            (QPalette.ColorRole.WindowText, "#f5f5f5"),
            (QPalette.ColorRole.Base, "#181818"),
            (QPalette.ColorRole.Text, "#f5f5f5"),
            (QPalette.ColorRole.Button, "#303030"),
            (QPalette.ColorRole.ButtonText, "#f5f5f5"),
        ):
            palette.setColor(role, QColor(color))
    qapp.setPalette(palette)
    yield request.param
    qapp.setPalette(original)


def save_update_screenshot(widget: QWidget, qtbot: QtBot, theme: str, name: str) -> None:
    shutter = Shutter(qtbot, name=f"update_{theme}_{name}")
    shutter.save(widget, delay=0)


@pytest.mark.parametrize(
    "method",
    [
        InstallMethod.homebrew,
        InstallMethod.flatpak,
        InstallMethod.deb,
        InstallMethod.winget,
        InstallMethod.scoop,
        InstallMethod.chocolatey,
        InstallMethod.unknown,
    ],
)
@pytest.mark.parametrize("newer", [False, True], ids=["check", "new-release"])
def test_package_update_dialog_screenshots(
    qtbot: QtBot, update_theme: str, method: InstallMethod, newer: bool
) -> None:
    formula = HOMEBREW_STABLE if method == InstallMethod.homebrew else None
    dialog = PackageUpdateDialog(Installation(method, "test", formula), newer=newer)
    qtbot.addWidget(dialog)
    dialog.show()
    name = f"dialog-{method.value}-{'new-release' if newer else 'check'}"
    save_update_screenshot(dialog, qtbot, update_theme, name)

    disclosure = next(
        (button for button in dialog.findChildren(QPushButton) if button.text() == "Command line"), None
    )
    if disclosure:
        disclosure.click()
        dialog.adjustSize()
        save_update_screenshot(dialog, qtbot, update_theme, f"{name}-command")
        copy = next(button for button in dialog.findChildren(QPushButton) if button.text() == "Copy command")
        copy.click()
        save_update_screenshot(dialog, qtbot, update_theme, f"{name}-copied")


@pytest.mark.parametrize(
    ("method", "newer"),
    [
        (InstallMethod.homebrew, False),
        (InstallMethod.homebrew, True),
        (InstallMethod.flatpak, False),
        (InstallMethod.flatpak, True),
        (InstallMethod.deb, False),
        (InstallMethod.deb, True),
        (InstallMethod.winget, False),
        (InstallMethod.winget, True),
        (InstallMethod.scoop, False),
        (InstallMethod.scoop, True),
        (InstallMethod.chocolatey, False),
        (InstallMethod.chocolatey, True),
        (InstallMethod.unknown, False),
        (InstallMethod.unknown, True),
    ],
)
def test_update_bar_screenshots(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, update_theme: str, method: InstallMethod, newer: bool
) -> None:
    applier = UpdateApplier(system="Linux", env={})
    applier.installation = Installation(method, "test")
    monkeypatch.setattr("bitcoin_safe.gui.qt.update_notification_bar.UpdateApplier", lambda: applier)
    bar = UpdateNotificationBar(SignalsMin(), None, proxies=None)
    qtbot.addWidget(bar)
    bar.upstream_version = "99.0.0" if newer else None
    if method == InstallMethod.unknown and newer:
        bar.assets = [Asset(tag="99.0.0", name="update.AppImage", url="https://example.com/update")]
    bar.check_state = CheckState.checked
    bar.refresh()
    bar.show()
    save_update_screenshot(
        bar, qtbot, update_theme, f"bar-{method.value}-{'new-release' if newer else 'check'}"
    )


@pytest.mark.parametrize(
    ("system", "artifact"),
    [("Linux", "update.AppImage"), ("Windows", "update-setup.exe"), ("Darwin", "update.dmg")],
)
def test_verified_update_prompt_screenshots(
    qtbot: QtBot, update_theme: str, system: str, artifact: str
) -> None:
    texts = UpdateApplier(system=system, env={}).get_apply_dialog_texts(Path(artifact))

    # These are the same native prompts used by the verified-download flow.
    def capture_and_close() -> None:
        modal = QApplication.activeModalWidget()
        assert isinstance(modal, QDialog)
        save_update_screenshot(modal, qtbot, update_theme, f"verified-{artifact}")
        modal.reject()

    QTimer.singleShot(0, capture_and_close)
    question_dialog(
        text=texts.text, title=texts.title, true_button=texts.true_button, false_button=texts.false_button
    )


@pytest.mark.parametrize("newer", [False, True])
def test_about_update_screenshots(qtbot: QtBot, update_theme: str, newer: bool) -> None:
    dialog = QDialog()
    tab = AboutTab(dialog)
    qtbot.addWidget(tab)
    tab.set_update_status(UpdateStatus(True, newer, "2.5.1" if newer else None, manage_updates=True))
    tab.show()
    save_update_screenshot(tab, qtbot, update_theme, f"about-{'new-release' if newer else 'manage'}")


@pytest.mark.parametrize("state", ["check", "older-release", "new-release"])
def test_standalone_update_bar_screenshots(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, update_theme: str, state: str
) -> None:
    applier = UpdateApplier(system="Linux", env={})
    applier.installation = Installation(InstallMethod.appimage, "test")
    monkeypatch.setattr("bitcoin_safe.gui.qt.update_notification_bar.UpdateApplier", lambda: applier)
    bar = UpdateNotificationBar(SignalsMin(), None, proxies=None)
    qtbot.addWidget(bar)
    if state != "check":
        tag = "99.0.0" if state == "new-release" else "0.0.1"
        bar.upstream_version = tag
        bar.assets = [Asset(tag=tag, name="update.AppImage", url="https://example.invalid/update.AppImage")]
    bar.refresh()
    bar.show()
    save_update_screenshot(bar, qtbot, update_theme, f"bar-appimage-{state}")


@pytest.mark.parametrize(
    "failure", ["missing-file", "missing-signature", "bad-signature", "bad-archive", "apply-failed"]
)
def test_update_error_screenshots(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, update_theme: str, tmp_path: Path, failure: str
) -> None:
    applier = UpdateApplier(system="Linux", env={})
    applier.installation = Installation(InstallMethod.appimage, "test")
    monkeypatch.setattr("bitcoin_safe.gui.qt.update_notification_bar.UpdateApplier", lambda: applier)
    bar = UpdateNotificationBar(SignalsMin(), None, proxies=None)
    qtbot.addWidget(bar)
    bar.show()
    artifact = tmp_path / "update.AppImage"
    if failure != "missing-file":
        artifact.touch()
    monkeypatch.setattr(
        bar.verifyer,
        "get_signature_from_web",
        lambda path: None if failure == "missing-signature" else tmp_path / "signature",
    )
    monkeypatch.setattr(bar.verifyer, "verify_signature", lambda *args, **kwargs: False)
    monkeypatch.setattr(applier, "can_apply", lambda path: True)
    monkeypatch.setattr(
        applier,
        "apply",
        lambda path: UpdateApplierResult(False, UpdateApplierAction.none, "Update could not be applied."),
    )
    captured: list[str] = []

    def capture_and_close() -> None:
        modal = QApplication.activeModalWidget()
        if isinstance(modal, QDialog):
            save_update_screenshot(modal, qtbot, update_theme, f"error-{failure}")
            captured.append(modal.windowTitle())
            modal.reject()

    QTimer.singleShot(0, capture_and_close)
    if failure == "apply-failed":
        bar._apply_binary_replacement(artifact)
    elif failure == "bad-archive":
        archive = tmp_path / "update.AppImage.tar.gz"
        archive.touch()
        bar.extract_artifact(archive)
    else:
        bar._verify_and_apply_update(SimpleNamespace(filename=artifact))
    assert captured


@pytest.mark.parametrize("result", ["downloaded", "restart", "installer", "applied"])
def test_update_success_screenshots(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, update_theme: str, tmp_path: Path, result: str
) -> None:
    applier = UpdateApplier(system="Linux", env={})
    applier.installation = Installation(InstallMethod.appimage, "test")
    monkeypatch.setattr("bitcoin_safe.gui.qt.update_notification_bar.UpdateApplier", lambda: applier)
    bar = UpdateNotificationBar(SignalsMin(), None, proxies=None)
    qtbot.addWidget(bar)
    bar.show()
    artifact = tmp_path / "update.AppImage"
    artifact.touch()
    if result == "downloaded":
        signature = tmp_path / "signature"
        signature.touch()
        monkeypatch.setattr(bar.verifyer, "get_signature_from_web", lambda path: signature)
        monkeypatch.setattr(bar.verifyer, "verify_signature", lambda *args, **kwargs: True)
        monkeypatch.setattr(bar, "get_download_folder", lambda: tmp_path)
        monkeypatch.setattr(bar, "move_and_overwrite", lambda source, destination: source)
        monkeypatch.setattr(applier, "can_apply", lambda path: False)
        bar._verify_and_apply_update(SimpleNamespace(filename=artifact))
    else:
        action = {
            "restart": UpdateApplierAction.restart,
            "installer": UpdateApplierAction.close,
            "applied": UpdateApplierAction.none,
        }[result]
        monkeypatch.setattr(applier, "can_apply", lambda path: True)
        monkeypatch.setattr(applier, "apply", lambda path: UpdateApplierResult(True, action, "Applied"))
        bar._apply_binary_replacement(artifact)
    save_update_screenshot(bar, qtbot, update_theme, f"success-{result}")


@pytest.mark.parametrize(
    ("method", "newer"),
    [
        (InstallMethod.homebrew, True),
        (InstallMethod.flatpak, True),
        (InstallMethod.deb, True),
        (InstallMethod.winget, True),
        (InstallMethod.scoop, True),
        (InstallMethod.chocolatey, True),
        (InstallMethod.homebrew, False),
        (InstallMethod.unknown, True),
        (InstallMethod.source, True),
        (InstallMethod.appimage, True),
        (InstallMethod.windows_setup, True),
        (InstallMethod.windows_portable, True),
        (InstallMethod.mac_dmg, True),
    ],
    ids=[
        "homebrew-release",
        "flatpak-release",
        "deb-release",
        "winget-release",
        "scoop-release",
        "chocolatey-release",
        "manage-updates",
        "unknown-release",
        "source-release",
        "appimage-release",
        "windows-setup-release",
        "windows-portable-release",
        "mac-dmg-release",
    ],
)
def test_full_window_update_screenshots(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    update_theme: str,
    method: InstallMethod,
    newer: bool,
) -> None:
    import bdkpython as bdk

    from bitcoin_safe.config import UserConfig
    from bitcoin_safe.fx import FX
    from bitcoin_safe.mempool_manager import MempoolManager
    from bitcoin_safe.theme import ThemeMode
    from tests.gui.qt.helpers import main_window_context

    # Prevent background checks and isolate all configuration from the real app.
    monkeypatch.setattr(UserConfig, "config_dir", tmp_path)
    monkeypatch.setattr(UserConfig, "config_file", tmp_path / "config.conf")
    monkeypatch.setattr(UserConfig, "window_properties_config_file", tmp_path / "window.conf")
    monkeypatch.setattr(UpdateNotificationBar, "check", lambda self: None)
    monkeypatch.setattr(FX, "update", lambda self: None)
    monkeypatch.setattr(MempoolManager, "set_data_from_mempoolspace", lambda self, force=False: None)
    config = UserConfig()
    config.network = bdk.Network.BITCOIN
    config.theme_mode = ThemeMode.DARK if update_theme == "dark" else ThemeMode.LIGHT

    with main_window_context(config) as window:
        window.resize(1200, 800)
        bar = window.update_notification_bar
        formula = HOMEBREW_STABLE if method == InstallMethod.homebrew else None
        bar.installation = Installation(method, "test", formula)
        bar.upstream_version = "99.0.0" if newer else None
        standalone_assets = {
            InstallMethod.unknown: "update.AppImage",
            InstallMethod.appimage: "update.AppImage",
            InstallMethod.windows_setup: "update-setup.exe",
            InstallMethod.windows_portable: "update-portable.exe",
            InstallMethod.mac_dmg: "update.dmg",
        }
        if method in standalone_assets:
            name = standalone_assets[method]
            bar.assets = [Asset(tag="99.0.0", name=name, url=f"https://example.invalid/{name}")]
        bar.check_state = CheckState.checked
        bar.refresh()
        bar.show()
        qtbot.waitUntil(lambda: bar.isVisible(), timeout=5000)
        shutter = Shutter(
            qtbot, name=f"update_{update_theme}_full-window-{method.value}-{'release' if newer else 'manage'}"
        )
        shutter.save(window, delay=0)

        if bar.installation.managed or method == InstallMethod.source:
            captured: list[bool] = []

            def capture_instructions() -> None:
                dialog = QApplication.activeModalWidget()
                if isinstance(dialog, QDialog):
                    try:
                        if isinstance(dialog, PackageUpdateDialog):
                            Shutter(
                                qtbot,
                                name=f"update_{update_theme}_full-window-{method.value}-{'release' if newer else 'manage'}-instructions",
                            ).save(dialog, delay=0)
                            captured.append(True)
                    finally:
                        dialog.reject()

            QTimer.singleShot(0, capture_instructions)
            button = bar.other_button if not bar.other_button.isHidden() else bar.optionalButton
            qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
            assert captured


@pytest.mark.parametrize("method", [InstallMethod.appimage, InstallMethod.homebrew, InstallMethod.unknown])
def test_failed_check_bar_screenshots(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, update_theme: str, method: InstallMethod
) -> None:
    applier = UpdateApplier(system="Linux", env={})
    applier.installation = Installation(method, "test")
    monkeypatch.setattr("bitcoin_safe.gui.qt.update_notification_bar.UpdateApplier", lambda: applier)
    bar = UpdateNotificationBar(SignalsMin(), None, proxies=None)
    qtbot.addWidget(bar)
    bar.check_state = CheckState.error
    bar.refresh()
    bar.show()
    save_update_screenshot(bar, qtbot, update_theme, f"bar-{method.value}-check-error")


def test_no_compatible_update_screenshot(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, update_theme: str
) -> None:
    applier = UpdateApplier(system="Linux", env={})
    applier.installation = Installation(InstallMethod.appimage, "test")
    monkeypatch.setattr("bitcoin_safe.gui.qt.update_notification_bar.UpdateApplier", lambda: applier)
    bar = UpdateNotificationBar(SignalsMin(), None, proxies=None)
    qtbot.addWidget(bar)
    bar.upstream_version = "99.0.0"
    bar.check_state = CheckState.checked
    bar.refresh()
    bar.show()
    save_update_screenshot(bar, qtbot, update_theme, "bar-appimage-no-compatible-update")
