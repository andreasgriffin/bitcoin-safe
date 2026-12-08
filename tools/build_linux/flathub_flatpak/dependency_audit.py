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

"""Offline audit of the tracked Flathub dependency requirements.

The full resolver is intentionally reserved for explicit dependency refreshes.
This module audits the already-generated, hash-pinned requirement files against
the local Poetry lockfile and reuses repo_builder's shared audit implementation.
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import Any

from packaging.requirements import Requirement

from tools.build_linux.flathub_flatpak import repo_builder


REQUIREMENT_LINE = re.compile(
    r"(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)==(?P<version>[^\s;]+) "
    r"--hash=sha256:(?P<hash>[0-9a-fA-F]{64})"
)


def _read_tracked_requirements(
    path: Path,
    packages_by_name: dict[str, dict[str, Any]],
    provenance: dict[str, list[repo_builder.BuildRequirement]],
) -> tuple[set[str], list[str]]:
    names: set[str] = set()
    errors: list[str] = []

    if not path.is_file():
        return names, [f"Missing tracked requirements file: {path}"]

    for line_number, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue

        match = REQUIREMENT_LINE.fullmatch(line)
        if not match:
            errors.append(f"{path.name}:{line_number}: expected NAME==VERSION --hash=sha256:<64 hex chars>")
            continue

        name = match.group("name")
        version = match.group("version")
        artifact_hash = match.group("hash").lower()
        normalized = repo_builder.normalize_project_name(name)

        if normalized in names:
            errors.append(f"{path.name}:{line_number}: duplicate dependency entry for {name}")
            continue
        names.add(normalized)

        requirement_text = f"{name}=={version}"
        try:
            Requirement(requirement_text)
        except ValueError as error:
            errors.append(f"{path.name}:{line_number}: invalid requirement {requirement_text!r}: {error}")
            continue

        package = {
            "name": name,
            "version": version,
            "source": {"sha256": artifact_hash},
            "file_entry": {"hash": f"sha256:{artifact_hash}"},
        }
        existing = packages_by_name.get(normalized)
        if existing is not None:
            existing_hash = existing["source"]["sha256"]
            if existing["version"] != version or existing_hash != artifact_hash:
                errors.append(f"{name}: conflicting pins between tracked requirements files")
                continue
        else:
            packages_by_name[normalized] = package

        provenance.setdefault(normalized, []).append(
            repo_builder.BuildRequirement(
                requirement=requirement_text,
                requested_by=path.name,
                source="tracked hash-pinned requirements",
            )
        )

    return names, errors


def audit_tracked_requirements(
    tree_root: Path,
    expected_header: str,
    backend_requirements_path: Path,
    runtime_requirements_path: Path,
    *,
    check_header: bool = True,
) -> None:
    """Audit tracked backend/runtime pins using only local files."""
    lock_payload = repo_builder.load_toml(tree_root / "poetry.lock")
    _, lock_packages = repo_builder.evaluate_packages(lock_payload)

    packages_by_name: dict[str, dict[str, Any]] = {}
    provenance: dict[str, list[repo_builder.BuildRequirement]] = {}
    errors: list[str] = []
    backend_names: set[str] = set()

    for path in (backend_requirements_path, runtime_requirements_path):
        if not path.is_file():
            errors.append(f"Missing tracked requirements file: {path}")
            continue

        if check_header:
            first_line = path.read_text(encoding="utf-8").splitlines()[:1]
            if not first_line or first_line[0] != expected_header:
                errors.append(
                    f"{path.name}: dependency-input hash is stale; run "
                    "`python -m tools.build_linux.flathub_flatpak.dependency_audit "
                    "--refresh-input-hash` after applying this patch"
                )

        names, file_errors = _read_tracked_requirements(path, packages_by_name, provenance)
        errors.extend(file_errors)
        if path == backend_requirements_path:
            backend_names = names

    pyproject = repo_builder.load_toml(tree_root / "pyproject.toml")
    required_build_names = {
        repo_builder.normalize_project_name(name) for name in repo_builder.BOOTSTRAP_BUILD_REQUIREMENTS
    }
    for raw_requirement in repo_builder.build_requirements_for_tree(tree_root):
        requirement = Requirement(raw_requirement)
        if requirement.marker and not requirement.marker.evaluate(repo_builder.RUNTIME_ENV):
            continue
        required_build_names.add(repo_builder.normalize_project_name(requirement.name))

    build_flatpak_dependencies = (
        pyproject.get("tool", {})
        .get("poetry", {})
        .get("group", {})
        .get("build_flatpak", {})
        .get("dependencies", {})
    )
    if isinstance(build_flatpak_dependencies, dict):
        required_build_names.update(
            repo_builder.normalize_project_name(name) for name in build_flatpak_dependencies
        )

    for missing_name in sorted(required_build_names - backend_names):
        errors.append(
            f"{missing_name}: direct build requirement is missing from requirements-build-backends.txt"
        )

    report, report_violations = repo_builder.build_dependency_audit_report(
        list(packages_by_name.values()),
        lock_packages,
        provenance,
        report_title="FLATHUB TRACKED DEPENDENCY AUDIT",
        summary_label="Tracked packages",
    )
    print(report)

    errors.extend(report_violations)
    if errors:
        raise RuntimeError("Flatpak build dependency audit failed:\n- " + "\n- ".join(sorted(set(errors))))


def refresh_input_hash_headers() -> None:
    """Update only the generated input-hash headers after validating all pins."""
    from tools.build_linux.flathub_flatpak import tracked_repo_files

    tree_root = repo_builder.REPO_ROOT
    backend_path = tracked_repo_files.tracked_build_backend_requirements_path()
    runtime_path = tracked_repo_files.tracked_runtime_requirements_path()
    expected_header = tracked_repo_files.requirements_input_hash_comment(tree_root)

    audit_tracked_requirements(
        tree_root,
        expected_header,
        backend_path,
        runtime_path,
        check_header=False,
    )

    for path in (backend_path, runtime_path):
        lines = path.read_text(encoding="utf-8").splitlines()
        if lines and lines[0].startswith(tracked_repo_files.REQUIREMENTS_INPUT_HASH_PREFIX):
            lines[0] = expected_header
        else:
            lines.insert(0, expected_header)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print("Updated tracked dependency input-hash headers (offline).")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--refresh-input-hash",
        action="store_true",
        help="Update only the tracked requirements input-hash headers after validating pins.",
    )
    args = parser.parse_args()

    from tools.build_linux.flathub_flatpak import tracked_repo_files

    tree_root = repo_builder.REPO_ROOT
    expected_header = tracked_repo_files.requirements_input_hash_comment(tree_root)
    if args.refresh_input_hash:
        refresh_input_hash_headers()
        return

    audit_tracked_requirements(
        tree_root,
        expected_header,
        tracked_repo_files.tracked_build_backend_requirements_path(),
        tracked_repo_files.tracked_runtime_requirements_path(),
    )


if __name__ == "__main__":
    main()
