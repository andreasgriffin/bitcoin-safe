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

from __future__ import annotations

from pathlib import Path

import pytest
import zxingcpp
from PIL.ImageQt import fromqimage
from PyQt6.QtCore import QSize
from PyQt6.QtPdf import QPdfDocument
from PyQt6.QtWidgets import QApplication

from bitcoin_safe.hardware_signers import HardwareSigners
from bitcoin_safe.pdf.recovery import Signer
from bitcoin_safe.pdfrecovery import BitcoinWalletRecoveryPDF


@pytest.mark.marker_qt_1
@pytest.mark.parametrize("threshold", [1, 2, 3])
def test_selected_recovery_sheets(qapp: QApplication, tmp_path: Path, threshold: int) -> None:
    pdf = BitcoinWalletRecoveryPDF("en_US")
    signers = [
        Signer("Signer 1", "AABBCCDD", HardwareSigners.jade),
        Signer("Coldcard", "12345678"),
        Signer("Signer 3", "FEDCBA98", HardwareSigners.bitbox02),
    ]
    xpub = "xpub1234567890" * 24
    descriptor = f"wsh(sortedmulti({threshold},{xpub}))"
    for index in [2, 0]:
        pdf.create_pdf(
            title="Family savings",
            wallet_descriptor_string=descriptor,
            keystore_description=f"Vault {index}\nStored <safely>",
            signers=signers,
            signer_index=index,
            threshold=threshold,
            seed=" ".join(f"word{i}" for i in range(12)) if index == 0 else None,
        )
    path = str(tmp_path / "recovery.pdf")
    pdf.save_pdf(path)
    document = QPdfDocument(None)
    assert document.load(path) == QPdfDocument.Error.None_
    assert document.pageCount() == 2
    for page, index in enumerate([2, 0]):
        size = document.pagePointSize(page)
        assert size.width() > size.height()
        raw = document.getAllText(page).text()
        text = "".join(raw.split())
        assert text.count(f"Vault{index}Stored<safely>") == 1
        note = document.getSelectionAtIndex(page, raw.index("Vault"), 5)
        bounds = note.boundingRectangle()
        assert 22 < bounds.left() < bounds.right() < 374
        assert 119 < bounds.top() < bounds.bottom() < 160
        assert f"Sheet{index + 1}of3" in text
        assert f"Any{threshold}ofthe3" in text
        assert descriptor in text
        image = fromqimage(document.render(page, QSize(2376, 1836)))
        barcode = zxingcpp.read_barcode(image)
        assert barcode and barcode.text == descriptor
        assert text.count(xpub) == 1
        assert "Keyorigin" not in text
        sets = "1setofseedwords" if threshold == 1 else f"{threshold}setsofseedwordsfromdifferentsigners"
        assert f"Torecoverthefunds,youneed{sets}andthewalletdescriptor." in text
        assert "Verifythateachfingerprintmatchestheoneprintedforthatsigner." in text
        assert text.count(signers[index].fingerprint) == 2
        assert all(s.fingerprint in text for s in signers)
        assert text.count("BlockstreamJade") == (2 if index == 0 else 1)
        assert text.count("ShiftCryptoBitBox02") == (3 if index == 2 else 1)
        assert "Coldcard" in text
        assert ("Attachthecompleted" in text) == (index == 2)
        assert ("word11" in text) == (index == 0)
