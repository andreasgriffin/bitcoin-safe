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

from unittest.mock import Mock

import pytest
from pytestqt.qtbot import QtBot

from bitcoin_safe.category_info import CategoryInfo
from bitcoin_safe.gui.qt.category_manager.category_core import CategoryCore
from bitcoin_safe.gui.qt.category_manager.category_menu import CategoryComboBox
from bitcoin_safe.signals import Signals, WalletSignals
from bitcoin_safe.wallet import Wallet


@pytest.mark.parametrize("category_count", [0, 1, 2])
def test_manage_categories_preserves_filter(qtbot: QtBot, category_count: int) -> None:
    wallet_signals = WalletSignals()
    infos = [CategoryInfo(f"category {i}", 0, 0, 0, 0, 0) for i in range(category_count)]
    wallet_signals.get_category_infos.connect(lambda: infos)
    core = CategoryCore(wallet=Mock(spec=Wallet), signals=Signals(), wallet_signals=wallet_signals)
    combo = CategoryComboBox(core)
    qtbot.addWidget(combo)
    assert combo.count() == 0
    combo.show()
    qtbot.waitUntil(combo.isVisible)
    assert combo.count() == category_count + 3
    if category_count == 2:
        combo.setCurrentIndex(2)
        combo.activated[int].emit(2)

    previous_index = combo.currentIndex()
    manage_index = combo.count() - 1
    assert combo.itemData(manage_index - 1) is combo.ADD_CATEGORY_DATA
    assert combo.itemText(manage_index) == "Manage Categories"
    with qtbot.waitSignal(combo.manage_categories_requested):
        combo.setCurrentIndex(manage_index)
        combo.activated[int].emit(manage_index)
    assert combo.currentIndex() == previous_index
