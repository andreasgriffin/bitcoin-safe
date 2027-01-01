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

from pathlib import Path
from unittest.mock import patch

import pytest
from tools.build_linux.flathub_flatpak import repo_builder, tracked_repo_files

HASH = "a" * 64


def package(name: str, dependencies: dict | None = None, groups: list[str] | None = None) -> dict:
    return {
        "name": name,
        "version": "1.0",
        "groups": groups or ["dev"],
        "files": [{"file": f"{name}-1.0.tar.gz", "hash": f"sha256:{HASH}"}],
        "dependencies": dependencies or {},
    }


def test_backend_resolution_rejects_missing_lock_without_pypi() -> None:
    with pytest.raises(RuntimeError, match="missing from poetry.lock"):
        repo_builder.resolve_backend_packages({}, {"missing>=1"}, repo_builder.PypiIndex())


def test_backend_resolution_checks_direct_and_transitive_constraints() -> None:
    locked = {"backend": package("backend", {"dependency": ">=2"}), "dependency": package("dependency")}
    with pytest.raises(RuntimeError, match="does not satisfy"):
        repo_builder.closure_from_lock(locked, {"backend>=2"})
    with pytest.raises(RuntimeError, match="does not satisfy"):
        repo_builder.closure_from_lock(locked, {"backend>=1"})
    del locked["dependency"]
    with pytest.raises(RuntimeError, match="missing from poetry.lock"):
        repo_builder.closure_from_lock(locked, {"backend"})


def test_backend_extras_include_optional_dependencies() -> None:
    backend = package(
        "backend", {"dependency": {"version": ">=1", "optional": True, "markers": 'extra == "feature"'}}
    )
    backend["extras"] = {"feature": ["dependency (>=1)"]}
    locked = {"backend": backend, "dependency": package("dependency")}
    assert {p["name"] for p in repo_builder.closure_from_lock(locked, {"backend[feature]"})} == {
        "backend",
        "dependency",
    }


@pytest.mark.parametrize(
    "broken",
    ["missing-lock", "wrong-version", "missing-hash", "wrong-hash", "missing-runtime", "missing-backend"],
)
def test_offline_audit_rejects_inconsistent_requirements(tmp_path: Path, broken: str) -> None:
    backend = tmp_path / "backend.txt"
    runtime = tmp_path / "runtime.txt"
    locked = {
        "package": [
            package("backend", {"helper": ">=1"}),
            package("helper"),
            package("runtime", groups=["main"]),
        ]
    }
    backend.write_text(f"backend==1.0 --hash=sha256:{HASH}\nhelper==1.0 --hash=sha256:{HASH}\n")
    runtime.write_text(f"runtime==1.0 --hash=sha256:{HASH}\n")
    if broken == "missing-lock":
        locked["package"] = locked["package"][:-1]
    elif broken == "wrong-version":
        runtime.write_text(f"runtime==2.0 --hash=sha256:{HASH}\n")
    elif broken == "missing-hash":
        runtime.write_text("runtime==1.0\n")
    elif broken == "wrong-hash":
        runtime.write_text(f"runtime==1.0 --hash=sha256:{'b' * 64}\n")
    elif broken == "missing-runtime":
        runtime.write_text("")
    elif broken == "missing-backend":
        backend.write_text(f"backend==1.0 --hash=sha256:{HASH}\n")
    with (
        patch.object(tracked_repo_files, "load_toml", return_value=locked),
        patch.object(tracked_repo_files, "verify_runtime_lock"),
        patch.object(tracked_repo_files, "tracked_build_backend_requirements_path", return_value=backend),
        patch.object(tracked_repo_files, "tracked_runtime_requirements_path", return_value=runtime),
        pytest.raises(RuntimeError),
    ):
        tracked_repo_files.audit_tracked_requirements(tmp_path)


def test_unchanged_inputs_only_run_offline_audit(tmp_path: Path) -> None:
    with (
        patch.object(tracked_repo_files, "verify_poetry_lock_is_fresh"),
        patch.object(tracked_repo_files, "tracked_requirements_match_current_inputs", return_value=True),
        patch.object(tracked_repo_files, "audit_tracked_requirements") as audit,
        patch.object(tracked_repo_files, "resolve_dependency_modules") as resolve,
    ):
        tracked_repo_files.refresh_dependency_requirements(tmp_path)
    audit.assert_called_once_with(tmp_path)
    resolve.assert_not_called()


def test_runtime_direct_constraints_are_checked(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[tool.poetry.dependencies]\npython = ">=3.12"\nruntime = "^2.0"\n'
    )
    with pytest.raises(RuntimeError, match="does not satisfy"):
        repo_builder.verify_runtime_lock(tmp_path, {"runtime": package("runtime")})
    with pytest.raises(RuntimeError, match="missing from poetry.lock"):
        repo_builder.verify_runtime_lock(tmp_path, {})


def test_runtime_transitive_lock_is_checked(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[tool.poetry.dependencies]\npython = ">=3.12"\nruntime = "^1.0"\n'
    )
    with pytest.raises(RuntimeError, match="missing from poetry.lock"):
        repo_builder.verify_runtime_lock(tmp_path, {"runtime": package("runtime", {"child": "*"})})


def test_platform_specific_lock_version_is_selected_independent_of_order() -> None:
    linux = package("example")
    linux["markers"] = "sys_platform == 'linux'"
    other = package("example")
    other["version"] = "2.0"
    other["markers"] = "sys_platform == 'darwin'"
    for packages in ([linux, other], [other, linux]):
        _, locked = repo_builder.evaluate_packages({"package": packages})
        assert locked["example"]["version"] == "1.0"


def test_offline_audit_does_not_require_poetry_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", "")
    with patch.object(tracked_repo_files, "tracked_requirements_match_current_inputs", return_value=True):
        tracked_repo_files.refresh_dependency_requirements(repo_builder.REPO_ROOT)


def test_stale_poetry_lock_fails_without_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", "")
    pyproject = (repo_builder.REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(pyproject.replace('pytest = ">=9.0.0"', 'pytest = ">=9.1.0"'))
    (tmp_path / "poetry.lock").write_bytes((repo_builder.REPO_ROOT / "poetry.lock").read_bytes())
    with pytest.raises(RuntimeError, match="poetry.lock is out of date"):
        tracked_repo_files.verify_poetry_lock_is_fresh(tmp_path)


@pytest.mark.parametrize(
    "content",
    [
        '[tool.poetry.dependencies]\npython = ">=3.12"\nexample = "^1"\n',
        '[project]\nrequires-python = ">=3.12"\ndependencies = ["example>=1"]\n',
        '[dependency-groups]\ndev = ["pytest>=9"]\n[tool.poetry.dependencies]\nexample = "^1"\n',
    ],
)
def test_offline_lock_hash_matches_poetry(tmp_path: Path, content: str) -> None:
    import tomllib

    from poetry.packages.locker import Locker

    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(content)
    lock = tmp_path / "poetry.lock"
    lock_hash = Locker(lock, tomllib.loads(content))._get_content_hash()
    lock.write_text(f'[metadata]\ncontent-hash = "{lock_hash}"\n')
    tracked_repo_files.verify_poetry_lock_is_fresh(tmp_path)


def test_zxing_wheel_and_native_modules_are_packaged() -> None:
    locked = repo_builder.load_toml(repo_builder.REPO_ROOT / "poetry.lock")
    package = next(item for item in locked["package"] if item["name"] == "zxing-cpp")
    artifact = repo_builder.choose_artifact(package["name"], package["version"], package["files"])
    assert "cp312-abi3-manylinux" in artifact["file"]
    native_modules = repo_builder.build_native_modules(repo_builder.load_native_git_dependencies())
    assert [module["name"] for module in native_modules] == ["hidapi"]
