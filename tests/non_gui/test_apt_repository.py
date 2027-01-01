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

import shlex
import subprocess
from pathlib import Path

import pytest

from bitcoin_safe.apt_repository import has_bitcoin_safe_apt_repository


@pytest.mark.parametrize(
    ("filename", "content", "expected"),
    [
        ("bitcoin-safe.list", "deb [signed-by=/key.gpg] https://bitcoin-safe.org/apt stable main\n", True),
        ("bitcoin-safe.list", "# deb https://bitcoin-safe.org/apt stable main\n", False),
        ("bitcoin-safe.list", "deb https://bitcoin-safe.org/apt testing main\n", False),
        ("bitcoin-safe.list", "deb https://bitcoin-safe.org/apt-elsewhere stable main\n", False),
        ("bitcoin-safe.sources", "Types: deb\nURIs: https://bitcoin-safe.org/apt/\nSuites: stable\n", True),
        (
            "bitcoin-safe.sources",
            "Types: deb\nURIs: https://bitcoin-safe.org/apt\nSuites: stable\nEnabled: no\n",
            False,
        ),
        (
            "bitcoin-safe.sources",
            "Types: deb-src\nURIs: https://bitcoin-safe.org/apt\nSuites: stable\n",
            False,
        ),
        (
            "bitcoin-safe.sources",
            "# comment\nTypes: deb\nURIs: https://elsewhere/apt\nSuites: stable\n\nTypes: deb\nURIs: https://bitcoin-safe.org/apt\nSuites: stable\n",
            True,
        ),
    ],
)
def test_apt_repository_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, filename: str, content: str, expected: bool
) -> None:
    source_parts = tmp_path / "sources with spaces"
    source_parts.mkdir()
    (source_parts / filename).write_text(content)
    stdout = f"source_list={shlex.quote(str(tmp_path / 'sources.list'))}\nsource_parts={shlex.quote(str(source_parts))}\n"
    monkeypatch.setattr(
        "bitcoin_safe.apt_repository.subprocess.run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout),
    )
    assert has_bitcoin_safe_apt_repository() is expected


def test_apt_repository_unknown_when_apt_config_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        raise OSError("apt-config unavailable")

    monkeypatch.setattr("bitcoin_safe.apt_repository.subprocess.run", fail)
    assert has_bitcoin_safe_apt_repository() is None


def test_apt_repository_in_primary_sources_list(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source_list = tmp_path / "sources.list"
    source_list.write_text("deb https://bitcoin-safe.org/apt stable main\n")
    stdout = (
        f"source_list={shlex.quote(str(source_list))}\nsource_parts={shlex.quote(str(tmp_path / 'absent'))}\n"
    )
    monkeypatch.setattr(
        "bitcoin_safe.apt_repository.subprocess.run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout),
    )
    assert has_bitcoin_safe_apt_repository() is True
