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

from dataclasses import dataclass

from bitcoin_qr_tools.qr_generator import QRGenerator
from PIL.ImageQt import ImageQt
from PyQt6.QtCore import QMarginsF, QRectF, Qt
from PyQt6.QtGui import (
    QColor,
    QFontMetricsF,
    QImageReader,
    QPageLayout,
    QPageSize,
    QPainter,
    QPdfWriter,
    QPen,
)
from PyQt6.QtSvg import QSvgRenderer

from bitcoin_safe.constants import APP_WEBSITE
from bitcoin_safe.gui.qt.util import svg_tools, svg_tools_hardware_signer
from bitcoin_safe.hardware_signers import HardwareSigner
from bitcoin_safe.i18n import translate

from .font_manager import PDFFontManager

PDF_DPI = 720
INK = "#20252b"
ORANGE = "#bd4900"
CREAM = "#fff5e9"
GRAY = "#f1f3f5"
CENTER = Qt.AlignmentFlag.AlignCenter
LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter


@dataclass(frozen=True)
class Signer:
    fallback_name: str
    fingerprint: str
    hardware: HardwareSigner | None = None

    @property
    def label(self) -> str:
        if not self.hardware:
            return self.fallback_name
        brand = self.hardware.brand_name
        model = self.hardware.display_name
        return model if model.casefold().startswith(brand.casefold()) else f"{brand} {model}"


@dataclass
class RecoverySheet:
    title: str
    descriptor: str
    threshold: int
    signers: list[Signer]
    index: int
    description: str
    seed: str | None

    @staticmethod
    def save(sheets: list["RecoverySheet"], filename: str, language: str) -> None:
        PDFFontManager.ensure_loaded()
        writer = QPdfWriter(filename)
        writer.setResolution(PDF_DPI)
        writer.setPageLayout(
            QPageLayout(
                QPageSize(QPageSize.PageSizeId.Letter), QPageLayout.Orientation.Landscape, QMarginsF()
            )
        )
        painter = QPainter(writer)
        if not painter.isActive():
            raise OSError("Cannot open recovery PDF")
        try:
            # Coordinates in points on landscape Letter, with two 396 x 612 panels.
            painter.scale(PDF_DPI / 72, PDF_DPI / 72)
            for i, sheet in enumerate(sheets):
                if i and not writer.newPage():
                    raise OSError("Cannot add recovery sheet")
                SheetPainter(painter, language).draw(sheet)
        finally:
            painter.end()


class SheetPainter:
    def __init__(self, painter: QPainter, language: str) -> None:
        self.p = painter
        self.language = language

    def box(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        fill: str,
        stroke: str = "transparent",
        dashed: bool = False,
    ) -> None:
        pen = QPen(QColor(stroke), 1)
        if dashed:
            pen.setStyle(Qt.PenStyle.DashLine)
        self.p.setPen(pen)
        self.p.setBrush(QColor(fill))
        self.p.drawRoundedRect(QRectF(x, y, w, h), 7, 7)

    def text(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        value: str,
        size: int = 10,
        bold: bool = False,
        color: str = INK,
        align: Qt.AlignmentFlag = LEFT,
        code: bool = False,
    ) -> None:
        if not value:
            return
        font = PDFFontManager.font(self.language)
        if code:
            font.setFamily("monospace")
        font.setBold(bold)
        flags = int(align) | int(Qt.TextFlag.TextWrapAnywhere if code else Qt.TextFlag.TextWordWrap)
        # Measure before printing so long translations and keys stay in their own panel.
        for pixels in range(size * 10, 0, -2):
            font.setPixelSize(pixels)
            metrics = QFontMetricsF(font, self.p.device())
            bounds = metrics.boundingRect(QRectF(0, 0, w * 10, h * 10), flags, value)
            if bounds.width() <= w * 10 and bounds.height() <= h * 10:
                break
        self.p.save()
        self.p.scale(0.1, 0.1)
        self.p.setPen(QColor(color))
        self.p.setFont(font)
        self.p.drawText(QRectF(x * 10, y * 10, w * 10, h * 10), flags, value)
        self.p.restore()

    def signer_icon(self, signer: Signer, x: float, center_y: float, size: float) -> float:
        """Draw the original device SVG and return the space used beside the label."""
        if not signer.hardware:
            return 0
        # Render separately so the PDF painter cannot add an outline to filled SVG paths.
        reader = QImageReader(str(svg_tools_hardware_signer.get_icon_path(signer.hardware.icon_name)))
        pixels = round(size * PDF_DPI / 72)
        reader.setScaledSize(reader.size().scaled(pixels, pixels, Qt.AspectRatioMode.KeepAspectRatio))
        image = reader.read()
        if image.isNull():
            return 0
        bounds = QRectF(image.rect())
        bounds.setSize(bounds.size() * (size / pixels))
        bounds.moveCenter(QRectF(x, center_y - size / 2, size, size).center())
        self.p.drawImage(bounds, image)
        return size + 5

    def draw(self, s: RecoverySheet) -> None:
        self.p.fillRect(QRectF(0, 0, 792, 612), QColor("white"))
        self.p.setPen(QPen(QColor("#aab0b5"), 0.7, Qt.PenStyle.DashLine))
        self.p.drawLine(396, 16, 396, 596)
        self.p.save()
        self.p.translate(396, 306)
        self.p.rotate(-90)
        self.p.fillRect(QRectF(-65, -8, 130, 16), QColor("white"))
        self.text(-64, -8, 128, 16, translate("pdf", "Please fold here!"), 9, True, INK, CENTER)
        self.p.restore()
        self.box(22, 22, 352, 40, INK)
        QSvgRenderer(str(svg_tools.get_icon_path("logo-simple-padded.svg"))).render(
            self.p, QRectF(30, 28, 28, 28)
        )
        self.text(65, 25, 168, 34, APP_WEBSITE.removeprefix("www."), 16, True, "white")
        self.text(235, 26, 127, 32, s.title, 11, True, "white", RIGHT)
        signer = s.signers[s.index]
        notes = s.description.strip()
        notes_height = 36 if notes else 0
        self.box(22, 71, 352, 53 + notes_height, CREAM)
        offset = self.signer_icon(signer, 32, 97.5, 25)
        self.text(34 + offset, 76, 184 - offset, 15, translate("pdf", "THIS SIGNER"), 9, True, ORANGE)
        self.text(34 + offset, 91, 184 - offset, 28, signer.label, 16, True)
        self.text(228, 76, 134, 15, translate("pdf", "Fingerprint"), 9, True, ORANGE, RIGHT)
        self.text(228, 91, 134, 28, signer.fingerprint, 15, True, INK, RIGHT)
        if notes:
            self.text(34, 119, 328, notes_height, notes)
        # Keep the card at its full size and take space from the signer list instead.
        self.p.save()
        self.p.translate(0, notes_height)
        self.card(s)
        self.policy(s, 148 - notes_height)
        self.p.restore()
        self.warnings()
        self.instructions(s)
        self.descriptor(s)

    def card(self, s: RecoverySheet) -> None:
        self.box(22, 135, 352, 171, "white", "#ef872e", True)
        if s.seed:
            words = s.seed.split()
            rows = (len(words) + 2) // 3
            for i, word in enumerate(words):
                x = 32 + 114 * (i // rows)
                height = 155 / rows
                y = 143 + height * (i % rows)
                self.text(x, y, 16, height, str(i + 1), 9, True, ORANGE, RIGHT)
                self.text(x + 22, y, 86, height, word, 11, True)
        else:
            self.text(
                44,
                163,
                308,
                65,
                translate("pdf", "Attach the completed recovery card here"),
                19,
                True,
                INK,
                CENTER,
            )
            self.text(
                46,
                233,
                304,
                44,
                translate("pdf", "Use the recovery words (usually 12 or 24) for {name}.").format(
                    name=s.signers[s.index].label
                ),
                11,
                True,
                ORANGE,
                CENTER,
            )

    def warnings(self) -> None:
        self.box(22, 535, 352, 55, "#fff1ed")
        for i, (icon, message) in enumerate(
            [
                ("no-photography-icon.svg", translate("pdf", "Never photograph or scan seed words.")),
                (
                    "no-typing-icon.svg",
                    translate("pdf", "Never type seed words into a computer or store them online."),
                ),
            ]
        ):
            x = 30 + i * 158
            QSvgRenderer(str(svg_tools.get_icon_path(icon))).render(self.p, QRectF(x, 550, 25, 25))
            self.text(x + 31, 540, 119 + i * 26, 45, message, 9, True)

    def policy(self, s: RecoverySheet, available_height: int) -> None:
        n = len(s.signers)
        self.text(22, 316, 235, 22, translate("pdf", "Signing policy"), 13, True, ORANGE)
        self.box(278, 316, 96, 22, CREAM)
        self.text(
            278,
            316,
            96,
            22,
            translate("pdf", "{m} of {n}").format(m=s.threshold, n=n),
            11,
            True,
            ORANGE,
            CENTER,
        )
        policy = (
            translate("pdf", "This single-signature wallet needs one signer to spend.")
            if n == 1
            else translate("pdf", "Any {required} of the {total} signers can authorize a payment.").format(
                required=s.threshold, total=n
            )
        )
        self.text(22, 339, 352, 32, policy, 11, True)
        if n > 1:
            height = min(29, available_height / n)
            for i, signer in enumerate(s.signers):
                y = 377 + height * i
                current = i == s.index
                self.box(22, y, 352, height - 1, CREAM if current else GRAY)
                offset = self.signer_icon(signer, 30, y + height / 2, min(21, height - 2))
                self.text(31 + offset, y, 165 - offset, height, signer.label, 11, True)
                if current:
                    self.text(198, y, 78, height, translate("pdf", "This sheet"), 9, True, ORANGE, CENTER)
                self.text(279, y, 85, height, signer.fingerprint, 10, True, INK, RIGHT)
        else:
            self.text(22, 380, 352, 19, translate("pdf", "Notes for heirs"), 12, True, ORANGE)
            self.p.setPen(QPen(QColor("#ced3d9"), 0.7))
            for y in range(426, 377 + available_height, 32):
                self.p.drawLine(22, y, 374, y)

    def instructions(self, s: RecoverySheet) -> None:
        n = len(s.signers)
        title = (
            translate("pdf", "Single-Sig Wallet Recovery")
            if n == 1
            else translate("pdf", "Multi-Sig Wallet Recovery")
        )
        self.text(418, 19, 352, 30, title, 19, True, INK, CENTER)
        self.text(
            418,
            49,
            352,
            17,
            translate("pdf", "Sheet {i} of {n}").format(i=s.index + 1, n=n),
            10,
            True,
            ORANGE,
            CENTER,
        )
        self.box(418, 76, 352, 129, CREAM)
        self.text(432, 82, 324, 20, translate("pdf", "Setup instructions"), 13, True, ORANGE)
        steps = [
            translate("pdf", "Check the printed words and their order against your backup.")
            if s.seed
            else translate("pdf", "Attach the recovery card for the signer shown on the left."),
            translate("pdf", "Fold along the dotted line with the words inside."),
            translate("pdf", "Keep this sheet in a secure location.")
            if n == 1
            else translate("pdf", "Repeat for each signer. Store each sheet in a separate secure location."),
        ]
        for i, step in enumerate(steps):
            y = 105 + i * 31
            self.box(432, y + 6, 18, 18, ORANGE)
            self.text(432, y + 6, 18, 18, str(i + 1), 10, True, "white", CENTER)
            self.text(458, y, 300, 30, step)
        self.box(418, 432, 352, 158, GRAY)
        self.text(431, 438, 326, 20, translate("pdf", "Instructions for heirs"), 13, True, ORANGE)
        requirements = (
            translate("pdf", "To recover the funds, you need 1 set of seed words and the wallet descriptor.")
            if s.threshold == 1
            else translate(
                "pdf",
                "To recover the funds, you need {required} sets of seed words from different signers and the wallet descriptor.",
            ).format(required=s.threshold)
        )
        self.text(431, 460, 326, 42, requirements, 11, True)
        instructions = translate(
            "pdf",
            "Import the descriptor into Bitcoin Safe. Restore each required signer on a hardware wallet, using its passphrase if applicable. Verify that each fingerprint matches the one printed for that signer.",
        )
        self.text(431, 505, 326, 76, instructions)

    def descriptor(self, s: RecoverySheet) -> None:
        self.text(418, 213, 352, 22, translate("pdf", "Wallet descriptor"), 13, True, ORANGE)
        qr = ImageQt(QRGenerator.create_qr_PILimage(s.descriptor).convert("RGB"))
        self.p.drawImage(QRectF(418, 239, 143, 143), qr)
        self.box(566, 239, 204, 143, GRAY)
        self.text(573, 244, 190, 133, s.descriptor, 9, code=True)
        self.text(
            418,
            388,
            352,
            37,
            translate(
                "pdf",
                "The descriptor lets you view balances and transactions without spending. Keep it private.",
            ),
            10,
        )
