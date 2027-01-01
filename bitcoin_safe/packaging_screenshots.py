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

import json
from pathlib import Path

COUNTS_PATH = Path(__file__).with_name("screenshot_counts.json")
LINUX_PACKAGES = ("flatpak", "appimage", "deb")
PACKAGES = (*LINUX_PACKAGES, "mac", "win")


def screenshot_url(package: str, index: int) -> str:
    return f"https://bitcoin-safe.org/packaging_screenshots/{package}/{index:02}.jpg"


def gallery(package: str) -> tuple[str, ...]:
    counts: dict[str, int] = json.loads(COUNTS_PATH.read_text(encoding="utf-8"))
    # Use one complete gallery. For example, Debian can use Flatpak or AppImage.
    alternatives = LINUX_PACKAGES if package in LINUX_PACKAGES else ()
    for candidate in (package, *alternatives, "win"):
        if count := counts.get(candidate):
            return tuple(screenshot_url(candidate, index) for index in range(1, count + 1))
    return ()
