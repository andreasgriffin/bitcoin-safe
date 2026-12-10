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

"""User-directed package update instructions; never executes an update."""

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QLabel, QPushButton, QVBoxLayout, QWidget

from bitcoin_safe.app_metadata import APP_METADATA
from bitcoin_safe.install_method import InstallMethod


class PackageUpdateDialog(QDialog):
    def __init__(self, method: InstallMethod, newer: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Manage updates"))
        layout = QVBoxLayout(self)
        instructions = {
            InstallMethod.homebrew: (
                self.tr(
                    "Update Bitcoin-Safe via Homebrew. If you use a graphical Homebrew manager, update the bitcoin-safe formula there. Otherwise use the command below."
                ),
                "brew update\nbrew upgrade andreasgriffin/bitcoin-safe/bitcoin-safe",
            ),
            InstallMethod.flatpak: (
                self.tr(
                    "Open your Software Center and update Bitcoin-Safe. Choose the installed Flatpak source. If installed from a bundle without an update source, use the original source."
                ),
                f"flatpak update {APP_METADATA.flatpak_app_id}",
            ),
            InstallMethod.deb: (
                self.tr(
                    "Open your Software Center or Software Updater and update Bitcoin-Safe. Choose the installed Debian package. If it is not listed, your APT source may be unavailable or you may have installed a standalone .deb; obtain a newer verified .deb from the original source."
                ),
                "sudo apt update\nsudo apt install --only-upgrade bitcoin-safe",
            ),
            InstallMethod.winget: (
                self.tr(
                    "Update Bitcoin-Safe via Windows Package Manager (WinGet). If you use a graphical WinGet manager, update Bitcoin-Safe there. Otherwise use the command below."
                ),
                "winget upgrade --id org.bitcoin_safe.BitcoinSafe --exact --source winget",
            ),
            InstallMethod.scoop: (
                self.tr(
                    "Update Bitcoin-Safe via Scoop. If you use a graphical Scoop manager, update Bitcoin-Safe there. Otherwise use the command below."
                ),
                "scoop update bitcoin-safe",
            ),
            InstallMethod.chocolatey: (
                self.tr(
                    "Update Bitcoin-Safe via Chocolatey. Open Chocolatey GUI if installed and choose Upgrade. Otherwise use the command below in an administrator terminal if required."
                ),
                "choco upgrade bitcoin-safe",
            ),
        }
        description, command = instructions.get(
            method, (self.tr("Update Bitcoin-Safe using the same method you used to install it."), "")
        )
        if method == InstallMethod.deb:
            description += "\n\n" + self.tr(
                "The command requires a configured repository offering a newer version."
            )
        description += "\n\n" + self.tr("Close Bitcoin-Safe before applying updates.")
        if newer and method in instructions:
            description += "\n\n" + self.tr("If the update is not listed yet, check again later.")
        label = QLabel(description, self)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        layout.addWidget(label)
        if command:
            disclosure = QPushButton(self.tr("Update using the command line"), self)
            disclosure.setCheckable(True)
            layout.addWidget(disclosure)
            details = QWidget(self)
            details_layout = QVBoxLayout(details)
            command_label = QLabel(command, details)
            command_label.setTextFormat(Qt.TextFormat.PlainText)
            command_label.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard
            )
            details_layout.addWidget(command_label)
            copy = QPushButton(self.tr("Copy command"), details)
            copy.clicked.connect(lambda: self._copy_command(command, copy))
            details_layout.addWidget(copy)
            details.hide()
            disclosure.toggled.connect(details.setVisible)
            layout.addWidget(details)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent=self)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _copy_command(self, command: str, button: QPushButton) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(command)
            button.setText(self.tr("Command copied"))


def open_software_center() -> bool:
    return QDesktopServices.openUrl(QUrl(f"appstream:{APP_METADATA.flatpak_app_id}"))
