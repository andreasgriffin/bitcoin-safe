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

from __future__ import annotations

from PyQt6.QtCore import QEvent, QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import QPushButton, QStyle, QVBoxLayout, QWidget

from bitcoin_safe.gui.qt.util import set_translucent, should_process_theme_change, svg_tools


class SidebarHelpLinks(QWidget):
    consulting_clicked = pyqtSignal()
    community_clicked = pyqtSignal()
    donate_clicked = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        # A line edit reserves a margin on both sides of its leading action.
        # Split that space between the inset and icon so both columns line up.
        style = self.style()
        assert style is not None
        margin = style.pixelMetric(QStyle.PixelMetric.PM_LineEditIconMargin)
        icon_size = style.pixelMetric(QStyle.PixelMetric.PM_LineEditIconSize)
        inset = margin + margin // 2
        layout.setContentsMargins(inset, 0, 0, 0)
        button_icon_size = icon_size + 2 * margin - inset

        self.consulting_button = QPushButton(self)
        self.community_button = QPushButton(self)
        self.donate_button = QPushButton(self)
        for button in (self.consulting_button, self.community_button, self.donate_button):
            button.setFlat(True)
            button.setIconSize(QSize(button_icon_size, button_icon_size))
            set_translucent(button, align="left")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            layout.addWidget(button)

        self.consulting_button.clicked.connect(self.consulting_clicked.emit)
        self.community_button.clicked.connect(self.community_clicked.emit)
        self.donate_button.clicked.connect(self.donate_clicked.emit)
        self.refresh_theme()
        self.updateUi()

    def refresh_theme(self) -> None:
        for button in (self.consulting_button, self.community_button, self.donate_button):
            button.setPalette(self.palette())
        self.consulting_button.setIcon(svg_tools.get_QIcon("consulting-person.svg"))
        self.community_button.setIcon(svg_tools.get_QIcon("bi--recipients.svg"))
        self.donate_button.setIcon(svg_tools.get_QIcon("heart.svg"))

    def changeEvent(self, a0: QEvent | None) -> None:
        super().changeEvent(a0)
        if should_process_theme_change(self, a0):
            self.refresh_theme()

    def updateUi(self) -> None:
        self.consulting_button.setText(self.tr("Book a call"))
        self.community_button.setText(self.tr("Community"))
        self.donate_button.setText(self.tr("Donate"))
