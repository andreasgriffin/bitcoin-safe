#
# Bitcoin-Safe
# Copyright (C) 2024-2026 Andreas Griffin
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

import logging
import os

import certifi

logger = logging.getLogger(__name__)


def set_os_env_ssl_certs():
    """Set os env ssl certs."""
    os.environ["SSL_CERT_FILE"] = certifi.where()


def ensure_zxing_works() -> None:
    """Verify that the packaged QR decoder can be imported at startup."""
    try:
        import zxingcpp

        if os.environ.get("BITCOIN_SAFE_QR_PACKAGING_CHECK") == "1":
            check_qr_packaging()
            logger.info("zxingcpp could be loaded successfully and decoded a QR code")
        else:
            logger.info("%s could be loaded successfully", zxingcpp.__name__)
    except Exception:
        logger.exception("failed to load zxingcpp or decode a QR code")
        raise


def check_qr_packaging() -> None:
    """Exercise the native QR and camera dependencies in package smoke tests."""
    import cv2
    import numpy as np
    import pyqrcode
    import zxingcpp
    from bitcoin_qr_tools.gui import camera_manager  # noqa: F401

    content = "bitcoin-safe packaging check"
    modules = np.array(pyqrcode.create(content).code, dtype=np.uint8)
    gray = np.pad((1 - modules) * 255, 4, constant_values=255).repeat(4, axis=0).repeat(4, axis=1)
    rgb = cv2.cvtColor(gray, cv2.COLOR_GRAY2RGB)
    height, width = rgb.shape[:2]
    image = zxingcpp.ImageView(rgb, width, height, zxingcpp.ImageFormat.RGB)
    if not any(result.text == content for result in zxingcpp.read_barcodes(image)):
        raise RuntimeError("ZXing failed to decode the test QR code")
