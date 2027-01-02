#
# Bitcoin-Safe
# Copyright (C) 2027 Andreas Griffin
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

"""Video-only artwork, drawn in logical pixels to match the native Qt capture."""

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer

from bitcoin_safe.constants import LOGO_NAME
from bitcoin_safe.gui.qt.util import svg_tools

FPS = 12


class DemoVideo:
    def __init__(self, sample: QPixmap):
        self.logo = QSvgRenderer(str(svg_tools.get_icon_path(LOGO_NAME)))
        if not self.logo.isValid():
            raise RuntimeError(f"Cannot render {LOGO_NAME}")
        self.size = sample.deviceIndependentSize().toSize()
        self.ratio = sample.devicePixelRatio()
        self.scale = self.size.width() / 1200
        self.caption = ""

    def canvas(self) -> QPixmap:
        size = self.size.toSizeF()
        size.setHeight(size.height() + 88 * self.scale)
        image = QPixmap((size * self.ratio).toSize())
        image.setDevicePixelRatio(self.ratio)
        image.fill(Qt.GlobalColor.white)
        return image

    @staticmethod
    def text(painter: QPainter, rect: QRectF, title: str, pixels: int, bold: bool = False) -> None:
        font = painter.font()
        font.setWeight(QFont.Weight.Bold if bold else QFont.Weight.Normal)
        font.setPixelSize(pixels)
        painter.setFont(font)
        painter.setPen(QColor("#0f172a" if bold else "#334155"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, title)

    def card(self, closing: bool) -> QPixmap:
        image = self.canvas()
        painter = QPainter(image)
        painter.scale(self.scale, self.scale)
        height = image.deviceIndependentSize().height() / self.scale
        wash = QLinearGradient(0, 0, 1200, height)
        wash.setColorAt(0, QColor("#c0d8fc"))
        wash.setColorAt(0.45, QColor("white"))
        wash.setColorAt(1, QColor("#f9f6e1"))
        painter.fillRect(QRectF(0, 0, 1200, height), wash)
        painter.translate(0, height / 2)
        self.logo.render(painter, QRectF(508, -207, 184, 190))
        self.text(painter, QRectF(0, 0, 1200, 100), "Bitcoin-Safe", 76, True)
        self.text(painter, QRectF(0, 110, 1200, 50), "Secure Bitcoin Wallet Management", 34)
        if closing:
            self.text(painter, QRectF(0, 208, 1200, 50), "https://bitcoin-safe.org", 28, True)
        painter.end()
        return image

    def compose(self, capture: QPixmap) -> QPixmap:
        image = self.canvas()
        painter = QPainter(image)
        painter.drawPixmap(0, 0, capture)
        painter.translate(0, self.size.height())
        painter.scale(self.scale, self.scale)
        painter.fillRect(QRectF(0, 0, 1200, 88), QColor("#f1f5f9"))
        self.logo.render(painter, QRectF(24, 15, 56, 58))
        self.text(painter, QRectF(84, 0, 170, 88), "Bitcoin-Safe", 25, True)
        painter.fillRect(QRectF(278, 24, 2, 40), QColor("#c0d8fc"))
        self.text(painter, QRectF(290, 0, 900, 88), self.caption, 26)
        painter.end()
        return image
