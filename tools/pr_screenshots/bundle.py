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

"""Check the prepared artifact without decoding images on the deployment runner."""

import hashlib
import re
from pathlib import Path

from limits import MAX_PAGES_FILE_BYTES, MAX_PAGES_SCREENSHOTS, GalleryLimits

PNG_HEADER = b"\x89PNG\r\n\x1a\n"


def validate_workspace(workspace: Path) -> None:
    if (
        workspace.is_symlink()
        or not workspace.is_dir()
        or {p.name for p in workspace.iterdir()} != {"public"}
    ):
        raise RuntimeError("Unexpected deployment workspace content")
    validate_bundle(workspace / "public")


def validate_bundle(root: Path) -> None:
    limits = GalleryLimits.from_environment()
    if root.is_symlink() or not root.is_dir():
        raise RuntimeError("Gallery directory is missing or is a symlink")
    total = 0
    found: dict[str, set[str]] = {"images": set(), "thumbnails": set(), "videos": set()}
    entries = list(root.iterdir())
    if {entry.name for entry in entries} - {"index.html", *found}:
        raise RuntimeError("Unexpected gallery content")
    index = root / "index.html"
    if index.is_symlink() or not index.is_file():
        raise RuntimeError("Gallery index is missing or is a symlink")
    if index.stat().st_size > MAX_PAGES_FILE_BYTES:
        raise RuntimeError("Gallery index exceeds Cloudflare Pages limit")
    total += index.stat().st_size
    for folder, names in found.items():
        directory = root / folder
        if not directory.exists() and not directory.is_symlink():
            continue
        if directory.is_symlink() or not directory.is_dir():
            raise RuntimeError("Invalid gallery image directory")
        video = folder == "videos"
        pattern = r"[0-9a-f]{64}\.mp4" if video else r"[0-9a-f]{64}\.png"
        for image in directory.iterdir():
            if image.is_symlink() or not image.is_file() or not re.fullmatch(pattern, image.name):
                raise RuntimeError("Invalid gallery image path")
            names.add(image.name)
            if len(names) > min(limits.max_screenshots, MAX_PAGES_SCREENSHOTS):
                raise RuntimeError("Gallery screenshot limit exceeded")
            if image.stat().st_size > MAX_PAGES_FILE_BYTES:
                raise RuntimeError("Gallery file exceeds Cloudflare Pages limit")
            total += image.stat().st_size
            if total > limits.max_output_bytes:
                raise RuntimeError("Gallery output size limit exceeded")
            with image.open("rb") as stream:
                header = stream.read(12)
                if video and header[4:] != b"ftypisom":
                    raise RuntimeError("Invalid gallery MP4")
                if not video and not header.startswith(PNG_HEADER):
                    raise RuntimeError("Gallery contains a non-PNG image")
                if folder != "thumbnails":
                    stream.seek(0)
                    if hashlib.file_digest(stream, "sha256").hexdigest() != image.stem:
                        raise RuntimeError("Gallery image hash mismatch")
    if total > limits.max_output_bytes or found["images"] != found["thumbnails"]:
        raise RuntimeError("Gallery is too large or has missing thumbnails")
