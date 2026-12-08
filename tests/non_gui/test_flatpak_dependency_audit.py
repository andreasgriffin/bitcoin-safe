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

from tools.build_linux.flathub_flatpak.repo_builder import (
    BuildRequirement,
    build_dependency_audit_report,
)


def make_backend_package(version: str = "0.13.13", sha256: str = "a" * 64) -> dict:
    return {
        "name": "uv_build",
        "version": version,
        "source": {"sha256": sha256},
    }


def test_build_dependency_audit_passes_when_locked_version_satisfies_requirement() -> None:
    package = make_backend_package()
    lock_packages = {"uv-build": {"name": "uv_build", "version": "0.13.13"}}
    provenance = {
        "uv-build": [
            BuildRequirement(
                "uv_build>=0.13",
                "example-package==1.2.3",
                "source distribution pyproject.toml [build-system].requires",
            )
        ]
    }

    report, violations = build_dependency_audit_report([package], lock_packages, provenance)

    assert violations == []
    assert "Result: PASS" in report
    assert "requested by: example-package==1.2.3" in report
    assert "[satisfied]" in report


def test_build_dependency_audit_rejects_dependency_missing_from_poetry_lock() -> None:
    package = make_backend_package()
    provenance = {
        "uv-build": [BuildRequirement("uv_build>=0.13", "example-package==1.2.3", "build-system.requires")]
    }

    report, violations = build_dependency_audit_report([package], {}, provenance)

    assert any("not present in poetry.lock" in violation for violation in violations)
    assert "UNLOCKED" in report
    assert "Result: FAIL" in report


def test_build_dependency_audit_rejects_locked_version_outside_requirement() -> None:
    package = make_backend_package(version="0.13.12")
    lock_packages = {"uv-build": {"name": "uv_build", "version": "0.13.12"}}
    provenance = {
        "uv-build": [BuildRequirement("uv_build>=0.13.13", "example-package==1.2.3", "build-system.requires")]
    }

    report, violations = build_dependency_audit_report([package], lock_packages, provenance)

    assert any("does not satisfy" in violation for violation in violations)
    assert "NOT SATISFIED" in report


def test_build_dependency_audit_rejects_missing_artifact_hash() -> None:
    package = make_backend_package(sha256="")
    lock_packages = {"uv-build": {"name": "uv_build", "version": "0.13.13"}}

    _, violations = build_dependency_audit_report([package], lock_packages, {})

    assert any("no valid SHA256 artifact hash" in violation for violation in violations)
