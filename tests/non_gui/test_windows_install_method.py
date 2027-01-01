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

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from bitcoin_safe.install_method import MARKER


@pytest.fixture(scope="module")
def install_method_executable(tmp_path_factory: pytest.TempPathFactory) -> Path:
    compiler = shutil.which("makensis")
    if sys.platform != "win32" or not compiler:
        pytest.skip("Requires Windows and makensis")

    directory = tmp_path_factory.mktemp("nsis-install-method")
    installer = directory / "test-installer.exe"
    include = Path("tools/build_wine/install_method.nsh").resolve()
    script = directory / "test-installer.nsi"
    script.write_text(
        f'''!include "FileFunc.nsh"
!include "TextFunc.nsh"
!include "LogicLib.nsh"
!define INSTALL_METHOD_MARKER "{MARKER}"
Var InstallMethod
!include "{include}"
Name "Install method test"
OutFile "{installer}"
InstallDir "$TEMP\\install-method-test"
SilentInstall silent
RequestExecutionLevel user
Section
  Call ResolveInstallMethod
  FileOpen $0 "$INSTDIR\\${{INSTALL_METHOD_MARKER}}" w
  FileWrite $0 "$InstallMethod$\\r$\\n"
  FileClose $0
SectionEnd
''',
        encoding="utf-8",
    )
    subprocess.run([compiler, str(script)], check=True, capture_output=True, timeout=30)
    return installer


@pytest.mark.parametrize(
    ("previous", "switch", "existing", "expected"),
    [
        (None, "", False, "windows_setup"),
        (None, "/INSTALLMETHOD=winget", False, "winget"),
        (None, "", True, "windows_setup"),
        ("unknown", "", True, "windows_setup"),
        ("unknown", "/INSTALLMETHOD=winget", True, "winget"),
        ("unknown", "/INSTALLMETHOD=chocolatey", True, "chocolatey"),
        (None, "/INSTALLMETHOD=windows_setup", True, "windows_setup"),
        (None, "/INSTALLMETHOD=winget", True, "winget"),
        ("winget", "", True, "winget"),
        ("chocolatey", "", True, "chocolatey"),
        ("windows_setup", "", True, "windows_setup"),
        ("winget", "/INSTALLMETHOD=windows_setup", True, "windows_setup"),
        ("winget", "/INSTALLMETHOD=chocolatey", True, "chocolatey"),
        ("winget", "/INSTALLMETHOD=invalid", True, "winget"),
        ("winget", "/INSTALLMETHOD=WINDOWS_SETUP", True, "winget"),
        ("invalid", "", True, "unknown"),
        ("WINGET", "", True, "unknown"),
        ("winget\nextra", "", True, "unknown"),
    ],
)
def test_installer_preserves_or_explicitly_changes_channel(
    install_method_executable: Path,
    tmp_path: Path,
    previous: str | None,
    switch: str,
    existing: bool,
    expected: str,
) -> None:
    marker = tmp_path / MARKER
    if existing:
        (tmp_path / "bitcoin_safe-1.0.exe").touch()
    if previous is not None:
        marker.write_text(previous + "\n", encoding="ascii")

    # NSIS requires /D to be last and its path must not be quoted.
    command = f'"{install_method_executable}" /S {switch} /D={tmp_path}'
    subprocess.run(command, check=True, timeout=30)
    assert marker.read_text(encoding="ascii").strip() == expected


def test_packaged_installer_resolves_method_before_replacing_files() -> None:
    installer = Path("tools/build_wine/bitcoin_safe.nsi").read_text(encoding="utf-8")
    assert '!include "install_method.nsh"' in installer
    assert installer.index("Call ResolveInstallMethod") < installer.index(";Uninstall previous version files")
