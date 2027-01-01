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

"""Bound ZIP directory parsing before zipfile allocates an entry list."""

import struct
from pathlib import Path

from limits import GalleryBudget

MAX_CENTRAL_BYTES = 32_000_000


def check_archive(path: Path, budget: GalleryBudget) -> None:
    with path.open("rb") as stream:
        stream.seek(0, 2)
        size = stream.tell()
        stream.seek(max(0, size - 65_557))
        tail = stream.read()
        end = tail.rfind(b"PK\x05\x06")
        if end < 0 or len(tail) - end < 22:
            raise RuntimeError("Invalid ZIP end record")
        _, disk, central_disk, disk_entries, entries, central_size, central_offset, comment = (
            struct.unpack_from("<4s4H2LH", tail, end)
        )
        if (
            end + 22 + comment != len(tail)
            or disk != 0
            or central_disk != 0
            or disk_entries != entries
            or entries == 0xFFFF
            or central_size > MAX_CENTRAL_BYTES
            or central_offset + central_size > size - len(tail) + end
        ):
            raise RuntimeError("Unsupported or oversized ZIP directory")
        if entries > budget.limits.max_entries - budget.entries:
            raise RuntimeError("Gallery ZIP entry limit exceeded")
        stream.seek(central_offset)
        central_end = central_offset + central_size
        count = 0
        while stream.tell() < central_end:
            header = stream.read(46)
            if len(header) != 46 or header[:4] != b"PK\x01\x02":
                raise RuntimeError("Invalid ZIP directory entry")
            name, extra, entry_comment = struct.unpack_from("<HHH", header, 28)
            stream.seek(name + extra + entry_comment, 1)
            count += 1
            if count > entries or stream.tell() > central_end:
                raise RuntimeError("Invalid ZIP entry count or size")
        if stream.tell() != central_end or count != entries:
            raise RuntimeError("Invalid ZIP entry count or size")
        budget.add_entries(count)
