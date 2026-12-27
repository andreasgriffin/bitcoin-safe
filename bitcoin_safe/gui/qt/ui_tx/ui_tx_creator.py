#
# Bitcoin-Safe
# Copyright (C) 2025-2026 Andreas Griffin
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

import logging
from dataclasses import dataclass, field
from enum import Enum
from functools import partial
from html import escape
from math import ceil
from typing import Any, cast

import bdkpython as bdk
import numpy as np
from bitcoin_safe_lib.bitcoin_data.data import Data, DataType
from bitcoin_safe_lib.gui.qt.satoshis import format_fee_rate
from bitcoin_safe_lib.gui.qt.signal_tracker import SignalProtocol, SignalTools, SignalTracker
from bitcoin_safe_lib.gui.qt.spinning_button import SpinningButton
from bitcoin_safe_lib.gui.qt.util import question_dialog
from bitcoin_safe_lib.storage import BaseSaveableClass, filtered_for_init
from bitcoin_safe_lib.util import clean_list, time_logger
from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QShowEvent
from PyQt6.QtWidgets import (
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QWidget,
)

from bitcoin_safe.constants import APP_NAME, MIN_RELAY_FEE
from bitcoin_safe.execute_config import GENERAL_RBF_AVAILABLE
from bitcoin_safe.foreign_utxo import ForeignUtxo
from bitcoin_safe.foreign_utxo_resolver import collect_foreign_parents, resolve_foreign_outpoints
from bitcoin_safe.fx import FX
from bitcoin_safe.gui.qt.block_change_signals import BlockChangesSignals
from bitcoin_safe.gui.qt.category_manager.category_core import CategoryCore
from bitcoin_safe.gui.qt.category_manager.category_list import CategoryList
from bitcoin_safe.gui.qt.tx_tools import TxTools
from bitcoin_safe.gui.qt.ui_tx.columns import (
    ColumnFee,
    ColumnInputs,
    ColumnRecipients,
    SourceSelection,
    SourceToggleButton,
)
from bitcoin_safe.gui.qt.ui_tx.ui_tx_base import UITx_Base
from bitcoin_safe.gui.qt.util import approve_previous_transaction_download, svg_tools
from bitcoin_safe.gui.qt.warning_bars import LinkingWarningBar
from bitcoin_safe.outpoint_parser import parse_outpoints

from ....config import UserConfig
from ....mempool_manager import MempoolManager, TxPrio, explorer_settings, fetch_missing_previous_transactions
from ....psbt_util import FeeInfo, FeeRate, TxWeight, weight_to_vsize
from ....pythonbdk_types import (
    OutPoint,
    PythonUtxo,
    Recipient,
    TransactionDetails,
    TxOut,
    UtxosForInputs,
)
from ....signals import (
    UpdateFilter,
    UpdateFilterReason,
    WalletFunctions,
)
from ....tx import HiddenTxUiInfos, TxInputInfo, TxUiInfos, calc_minimum_rbf_fee_info
from ....wallet import (
    ToolsTxUiInfo,
    TxConfirmationStatus,
    TxStatus,
    Wallet,
    get_tx_details,
    get_wallets,
)
from ....wallet_aggregation import collect_known_outputs
from ..dialog_import import ImportDialog
from ..my_treeview import MyItemDataRole
from ..util import HLine, Message, MessageType
from ..utxo_list import UTXOList, UtxoListWithToolbar
from ..wrappers import Menu
from .recipients import RecipientBox, RecipientWidget

logger = logging.getLogger(__name__)


class RefreshCounterKey(Enum):
    FEE_SPIN = "fee_spin"
    UTXO_SELECTION = "utxo_selection"
    CATEGORY_SELECTION = "category_selection"
    AMOUNT_CHANGE = "amount_change"
    ADDRESS_CHANGE = "address_change"


@dataclass
class RefreshCounters:
    counts: dict[RefreshCounterKey, int] = field(
        default_factory=lambda: {key: 0 for key in RefreshCounterKey},
    )

    def bump(self, key: RefreshCounterKey) -> None:
        if key in self.counts:
            self.counts[key] += 1

    def snapshot(self) -> dict[str, int]:
        return {key.value: count for key, count in self.counts.items()}

    def reset(self) -> None:
        for key in self.counts:
            self.counts[key] = 0


class UITx_Creator(UITx_Base, BaseSaveableClass):
    VERSION = "0.0.0"
    known_classes = {
        **BaseSaveableClass.known_classes,
        UtxoListWithToolbar.__name__: UtxoListWithToolbar,
        CategoryList.__name__: CategoryList,
        TxUiInfos.__name__: TxUiInfos,
        ForeignUtxo.__name__: ForeignUtxo,
    }

    signal_input_changed = cast(SignalProtocol[[]], pyqtSignal())
    signal_create_tx = cast(SignalProtocol[[TxUiInfos]], pyqtSignal(TxUiInfos))

    @staticmethod
    def cls_kwargs(
        wallet_functions: WalletFunctions,
        config: UserConfig,
        mempool_manager: MempoolManager,
        fx: FX,
    ):
        return {
            "wallet_functions": wallet_functions,
            "config": config,
            "mempool_manager": mempool_manager,
            "fx": fx,
        }

    def __init__(
        self,
        mempool_manager: MempoolManager,
        fx: FX,
        config: UserConfig,
        wallet_functions: WalletFunctions,
        category_core: CategoryCore | None = None,
        opportunistic_coin_select: bool = False,
        manual_coin_select: bool = False,
        tx_ui_infos: TxUiInfos | None = None,
        category_list: CategoryList | None = None,
        utxo_list_with_toolbar: UtxoListWithToolbar | None = None,
        foreign_inputs: dict[str, ForeignUtxo] | None = None,
        selected_outpoints: list[str] | None = None,
        parent=None,
    ) -> None:
        """Initialize instance."""
        super().__init__(
            config=config,
            fx=fx,
            wallet_functions=wallet_functions,
            mempool_manager=mempool_manager,
            parent=parent,
        )
        self.wallet: Wallet | None = category_core.wallet if category_core else None
        self._ui_well_defined = False
        self.initial_tx_ui_infos = tx_ui_infos
        self._signal_tracker_wallet_signals = SignalTracker()
        self._refresh_counters: RefreshCounters | None = None
        self._refresh_counters_enabled = False
        # Track input-change reasons so fee/amount recomputation happens once per burst.
        self._input_changes_pending: set[RefreshCounterKey] = set()
        self._input_change_timer = QTimer(self)
        self._input_change_timer.setSingleShot(True)
        self._input_change_timer.timeout.connect(self._apply_input_changed)

        if category_list:
            self.category_list = category_list
            category_list.set_category_core(category_core=category_core)
        else:
            self.category_list = CategoryList(
                config=self.config,
                fx=self.fx,
                category_core=category_core,
                signals=self.signals,
            )
        self.category_list.setDragEnabled(False)
        self.category_list.setAcceptDrops(False)

        if utxo_list_with_toolbar:
            self.utxo_list = utxo_list_with_toolbar.utxo_list
            self.utxo_list_with_toolbar = utxo_list_with_toolbar
        else:
            self.utxo_list = UTXOList(
                config=self.config,
                wallet_functions=self.wallet_functions,
                outpoints=[],
                fx=self.fx,
                sort_column=UTXOList.Columns.STATUS,
                sort_order=Qt.SortOrder.AscendingOrder,
            )

            self.utxo_list_with_toolbar = UtxoListWithToolbar(self.utxo_list, self.config, parent=self)

        self.foreign_inputs = {OutPoint.from_str(op): item for op, item in (foreign_inputs or {}).items()}
        self._import_generation = 0
        self._import_busy = False
        self.signal_tracker.connect(self.utxo_list.signal_remove_foreign_inputs, self.remove_foreign_inputs)
        # The draft owns the selection, even when a row disappears from the UTXO list.
        self.selected_outpoints: set[OutPoint] = set()
        if selected_outpoints is None and tx_ui_infos and not tx_ui_infos.hide_UTXO_selection:
            self.selected_outpoints.update(tx_ui_infos.inputs)
            self.selected_outpoints.update(tx_ui_infos.source_tx_inputs)
        for outpoint in selected_outpoints or []:
            try:
                self.selected_outpoints.add(OutPoint.from_str(outpoint))
            except ValueError:
                logger.warning("Ignoring invalid saved input selection: %s", outpoint)
        self.hidden_tx_infos = tx_ui_infos.hidden if tx_ui_infos else HiddenTxUiInfos()
        # The list projects this same set; selection updates must mutate it in place.
        self.utxo_list.authoritative_selection = self.selected_outpoints
        self.utxo_list.outpoints = list(
            dict.fromkeys(self.get_outpoints() + sorted(self.selected_outpoints, key=str))
        )

        self.searchable_list = self.utxo_list

        self.outer_widget_sub = QWidget(self)
        self.outer_widget_sub_layout = QHBoxLayout(self.outer_widget_sub)
        self.outer_widget_sub_layout.setContentsMargins(0, 0, 0, 0)  # Left, Top, Right, Bottom margins
        self.outer_widget_sub.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._layout.addWidget(self.outer_widget_sub, stretch=1)

        self.splitter = QSplitter()
        self.splitter.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.outer_widget_sub_layout.addWidget(self.splitter)

        #     return self.tabs_inputs
        self.column_inputs = ColumnInputs(
            category_list=self.category_list,
            widget_utxo_with_toolbar=self.utxo_list_with_toolbar,
            fx=self.fx,
            parent=self,
            allow_add_utxos=True,
        )
        self.column_inputs.header_widget.icon.hide()
        self.column_inputs.header_widget.label_title.hide()
        self.column_inputs.checkBox_auto_opportunistic_coin_select.clicked.connect(
            self.on_checkBox_opportunistic_coin_select
        )
        self.menu_add_source = Menu(self)
        self.signal_tracker.connect(
            cast(SignalProtocol[[]], self.menu_add_source.aboutToShow), self.update_add_source_menu
        )
        self.column_inputs.button_add_source.setMenu(self.menu_add_source)
        self.splitter.addWidget(self.column_inputs)
        self.column_inputs.hide()

        self.column_recipients = ColumnRecipients(
            fx=fx,
            wallet_functions=self.wallet_functions,
            parent=self,
            config=self.config,
            loop_in_thread=self.loop_in_thread,
        )
        self.button_toggle_source = SourceToggleButton(
            self.category_list,
            self.column_inputs.checkBox_manual_coin_select,
            self.selected_outpoints,
            self.column_recipients.header_widget,
        )
        self.button_toggle_source.toggled.connect(self._show_source)
        # Equal space on both sides centers the title until the controls need more room.
        self.source_controls = QHBoxLayout()
        self.column_recipients.header_widget.h_laylout.insertLayout(0, self.source_controls, 1)
        self.source_controls.addWidget(self.button_toggle_source)
        self.source_selection = SourceSelection(self.button_toggle_source)
        self.source_controls.addWidget(self.source_selection)
        self.source_controls.addStretch()
        self._cache_last_category: str | None = None
        self.recipients = self.column_recipients.recipients
        self.recipients.signal_address_text_changed.connect(self.on_signal_address_text_changed)

        self.column_fee = ColumnFee(
            wallet_functions=self.wallet_functions,
            mempool_manager=mempool_manager,
            fx=fx,
            parent=self,
            enable_approximate_fee_label=False,
            tx_status=self.get_tx_status(),
        )
        self.column_fee.action_set_nlocktime.toggled.connect(self._on_nlocktime_toggled)
        self.column_fee.nlocktime_group.signal_on_change.connect(self._on_nlocktime_changed)

        self.button_box = QDialogButtonBox()
        self.button_ok = SpinningButton(
            "",
            signal_stop_spinning=(
                _wallet_signal.finished_psbt_creation
                if self.wallet
                and (_wallet_signal := self.wallet_functions.wallet_signals.get(self.wallet.id))
                else None
            ),
            enabled_icon=svg_tools.get_QIcon("checkmark.svg"),
            timeout=20,
            svg_tools=svg_tools,
        )
        self.button_box.addButton(self.button_ok, QDialogButtonBox.ButtonRole.AcceptRole)
        if self.button_ok:
            self.button_ok.setDefault(True)
            self.button_ok.clicked.connect(self.create_tx)

        self.button_back = QPushButton()
        self.button_back.setIcon(svg_tools.get_QIcon("bi--arrow-left-short.svg"))
        self.button_box.addButton(self.button_back, QDialogButtonBox.ButtonRole.ResetRole)
        self.button_back.clicked.connect(self.navigate_tab_history_backward)

        self.button_clear = self.button_box.addButton(QDialogButtonBox.StandardButton.Reset)
        if self.button_clear:
            self.button_clear.setIcon(svg_tools.get_QIcon("bi--arrow-clockwise.svg"))
            self.button_clear.clicked.connect(self.clear_ui)
        self._show_reset_button = True

        self._layout.addWidget(HLine())
        self._layout.addWidget(self.button_box)

        self.splitter.addWidget(self.column_recipients)
        self.splitter.addWidget(self.column_fee)
        # Make sure it never collapses:
        self.reset_splitter_sizes()

        self.column_inputs.checkBox_auto_opportunistic_coin_select.setChecked(opportunistic_coin_select)
        self.column_inputs.checkBox_manual_coin_select.setChecked(manual_coin_select)

        self.set_category_core(category_core=category_core)
        self.updateUi()
        self.set_utxo_list_visible(manual_coin_select)

        # signals
        self.column_inputs.checkBox_manual_coin_select.checkStateChanged.connect(
            self.coin_selection_checkbox_state_change
        )
        self.signal_tracker.connect(self.mempool_manager.signal_data_updated, self.update_fee_rate_to_mempool)
        self.signal_tracker.connect(self.utxo_list.signal_selection_changed, self.on_utxo_selection_changed)
        self.recipients.signal_amount_changed.connect(self.on_signal_amount_changed)
        self.recipients.signal_added_recipient.connect(self.on_recipients_added)
        self.recipients.signal_removed_recipient.connect(self.on_recipients_removed)
        self.recipients.signal_recipients_imported.connect(self.on_recipients_imported)
        self.category_list.signal_selection_changed.connect(self.on_category_selection_changed)
        self.column_fee.fee_group.signal_fee_rate_change.connect(self.on_fee_rate_change)
        self.signal_tracker.connect(self.signals.language_switch, self.updateUi)
        self.signal_tracker.connect(self.signals.currency_switch, self.update_all_totals)
        self.signal_tracker.connect(self.signals.any_wallet_updated, self.on_wallet_updated)

        # must be after setting signals, to trigger signals when adding a recipient
        self.recipients.add_recipient()

    def _bump_refresh_counter(self, key: RefreshCounterKey) -> None:
        if self._refresh_counters is None:
            return
        self._refresh_counters.bump(key)

    def enable_refresh_counters(self) -> None:
        if self._refresh_counters_enabled:
            return
        self._refresh_counters_enabled = True
        if self._refresh_counters is None:
            self._refresh_counters = RefreshCounters()

    def refresh_counter_snapshot(self) -> dict[str, int]:
        if self._refresh_counters is None:
            return {}
        return self._refresh_counters.snapshot()

    def reset_splitter_sizes(self):
        """Reset splitter sizes."""
        self.splitter.setSizes([1, 10, 1])
        self.splitter.setCollapsible(self.splitter.indexOf(self.column_inputs), False)
        self.splitter.setCollapsible(self.splitter.indexOf(self.column_recipients), False)
        self.splitter.setCollapsible(self.splitter.indexOf(self.column_fee), False)
        # # No stretch: this pane won't grow or shrink
        self.splitter.setStretchFactor(self.splitter.indexOf(self.column_inputs), 2)
        self.splitter.setStretchFactor(self.splitter.indexOf(self.column_recipients), 1)
        self.splitter.setStretchFactor(self.splitter.indexOf(self.column_fee), 0)

    def _show_source(self, expanded: bool) -> None:
        button = self.button_toggle_source
        focused = button.hasFocus()
        hidden = button.isHidden()
        self.column_recipients.header_widget.h_laylout.setStretchFactor(
            self.source_controls, 0 if expanded else 1
        )
        layout = self.column_inputs.header_widget.h_laylout if expanded else self.source_controls
        layout.insertWidget(0, button)
        layout.insertWidget(1, self.source_selection)
        self.source_selection.setVisible(not hidden)
        self.column_inputs.setVisible(expanded and not hidden)
        button.setVisible(not hidden)
        if focused:
            button.setFocus()

    def dump(self) -> dict[str, Any]:
        """Dump."""
        d = super().dump()
        d["opportunistic_coin_select"] = (
            self.column_inputs.checkBox_auto_opportunistic_coin_select.isChecked()
        )
        d["manual_coin_select"] = self.column_inputs.checkBox_manual_coin_select.isChecked()
        d["utxo_list_with_toolbar"] = self.utxo_list_with_toolbar
        d["category_list"] = self.category_list
        tx_infos = self.get_tx_ui_infos()
        # Foreign snapshots are persisted once in foreign_inputs; selection is saved separately.
        tx_infos.inputs = {op: item for op, item in tx_infos.inputs.items() if item.psbt_input is None}
        d["tx_ui_infos"] = tx_infos
        d["foreign_inputs"] = {str(outpoint): item for outpoint, item in self.foreign_inputs.items()}
        d["selected_outpoints"] = sorted(str(op) for op in self.selected_outpoints)
        return d

    @classmethod
    def from_dump(cls, dct: dict, class_kwargs: dict | None = None):
        """From dump."""
        super()._from_dump(dct, class_kwargs=class_kwargs)
        return cls(**filtered_for_init(dct, cls))

    def set_category_core(self, category_core: CategoryCore | None):
        """Set category core."""
        self._signal_tracker_wallet_signals.disconnect_all()
        self.category_list.set_category_core(category_core)
        wallet = category_core.wallet if category_core else None
        if wallet is not self.wallet:
            self._import_generation += 1
            self._set_import_busy(False)
        self.wallet = wallet
        if self.wallet and (_wallet_signals := self.wallet_functions.wallet_signals.get(self.wallet.id)):
            self._signal_tracker_wallet_signals.connect(_wallet_signals.updated, self.update_with_filter)

        if self.wallet and (_wallet_signal := self.wallet_functions.wallet_signals.get(self.wallet.id)):
            self.button_ok.set_enable_signal(signal_stop_spinning=(_wallet_signal.finished_psbt_creation))

    def _on_nlocktime_toggled(self, checked: bool) -> None:
        """Update defaults when nLocktime UI is shown."""
        if not checked:
            self._on_nlocktime_changed()
            return
        self.column_fee.nlocktime_group.reset_ui(self._get_robust_height())
        self._on_nlocktime_changed()

    def _on_nlocktime_changed(self, *args: object) -> None:
        """Refresh warning bars when the nLocktime inputs change."""
        tx_ui_infos = self.get_tx_ui_infos()
        self._set_warning_bars(
            outpoints=list(tx_ui_infos.inputs.keys()),
            recipient_addresses=[recipient.address for recipient in self.recipients.recipients],
            tx_status=self.get_tx_status(),
            nlocktime=tx_ui_infos.nlocktime,
        )

    def _get_robust_height(self) -> int:
        return self.wallet.get_height() if self.wallet else super()._get_robust_height()

    def get_tx_status(self) -> TxStatus:
        """Get tx status."""
        return TxStatus(
            tx=None,
            chain_position=None,
            get_height=self._get_robust_height,
            fallback_confirmation_status=(TxConfirmationStatus.DRAFT),
        )

    def on_input_changed(self, reason: RefreshCounterKey = RefreshCounterKey.UTXO_SELECTION) -> None:
        """On input changed."""
        if reason == RefreshCounterKey.UTXO_SELECTION:
            self.button_toggle_source.update_description()
        if not self._input_change_timer.isActive():
            self._input_change_timer.start(50)
        self._input_changes_pending.add(reason)

    def _apply_input_changed(self) -> None:
        """Apply input changed."""
        if not self._input_changes_pending:
            return
        pending_reasons = set(self._input_changes_pending)
        self._input_changes_pending.clear()
        if self._refresh_counters_enabled and self._refresh_counters:
            for reason in pending_reasons:
                self._refresh_counters.bump(reason)
        fee_rate = self.column_fee.fee_group.spin_fee_rate.value()
        tx_ui_infos = self.get_tx_ui_infos()
        # set max values
        fee_info = self.estimate_fee_info(fee_rate=fee_rate, txinfos=tx_ui_infos)
        self.reapply_max_amounts(fee_amount=fee_info.fee_amount, txinfos=tx_ui_infos)
        self.column_fee.fee_group.set_fee_info(
            fee_info=fee_info,
        )

        if self.column_inputs.checkBox_manual_coin_select.isChecked():
            selected_categories = set([c.category for c in self.category_list.get_selected_category_infos()])
            self.utxo_list.set_filter_categories(selected_categories if selected_categories else None)

        # Send-max can change recipient amounts without changing the input snapshot.
        tx_ui_infos.recipients = self.recipients.recipients
        updated_fee_info = self.estimate_fee_info(fee_rate=fee_rate, txinfos=tx_ui_infos)

        # update fee infos (dependent on output amounts)
        self.update_opportunistic_checkbox()
        self.high_fee_rate_warning_label.update_fee_rate_warning(
            fee_rate=fee_rate,
            max_reasonable_fee_rate=self.mempool_manager.max_reasonable_fee_rate(),
            confirmation_status=TxConfirmationStatus.LOCAL,
        )
        self.handle_cpfp(txinfos=tx_ui_infos, fee_info=updated_fee_info)
        self.update_sending_source_totals(tx_ui_infos)
        self.update_recipients_totals()

        self._set_warning_bars(
            outpoints=list(tx_ui_infos.inputs.keys()),
            recipient_addresses=[recipient.address for recipient in self.recipients.recipients],
            tx_status=self.get_tx_status(),
            nlocktime=tx_ui_infos.nlocktime,
            fee_info=updated_fee_info,
        )

    def _set_warning_bars(
        self,
        outpoints: list[OutPoint],
        recipient_addresses: list[str],
        tx_status: TxStatus,
        nlocktime: int | None = None,
        fee_info: FeeInfo | None = None,
    ):
        """Set warning bars."""
        super()._set_warning_bars(
            outpoints=outpoints,
            recipient_addresses=recipient_addresses,
            tx_status=tx_status,
            nlocktime=nlocktime,
        )
        if fee_info is None:
            self.update_high_fee_warning_label()
        else:
            self._update_high_fee_warning_label(
                recipients=self.recipients, fee_info=fee_info, tx_status=tx_status
            )

    def showEvent(self, a0: QShowEvent | None):
        """ShowEvent."""
        if not self._ui_well_defined:
            self._ui_well_defined = True
            if self.initial_tx_ui_infos:
                try:
                    # the initial_tx_ui_infos can cause problems since the wallet
                    # state can have changed in the meantime, such that it requires full rbf
                    self.set_ui(
                        tx_ui_infos=self.initial_tx_ui_infos,
                        selected_outpoints=set(self.selected_outpoints),
                    )
                    if self.foreign_inputs:
                        self.show_all_inputs()
                except Exception as e:
                    logger.error(f"error in loading initial_tx_ui_infos {str(e)}")
                    self.clear_ui()
            elif self.foreign_inputs:
                selected = set(self.selected_outpoints)
                self.set_ui(TxUiInfos())
                self.show_all_inputs()
                self.set_selected_outpoints(selected)
            else:
                self.clear_ui()
        super().showEvent(a0)

    def on_fee_rate_change(self, fee_rate: float) -> None:
        """On fee rate change."""
        self.on_input_changed(RefreshCounterKey.FEE_SPIN)

    @time_logger
    def update_with_filter(self, update_filter: UpdateFilter) -> None:
        """Update with filter."""
        should_update = False
        if should_update or update_filter.refresh_all:
            should_update = True
        if should_update or update_filter.outpoints:
            should_update = True

        if not should_update:
            return

        logger.debug(f"{self.__class__.__name__} update_with_filter")
        self.on_input_changed_and_categories(RefreshCounterKey.UTXO_SELECTION)
        self.refresh_inputs()

    def update_recipients_totals(self):
        """Update recipients totals."""
        amount = self._get_total_non_change_output_amount(
            self.recipients.recipients,
        )
        self.column_recipients.totals.set_amount(amount)

    def update_sending_source_totals(self, txinfos: TxUiInfos | None = None) -> None:
        """Update sending source totals."""
        self.column_inputs.totals.set_amount(self.get_total_input_value(txinfos))

    def update_all_totals(self):
        """Update all totals."""
        self.update_sending_source_totals()
        self.update_recipients_totals()
        self.column_fee.updateUi()

    def updateUi(self) -> None:
        """UpdateUi."""
        super().updateUi()
        # translations
        self.column_inputs.updateUi()
        self.button_toggle_source.update_description()
        self.column_recipients.updateUi()
        self.column_fee.updateUi()
        self.button_ok.setText(self.tr("Create"))
        self.button_back.setText(self.tr("Back"))

        # non-output dependent  values
        self.update_opportunistic_checkbox()
        self.update_all_totals()
        self.column_fee.header_widget.syncWith(
            self.column_inputs.header_widget, self.column_recipients.header_widget
        )
        self.set_show_reset_button(self._show_reset_button)

    def update_opportunistic_checkbox(self):
        """Update opportunistic checkbox."""
        opportunistic_merging_threshold = self.opportunistic_merging_threshold()
        self.column_inputs.checkBox_auto_opportunistic_coin_select.setText(
            self.tr("Reduce future fees by merging UTXOs below {rate}").format(
                rate=format_fee_rate(opportunistic_merging_threshold, self.config.network)
            )
        )
        self.column_inputs.checkBox_auto_opportunistic_coin_select.setToolTip(
            self.tr(
                "Additional inputs may be added \nbelow {rate} to consolidate UTXOs and reduce future fees"
            ).format(rate=format_fee_rate(opportunistic_merging_threshold, self.config.network))
        )

    def navigate_tab_history_backward(self):
        """Return to the previously active tab."""

        self.signals.tab_history_backward.emit()

    def set_show_reset_button(self, visible: bool) -> None:
        """Show or hide the built-in reset action."""
        self._show_reset_button = visible
        if self.button_clear:
            self.button_clear.setVisible(visible)

    def on_signal_address_text_changed(self, recipient_widget: RecipientWidget):
        """On signal address text changed."""
        self.update_categories()
        self.on_input_changed(RefreshCounterKey.ADDRESS_CHANGE)

    def on_utxo_selection_changed(self) -> None:
        if self.utxo_list._currently_updating:
            return
        previous = set(self.selected_outpoints)
        self.selected_outpoints.difference_update(self.utxo_list.get_displayed_outpoints())
        self.selected_outpoints.update(self.utxo_list.get_selected_outpoints())
        if (previous - self.selected_outpoints) - set(self.get_outpoints()):
            QTimer.singleShot(0, self.refresh_inputs)
        self.on_input_changed(RefreshCounterKey.UTXO_SELECTION)

    def set_selected_outpoints(self, outpoints: set[OutPoint], *, scroll_to_last: bool = False) -> None:
        outpoints = set(outpoints)
        self.selected_outpoints.clear()
        self.selected_outpoints.update(outpoints)
        displayed = set(self.get_outpoints()) | self.foreign_inputs.keys() | self.selected_outpoints
        if displayed != set(self.utxo_list.outpoints):
            self.refresh_inputs()
        else:
            self.utxo_list.project_selection(scroll_to_last=scroll_to_last)
            self.utxo_list_with_toolbar.update_labels()
        self.on_input_changed(RefreshCounterKey.UTXO_SELECTION)

    def clear_utxo_list_selection(self):
        """Clear utxo list selection."""
        self.set_selected_outpoints(set())

    def on_category_selection_changed(self):
        """On category selection changed."""
        if self.column_inputs.checkBox_auto_opportunistic_coin_select.isChecked():
            self.coin_selection_checkbox_state_change()
        else:
            self.on_input_changed_and_categories(RefreshCounterKey.CATEGORY_SELECTION)

    def on_recipients_added(self, recipient_tab_widget: RecipientBox):
        """On recipients added."""
        self.on_input_changed_and_categories(RefreshCounterKey.AMOUNT_CHANGE)

    def on_recipients_removed(self):
        """On recipients removed."""
        self.on_input_changed_and_categories(RefreshCounterKey.AMOUNT_CHANGE)

    def on_recipients_imported(self) -> None:
        """Refresh transaction state after CSV imports."""
        self.on_input_changed_and_categories(RefreshCounterKey.AMOUNT_CHANGE)

    def on_signal_amount_changed(self, recipient_widget: Any):
        """On signal amount changed."""
        self.on_input_changed(RefreshCounterKey.AMOUNT_CHANGE)

    def on_input_changed_and_categories(self, reason: RefreshCounterKey = RefreshCounterKey.UTXO_SELECTION):
        """On input changed and categories."""
        self.on_input_changed(reason)
        self.update_categories()

    def update_high_fee_warning_label(self):
        """Update high fee warning label."""
        fee_rate = self.column_fee.fee_group.spin_fee_rate.value()
        fee_info = self.estimate_fee_info(fee_rate)
        self._update_high_fee_warning_label(
            recipients=self.recipients, fee_info=fee_info, tx_status=self.get_tx_status()
        )

    def update_categories(self):
        """Update categories."""
        if not self.wallet:
            return
        tx_ui_infos = self.get_tx_ui_infos()

        if not tx_ui_infos.inputs:
            return

        addresses = clean_list([recipient.address for recipient in self.recipients.recipients])
        if not addresses:
            return
        recipient_category = self.wallet.determine_recipient_category(tx_ui_infos.selected_utxos())

        if recipient_category == self._cache_last_category:
            return

        self._cache_last_category = recipient_category
        assigned_addresses = self.wallet.set_addresses_category_if_unused(
            recipient_category=recipient_category, addresses=addresses
        )

        self._set_warning_bars(
            outpoints=list(tx_ui_infos.inputs.keys()),
            recipient_addresses=[recipient.address for recipient in self.recipients.recipients],
            tx_status=self.get_tx_status(),
            nlocktime=tx_ui_infos.nlocktime,
        )

        self.wallet_functions.wallet_signals[self.wallet.id].updated.emit(
            UpdateFilter(addresses=assigned_addresses, reason=UpdateFilterReason.UnusedAddressesCategorySet)
        )

    def reset_fee_rate(self) -> None:
        """Reset fee rate."""
        self.column_fee.fee_group.set_spin_fee_value(self.mempool_manager.get_prio_fee_rates()[TxPrio.low])

    def _ensure_default_funded_category_selection(self) -> None:
        """Select a funded category when the send tab has no saved input selection.

        Example:
        - Fresh send tab: `TxUiInfos()` -> auto-pick the first funded category.
        - Restored manual coin selection: do nothing here because `set_ui()` restores the UTXOs.
        """
        if not self.wallet:
            return

        self.category_list.force_full_ui_creation()
        selected_categories = self.category_list.get_selected_category_infos()
        if selected_categories:
            return

        if self.category_list.select_first_funded_category(scroll_to_last=True):
            return

        self.category_list.select_row_by_clipboard(
            self.wallet.labels.get_default_category(), scroll_to_last=True
        )

    def clear_ui(self) -> None:
        """Clear ui."""
        self.button_toggle_source.setChecked(False)
        if not self.wallet:
            return
        with BlockChangesSignals([self.category_list]):
            # Example: "Reset" after selecting an empty default category should behave like a
            # fresh send tab, so clear the old category selection before `set_ui(TxUiInfos())`.
            self.category_list.select_rows(
                [], self.category_list.key_column, role=MyItemDataRole.ROLE_CLIPBOARD_DATA
            )

        with BlockChangesSignals([self.utxo_list]):
            self._import_generation += 1
            self._set_import_busy(False)
            self.foreign_inputs.clear()
            self.selected_outpoints.clear()
            self.column_inputs.upper_widget_category_selection.setVisible(True)
            self.refresh_inputs()
            self.set_ui(TxUiInfos())
            self.utxo_list.update_content()
        # Example: after reset, typing a new recipient address in the same category as the
        # previous draft should still re-apply that category.
        self._cache_last_category = None
        self.on_input_changed_and_categories(RefreshCounterKey.UTXO_SELECTION)
        self.hidden_tx_infos = HiddenTxUiInfos()

    def create_tx(self) -> None:
        """Create tx."""
        if not self.wallet or self._import_busy:
            return
        if (
            not self.column_inputs.checkBox_manual_coin_select.isChecked()
            and not self.category_list.get_selected_keys()
        ):
            Message(
                self.tr("Please select an input category on the left, that fits the transaction recipients."),
                parent=self,
            )
            self.wallet_functions.wallet_signals[self.wallet.id].finished_psbt_creation.emit()
            return

        tx_ui_infos = self.get_tx_ui_infos()

        if self.column_inputs.checkBox_manual_coin_select.isChecked():
            # Never silently fund a transaction from a subset of the intended inputs.
            unresolved = self.selected_outpoints - tx_ui_infos.inputs.keys()
            if unresolved:
                Message(
                    self.tr("Some selected inputs are unavailable."),
                    parent=self,
                    type=MessageType.Warning,
                )
                self.wallet_functions.wallet_signals[self.wallet.id].finished_psbt_creation.emit()
                return

        if self.column_inputs.checkBox_manual_coin_select.isChecked() and not tx_ui_infos.inputs:
            Message(
                self.tr(
                    "Select one or more UTXOs from the list on the left, "
                    'or uncheck "Select specific UTXOs" above to let '
                    "{app_name} pick the best coins for your transaction."
                ).format(app_name=APP_NAME),
                type=MessageType.Warning,
                parent=self,
            )
            self.wallet_functions.wallet_signals[self.wallet.id].finished_psbt_creation.emit()
            return

        wallets = get_wallets(self.wallet_functions)
        # Recheck current spendability and previous-output consistency for foreign inputs.
        foreign_outpoints = {op for op, item in tx_ui_infos.inputs.items() if item.psbt_input is not None}
        known = collect_known_outputs(foreign_outpoints, [self.wallet, *wallets])
        try:
            for outpoint, result in known.items():
                if isinstance(result, Exception):
                    raise result
                Wallet.validate_foreign_input(outpoint, tx_ui_infos.inputs[outpoint], result)
        except Exception as exc:
            Message(str(exc), parent=self, type=MessageType.Warning)
            self.wallet_functions.wallet_signals[self.wallet.id].finished_psbt_creation.emit()
            return
        minimum_fee_rate = (
            FeeRate.to_sats_per_vb(_fee_rate)
            if (_fee_rate := self.wallet.get_min_broadcast_fee_rate())
            else MIN_RELAY_FEE
        )

        if tx_ui_infos.fee_rate is not None and tx_ui_infos.fee_rate < minimum_fee_rate:
            if question_dialog(
                self.tr(
                    "Please change the fee rate to be at least {minimum},\n"
                    "otherwise you may not be able to broadcast it."
                ).format(minimum=format_fee_rate(minimum_fee_rate, network=self.config.network)),
                true_button=self.tr("Change fee rate"),
                false_button=self.tr("Keep fee rate"),
                title=self.tr("Fee rate too low"),
            ):
                self.wallet_functions.wallet_signals[self.wallet.id].finished_psbt_creation.emit()
                return

        # warn if multiple categories are combined
        category_dict = self.get_category_dict_of_addresses(
            [utxo.address for utxo in tx_ui_infos.selected_utxos()], wallets=wallets
        )
        if len(category_dict) > 1:
            Message(
                LinkingWarningBar.get_warning_text(category_dict),
                type=MessageType.Warning,
                parent=self,
            )
            if not question_dialog(
                self.tr("Do you want to continue, even though both coin categories become linkable?"),
                title="Category Linking",
            ):
                self.wallet_functions.wallet_signals[self.wallet.id].finished_psbt_creation.emit()
                return

        self.signal_create_tx.emit(tx_ui_infos)

    def update_fee_rate_to_mempool(self) -> None:
        "Do this only ONCE after the mempool data is fetched"
        if self.column_fee.fee_group.spin_fee_rate.value() == MIN_RELAY_FEE:
            self.reset_fee_rate()
        self.mempool_manager.signal_data_updated.disconnect(self.update_fee_rate_to_mempool)

    def _spendable_inputs(self) -> dict[OutPoint, TxInputInfo]:
        if not self.wallet:
            return {}
        wallets = [self.wallet, *[w for w in get_wallets(self.wallet_functions) if w != self.wallet]]
        known = collect_known_outputs(set(self.foreign_inputs), wallets)
        usable: dict[OutPoint, TxInputInfo] = {}
        for op, foreign in self.foreign_inputs.items():
            item = TxInputInfo(foreign.utxo, foreign.psbt_input, foreign.satisfaction_weight)
            try:
                evidence = known[op]
                if isinstance(evidence, Exception):
                    raise evidence
                Wallet.validate_foreign_input(op, item, evidence)
                usable[op] = item
            except Exception as exc:
                logger.debug("Foreign input %s unavailable: %s", op, exc)
        # Native wallet inputs take precedence over imported copies.
        usable.update({utxo.outpoint: TxInputInfo(utxo) for utxo in self.wallet.get_all_utxos()})
        if replacement := self.hidden_tx_infos.replace_tx:
            original = {OutPoint.from_bdk(txin.previous_output) for txin in replacement.input()}
            txos = self.wallet.get_all_txos_dict()
            usable.update({op: TxInputInfo(txos[str(op)]) for op in original if str(op) in txos})
        return usable

    def get_outpoints(self) -> list[OutPoint]:
        return sorted(self._spendable_inputs(), key=str)

    def _local_input_outpoints(self) -> set[OutPoint]:
        active = {utxo.outpoint for utxo in self.wallet.get_all_utxos()} if self.wallet else set()
        if replacement := self.hidden_tx_infos.replace_tx:
            active.update(OutPoint.from_bdk(txin.previous_output) for txin in replacement.input())
        return active

    def on_wallet_updated(self, update_filter: UpdateFilter) -> None:
        if self._ui_well_defined and self.foreign_inputs:
            self.refresh_inputs()
            self.on_input_changed(RefreshCounterKey.UTXO_SELECTION)

    def refresh_inputs(self) -> None:
        available = set(self.get_outpoints())
        displayed = available | self.foreign_inputs.keys() | self.selected_outpoints
        txouts = {op: item.utxo.txout for op, item in self.foreign_inputs.items()}
        if self.initial_tx_ui_infos:
            for op, info in self.initial_tx_ui_infos.inputs.items():
                if op in displayed:
                    txouts.setdefault(op, info.utxo.txout)
        wallet_ids = {op: item.wallet_id for op, item in self.foreign_inputs.items()}
        if self.wallet:
            for op, txout in txouts.items():
                if op not in wallet_ids and self.wallet.bdkwallet.is_mine(txout.script_pubkey):
                    wallet_ids[op] = self.wallet.id
        self.utxo_list.removable_outpoints = set(self.foreign_inputs)
        self.utxo_list.set_utxos(sorted(displayed, key=str), txouts, wallet_ids, available)
        if self.selected_outpoints - available:
            self.utxo_list.set_column_hidden(UTXOList.Columns.OUTPOINT, False)

    def on_checkBox_opportunistic_coin_select(self):
        """On checkBox opportunistic coin select."""
        self.coin_selection_checkbox_state_change()

    def update_add_source_menu(self) -> None:
        self.menu_add_source.clear()
        wallet_menu = self.menu_add_source.add_menu(self.tr("Import UTXOs from wallet"))
        wallets = [wallet for wallet in get_wallets(self.wallet_functions) if wallet != self.wallet]
        wallet_menu.add_action(
            self.tr("Add UTXOs from all open wallets"), partial(self.import_wallets_utxos, wallets)
        )
        wallet_menu.addSeparator()
        for wallet in wallets:
            wallet_menu.add_action(wallet.id, partial(self.import_wallet_utxos, wallet))
        wallet_menu.setEnabled(bool(wallets))
        self.menu_add_source.add_action(self.tr("Add foreign UTXOs"), self.click_add_utxo)
        self.menu_add_source.add_action(self.tr("Merge other PSBT"), self.click_merge_psbt)

    def remove_foreign_inputs(self, outpoints: list[OutPoint]) -> None:
        removed = set(outpoints) & self.foreign_inputs.keys()
        if not removed:
            return
        self._import_generation += 1
        self._set_import_busy(False)
        for outpoint in removed:
            del self.foreign_inputs[outpoint]
        self.selected_outpoints.difference_update(removed - self._local_input_outpoints())
        self.refresh_inputs()
        if not self.foreign_inputs:
            self.column_inputs.upper_widget_category_selection.setVisible(True)
        self.on_input_changed_and_categories(RefreshCounterKey.UTXO_SELECTION)

    def show_all_inputs(self) -> None:
        selected = set(self.selected_outpoints)
        with BlockChangesSignals([self.category_list]):
            self.category_list.select_rows(
                [], self.category_list.key_column, role=MyItemDataRole.ROLE_CLIPBOARD_DATA
            )
        self.column_inputs.checkBox_auto_opportunistic_coin_select.setChecked(False)
        self.column_inputs.checkBox_manual_coin_select.setChecked(True)
        self.utxo_list.set_filter_categories(None)
        self.column_inputs.upper_widget_category_selection.setHidden(True)
        self.set_selected_outpoints(selected)
        self.utxo_list.set_column_hidden(UTXOList.Columns.WALLET_ID, False)
        self.on_input_changed_and_categories(RefreshCounterKey.UTXO_SELECTION)

    def import_wallet_utxos(self, wallet: Wallet) -> None:
        self.import_wallets_utxos([wallet])

    def import_wallets_utxos(self, source_wallets: list[Wallet]) -> None:
        outpoints = list(
            dict.fromkeys(utxo.outpoint for wallet in source_wallets for utxo in wallet.get_all_utxos())
        )
        self.import_outpoints(outpoints, select=False, skip_spent=True)

    def _add_foreign_inputs(self, imported: dict[OutPoint, ForeignUtxo]) -> None:
        for op, item in imported.items():
            existing = self.foreign_inputs.get(op)
            if existing and existing.utxo.txout != item.utxo.txout:
                raise ValueError(f"{op}: previous output conflicts with imported metadata")
        for op, item in imported.items():
            self.foreign_inputs.setdefault(op, item)

    def _set_import_busy(self, busy: bool) -> None:
        self._import_busy = busy
        self.button_ok.setEnabled(not busy)
        self.column_inputs.set_inputs_enabled(
            not busy and not (self.initial_tx_ui_infos and self.initial_tx_ui_infos.utxos_read_only)
        )

    def import_outpoints(
        self,
        outpoints: list[OutPoint],
        select: bool,
        parse_errors: list[str] | None = None,
        psbt: bdk.Psbt | None = None,
        skip_spent: bool = False,
        source_inputs: dict[OutPoint, bdk.Input] | None = None,
    ) -> None:
        if not self.wallet or not outpoints or self._import_busy:
            return

        def check_psbt_conflicts() -> None:
            if psbt is not None and (conflicts := set(outpoints) & self.selected_outpoints):
                raise ValueError(
                    self.tr(
                        "The PSBT contains inputs already selected in the current transaction: {outpoints}"
                    ).format(outpoints=", ".join(sorted(map(str, conflicts))))
                )

        check_psbt_conflicts()
        wallet = self.wallet
        wallets = [wallet] + [other for other in get_wallets(self.wallet_functions) if other != wallet]
        local = {utxo.outpoint: utxo for utxo in wallet.get_all_utxos()}
        psbt_inputs = source_inputs or {}
        tx = psbt.extract_tx_unchecked_fee_rate() if psbt else None
        if psbt:
            psbt_inputs = dict(zip(outpoints, psbt.input(), strict=True))
            if len(psbt_inputs) != len(outpoints):
                raise ValueError("PSBT contains duplicate transaction inputs")
            # Validate local inputs too, even though the wallet supplies their metadata.
            for op in set(outpoints) & local.keys():
                supplied = psbt_inputs[op]
                if supplied.non_witness_utxo is not None:
                    previous = ForeignUtxo.previous_output(op, supplied)
                    if TxOut.from_bdk(previous) != local[op].txout:
                        raise ValueError(f"{op}: PSBT previous output conflicts with wallet data")
                if (
                    supplied.witness_utxo is not None
                    and TxOut.from_bdk(supplied.witness_utxo) != local[op].txout
                ):
                    raise ValueError(f"{op}: PSBT previous output conflicts with wallet data")
        foreign_points = list(set(outpoints) - local.keys())
        self._set_import_busy(True)
        generation = self._import_generation
        network = self.config.network
        settings = explorer_settings(self.mempool_manager.network_config)
        _, explorer, _ = settings

        def current() -> bool:
            return generation == self._import_generation and self.wallet is wallet

        def on_success(result: tuple[dict[OutPoint, ForeignUtxo], list[str]]) -> None:
            if not current() or self.config.network != network:
                return
            if download_txids and explorer_settings(self.mempool_manager.network_config) != settings:
                return
            imported, errors = result
            try:
                if psbt and (errors or set(imported) != set(foreign_points)):
                    raise ValueError("\n".join(errors) or "Some inputs could not be resolved")
                recipients = (
                    [Recipient.from_txout(output, self.config.network) for output in tx.output()]
                    if tx is not None
                    else []
                )
                check_psbt_conflicts()
                self._add_foreign_inputs(imported)
                valid_outpoints = (set(outpoints) & local.keys()) | imported.keys()
                if imported or psbt or (select and valid_outpoints):
                    self.show_all_inputs()
                    self.refresh_inputs()
                if select:
                    self.set_selected_outpoints(self.selected_outpoints | valid_outpoints)
                if psbt:
                    existing = [
                        r
                        for r in self.recipients.recipients
                        if r.address or r.amount or r.label or r.checked_max_amount
                    ]
                    self.recipients.recipients = existing + recipients
                    if not existing and not recipients:
                        self.recipients.add_recipient()
                    self._input_change_timer.stop()
                    self._apply_input_changed()
                if all_errors := (parse_errors or []) + errors:
                    Message("\n".join(all_errors), parent=self, type=MessageType.Warning)
            except Exception as exc:
                Message(
                    self.tr("Could not import inputs: {error}").format(error=exc),
                    parent=self,
                    type=MessageType.Warning,
                )

        def on_error(error: Any) -> None:
            if current():
                Message(
                    self.tr("Could not import inputs: {error}").format(error=error[1]),
                    parent=self,
                    type=MessageType.Warning,
                )

        def on_done(_: Any) -> None:
            if current():
                self._set_import_busy(False)

        try:
            existing_inputs = dict(self.foreign_inputs)
            known, parents = collect_foreign_parents(foreign_points, wallets, psbt_inputs, existing_inputs)
            download_txids = (
                {txid for txid, parent in parents.items() if parent is None} if explorer else set()
            )
            if download_txids and (
                not approve_previous_transaction_download(sorted(download_txids), explorer)
                or not current()
                or self.config.network != network
            ):
                on_done(None)
                return

            async def resolve() -> tuple[dict[OutPoint, ForeignUtxo], list[str]]:
                outputs, transactions = known, parents
                if download_txids and current() and self.config.network == network:
                    # Recheck local evidence after the modal dialog; never fetch newly missing TXIDs.
                    outputs, transactions = collect_foreign_parents(
                        foreign_points, wallets, psbt_inputs, existing_inputs
                    )
                    txids = download_txids & {txid for txid, parent in transactions.items() if parent is None}
                    transactions.update(
                        await fetch_missing_previous_transactions(
                            sorted(txids), self.mempool_manager, settings
                        )
                    )
                return resolve_foreign_outpoints(
                    wallet, wallets, outputs, transactions, psbt_inputs, existing_inputs, skip_spent
                )

            self.loop_in_thread.run_task(resolve(), on_success=on_success, on_error=on_error, on_done=on_done)
        except Exception as exc:
            on_done(None)
            if current():
                Message(
                    self.tr("Could not import inputs: {error}").format(error=exc),
                    parent=self,
                    type=MessageType.Warning,
                )

    def merge_psbt(self, psbt: bdk.Psbt) -> None:
        outpoints = [
            OutPoint.from_bdk(txin.previous_output) for txin in psbt.extract_tx_unchecked_fee_rate().input()
        ]
        self.import_outpoints(outpoints, select=True, psbt=psbt)

    def click_add_utxo(self) -> None:
        self.open_input_import_dialog(psbt_only=False)

    def click_merge_psbt(self) -> None:
        self.open_input_import_dialog(psbt_only=True)

    def open_input_import_dialog(self, psbt_only: bool) -> None:
        def process_input(s: str) -> None:
            if psbt_only:
                try:
                    data = Data.from_str(s, network=self.config.network, data_type=DataType.PSBT)
                    if not isinstance(data.data, bdk.Psbt):
                        raise ValueError(self.tr("Expected a PSBT"))
                    self.merge_psbt(data.data)
                except Exception as exc:
                    Message(
                        self.tr("Could not merge PSBT: {error}").format(error=exc),
                        parent=self,
                        type=MessageType.Warning,
                    )
                return
            outpoints, parse_errors = parse_outpoints(s, set())
            if outpoints:
                self.import_outpoints(outpoints, select=True, parse_errors=parse_errors)
            elif parse_errors:
                Message("\n".join(parse_errors), parent=self, type=MessageType.Warning)

        explorer_url = self.mempool_manager.network_config.mempool_url
        notice_text = self.tr(
            "Privacy notice: Bitcoin Safe first searches its locally available wallet data."
        )
        if explorer_url:
            explorer = f'<a href="{escape(explorer_url, quote=True)}">{escape(explorer_url)}</a>'
            notice_text += " " + self.tr(
                "If a previous transaction is not available locally, it downloads it from the configured "
                "block explorer ({explorer}). The server can see which transaction IDs are requested."
            ).format(explorer=explorer)
        else:
            notice_text += " " + self.tr(
                "No block explorer is configured, so missing transactions cannot be downloaded."
            )
        notice = QLabel(notice_text)
        notice.setWordWrap(True)
        notice.setTextFormat(Qt.TextFormat.RichText)
        notice.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        notice.setOpenExternalLinks(True)

        self._attached_import_dialog = ImportDialog(
            self.config.network,
            on_open=process_input,
            window_title=self.tr("Merge other PSBT") if psbt_only else self.tr("Add foreign UTXOs"),
            text_button_ok=self.tr("Load PSBT") if psbt_only else self.tr("Load UTXOs"),
            text_instruction_label=(
                self.tr("Paste a PSBT.")
                if psbt_only
                else self.tr("Enter one UTXO per line in the format txid:vout.")
            ),
            instruction_widget=notice,
            multiline=True,
            text_placeholder=self.tr("Paste a PSBT") if psbt_only else "txid:vout",
            file_filter=None if psbt_only else self.tr("Text files (*.txt);;All files (*)"),
            close_all_video_widgets=self.signals.close_all_video_widgets,
        )
        self._attached_import_dialog.show()

    def opportunistic_merging_threshold(self) -> float:
        """Calculates the ema fee rate from past transactions.

        Then it lowers this to the low prio mempool fee rate (if the high prio fee rate it is 10x higher than
        the min relay fee).
        """
        fee_rate = self.wallet.get_ema_fee_rate() if self.wallet else MIN_RELAY_FEE

        if self.mempool_manager.get_prio_fee_rates()[TxPrio.high] >= 10 * MIN_RELAY_FEE:
            # assume, fee_rate = 5 sat/vb.
            # And the mempool is empty. Then enevn the high prio fee rate is 1 sat/vb.
            # the opportunistic_merging_threshold should remain at 5 sat/vB.
            #
            # However if we are in a high fee environment,
            # then the opportunistic_merging should only occur if we are <=  low prio fee rate
            fee_rate = min(fee_rate, self.mempool_manager.get_prio_fee_rates()[TxPrio.low])
        return fee_rate

    def _select_minimum_number_utxos_no_fee(
        self, utxos_for_input: UtxosForInputs, send_value: int
    ) -> UtxosForInputs:
        """Select minimum number utxos no fee."""
        if utxos_for_input.spend_all_utxos or not utxos_for_input.utxos:
            return utxos_for_input

        utxo_values = np.array([utxo.value for utxo in utxos_for_input.utxos])
        sort_filter: list[int] = (np.argsort(utxo_values)[::-1]).tolist()  # type: ignore

        selected_utxos: list[PythonUtxo] = []
        for i in sort_filter:
            utxo = utxos_for_input.utxos[i]
            selected_utxos.append(utxo)
            if sum(utxo.value for utxo in selected_utxos) >= send_value:
                break

        return UtxosForInputs(
            utxos=selected_utxos,
            included_opportunistic_merging_utxos=utxos_for_input.included_opportunistic_merging_utxos,
            spend_all_utxos=utxos_for_input.spend_all_utxos,
        )

    def estimate_fee_info(self, fee_rate: float | None = None, txinfos: TxUiInfos | None = None) -> FeeInfo:
        """Estimate fee info."""
        recipients = self.recipients.recipients
        sent_values = [recipient.amount for recipient in recipients]
        if fee_rate is None:
            fee_rate = self.column_fee.fee_group.spin_fee_rate.value()

        txinfos = txinfos if txinfos is not None else self.get_tx_ui_infos()

        utxos_for_input = self._select_minimum_number_utxos_no_fee(
            UtxosForInputs(txinfos.selected_utxos(), spend_all_utxos=txinfos.spend_all_utxos),
            send_value=sum(sent_values),
        )

        inputs = [txinfos.inputs.get(utxo.outpoint) or TxInputInfo(utxo) for utxo in utxos_for_input.utxos]
        weight = TxWeight.from_recipients(
            inputs,
            recipients,
            self.config.network,
            self.wallet.bdkwallet if self.wallet else None,
            self.wallet.get_mn_tuple() if self.wallet else (1, 1),
        ).estimate()
        vsize = weight_to_vsize(weight)
        return FeeInfo(ceil(vsize * fee_rate), vsize, fee_amount_is_estimated=True, vsize_is_estimated=True)

    def get_tx_ui_infos(self, use_categories: bool | None = None) -> TxUiInfos:
        """Get tx ui infos."""
        infos = TxUiInfos()
        if not self.wallet:
            return infos

        infos.hidden = self.hidden_tx_infos

        use_categories = (
            use_categories
            if isinstance(use_categories, bool)
            else bool(not self.column_inputs.checkBox_manual_coin_select.isChecked())
        )

        for recipient in self.recipients.recipients:
            infos.add_recipient(recipient)

        # logger.debug(
        #     f"set psbt builder fee_rate {self.column_fee.fee_group.spin_fee_rate.value()}"
        # )
        fee_rate = self.column_fee.fee_group.spin_fee_rate.value()
        infos.set_fee_rate(fee_rate)
        infos.opportunistic_merge_utxos = (
            self.column_inputs.checkBox_auto_opportunistic_coin_select.isChecked()
            and fee_rate <= self.opportunistic_merging_threshold()
        )

        wallets = [self.wallet] if use_categories else get_wallets(self.wallet_functions)

        infos.categories = [info.category for info in self.category_list.get_selected_category_infos()]

        if use_categories:
            ToolsTxUiInfo.fill_utxo_dict_from_categories(
                infos,
                infos.categories,
                wallets,
            )

        if not use_categories:
            spendable = self._spendable_inputs()
            infos.inputs = {op: spendable[op] for op in self.selected_outpoints if op in spendable}
            infos.main_wallet_id = self.wallet.id
            infos.spend_all_utxos = True
            # Example: after reopening the app, `set_ui(...)` should show the advanced
            # UTXO picker again for a manual selection instead of switching back to categories.
            infos.hide_UTXO_selection = False

        infos.recipient_read_only = not self.recipients.allow_edit
        infos.utxos_read_only = not self.utxo_list.allow_edit or (
            not self._import_busy and not self.column_inputs.inputs_enabled()
        )
        infos.nlocktime = self.column_fee.nlocktime()
        return infos

    def get_global_xpub_dict(self, wallets: list[Wallet]) -> dict[str, tuple[str, str]]:
        """Get global xpub dict."""
        return {
            keystore.xpub: (keystore.fingerprint, keystore.key_origin)
            for wallet in wallets
            for keystore in wallet.keystores
        }

    def reapply_max_amounts(self, fee_amount: int, txinfos: TxUiInfos | None = None) -> None:
        """Reapply max amounts."""
        txinfos = txinfos if txinfos is not None else self.get_tx_ui_infos()
        total_input_value = self.get_total_input_value(txinfos)
        recipient_group_boxes = self.recipients.get_recipient_group_boxes()
        for recipient_group_box in recipient_group_boxes:
            recipient_group_box.recipient_widget.amount_spin_box.set_warning_maximum(total_input_value)

        recipient_group_boxes_max_checked = [
            recipient_group_box
            for recipient_group_box in recipient_group_boxes
            if recipient_group_box.recipient_widget.send_max_checkbox.isChecked()
        ]
        total_change_amount = max(
            0, self.get_total_change_amount(include_max_checked=False, txinfos=txinfos) - fee_amount
        )
        for recipient_group_box in recipient_group_boxes_max_checked:
            self.set_max_amount(
                recipient_group_box, total_change_amount // len(recipient_group_boxes_max_checked)
            )

    def get_total_input_value(self, txinfos: TxUiInfos | None = None) -> int:
        """Get total input value."""
        txinfos = txinfos if txinfos is not None else self.get_tx_ui_infos()
        total_input_value = sum(utxo.value for utxo in txinfos.selected_utxos() if utxo)
        return total_input_value

    def get_total_change_amount(
        self, include_max_checked: bool = False, txinfos: TxUiInfos | None = None
    ) -> int:
        """Get total change amount."""
        txinfos = txinfos if txinfos is not None else self.get_tx_ui_infos()
        total_input_value = sum(utxo.value for utxo in txinfos.selected_utxos() if utxo)

        total_output_value = sum(
            recipient.amount
            for recipient in txinfos.recipients
            if (recipient.checked_max_amount and include_max_checked) or not recipient.checked_max_amount
        )  # this includes the old value of the spinbox

        total_change_amount = total_input_value - total_output_value
        return total_change_amount

    def set_max_amount(self, recipient_group_box: RecipientBox, max_amount: int) -> None:
        """Set max amount."""
        with BlockChangesSignals([recipient_group_box]):
            recipient_group_box.recipient_widget.amount = max_amount

    def coin_selection_checkbox_state_change(self) -> None:
        """Coin selection checkbox state change."""
        self.set_utxo_list_visible(bool(self.column_inputs.checkBox_manual_coin_select.isChecked()))

        tx_ui_infos = self.get_tx_ui_infos(use_categories=True)
        # only coin select if checkBox_reduce_future_fees
        # otherwise the suer wants to do it himself
        if (
            self.column_inputs.checkBox_manual_coin_select.isChecked()
            and tx_ui_infos.opportunistic_merge_utxos
        ):
            # take the coin selection from the category to the utxo tab (but only if one is selected)
            self.set_coin_selection_in_sent_tab(tx_ui_infos)
        else:
            self.clear_utxo_list_selection()

    def set_utxo_list_visible(self, value: bool):
        """Set utxo list visible."""
        self.column_inputs.lower_widget_utxo_selection.setHidden(not value)
        if value:
            upper = self.category_list.sizeHint().height()
            self.column_inputs.v_splitter.setSizes([upper, max(upper, self.height() - upper)])

    def set_coin_selection_in_sent_tab(self, txinfos: TxUiInfos) -> None:
        """Set coin selection in sent tab."""
        if not self.wallet:
            return
        utxos_for_input = self.wallet.handle_opportunistic_merge_utxos(txinfos)

        self.set_selected_outpoints({utxo.outpoint for utxo in utxos_for_input.utxos}, scroll_to_last=True)

    def handle_conflicting_utxo(self, txinfos: TxUiInfos, available: set[OutPoint] | None = None) -> None:
        """Handle conflicting utxo."""
        if not self.wallet:
            return
        ##################
        # detect and handle rbf
        outpoints = set(txinfos.inputs)
        if available is not None:
            outpoints &= available
        conflicting_python_txos = self.wallet.get_conflicting_python_txos(outpoints)

        conflicting_txids = {
            conflicting_python_txo.is_spent_by_txid
            for conflicting_python_txo in conflicting_python_txos
            if conflicting_python_txo.is_spent_by_txid
        }

        tx_details = [self.wallet.get_tx(conflicting_txid) for conflicting_txid in conflicting_txids]
        chain_positions = [tx.chain_position for tx in tx_details if tx]

        conflicting_confirmed = set(
            [
                conflicting_python_utxo
                for conflicting_python_utxo, chain_position in zip(
                    conflicting_python_txos, chain_positions, strict=False
                )
                if chain_position.is_confirmed()
            ]
        )
        if conflicting_confirmed:
            Message(
                self.tr("The inputs {inputs} conflict with these confirmed txids {txids}.").format(
                    inputs=[utxo.outpoint for utxo in conflicting_confirmed],
                    txids=[utxo.is_spent_by_txid for utxo in conflicting_confirmed],
                ),
                parent=self,
            )
        conflicted_unconfirmed = set(conflicting_python_txos) - conflicting_confirmed
        if conflicted_unconfirmed:
            # RBF is going on
            # these involved txs i can do rbf

            # for each conflicted_unconfirmed, get all roots and dependents
            dependents_to_be_replaced: dict[str, TransactionDetails] = {}
            for utxo in conflicted_unconfirmed:
                if utxo.is_spent_by_txid:
                    for fulltx in self.wallet.get_fulltxdetail_and_dependents(
                        utxo.is_spent_by_txid, include_root_tx=False
                    ):
                        dependents_to_be_replaced[fulltx.txid] = fulltx.tx

            if dependents_to_be_replaced:
                Message(
                    self.tr(
                        "The unconfirmed dependent transactions {txids} will be "
                        "removed by this new transaction you are creating."
                    ).format(txids=dependents_to_be_replaced.keys()),
                    parent=self,
                )

            # for each conflicted_unconfirmed, get all roots and dependents
            txs_to_be_replaced: dict[str, TransactionDetails] = {}
            for utxo in conflicted_unconfirmed:
                if utxo.is_spent_by_txid:
                    for fulltx in self.wallet.get_fulltxdetail_and_dependents(utxo.is_spent_by_txid):
                        txs_to_be_replaced[fulltx.txid] = fulltx.tx

            fee_amount = sum((_tx_details.fee or 0) for _tx_details in txs_to_be_replaced.values())

            # because BumpFeeTxBuilder cannot build tx with too low fee,
            # we have to raise errors, if fee cannot be calculated
            fee_info = None
            if GENERAL_RBF_AVAILABLE:
                try:
                    builder_infos = self.wallet.create_psbt(txinfos)
                    fee_info = FeeInfo.estimate_segwit_fee_rate_from_psbt(builder_infos.psbt)
                except Exception:
                    pass
            else:
                if not txinfos.replace_tx and len(txs_to_be_replaced) == 1:
                    TxTools.add_replace_tx_to_txuiinfos(
                        replace_tx=list(txs_to_be_replaced.values()).pop().transaction, txinfos=txinfos
                    )
                assert txinfos.replace_tx, (
                    f"No replace_tx available in bdk. There are {len(conflicted_unconfirmed)=}"
                )
                replace_txid = str(txinfos.replace_tx.compute_txid())
                replace_tx_details, wallet = get_tx_details(
                    txid=replace_txid, wallet_functions=self.wallet_functions
                )
                if not replace_tx_details:
                    logger.error(f"Could not get tx_details of {replace_txid=} for rbf")
                    return
                fee_info = FeeInfo.from_txdetails(replace_tx_details)

            if not fee_info:
                raise Exception("General RBF is currently not provided by bdk")

            if fee_info.vsize_is_lower_bound:
                raise ValueError(self.tr("Cannot estimate the replacement transaction size for RBF."))

            min_rbf_fee_rate = calc_minimum_rbf_fee_info(
                fee_amount=fee_amount,
                new_tx_vsize=fee_info.vsize,
                mempool_manager=self.mempool_manager,
                fee_amount_is_estimated=False,
                vsize_is_estimated=fee_info.vsize_is_estimated,
            ).fee_rate()
            if not GENERAL_RBF_AVAILABLE:
                # the BumpFeeTxBuilder disallows the minimum rbf fee, and requires a slightly higer fee
                # the error message by BumpFeeTxBuilder is unfortunately
                # completely wrong (and giving a >=2*minimum_rbf_fee_rate)
                min_rbf_fee_rate += 0.1

            txinfos.fee_rate = max(
                txinfos.fee_rate if txinfos.fee_rate is not None else MIN_RELAY_FEE, min_rbf_fee_rate
            )

            self.column_fee.fee_group.set_fee_infos(
                fee_info=fee_info, tx_status=self.get_tx_status(), can_rbf_safely=False
            )  # False since, RBF doesnt apply for PSBT
            self.refresh_inputs()
            self.set_rbf_labels(
                conflicted_unconfirmed=conflicted_unconfirmed,
                current_fee=fee_info,
                min_fee_rate=txinfos.fee_rate,
            )
        else:
            self.set_rbf_labels(
                conflicted_unconfirmed=conflicted_unconfirmed, current_fee=None, min_fee_rate=None
            )

    def set_rbf_labels(
        self, conflicted_unconfirmed: set[PythonUtxo], current_fee: FeeInfo | None, min_fee_rate: float | None
    ):
        conflicing_txids = set(txo.is_spent_by_txid for txo in conflicted_unconfirmed if txo.is_spent_by_txid)

        self._set_rbf_notification_bar(
            current_fee=current_fee, min_fee_rate=min_fee_rate, conflicing_txids=conflicing_txids
        )
        self.column_fee.fee_group.set_rbf_label(
            current_fee=current_fee, min_fee_rate=min_fee_rate, conflicing_txids=conflicing_txids
        )

    def handle_cpfp(self, txinfos: TxUiInfos, fee_info: FeeInfo | None = None) -> None:
        """Handle cpfp."""
        parent_txids = set()
        # only assume it can be cpfp if the utxos are selected --> spend_all_utxos=True
        if txinfos.spend_all_utxos:
            utxos = txinfos.selected_utxos()
            parent_txids = set(utxo.outpoint.txid_str for utxo in utxos)

        self.set_cpfp_labels(
            parent_txids=parent_txids,
            this_fee_info=fee_info if fee_info is not None else self.estimate_fee_info(txinfos=txinfos),
            fee_group=self.column_fee.fee_group,
            chain_position=None,
        )

    def set_ui(self, tx_ui_infos: TxUiInfos, selected_outpoints: set[OutPoint] | None = None) -> None:
        """Set ui. An explicit selection from a saved draft takes precedence."""
        restoring_draft = selected_outpoints is not None
        if selected_outpoints is None:
            selected_outpoints = set(tx_ui_infos.inputs) | set(tx_ui_infos.source_tx_inputs)
        self._import_generation += 1
        self._set_import_busy(False)
        # prevent showEvent from interfering
        self._ui_well_defined = True
        self.initial_tx_ui_infos = tx_ui_infos
        self.hidden_tx_infos = tx_ui_infos.hidden

        # Saved inputs may now be spent; keep them as unavailable draft rows,
        # rather than interpreting them as a new replacement transaction.
        available = set(self.get_outpoints()) if restoring_draft and not tx_ui_infos.replace_tx else None
        self.handle_conflicting_utxo(txinfos=tx_ui_infos, available=available)
        self.handle_cpfp(tx_ui_infos)

        if tx_ui_infos.fee_rate is not None:
            self.column_fee.fee_group.set_spin_fee_value(tx_ui_infos.fee_rate)
        else:
            self.reset_fee_rate()
        chain_height = self._get_robust_height()
        self.column_fee.set_nlocktime(tx_ui_infos.nlocktime, chain_height)
        self.update_nlocktime_warning(tx_ui_infos.nlocktime, chain_height)

        # do first tab_changed, because it will set the utxo_list.select_rows
        hide_UTXO_selection = tx_ui_infos.hide_UTXO_selection in [True, None]
        self.column_inputs.checkBox_manual_coin_select.setChecked(not hide_UTXO_selection)

        self.reset_splitter_sizes()
        self.utxo_list.update_content()

        self.category_list.force_full_ui_creation()

        # Restore order:
        # - Category draft: reselect the saved categories.
        # - Manual coin selection: reselect the exact UTXOs and keep the matching categories selected
        #   so the filtered UTXO list still shows those rows after restore.
        # - Fresh send tab: no saved inputs -> fall back to the first funded category.
        categories = set(tx_ui_infos.categories or [])
        if not categories and tx_ui_infos.inputs and self.wallet:
            for utxo in tx_ui_infos.selected_utxos():
                categories.add(self.wallet.labels.get_category(utxo.address))
                categories.update(self.wallet.get_categories_for_txid(utxo.outpoint.txid_str))
        categories = clean_list(list(categories))
        if tx_ui_infos.categories and not tx_ui_infos.inputs and not selected_outpoints:
            hide_UTXO_selection = True

        self.column_inputs.checkBox_manual_coin_select.setChecked(not hide_UTXO_selection)

        if categories:
            self.category_list.select_rows(
                categories,
                column=self.category_list.key_column,
                role=MyItemDataRole.ROLE_CLIPBOARD_DATA,
                scroll_to_last=True,
            )
        else:
            self._ensure_default_funded_category_selection()

        # The exact manual selection wins even when some rows are unavailable.
        self.set_selected_outpoints(
            selected_outpoints if not hide_UTXO_selection else set(), scroll_to_last=True
        )
        self.refresh_inputs()

        self.button_toggle_source.setVisible(not tx_ui_infos.hide_entire_input_column)
        self.source_selection.setVisible(not tx_ui_infos.hide_entire_input_column)
        self.column_inputs.setVisible(
            not tx_ui_infos.hide_entire_input_column and self.button_toggle_source.isChecked()
        )
        if tx_ui_infos.hide_entire_input_column:
            self.splitter.setSizes([0, 1, 1])

        # do the recipients after the utxo list setting. otherwise setting the uxtos,
        # will reduce the sent amount to what is maximally possible, by the selected utxos
        self.recipients.set_allow_edit(not tx_ui_infos.recipient_read_only)
        self.recipients.recipients = tx_ui_infos.recipients
        if not self.recipients.recipients:
            self.recipients.add_recipient()

        self.utxo_list.set_allow_edit(not tx_ui_infos.utxos_read_only)
        self.column_inputs.set_inputs_enabled(not tx_ui_infos.utxos_read_only)
        source_tx_inputs = {
            op: item for op, item in tx_ui_infos.source_tx_inputs.items() if op in self.selected_outpoints
        }
        foreign_points = list(
            source_tx_inputs.keys() - self._local_input_outpoints() - self.foreign_inputs.keys()
        )
        if foreign_points:
            supplied = {op: item for op, item in source_tx_inputs.items() if item is not None}
            self.import_outpoints(foreign_points, select=False, source_inputs=supplied)

    def close(self):
        """Close."""
        self._import_generation += 1
        self.signal_tracker.disconnect_all()
        self._signal_tracker_wallet_signals.disconnect_all()
        SignalTools.disconnect_all_signals_from(self)

        self.column_recipients.close()
        self.category_list.close()
        self.utxo_list_with_toolbar.close()
        self.setParent(None)
        return super().close()
