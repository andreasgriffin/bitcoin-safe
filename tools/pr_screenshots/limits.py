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

"""Resource limits shared by screenshot preparation and deployment."""

import os
from dataclasses import dataclass

MAX_PAGES_FILE_BYTES = 25 * 1024 * 1024
MAX_PAGES_SCREENSHOTS = 9_999


@dataclass(frozen=True)
class GalleryLimits:
    max_download_bytes: int = 500_000_000
    max_entries: int = 20_000
    max_screenshots: int = 4_000
    max_input_bytes: int = 500_000_000
    max_pixels: int = 2_000_000_000
    max_output_bytes: int = 500_000_000

    @classmethod
    def from_environment(cls) -> "GalleryLimits":
        defaults = cls()
        return cls(
            max_download_bytes=int(
                os.environ.get("SCREENSHOT_MAX_DOWNLOAD_BYTES", str(defaults.max_download_bytes))
            ),
            max_entries=int(os.environ.get("SCREENSHOT_MAX_ENTRIES", str(defaults.max_entries))),
            max_screenshots=int(os.environ.get("SCREENSHOT_MAX_SCREENSHOTS", str(defaults.max_screenshots))),
            max_input_bytes=int(os.environ.get("SCREENSHOT_MAX_INPUT_BYTES", str(defaults.max_input_bytes))),
            max_pixels=int(os.environ.get("SCREENSHOT_MAX_PIXELS", str(defaults.max_pixels))),
            max_output_bytes=int(
                os.environ.get("SCREENSHOT_MAX_OUTPUT_BYTES", str(defaults.max_output_bytes))
            ),
        )


@dataclass
class GalleryBudget:
    limits: GalleryLimits
    entries: int = 0
    screenshots: int = 0
    input_bytes: int = 0
    pixels: int = 0
    output_bytes: int = 0

    def add_entries(self, amount: int) -> None:
        self.entries += amount
        if self.entries > self.limits.max_entries:
            raise RuntimeError("Gallery ZIP entry limit exceeded")

    def add_input(self, amount: int) -> None:
        self.input_bytes += amount
        if self.input_bytes > self.limits.max_input_bytes:
            raise RuntimeError("Gallery decompressed input limit exceeded")

    def add_pixels(self, amount: int) -> None:
        self.pixels += amount
        if self.pixels > self.limits.max_pixels:
            raise RuntimeError("Gallery decoded pixel limit exceeded")

    def add_screenshot(self) -> None:
        self.screenshots += 1
        if self.screenshots > min(self.limits.max_screenshots, MAX_PAGES_SCREENSHOTS):
            raise RuntimeError("Gallery screenshot limit exceeded")

    def add_output(self, amount: int) -> None:
        self.output_bytes += amount
        if self.output_bytes > self.limits.max_output_bytes:
            raise RuntimeError("Gallery output size limit exceeded")
