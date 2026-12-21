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
3. Continue, then use Tools > Check for update and click Update instructions.
   The release check needs network access. Restore the version afterward.

An `apt` file in the project directory will not change detection: the marker value
is `deb`, and Linux only reads it from an APPDIR containing the running executable.
"""

from functools import partial

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QDesktopServices, QFontDatabase
from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFrame,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from bitcoin_safe.app_metadata import APP_METADATA
from bitcoin_safe.apt_repository import APT_REPOSITORY_URL, has_bitcoin_safe_apt_repository
from bitcoin_safe.constants import APP_NAME
from bitcoin_safe.gui.qt.util import do_copy, svg_tools
from bitcoin_safe.gui.qt.website import website_url
from bitcoin_safe.install_method import (
    HOMEBREW_FORMULAS,
    HOMEBREW_STABLE,
    Installation,
    InstallMethod,
)


class PackageUpdateDialog(QDialog):
    def __init__(self, installation: Installation, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        method = installation.method
        self.setWindowTitle(self.tr("Manage updates"))
        layout = QVBoxLayout(self)
        commands = {
            InstallMethod.homebrew: f"brew update\nbrew upgrade {installation.package_id}"
            if installation.package_id in HOMEBREW_FORMULAS
            else "",
            InstallMethod.flatpak: f"flatpak update {APP_METADATA.flatpak_app_id}",
            InstallMethod.deb: "sudo apt update\nsudo apt install --only-upgrade bitcoin-safe",
            InstallMethod.winget: "winget upgrade --id org.bitcoin_safe.BitcoinSafe --exact --source winget",
            InstallMethod.scoop: "scoop update bitcoin-safe",
            InstallMethod.chocolatey: "choco upgrade bitcoin-safe",
        }
        command = commands.get(method, "")
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent=self)
        alternatives: list[tuple[str, str, str]] = []
        if method == InstallMethod.homebrew and not command:
            alternatives = [("", self.tr("Copy"), f"brew update\nbrew upgrade {HOMEBREW_STABLE}")]
            explanation = QLabel(
                self.tr(
                    "The installed Homebrew package could not be identified. "
                    "Check the package name if you installed a different version."
                ),
                self,
            )
            explanation.setWordWrap(True)
            layout.addWidget(explanation)
        elif method == InstallMethod.deb and has_bitcoin_safe_apt_repository() is not True:
            setup = (
                f"curl -fsSL {APT_REPOSITORY_URL}/bitcoin-safe-archive-keyring.gpg | "
                "sudo tee /usr/share/keyrings/bitcoin-safe-archive-keyring.gpg > /dev/null\n"
                f'echo "deb [signed-by=/usr/share/keyrings/bitcoin-safe-archive-keyring.gpg] {APT_REPOSITORY_URL} stable main" '
                "| sudo tee /etc/apt/sources.list.d/bitcoin-safe.list"
            )
            alternatives = [
                (
                    self.tr("If the {app_name} APT repository is not configured, set it up first:").format(
                        app_name=APP_NAME
                    ),
                    self.tr("Copy setup commands"),
                    setup,
                ),
                (
                    self.tr("Then update {app_name}:").format(app_name=APP_NAME),
                    self.tr("Copy update commands"),
                    command,
                ),
            ]
        elif command:
            alternatives = [("", self.tr("Copy"), command)]

        if alternatives:
            layout.addWidget(
                QLabel(
                    self.tr("Copy the command, close {app_name}, then run it in a terminal:").format(
                        app_name=APP_NAME
                    ),
                    self,
                )
            )
        for heading, copy_text, update_command in alternatives:
            if heading:
                layout.addWidget(QLabel(heading, self))
            command_label = QLabel(update_command, self)
            command_label.setWordWrap(True)
            command_label.setMaximumWidth(720)
            command_label.setTextFormat(Qt.TextFormat.PlainText)
            command_label.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard
            )
            command_label.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
            command_label.setFrameShape(QFrame.Shape.StyledPanel)
            command_label.setMargin(10)
            layout.addWidget(command_label)
            copy = QPushButton(copy_text, self)
            buttons.addButton(copy, QDialogButtonBox.ButtonRole.ActionRole)
            copy.setIcon(svg_tools.get_QIcon("bi--copy.svg"))
            copy.clicked.connect(partial(do_copy, update_command, None, self))
        if method in {InstallMethod.deb, InstallMethod.flatpak}:
            message = (
                self.tr(
                    "APT needs a configured repository for updates. You can also download a newer .deb package."
                )
                if method == InstallMethod.deb
                else self.tr(
                    "If you installed a standalone Flatpak bundle without an update source, "
                    "see the download page for a newer bundle."
                )
            )
            note = QLabel(message, self)
            note.setWordWrap(True)
            layout.addWidget(note)
            url = website_url(f"{APP_METADATA.homepage}/download/")
            link = QLabel(f'<a href="{url}">{self.tr("Download page")}</a>', self)
            link.setOpenExternalLinks(True)
            layout.addWidget(link)
        elif method == InstallMethod.chocolatey:
            layout.addWidget(QLabel(self.tr("Chocolatey may require an administrator terminal."), self))
        elif not alternatives:
            layout.addWidget(QLabel(self.tr("Update using your original installation method."), self))
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


def open_software_center() -> bool:
    return QDesktopServices.openUrl(QUrl(f"appstream:{APP_METADATA.flatpak_app_id}"))
