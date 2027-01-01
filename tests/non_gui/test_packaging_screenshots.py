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

from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

import pytest
from tools import populate_screenshots

from bitcoin_safe import packaging_screenshots as screenshots


def test_gallery_prefers_package_then_os_then_windows(tmp_path: Path) -> None:
    inventory = tmp_path / "counts.json"
    inventory.write_text('{"appimage": 2, "flatpak": 1, "win": 1}', encoding="utf-8")
    with patch.object(screenshots, "COUNTS_PATH", inventory):
        assert screenshots.gallery("appimage") == (
            screenshots.screenshot_url("appimage", 1),
            screenshots.screenshot_url("appimage", 2),
        )
        assert screenshots.gallery("deb") == (screenshots.screenshot_url("flatpak", 1),)
        assert screenshots.gallery("mac") == (screenshots.screenshot_url("win", 1),)
        inventory.write_text('{"win": 1}', encoding="utf-8")
        assert screenshots.gallery("deb") == screenshots.gallery("win")


def test_discovery_stops_at_first_missing_image() -> None:
    image = MagicMock()
    image.__enter__.return_value.headers.get_content_type.return_value = "image/jpeg"
    missing = HTTPError("url", 404, "Missing", MagicMock(), None)
    with patch.object(populate_screenshots, "urlopen", side_effect=[image, missing]) as probe:
        assert populate_screenshots.screenshot_count("deb") == 1
        assert [call.args[0].full_url for call in probe.call_args_list] == [
            "https://bitcoin-safe.org/packaging_screenshots/deb/01.jpg",
            "https://bitcoin-safe.org/packaging_screenshots/deb/02.jpg",
        ]


def test_server_error_preserves_inventory(tmp_path: Path) -> None:
    inventory = tmp_path / "counts.json"
    inventory.write_text("previous", encoding="utf-8")
    error = HTTPError("url", 503, "Unavailable", MagicMock(), None)
    with (
        patch.object(populate_screenshots, "COUNTS_PATH", inventory),
        patch.object(populate_screenshots, "urlopen", side_effect=error),
        pytest.raises(HTTPError),
    ):
        populate_screenshots.populate_screenshots()
    assert inventory.read_text(encoding="utf-8") == "previous"
