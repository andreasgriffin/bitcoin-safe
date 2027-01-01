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

"""Check APT's configured package sources without changing them."""

import re
import shlex
import subprocess
from email.parser import Parser
from pathlib import Path

APT_REPOSITORY_URL = "https://bitcoin-safe.org/apt"


def has_bitcoin_safe_apt_repository() -> bool | None:
    """Return None when APT configuration cannot be inspected."""
    try:
        result = subprocess.run(
            [
                "apt-config",
                "shell",
                "source_list",
                "Dir::Etc::sourcelist/f",
                "source_parts",
                "Dir::Etc::sourceparts/d",
            ],
            capture_output=True,
            text=True,
            timeout=2,
            check=True,
        )
        paths = dict(item.split("=", 1) for item in shlex.split(result.stdout))
        source_list = Path(paths["source_list"])
        source_parts = Path(paths["source_parts"])
        files = ([source_list] if source_list.exists() else []) + sorted(source_parts.glob("*.list"))
        files += sorted(source_parts.glob("*.sources"))
        for path in files:
            text = path.read_text(encoding="utf-8")
            if path.suffix == ".sources":
                # Deb822 sources can contain multiple stanzas, e.g. URIs and Suites on separate lines.
                text = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
                for stanza in re.split(r"\n\s*\n", text):
                    fields = Parser().parsestr(stanza)
                    if (
                        fields.get("Enabled", "yes").strip().lower() != "no"
                        and "deb" in fields.get("Types", "").split()
                        and "stable" in fields.get("Suites", "").split()
                        and APT_REPOSITORY_URL in (uri.rstrip("/") for uri in fields.get("URIs", "").split())
                    ):
                        return True
            else:
                # One-line sources may have options between "deb" and the repository URL.
                pattern = rf"^\s*deb\s+(?:\[[^\]]*\]\s*)?{re.escape(APT_REPOSITORY_URL)}/?\s+stable(?:\s|$)"
                if any(re.match(pattern, line) for line in text.splitlines()):
                    return True
        return False
    except (OSError, UnicodeError, subprocess.SubprocessError, KeyError, ValueError):
        return None
