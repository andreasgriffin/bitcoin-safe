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

"""Refresh the offline packaging screenshot inventory on version changes."""

import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from bitcoin_safe.constants import APP_NAME
from bitcoin_safe.packaging_screenshots import COUNTS_PATH, PACKAGES, screenshot_url


def screenshot_count(package: str) -> int:
    # Each gallery starts at 01.jpg and ends at the first missing number.
    for index in range(1, 101):
        url = screenshot_url(package, index)
        try:
            with urlopen(
                Request(url, headers={"User-Agent": f"{APP_NAME} packaging"}, method="HEAD"), timeout=10
            ) as response:
                if not response.headers.get_content_type().startswith("image/"):
                    raise ValueError(f"Expected an image at {url}")
        except HTTPError as error:
            if error.code == 404:
                return index - 1
            raise
    raise ValueError(f"Unexpectedly long screenshot gallery for {package}")


def populate_screenshots() -> None:
    counts = {package: screenshot_count(package) for package in PACKAGES}
    if not any(counts.values()):
        raise ValueError("No screenshots found. Keeping the previous inventory.")
    COUNTS_PATH.write_text(json.dumps(counts) + "\n", encoding="utf-8")
    print(f"Packaging screenshot counts: {counts}")


if __name__ == "__main__":
    populate_screenshots()
