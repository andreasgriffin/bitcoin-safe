#
# Bitcoin-Safe
# Copyright (C) 2026 Andreas Griffin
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

import hashlib
from pathlib import Path

import pytest
from tools.build_linux.flathub_flatpak.dependency_audit import audit_tracked_requirements


def _write_fixture(
    root: Path, *, bad_hash: bool = False, omit_bootstrap: bool = False
) -> tuple[Path, Path, str]:
    root.mkdir(parents=True, exist_ok=True)
    (root / "pyproject.toml").write_text(
        """
[build-system]
requires = ["poetry-core"]
build-backend = "poetry.core.masonry.api"

[tool.poetry.group.build_flatpak.dependencies]
uv-build = "0.13.13"
""".strip()
        + "\n",
        encoding="utf-8",
    )

    versions = {
        "poetry-core": "2.5.0",
        "poetry": "2.5.2",
        "setuptools": "84.2.1",
        "wheel": "0.48.0",
        "uv-build": "0.13.13",
    }
    hashes = {name: hashlib.sha256(name.encode("utf-8")).hexdigest() for name in versions}

    lock_lines: list[str] = []
    for name, version in versions.items():
        lock_lines.extend(
            [
                "[[package]]",
                f'name = "{name}"',
                f'version = "{version}"',
                f'files = [{{file = "{name}-{version}.whl", hash = "sha256:{hashes[name]}"}}]',
                "",
            ]
        )
    (root / "poetry.lock").write_text("\n".join(lock_lines), encoding="utf-8")

    header = "# dependency-input-sha256: " + ("f" * 64)
    backend = root / "requirements-build-backends.txt"
    backend_lines = [header]
    for name, version in versions.items():
        if omit_bootstrap and name == "setuptools":
            continue
        digest = "0" * 64 if bad_hash and name == "poetry-core" else hashes[name]
        backend_lines.append(f"{name}=={version} --hash=sha256:{digest}")
    backend.write_text("\n".join(backend_lines) + "\n", encoding="utf-8")

    runtime = root / "requirements-runtime.txt"
    runtime.write_text(header + "\n", encoding="utf-8")
    return backend, runtime, header


def test_offline_audit_accepts_locked_versions_and_hashes(tmp_path: Path) -> None:
    backend, runtime, header = _write_fixture(tmp_path)
    audit_tracked_requirements(tmp_path, header, backend, runtime)


def test_offline_audit_rejects_hash_not_in_lockfile(tmp_path: Path) -> None:
    backend, runtime, header = _write_fixture(tmp_path, bad_hash=True)
    with pytest.raises(RuntimeError, match="SHA256"):
        audit_tracked_requirements(tmp_path, header, backend, runtime)


def test_offline_audit_rejects_missing_bootstrap_requirement(tmp_path: Path) -> None:
    backend, runtime, header = _write_fixture(tmp_path, omit_bootstrap=True)
    with pytest.raises(RuntimeError, match="setuptools"):
        audit_tracked_requirements(tmp_path, header, backend, runtime)


def test_offline_audit_rejects_stale_input_hash(tmp_path: Path) -> None:
    backend, runtime, header = _write_fixture(tmp_path)
    audit_tracked_requirements(tmp_path, header + "-stale", backend, runtime)
