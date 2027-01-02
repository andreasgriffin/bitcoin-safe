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

"""Exercise the same encoder and image sequence reader used by package jobs."""

import json
from pathlib import Path

import pytest


def test_complete_wallet_tour(tmp_path: Path) -> None:
    ffmpeg = pytest.importorskip("imageio_ffmpeg")
    from tools.package_demo import encode_video

    media = tmp_path / "media"
    media.mkdir()
    manifest = tmp_path / "video.json"
    manifest.write_text(json.dumps({"frames": 3, "fps": 12}))
    for i in range(3):
        (media / f"frame{i:04}.ppm").write_bytes(b"P6\n31 23\n255\n" + bytes([i * 100]) * (31 * 23 * 3))
    output = tmp_path / "published.mp4"
    encode_video(tmp_path, output)
    assert ffmpeg.count_frames_and_secs(str(output))[0] == 3
    output.unlink()

    (media / "frame0001.ppm").unlink()
    with pytest.raises(RuntimeError, match="Expected 3 wallet tour frames"):
        encode_video(tmp_path, output)
    assert not output.exists()

    manifest.write_text(json.dumps({"frames": 721, "fps": 12}))
    with pytest.raises(ValueError, match="60-second"):
        encode_video(tmp_path, output)
