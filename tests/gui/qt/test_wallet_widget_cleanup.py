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

from unittest.mock import Mock

import bdkpython as bdk
import pytest
from PyQt6 import sip
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QBrush, QColor, QStandardItem
from PyQt6.QtWidgets import QCheckBox
from pytestqt.qtbot import QtBot

from bitcoin_safe.category_info import CategoryInfo
from bitcoin_safe.fx import FX
from bitcoin_safe.gui.qt.address_list import AddressList
from bitcoin_safe.gui.qt.category_manager.category_core import CategoryCore
from bitcoin_safe.gui.qt.category_manager.category_list import CategoryList, CategoryListWithToolbar
from bitcoin_safe.gui.qt.category_manager.category_manager import CategoryManager
from bitcoin_safe.gui.qt.my_treeview import MyItemDataRole
from bitcoin_safe.gui.qt.ui_tx.columns import SourceSelection
from bitcoin_safe.gui.qt.ui_tx.header_widget import HeaderWidget
from bitcoin_safe.gui.qt.ui_tx.recipients import Recipients, RecipientWidget
from bitcoin_safe.gui.qt.utxo_list import UTXOList, UtxoListWithToolbar
from bitcoin_safe.pythonbdk_types import OutPoint
from bitcoin_safe.signals import Signals, UpdateFilter, WalletFunctions, WalletSignals
from bitcoin_safe.wallet import Wallet
from tests.helpers import TestConfig as ConfigForTest


def test_category_balances_reset_foreground_when_funded(qtbot: QtBot) -> None:
    config = ConfigForTest()
    signals = Signals()
    wallet_signals = WalletSignals()
    wallet = Mock(spec=Wallet)
    wallet.network = bdk.Network.REGTEST
    categories = [CategoryInfo("Savings", 0, 0, 0, 0, 0)]
    wallet_signals.get_category_infos.connect(lambda: categories)
    fx = FX(config=config, loop_in_thread=None, update_rates=False)
    core = CategoryCore(wallet=wallet, signals=signals, wallet_signals=wallet_signals)
    tree = CategoryList(config=config, fx=fx, category_core=core, signals=signals)
    qtbot.addWidget(tree)
    tree.force_full_ui_creation()
    columns = (tree.Columns.TXO_BALANCE, tree.Columns.UTXO_BALANCE, tree.Columns.FIAT_UTXO_BALANCE)

    for balance in (0, 1234, 0):
        categories[0] = CategoryInfo("Savings", 0, 0, 0, balance, balance)
        tree.refresh_row(categories[0], 0)
        for column in columns:
            item = tree._source_model.item(0, column)
            assert item is not None
            expected = None if balance else QBrush(QColor(127, 127, 127))
            assert item.data(Qt.ItemDataRole.ForegroundRole) == expected

    tree.close()
    fx.close()


def test_address_balances_reset_foreground_when_funded(qtbot: QtBot) -> None:
    config = ConfigForTest()
    signals = Signals()
    fx = FX(config=config, loop_in_thread=None, update_rates=False)
    tree = AddressList(config=config, fx=fx, wallet_functions=WalletFunctions(signals))
    qtbot.addWidget(tree)
    tree._source_model.appendRow([QStandardItem() for _ in tree.Columns])
    wallet = Mock(spec=Wallet)
    wallet.network = bdk.Network.REGTEST
    wallet.labels = Mock()
    wallet.labels.get_category.return_value = ""
    wallet.get_label_for_address.return_value = ""
    wallet.get_involved_txids.return_value = []

    for balance in (0, 1234, 0):
        wallet.get_addr_balance.return_value.total = balance
        tree.refresh_row("address", 0, wallet=wallet, dict_fulltxdetail={})
        for column in (tree.Columns.COIN_BALANCE, tree.Columns.FIAT_BALANCE):
            item = tree._source_model.item(0, column)
            assert item is not None
            expected = None if balance else QBrush(QColor(127, 127, 127))
            assert item.data(Qt.ItemDataRole.ForegroundRole) == expected

    tree.close()
    fx.close()


def test_closing_recipient_disconnects_label_editor(qtbot: QtBot) -> None:
    signals = Signals()
    wallet_functions = WalletFunctions(signals)
    first = RecipientWidget(fx=None, wallet_functions=wallet_functions, network=bdk.Network.REGTEST)
    second = RecipientWidget(fx=None, wallet_functions=wallet_functions, network=bdk.Network.REGTEST)
    qtbot.addWidget(first)
    qtbot.addWidget(second)
    initial_receivers = signals.receivers(signals.any_wallet_updated)

    first.close()
    assert signals.receivers(signals.any_wallet_updated) == initial_receivers - 2
    sip.delete(first.label_line_edit.category_edit)
    signals.any_wallet_updated.emit(UpdateFilter(refresh_all=True))
    assert second.label_line_edit.category() == ""

    second.close()
    assert signals.receivers(signals.any_wallet_updated) == 0


@pytest.mark.parametrize("list_type", ["utxo", "category"])
def test_closing_list_toolbar_disconnects_wallet_and_fx_signals(qtbot: QtBot, list_type: str) -> None:
    config = ConfigForTest()
    signals = Signals()
    fx = FX(config=config, loop_in_thread=None, update_rates=False)
    if list_type == "utxo":
        tree = UTXOList(config=config, wallet_functions=WalletFunctions(signals), outpoints=[], fx=fx)
        toolbar = UtxoListWithToolbar(tree, config)
    else:
        tree = CategoryList(config=config, fx=fx, category_core=None, signals=signals)
        toolbar = CategoryListWithToolbar(tree, config)
    qtbot.addWidget(toolbar)

    assert signals.receivers(signals.any_wallet_updated) == 2
    assert fx.receivers(fx.signal_data_updated) == 1
    toolbar.close()
    assert signals.receivers(signals.any_wallet_updated) == 0
    assert signals.receivers(signals.language_switch) == 0
    assert signals.receivers(signals.currency_switch) == 0
    assert fx.receivers(fx.signal_data_updated) == 0
    signals.any_wallet_updated.emit(UpdateFilter(refresh_all=True))
    fx.signal_data_updated.emit()
    fx.close()


@pytest.mark.parametrize(
    "key, modifiers",
    [
        (Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier),
        (Qt.Key.Key_W, Qt.KeyboardModifier.ControlModifier),
    ],
)
def test_category_manager_can_reopen_after_shortcut(
    qtbot: QtBot, key: Qt.Key, modifiers: Qt.KeyboardModifier
) -> None:
    config = ConfigForTest()
    signals = Signals()
    wallet_signals = WalletSignals()
    wallet = Mock(spec=Wallet)
    wallet.id = "test"
    wallet.network = bdk.Network.REGTEST
    categories = [CategoryInfo("first", 0, 0, 0, 0, 0)]
    wallet_signals.get_category_infos.connect(lambda: categories)
    fx = FX(config=config, loop_in_thread=None, update_rates=False)
    core = CategoryCore(wallet=wallet, signals=signals, wallet_signals=wallet_signals)
    manager = CategoryManager(config=config, fx=fx, category_core=core, wallet_id=wallet.id)
    qtbot.addWidget(manager)
    with qtbot.waitExposed(manager):
        manager.show()
    manager.activateWindow()
    qtbot.waitUntil(manager.isActiveWindow)
    manager.category_list.setFocus()
    qtbot.keyClick(manager.focusWidget() or manager, key, modifier=modifiers)
    qtbot.waitUntil(manager.isHidden)

    manager.show()
    qtbot.waitUntil(manager.isVisible)
    assert manager.category_list_with_toolbar.parent() is manager
    assert manager.category_list_with_toolbar.searchable_list is manager.category_list
    categories.append(CategoryInfo("second", 0, 0, 0, 0, 0))
    signals.any_wallet_updated.emit(UpdateFilter(refresh_all=True))
    assert manager.category_list.model().rowCount() == 2

    manager.close()
    assert manager.isHidden()
    assert signals.receivers(signals.any_wallet_updated) == 0
    assert fx.receivers(fx.signal_data_updated) == 0
    fx.close()


@pytest.mark.parametrize("tx_type", ["creator", "viewer"])
def test_transaction_widget_disconnects_updates_on_close(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, tx_type: str
) -> None:
    from bitcoin_safe_lib.bitcoin_data.data import Data, DataType

    from bitcoin_safe.gui.qt.qt_wallet import create_tx_viewer
    from bitcoin_safe.gui.qt.ui_tx.ui_tx_creator import UITx_Creator
    from bitcoin_safe.gui.qt.ui_tx.ui_tx_viewer import UITx_Viewer
    from bitcoin_safe.mempool_manager import MempoolManager
    from tests.non_gui.test_psbt_util import p2wsh_psbt_0_1of1

    config = ConfigForTest()
    config.network = bdk.Network.REGTEST
    signals = Signals()
    wallet_functions = WalletFunctions(signals)
    fx = FX(config=config, loop_in_thread=None, update_rates=False)
    mempool = MempoolManager(config.network_config, signals, None)
    widget_class = UITx_Creator if tx_type == "creator" else UITx_Viewer
    calls: list[UITx_Creator | UITx_Viewer] = []
    original_update = widget_class.update_all_totals

    def record_update(widget: UITx_Creator | UITx_Viewer) -> None:
        calls.append(widget)
        original_update(widget)

    monkeypatch.setattr(widget_class, "update_all_totals", record_update)
    if tx_type == "creator":
        widget = UITx_Creator(mempool, fx, config, wallet_functions)
    else:
        data = Data(p2wsh_psbt_0_1of1, DataType.PSBT, bdk.Network.REGTEST)
        widget = create_tx_viewer(
            config, wallet_functions, fx, mempool, bdk.Network.REGTEST, data, None, None
        )
    qtbot.addWidget(widget)
    calls.clear()
    signals.currency_switch.emit()
    assert calls == [widget]
    calls.clear()
    if isinstance(widget, UITx_Viewer):
        original_close = widget.label_line_edit.close

        def close_label() -> bool:
            signals.currency_switch.emit()
            widget.utxo_list.signal_finished_update.emit()
            return original_close()

        monkeypatch.setattr(widget.label_line_edit, "close", close_label)
    widget.close()
    assert calls == []
    calls.clear()
    signals.currency_switch.emit()
    assert calls == []
    mempool.close()
    fx.close()


def test_send_source_can_collapse_without_changing_selection(qtbot: QtBot) -> None:
    from bitcoin_safe.gui.qt.ui_tx.ui_tx_creator import UITx_Creator
    from bitcoin_safe.mempool_manager import MempoolManager
    from bitcoin_safe.tx import TxUiInfos

    config = ConfigForTest()
    config.network = bdk.Network.REGTEST
    signals = Signals()
    fx = FX(config=config, loop_in_thread=None, update_rates=False)
    mempool = MempoolManager(config.network_config, signals, None)
    creator = UITx_Creator(mempool, fx, config, WalletFunctions(signals))
    qtbot.addWidget(creator)
    creator.resize(1200, 600)
    creator.show()
    qtbot.waitUntil(lambda: creator._ui_well_defined)
    button = creator.button_toggle_source
    assert not button.isChecked()
    assert not button.text()
    assert button.toolTip() == "Show Inputs"
    show_icon = button.icon().pixmap(24, 24).toImage()
    assert not show_icon.isNull()
    assert button.parent() is creator.column_recipients.header_widget
    header = creator.column_recipients.header_widget

    def assert_title_centered() -> None:
        title = header.icon.geometry().united(header.label_title.geometry())
        left_gap = title.left() - creator.source_selection.geometry().right()
        right_gap = creator.recipients.add_recipient_button.geometry().left() - title.right()
        assert abs(left_gap - right_gap) <= 1

    assert_title_centered()
    center = button.mapTo(creator, button.rect().center())
    position = button.mapTo(creator, button.rect().topLeft())
    assert creator.column_inputs.isHidden()
    assert button.isVisible()
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(creator.column_inputs.isVisible)
    qtbot.waitUntil(
        lambda: creator.column_inputs.geometry().right() < creator.column_recipients.geometry().left()
    )

    assert button.rect().contains(button.mapFrom(creator, center))
    assert button.isChecked()
    assert not button.text()
    assert button.toolTip() == "Hide Inputs"
    hide_icon = button.icon().pixmap(24, 24).toImage()
    assert not hide_icon.isNull()
    assert hide_icon != show_icon
    assert button.isVisible()
    assert button.parent() is creator.column_inputs.header_widget
    assert (button.mapTo(creator, button.rect().topLeft()) - position).manhattanLength() <= 2
    outpoint = OutPoint.from_str(f"{'01' * 32}:0")
    creator.column_inputs.checkBox_manual_coin_select.setChecked(True)
    creator.set_selected_outpoints({outpoint})
    recipients_width = creator.column_recipients.width()
    button.click()
    qtbot.waitUntil(creator.column_inputs.isHidden)
    qtbot.waitUntil(lambda: creator.column_recipients.width() > recipients_width)
    assert_title_centered()
    qtbot.screenshot(creator, suffix="source_collapsed")
    assert creator.selected_outpoints == {outpoint}
    assert creator.column_inputs.checkBox_manual_coin_select.isChecked()
    assert button.isVisible()
    assert button.toolTip() == button.accessibleName() == "Show Inputs"
    creator.set_selected_outpoints({OutPoint.from_str(f"{i:064x}:0") for i in range(1, 6)})
    assert creator.source_selection.summary.isVisible()
    assert creator.source_selection.summary.text() == "5 UTXOs selected"
    qtbot.screenshot(creator, suffix="source_five_utxos")
    creator.column_inputs.checkBox_manual_coin_select.setChecked(False)
    assert creator.source_selection.combo.isVisible()
    creator.column_inputs.checkBox_manual_coin_select.setChecked(True)
    creator.set_selected_outpoints({outpoint})

    button.click()
    qtbot.waitUntil(creator.column_inputs.isVisible)
    qtbot.waitUntil(
        lambda: creator.column_inputs.geometry().right() < creator.column_recipients.geometry().left()
    )
    qtbot.screenshot(creator, suffix="source_expanded")
    assert creator.selected_outpoints == {outpoint}
    assert creator.column_inputs.checkBox_manual_coin_select.isChecked()
    assert button.isChecked()
    assert button.toolTip() == button.accessibleName() == "Hide Inputs"

    # Hiding inputs for one draft should only temporarily override the user's choice.
    for expanded in (True, False):
        button.setChecked(expanded)
        creator.set_ui(TxUiInfos())
        assert creator.column_inputs.isVisible() == expanded
        creator.set_ui(TxUiInfos(hide_entire_input_column=True))
        assert button.isHidden()
        assert creator.source_selection.isHidden()
        assert creator.column_inputs.isHidden()
        creator.set_ui(TxUiInfos())
        assert button.isVisible()
        assert creator.source_selection.isVisible()
        assert button.isChecked() == expanded
        assert creator.column_inputs.isVisible() == expanded

    button.click()
    assert creator.column_inputs.isVisible()
    creator.button_clear.click()
    assert creator.column_inputs.isHidden()
    assert button.isVisible()

    creator.close()
    mempool.close()
    fx.close()


def test_collapsed_source_shows_selected_categories(qtbot: QtBot) -> None:
    config = ConfigForTest()
    signals = Signals()
    wallet_signals = WalletSignals()
    wallet = Mock(spec=Wallet)
    wallet.network = bdk.Network.REGTEST
    categories = [CategoryInfo(name, 0, 0, 0, 0, 0) for name in ("Savings", "Spending")]
    wallet_signals.get_category_infos.connect(lambda: categories)
    fx = FX(config=config, loop_in_thread=None, update_rates=False)
    core = CategoryCore(wallet=wallet, signals=signals, wallet_signals=wallet_signals)
    category_list = CategoryList(config=config, fx=fx, category_core=core, signals=signals)
    manual_coin_select = QCheckBox()
    selected_outpoints: set[OutPoint] = set()
    selection = SourceSelection(category_list, manual_coin_select, selected_outpoints)
    qtbot.addWidget(selection)
    qtbot.addWidget(category_list)
    category_list.force_full_ui_creation()

    category_list.select_rows(
        [info.category for info in categories],
        category_list.key_column,
        role=MyItemDataRole.ROLE_CLIPBOARD_DATA,
    )
    qtbot.waitUntil(lambda: len(selection.categories()) == 2)
    assert selection.summary.text() == "2 categories"
    assert selection.currentWidget() is selection.summary
    assert all(info.category in selection.toolTip() for info in categories)
    selected_outpoints.add(OutPoint.from_str(f"{1:064x}:0"))
    manual_coin_select.setChecked(True)
    assert "1 UTXO selected" in selection.toolTip()
    selected_outpoints.update(OutPoint.from_str(f"{i:064x}:0") for i in range(1, 6))
    selection.refresh()
    assert "5 UTXOs selected" in selection.toolTip()
    assert all(info.category in selection.toolTip() for info in categories)

    category_list.select_rows(
        [categories[0].category], category_list.key_column, role=MyItemDataRole.ROLE_CLIPBOARD_DATA
    )
    assert selection.categories() == [categories[0].category]
    assert categories[0].category in selection.toolTip()
    assert "5 UTXOs selected" in selection.toolTip()
    category_list.select_rows([], category_list.key_column, role=MyItemDataRole.ROLE_CLIPBOARD_DATA)
    qtbot.waitUntil(lambda: not selection.categories())
    assert selection.toolTip() == "5 UTXOs selected"
    manual_coin_select.setChecked(False)
    assert selection.toolTip() == ""
    selection.show()
    assert selection.combo.isVisible()
    combo = selection.combo
    category_list.select_row_by_clipboard("Savings")
    assert combo.currentText() == "Savings"
    combo.showPopup()
    view = combo.view()
    qtbot.waitUntil(view.isVisible)
    assert combo.count() == 2
    index = view.model().index(combo.findText("Spending"), 0)
    assert view.viewport().rect().contains(view.visualRect(index).center())
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.visualRect(index).center())
    assert selection.categories() == ["Spending"]
    assert selection.combo.currentText() == "Spending"
    combo.showPopup()
    qtbot.waitUntil(view.isVisible)
    changed_texts: list[str] = []
    combo.currentTextChanged.connect(changed_texts.append)
    categories[1] = CategoryInfo("Spending", 0, 0, 0, 0, 1234)
    category_list.force_full_ui_creation()
    assert not changed_texts
    assert category_list.get_selected_category_infos() == [categories[1]]
    assert view.isVisible()
    assert combo.currentText() == "Spending"
    assert combo.count() == 2
    combo.hidePopup()

    original_width = combo.sizeHint().width()
    assert selection.sizeHint().width() == original_width
    longest = "Long-term travel savings"
    categories.insert(0, CategoryInfo(longest, 0, 0, 0, 0, 0))
    category_list.force_full_ui_creation()
    assert combo.count() == 3
    assert not combo.itemIcon(combo.findText(longest)).isNull()
    assert combo.sizeHint().width() > original_width
    assert selection.categories() == ["Spending"]
    assert combo.currentText() == "Spending"
    categories.pop(0)
    category_list.force_full_ui_creation()
    assert selection.categories() == ["Spending"]
    assert combo.currentText() == "Spending"
    assert combo.sizeHint().width() == original_width
    categories.reverse()
    category_list.force_full_ui_creation()
    assert selection.categories() == ["Spending"]
    assert combo.currentText() == "Spending"

    category_list.close()
    fx.close()


def test_recipients_disconnect_language_before_closing_boxes(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    signals = Signals()
    wallet_functions = WalletFunctions(signals)
    calls: list[Recipients] = []
    original_update = Recipients.updateUi

    def record_update(widget: Recipients) -> None:
        calls.append(widget)
        original_update(widget)

    monkeypatch.setattr(Recipients, "updateUi", record_update)
    first = Recipients(wallet_functions, bdk.Network.REGTEST, None, HeaderWidget())
    second = Recipients(wallet_functions, bdk.Network.REGTEST, None, HeaderWidget())
    qtbot.addWidget(first)
    qtbot.addWidget(second)
    box = first.add_recipient()
    original_close = box.close

    def close_box() -> bool:
        signals.language_switch.emit()
        return original_close()

    monkeypatch.setattr(box, "close", close_box)
    calls.clear()
    first.close()
    assert calls == [second]
    calls.clear()
    signals.language_switch.emit()
    assert calls == [second]
    second.close()
    calls.clear()
    signals.language_switch.emit()
    assert calls == []
