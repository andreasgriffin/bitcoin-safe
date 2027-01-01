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

"""Resolve stable runtime paths independently of the graphical interface."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from pathlib import Path


def _pyinstaller_temp_directory(env: Mapping[str, str]) -> Path | None:
    for env_key in ("_MEIPASS", "_MEIPASS2", "_PYI_APPLICATION_HOME_DIR"):
        meipass = env.get(env_key)
        if meipass:
            return Path(meipass).resolve(strict=False)
    return None


def _is_pyinstaller_temp_path(path: Path) -> bool:
    return any(part.lower().startswith("_mei") for part in path.parts)


def resolve_windows_runtime_executable(
    current_binary: Path | None = None,
    runtime_entrypoint: Path | None = None,
    env: Mapping[str, str] | None = None,
    os_name: str | None = None,
) -> Path:
    binary = (current_binary or Path(sys.executable)).resolve(strict=False)
    resolved_os_name = os.name if os_name is None else os_name
    if resolved_os_name != "nt":
        return binary
    if binary.suffix.lower() != ".exe":
        return binary

    entrypoint = (runtime_entrypoint or Path(sys.argv[0])).resolve(strict=False)
    if entrypoint.suffix.lower() != ".exe" or not entrypoint.exists():
        return binary

    binary_directory = binary.parent.resolve(strict=False)
    entrypoint_directory = entrypoint.parent.resolve(strict=False)
    if entrypoint_directory == binary_directory:
        return binary

    environment = dict(os.environ) if env is None else dict(env)
    meipass = _pyinstaller_temp_directory(environment)
    if meipass and meipass == binary_directory:
        return entrypoint

    if _is_pyinstaller_temp_path(binary_directory):
        return entrypoint

    return binary
