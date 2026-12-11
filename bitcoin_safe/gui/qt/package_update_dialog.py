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

"""User-directed package update instructions; never executes an update.

To preview update messages in VS Code:
1. Temporarily lower `__version__` in `bitcoin_safe/__init__.py` (e.g. `0.0.1`).
2. Break at `logger.debug` in `UpdateNotificationBar.__init__`. In the Debug Console:
   `self.update_applier.installation = self.installation = type(self.installation)(InstallMethod.deb, "debug")`
   Replace `deb` with another `InstallMethod` to preview its update flow. For the
   Homebrew command, pass its formula as the third argument to the constructor.
3. Continue, then use Tools > Check for update and click Other method or Update
   instructions. The release check needs network access. Restore the version afterward.

An `apt` file in the project directory will not change detection: the marker value
is `deb`, and Linux only reads it from an APPDIR containing the running executable.
"""

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QLabel, QPushButton, QVBoxLayout, QWidget

from bitcoin_safe.app_metadata import APP_METADATA
from bitcoin_safe.constants import APP_NAME
from bitcoin_safe.install_method import HOMEBREW_FORMULAS, Installation, InstallMethod


class PackageUpdateDialog(QDialog):
    def __init__(
        self, installation: Installation, newer: bool = False, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        method = installation.method
        self.setWindowTitle(self.tr("Manage updates"))
        layout = QVBoxLayout(self)
        instructions = {
            InstallMethod.homebrew: (
                self.tr("Update the installed formula in your Homebrew manager, or use the command below."),
                f"brew update\nbrew upgrade {installation.package_id}"
                if installation.package_id in HOMEBREW_FORMULAS
                else "",
            ),
            InstallMethod.flatpak: (
                self.tr(
                    "In Software Center, update the installed Flatpak. For a local bundle, use its original source."
                ),
                f"flatpak update {APP_METADATA.flatpak_app_id}",
            ),
            InstallMethod.deb: (
                self.tr(
                    "In Software Center, update the installed Debian package. If missing, get a verified .deb from its original source."
                ),
                "sudo apt update\nsudo apt install --only-upgrade bitcoin-safe",
            ),
            InstallMethod.winget: (
                self.tr("Update in your WinGet app, or use the command below."),
                "winget upgrade --id org.bitcoin_safe.BitcoinSafe --exact --source winget",
            ),
            InstallMethod.scoop: (
                self.tr("Update in your Scoop app, or use the command below."),
                "scoop update bitcoin-safe",
            ),
            InstallMethod.chocolatey: (
                self.tr("Use Chocolatey GUI, or the command below in an administrator terminal if required."),
                "choco upgrade bitcoin-safe",
            ),
        }
        description, command = instructions.get(
            method,
            (
                self.tr("Update {app_name} using its original installation method.").format(
                    app_name=APP_NAME
                ),
                "",
            ),
        )
        if method == InstallMethod.homebrew and not command:
            description = self.tr("Update the installed formula in your Homebrew manager.")
        if method == InstallMethod.deb:
            description += "\n\n" + self.tr("The command requires a configured repository with an update.")
        description += "\n\n" + self.tr("Close {app_name} before updating.").format(app_name=APP_NAME)
        if newer and method in instructions:
            description += "\n\n" + self.tr("If the update is not listed yet, check again later.")
        label = QLabel(description, self)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        layout.addWidget(label)
        if command:
            disclosure = QPushButton(self.tr("Command line"), self)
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
