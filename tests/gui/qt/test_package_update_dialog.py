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

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton
from pytestqt.qtbot import QtBot

from bitcoin_safe.gui.qt.package_update_dialog import PackageUpdateDialog, open_software_center
from bitcoin_safe.install_method import HOMEBREW_MAIN, HOMEBREW_STABLE, Installation, InstallMethod


@pytest.mark.parametrize(
    ("method", "command"),
    [
        (InstallMethod.homebrew, "brew update\nbrew upgrade andreasgriffin/bitcoin-safe/bitcoin-safe"),
        (InstallMethod.flatpak, "flatpak update org.bitcoin_safe.BitcoinSafe"),
        (InstallMethod.deb, "sudo apt update\nsudo apt install --only-upgrade bitcoin-safe"),
        (InstallMethod.winget, "winget upgrade --id org.bitcoin_safe.BitcoinSafe --exact --source winget"),
        (InstallMethod.scoop, "scoop update bitcoin-safe"),
        (InstallMethod.chocolatey, "choco upgrade bitcoin-safe"),
    ],
)
def test_copy_command_only_on_request(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, method: InstallMethod, command: str
) -> None:
    messages = []
    monkeypatch.setattr(
        "bitcoin_safe.gui.qt.util.show_tooltip_after_delay",
        lambda message, parent=None: messages.append(message),
    )
    monkeypatch.setattr(
        "bitcoin_safe.gui.qt.package_update_dialog.has_bitcoin_safe_apt_repository", lambda: True
    )
    formula = HOMEBREW_STABLE if method == InstallMethod.homebrew else None
    dialog = PackageUpdateDialog(Installation(method, "test", formula))
    qtbot.addWidget(dialog)
    dialog.show()
    buttons = dialog.findChildren(QPushButton)
    label = next(label for label in dialog.findChildren(QLabel) if label.text() == command)
    copy = next(button for button in buttons if button.text() == "Copy")
    assert label.isVisible()
    assert copy.isVisible()
    assert not copy.icon().isNull()
    qtbot.mouseClick(copy, Qt.MouseButton.LeftButton)
    assert QApplication.clipboard().text() == command
    assert copy.text() == "Copy"
    assert messages == ["Text copied to Clipboard"]


def test_software_center_uses_appstream_uri(monkeypatch: pytest.MonkeyPatch) -> None:
    captured = []
    monkeypatch.setattr(
        "bitcoin_safe.gui.qt.package_update_dialog.QDesktopServices.openUrl",
        lambda url: captured.append(url.toString()) or True,
    )
    assert open_software_center()
    assert captured == ["appstream:org.bitcoin_safe.BitcoinSafe"]


def test_about_managed_status_stays_actionable(qtbot: QtBot) -> None:
    from PyQt6.QtWidgets import QDialog

    from bitcoin_safe.gui.qt.about_tab import AboutTab, UpdateStatus

    tab = AboutTab(QDialog())
    qtbot.addWidget(tab)
    tab.set_update_status(
        UpdateStatus(is_checked=True, has_update=False, latest_version=None, manage_updates=True)
    )
    assert not tab._update_button.isHidden()
    assert tab._update_button.text() == "Manage updates"
    assert tab._version_status_label.isHidden()
    tab.set_update_status(
        UpdateStatus(is_checked=True, has_update=True, latest_version="2.5.1", manage_updates=True)
    )
    assert tab._update_button.text() == "New release available"


@pytest.mark.parametrize("formula", [HOMEBREW_STABLE, HOMEBREW_MAIN])
def test_homebrew_formula_command(qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, formula: str) -> None:
    monkeypatch.setattr("bitcoin_safe.gui.qt.util.show_tooltip_after_delay", lambda *args, **kwargs: None)
    dialog = PackageUpdateDialog(Installation(InstallMethod.homebrew, "test", formula))
    qtbot.addWidget(dialog)
    copy = next(button for button in dialog.findChildren(QPushButton) if button.text() == "Copy")
    copy.click()
    assert QApplication.clipboard().text() == f"brew update\nbrew upgrade {formula}"


@pytest.mark.parametrize("formula", [None, "untrusted/formula"])
def test_homebrew_unknown_formula_offers_stable_command(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, formula: str | None
) -> None:
    monkeypatch.setattr("bitcoin_safe.gui.qt.util.show_tooltip_after_delay", lambda *args, **kwargs: None)
    dialog = PackageUpdateDialog(Installation(InstallMethod.homebrew, "test", formula))
    qtbot.addWidget(dialog)
    labels = [label.text() for label in dialog.findChildren(QLabel)]
    button = next(button for button in dialog.findChildren(QPushButton) if button.text() == "Copy")
    button.click()
    assert QApplication.clipboard().text() == f"brew update\nbrew upgrade {HOMEBREW_STABLE}"
    assert not any("untrusted/formula" in label for label in labels)
    assert not any(HOMEBREW_MAIN in label for label in labels)


@pytest.mark.parametrize("configured", [False, None])
def test_deb_without_confirmed_repository_shows_setup_and_update(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, configured: bool | None
) -> None:
    monkeypatch.setattr(
        "bitcoin_safe.gui.qt.package_update_dialog.has_bitcoin_safe_apt_repository", lambda: configured
    )
    monkeypatch.setattr("bitcoin_safe.gui.qt.util.show_tooltip_after_delay", lambda *args, **kwargs: None)
    dialog = PackageUpdateDialog(Installation(InstallMethod.deb, "test"))
    qtbot.addWidget(dialog)
    setup = next(
        button for button in dialog.findChildren(QPushButton) if button.text() == "Copy setup commands"
    )
    setup.click()
    assert QApplication.clipboard().text() == (
        "curl -fsSL https://bitcoin-safe.org/apt/bitcoin-safe-archive-keyring.gpg | "
        "sudo tee /usr/share/keyrings/bitcoin-safe-archive-keyring.gpg > /dev/null\n"
        'echo "deb [signed-by=/usr/share/keyrings/bitcoin-safe-archive-keyring.gpg] https://bitcoin-safe.org/apt stable main" '
        "| sudo tee /etc/apt/sources.list.d/bitcoin-safe.list"
    )
    update = next(
        button for button in dialog.findChildren(QPushButton) if button.text() == "Copy update commands"
    )
    update.click()
    assert QApplication.clipboard().text() == "sudo apt update\nsudo apt install --only-upgrade bitcoin-safe"


@pytest.mark.parametrize("method", [InstallMethod.deb, InstallMethod.flatpak])
def test_linux_instructions_link_to_download_page(qtbot: QtBot, method: InstallMethod) -> None:
    dialog = PackageUpdateDialog(Installation(method, "test"))
    qtbot.addWidget(dialog)
    assert any(
        "/download/" in label.text() and label.openExternalLinks() for label in dialog.findChildren(QLabel)
    )
