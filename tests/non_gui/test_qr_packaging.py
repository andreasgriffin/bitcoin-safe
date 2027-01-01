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

import logging
import os
from unittest.mock import patch

import pytest

from bitcoin_safe.dynamic_lib_load import check_qr_packaging, ensure_zxing_works


def test_packaged_qr_decoder(caplog: pytest.LogCaptureFixture) -> None:
    with patch.dict(os.environ, {"BITCOIN_SAFE_QR_PACKAGING_CHECK": "1"}), caplog.at_level(logging.INFO):
        ensure_zxing_works()
    assert "decoded a QR code" in caplog.text


def test_packaged_qr_decoder_rejects_empty_results() -> None:
    with (
        patch("zxingcpp.read_barcodes", return_value=[]),
        pytest.raises(RuntimeError, match="failed to decode"),
    ):
        check_qr_packaging()


def test_normal_startup_does_not_decode_qr() -> None:
    with (
        patch.dict(os.environ, {"BITCOIN_SAFE_QR_PACKAGING_CHECK": "0"}),
        patch("bitcoin_safe.dynamic_lib_load.check_qr_packaging") as check,
    ):
        ensure_zxing_works()
    check.assert_not_called()
