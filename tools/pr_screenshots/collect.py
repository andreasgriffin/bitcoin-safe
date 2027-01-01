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

"""Collect only direct screenshot files without traversing links or junctions."""

import shutil
from pathlib import Path


def collect(source: Path, target: Path) -> None:
    if not source.is_dir() or source.is_symlink() or source.is_junction():
        return
    for directory in source.iterdir():
        if not directory.name.startswith("screenshots_") or directory.is_symlink() or directory.is_junction():
            continue
        if not directory.is_dir():
            continue
        for image in directory.iterdir():
            if image.suffix.lower() != ".png" or image.is_symlink() or not image.is_file():
                continue
            destination = target / directory.name / image.name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(image, destination)


if __name__ == "__main__":
    collect(Path("tests/output"), Path("screenshot-artifact"))
