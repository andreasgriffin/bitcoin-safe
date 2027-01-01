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

import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="requires POSIX bash")


@pytest.mark.parametrize(
    "result", ["failure", "cancelled", "skipped", "queued", "in_progress", "", "unknown"]
)
@pytest.mark.parametrize("workflow", ["BUILD_RESULT", "REPRO_RESULT"])
def test_merge_gate_blocks_unsuccessful_reusable_workflows(
    tmp_path: Path, workflow: str, result: str
) -> None:
    completed = run_gate(tmp_path, {workflow: result})
    assert completed.returncode == 1
    assert "blocking" in completed.stdout


@pytest.mark.parametrize(
    "result", ["failure", "cancelled", "skipped", "queued", "in_progress", "", "unknown"]
)
def test_merge_gate_blocks_unsuccessful_tests_on_main(tmp_path: Path, result: str) -> None:
    completed = run_gate(tmp_path, {"TEST_RESULT": result})
    assert completed.returncode == 1
    assert "tests:" in completed.stdout
    assert "blocking" in completed.stdout


def test_merge_gate_accepts_success_and_intentional_test_skip(tmp_path: Path) -> None:
    assert run_gate(tmp_path, {}).returncode == 0
    completed = run_gate(tmp_path, {"BASE_REF": "other", "TEST_RESULT": "skipped"})
    assert completed.returncode == 0
    assert "intentionally skipped" in completed.stdout
    assert run_gate(tmp_path, {"BASE_REF": "other"}).returncode == 1


def test_merge_gate_accepts_reproducibility_skip_without_label(tmp_path: Path) -> None:
    completed = run_gate(tmp_path, {"REPRO_REQUIRED": "false", "REPRO_RESULT": "skipped"})
    assert completed.returncode == 0
    assert "Build-Relevant label is absent" in completed.stdout


@pytest.mark.parametrize("result", ["success", "failure", "cancelled", ""])
def test_merge_gate_blocks_unexpected_reproducibility_result_without_label(
    tmp_path: Path, result: str
) -> None:
    completed = run_gate(tmp_path, {"REPRO_REQUIRED": "false", "REPRO_RESULT": result})
    assert completed.returncode == 1
    assert "blocking" in completed.stdout


def run_gate(tmp_path: Path, overrides: dict[str, str]) -> subprocess.CompletedProcess[str]:
    workflow = yaml.safe_load(Path(".github/workflows/merge-gate.yml").read_text())
    script = workflow["jobs"]["merge-gate"]["steps"][0]["run"]
    env = os.environ | {
        "BUILD_RESULT": "success",
        "TEST_RESULT": "success",
        "REPRO_RESULT": "success",
        "REPRO_REQUIRED": "true",
        "BASE_REF": "main",
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
    }
    return subprocess.run(
        ["bash", "-eo", "pipefail", "-c", script], env=env | overrides, text=True, capture_output=True
    )
