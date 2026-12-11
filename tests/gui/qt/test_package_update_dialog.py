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


def test_homebrew_unknown_formula_has_no_guessed_command(qtbot: QtBot) -> None:
    dialog = PackageUpdateDialog(Installation(InstallMethod.homebrew, "test", "untrusted/formula"))
    qtbot.addWidget(dialog)
    assert not any(button.text() == "Copy" for button in dialog.findChildren(QPushButton))
