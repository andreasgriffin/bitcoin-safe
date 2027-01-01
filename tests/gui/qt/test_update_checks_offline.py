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

import pytest
from bitcoin_safe_lib.async_tools.loop_in_thread import LoopInThread
from pytestqt.qtbot import QtBot

from bitcoin_safe.gui.qt.update_notification_bar import CheckState, UpdateNotificationBar
from bitcoin_safe.install_method import Installation, InstallMethod
from bitcoin_safe.signals import SignalsMin
from bitcoin_safe.update_applier import UpdateApplier


@pytest.mark.parametrize("method", [InstallMethod.unknown, InstallMethod.homebrew])
def test_update_check_uses_offline_release_fixture(
    qtbot: QtBot, loop_in_thread: LoopInThread, monkeypatch: pytest.MonkeyPatch, method: InstallMethod
) -> None:
    applier = UpdateApplier(system="Linux", env={})
    applier.installation = Installation(method, "test")
    monkeypatch.setattr("bitcoin_safe.gui.qt.update_notification_bar.UpdateApplier", lambda: applier)
    bar = UpdateNotificationBar(SignalsMin(), loop_in_thread, proxies=None)
    qtbot.addWidget(bar)

    with qtbot.waitSignal(bar.signal_check_finished, timeout=10_000):
        bar.check_and_make_visible()

    assert bar.check_state == CheckState.checked
    assert bar.upstream_version == "99.0.0"
    assert bar.is_new_version_available()
    if method == InstallMethod.homebrew:
        assert not bar.assets
        assert bar.is_update_available()
    else:
        assert bar.is_update_available() == bool(bar.assets)
