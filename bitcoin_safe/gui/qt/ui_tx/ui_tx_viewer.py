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

import enum
import logging
from functools import partial
from html import escape
from time import time
from typing import Any, cast

import bdkpython as bdk
from bitcoin_safe_lib.async_tools.loop_in_thread import ExcInfo, MultipleStrategy
from bitcoin_safe_lib.bitcoin_data.data import Data, DataType
from bitcoin_safe_lib.gui.qt.signal_tracker import SignalProtocol, SignalTools
from bitcoin_safe_lib.gui.qt.spinning_button import SpinningButton
from bitcoin_safe_lib.gui.qt.util import question_dialog
from bitcoin_safe_lib.tx_util import serialized_to_hex
from PyQt6 import sip
from PyQt6.QtCore import QEvent, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QResizeEvent, QShowEvent
from PyQt6.QtWidgets import (
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from bitcoin_safe.address_comparer import AddressComparer, FuzzyMatch
from bitcoin_safe.broadcast_types import BroadcastCompletion, BroadcastOutcome, BroadcastRequest
from bitcoin_safe.client import Client
from bitcoin_safe.constants import LOCAL_TX_LAST_SEEN
from bitcoin_safe.execute_config import DEMO_MODE
from bitcoin_safe.fx import FX
from bitcoin_safe.gui.qt.hist_list import ButtonInfoType, button_info
from bitcoin_safe.gui.qt.labeledit import WalletLabelAndCategoryEdit
from bitcoin_safe.gui.qt.my_treeview import needs_frequent_flag
from bitcoin_safe.gui.qt.notification_bar import NotificationBar
from bitcoin_safe.gui.qt.packaged_tx_like import UiElements
from bitcoin_safe.gui.qt.sankey_bitcoin import SankeyData
from bitcoin_safe.gui.qt.transaction_pdf_export import ViewerTransactionPDFExporter
from bitcoin_safe.gui.qt.tx_export import TxExport
from bitcoin_safe.gui.qt.tx_signing_steps import TxSigningSteps
from bitcoin_safe.gui.qt.tx_tools import TxTools
from bitcoin_safe.gui.qt.tx_util import advance_tip_for_addresses, get_clients
from bitcoin_safe.gui.qt.ui_tx.toggle_button_group import ToggleButtonGroup
from bitcoin_safe.gui.qt.ui_tx.txid_label import TxidLabel
from bitcoin_safe.gui.qt.ui_tx.ui_tx_base import UITx_Base
from bitcoin_safe.gui.qt.util import svg_tools
from bitcoin_safe.gui.qt.warning_bars import PoisoningWarningBar
from bitcoin_safe.html_utils import html_f
from bitcoin_safe.input_signer_attribution import fingerprint_for_pubkey
from bitcoin_safe.keystore import KeyStore
from bitcoin_safe.labels import LabelType
from bitcoin_safe.locktime_estimation import is_nlocktime_already_valid
from bitcoin_safe.plugin_framework.plugins.chat_sync.client import SyncClient
from bitcoin_safe.tx import HiddenTxUiInfos, PostBroadcastEnum, short_tx_id

from ....config import UserConfig
from ....mempool_manager import MempoolManager
from ....psbt_util import (
    FeeInfo,
    PsbtInputVerification,
    PubKeyInfo,
    SigningInput,
    analyze_signing_inputs,
    group_signing_inputs,
    psbt_input_utxos,
    psbt_is_finalized,
    read_psbt,
    unsigned_tx_bytes,
)
from ....pythonbdk_types import (
    OutPoint,
    PythonUtxo,
    Recipient,
    TransactionDetails,
    TxOut,
    get_prev_outpoints,
)
from ....signals import (
    UpdateFilter,
    UpdateFilterReason,
    WalletFunctions,
)
from ....signer import (
    AbstractSignatureImporter,
    SignatureImporterClipboard,
    SignatureImporterFile,
    SignatureImporterQR,
    SignatureImporterUSB,
    SignatureImporterWallet,
    SignerIdentity,
)
from ....wallet import (
    ToolsTxUiInfo,
    TxConfirmationStatus,
    TxStatus,
    Wallet,
    get_tx_details,
    get_wallet_for_psbt_input,
    get_wallets,
)
from ..util import (
    HLine,
    Message,
    MessageType,
    add_to_buttonbox,
    caught_exception_message,
    clear_layout,
    set_margins,
    set_no_margins,
    should_process_theme_change,
    sort_id_to_icon,
)
from ..utxo_list import UtxoListWithToolbar
from .columns import BaseColumn, ColumnFee, ColumnInputs, ColumnRecipients, ColumnSankey

logger = logging.getLogger(__name__)


class ViewerPresentation(enum.Enum):
    standalone_tab = enum.auto()
    embedded_card = enum.auto()


class PSBTAlreadyBroadcastedBar(NotificationBar):
    def __init__(self, parent: QWidget | None = None) -> None:
        """Initialize instance."""
        super().__init__(
            text="",
            optional_button_text="",
            has_close_button=True,
            parent=parent,
        )
        self.set_background_base_color(QColor("lightblue"))

        self.optionalButton.setVisible(False)

        self.setVisible(False)

    def set(self, wallet_tx_details: TransactionDetails | None, wallet: Wallet | None, data: Data):
        """Set."""
        if isinstance(data.data, bdk.Psbt) and wallet_tx_details and wallet:
            self.setHidden(False)
            self.icon_label.setText(
                self.tr("This transaction {txid} was already signed and is in wallet {wallet}").format(
                    txid=short_tx_id(wallet_tx_details.txid), wallet=html_f(wallet.id, bf=True)
                )
            )
            return
        if isinstance(data.data, bdk.Transaction) and wallet_tx_details and wallet:
            if serialized_to_hex(wallet_tx_details.transaction.serialize()) != serialized_to_hex(
                data.data.serialize()
            ):
                self.setHidden(False)
                self.icon_label.setText(
                    self.tr(
                        "This transaction {txid} exists is in wallet {wallet} and the serializations of both differ."
                    ).format(txid=short_tx_id(wallet_tx_details.txid), wallet=html_f(wallet.id, bf=True))
                )
                return

        self.setHidden(True)
        self.icon_label.setText("")


BROADCAST_SPINNER_TIMEOUT_SECONDS = 20


class UITx_Viewer(UITx_Base):
    signal_updated_content: SignalProtocol[Data] = cast(Any, pyqtSignal(Data))
    signal_edit_tx = cast(SignalProtocol[[]], pyqtSignal())
    signal_broadcast_finished = cast(SignalProtocol[[]], pyqtSignal())

    def __init__(
        self,
        config: UserConfig,
        wallet_functions: WalletFunctions,
        fx: FX,
        widget_utxo_with_toolbar: UtxoListWithToolbar,
        network: bdk.Network,
        mempool_manager: MempoolManager,
        data: Data,
        client: Client | None = None,
        fee_info: FeeInfo | None = None,
        chain_position: bdk.ChainPosition | None = None,
        parent=None,
        focus_ui_element: UiElements = UiElements.none,
        hidden_tx_infos: HiddenTxUiInfos | None = None,
    ) -> None:
        """Initialize instance."""
        super().__init__(
            fx=fx,
            parent=parent,
            config=config,
            wallet_functions=wallet_functions,
            mempool_manager=mempool_manager,
        )
        self.focus_ui_element = focus_ui_element
        self.data = data
        self.network = network
        self.fee_info = fee_info
        self.client = client
        self.utxo_list_with_toolbar = widget_utxo_with_toolbar
        self.utxo_list = widget_utxo_with_toolbar.utxo_list
        self.chain_position = chain_position
        self._forced_update = False
        self._pending_update = True
        self._viewer_closed = False
        self._sankey_generation = 0
        self._poisoning_generation = 0
        self.hidden_tx_infos = hidden_tx_infos
        self.post_broadcast_action = PostBroadcastEnum.open_hist_list
        self._post_broadcast_consumed_txid: str | None = None
        self._broadcast_requests: dict[str, bdk.Transaction] = {}
        self._cached_output_sum: tuple[Data, int] | None = None
        self.presentation = ViewerPresentation.standalone_tab
        ##################
        self.searchable_list = widget_utxo_with_toolbar.utxo_list

        # address_poisoning
        self.address_poisoning_warning_bar = PoisoningWarningBar(signals_min=self.signals, parent=self)
        self._layout.addWidget(self.address_poisoning_warning_bar)

        # PSBTAlreadyBroadcastedBar
        self.psbt_already_broadcasted_bar = PSBTAlreadyBroadcastedBar(parent=self)
        self._layout.addWidget(self.psbt_already_broadcasted_bar)

        # tx label
        self.container_label = QWidget(self)
        container_label_layout = QHBoxLayout(self.container_label)
        container_label_layout.setContentsMargins(0, 0, 0, 0)  # Left, Top, Right, Bottom margins
        self.label_label = QLabel("")
        self.label_line_edit = WalletLabelAndCategoryEdit(
            wallet_functions=self.wallet_functions,
            get_label_ref=self.txid,
            label_type=LabelType.tx,
            parent=self,
            dismiss_label_on_focus_loss=False,
        )
        container_label_layout.addWidget(self.label_label)
        container_label_layout.addWidget(self.label_line_edit)
        self._layout.addWidget(self.container_label)

        # upper widget
        self.upper_widget = QWidget(self)
        self.upper_widget_layout = QHBoxLayout(self.upper_widget)
        set_no_margins(self.upper_widget_layout)
        self._layout.addWidget(self.upper_widget)
        self._layout.addWidget(HLine())

        # in out
        self.splitter = QSplitter()
        self.splitter.setObjectName(f"member of {self.__class__.__name__}")
        # button = QPushButton("Edit")
        # button.setFixedHeight(button.sizeHint().height())
        # button.setIcon(QIcon(icon_path("pen-padded.svg")))
        # button.setIconSize(QSize(16, 16))  # 24x24 pixels
        # button.clicked.connect(lambda: self.edit())
        # self.tabs_inputs_outputs.set_top_right_widget(button)
        self.upper_widget_layout.addWidget(self.splitter)

        # inputs
        self.column_inputs = ColumnInputs(
            category_list=None,
            widget_utxo_with_toolbar=widget_utxo_with_toolbar,
            fx=self.fx,
        )
        set_margins(
            self.column_inputs._layout,
            {
                Qt.Edge.LeftEdge: 0,
            },
        )
        self.splitter.addWidget(self.column_inputs)

        # outputs
        self.column_recipients = ColumnRecipients(
            fx=fx,
            wallet_functions=self.wallet_functions,
            allow_edit=False,
            config=self.config,
            loop_in_thread=self.loop_in_thread,
        )
        set_margins(
            self.column_recipients._layout,
            {
                Qt.Edge.LeftEdge: 0,
            },
        )
        self.recipients = self.column_recipients.recipients
        self.splitter.addWidget(self.column_recipients)

        self.txid_label = TxidLabel(config=self.config, parent=self)
        self.txid_label.set_txid(self.txid())
        self.header_button_group = ToggleButtonGroup(self)

        # sankey
        self.column_sankey = ColumnSankey(wallet_functions=self.wallet_functions, fx=self.fx, parent=self)
        self.column_sankey.sankey_bitcoin.signal_refresh_requested.connect(self._refresh_sankey)
        set_margins(
            self.column_sankey._layout,
            {
                Qt.Edge.LeftEdge: 0,
            },
        )
        self.splitter.addWidget(self.column_sankey)

        # fee_rate
        self.column_fee = ColumnFee(
            wallet_functions=self.wallet_functions,
            mempool_manager=self.mempool_manager,
            fx=fx,
            fee_info=fee_info,
            allow_edit=False,
            is_viewer=True,
            tx_status=self.get_tx_status(chain_position=chain_position),
        )
        self._place_header_controls(self.column_fee.header_widget)
        self.splitter.addWidget(self.column_fee)

        self.splitter.setCollapsible(self.splitter.indexOf(self.column_inputs), True)
        self.splitter.setCollapsible(self.splitter.indexOf(self.column_recipients), False)
        self.splitter.setCollapsible(self.splitter.indexOf(self.column_sankey), True)
        self.splitter.setCollapsible(self.splitter.indexOf(self.column_fee), False)
        # # No stretch: this pane won't grow or shrink
        self.splitter.setStretchFactor(self.splitter.indexOf(self.column_inputs), 2)
        self.splitter.setStretchFactor(self.splitter.indexOf(self.column_recipients), 1)
        self.splitter.setStretchFactor(self.splitter.indexOf(self.column_sankey), 1)
        self.splitter.setStretchFactor(self.splitter.indexOf(self.column_fee), 0)

        self.set_tab_focus(UiElements.default if focus_ui_element == UiElements.none else focus_ui_element)

        # progress bar  import export  flow container
        self.tx_singning_steps_container = QWidget(self)
        self.tx_singning_steps_container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.tx_singning_steps_container_layout = QVBoxLayout(self.tx_singning_steps_container)
        set_no_margins(self.tx_singning_steps_container_layout)
        self._layout.addWidget(self.tx_singning_steps_container)
        self.tx_singning_steps: TxSigningSteps | None = None

        # # txid and block explorers
        # self.blockexplorer_group = BlockExplorerGroup(tx.txid(), layout=self.right_sidebar_layout)
        self.export_data_simple = TxExport(
            data=self.data,
            network=self.network,
            signals_min=self.signals,
            loop_in_thread=self.loop_in_thread,
            parent=self,
            sync_client=get_clients(wallet_functions=self.wallet_functions, cls=SyncClient),
        )
        self.export_data_simple.button_export_file.pdf_exporter = ViewerTransactionPDFExporter(self)
        self.export_data_simple.button_export_file.signal_on_menu_updated.connect(
            self._on_export_file_menu_updated
        )
        self.export_data_simple.button_export_file.refresh_menu()
        self._layout.addWidget(self.export_data_simple)
        self.recipients.set_csv_toolbutton_visible(False)

        # buttons

        # Create the QDialogButtonBox
        self.buttonBox = QDialogButtonBox()

        # Create custom buttons
        self.button_edit_tx = add_to_buttonbox(
            self.buttonBox,
            "",
            button_info(ButtonInfoType.edit).icon_name,
            on_clicked=partial(self.edit, None),
            role=QDialogButtonBox.ButtonRole.ResetRole,
        )
        self.button_rbf = add_to_buttonbox(
            self.buttonBox,
            "",
            button_info(ButtonInfoType.rbf).icon_name,
            on_clicked=self.rbf,
            role=QDialogButtonBox.ButtonRole.ResetRole,
        )
        self.button_cpfp_tx = add_to_buttonbox(
            self.buttonBox,
            "",
            button_info(ButtonInfoType.cpfp).icon_name,
            on_clicked=self.cpfp,
            role=QDialogButtonBox.ButtonRole.ResetRole,
        )
        self.button_back = add_to_buttonbox(
            self.buttonBox,
            "",
            icon_name="bi--arrow-left-short-padded.svg",
            on_clicked=self.navigate_tab_history_backward,
            role=QDialogButtonBox.ButtonRole.ResetRole,
        )
        self.button_save_local_tx = add_to_buttonbox(
            self.buttonBox,
            "",
            "offline_tx-padded.svg",
            on_clicked=self.save_local_tx,
            role=QDialogButtonBox.ButtonRole.NoRole,
        )
        self.button_send = SpinningButton(
            "",
            signal_stop_spinning=self.signal_broadcast_finished,
            enabled_icon=svg_tools.get_QIcon("bi--send-padded.svg"),
            timeout=BROADCAST_SPINNER_TIMEOUT_SECONDS,
            svg_tools=svg_tools,
        )
        self.button_send.clicked.connect(self.broadcast)
        self.buttonBox.addButton(self.button_send, QDialogButtonBox.ButtonRole.AcceptRole)

        self._layout.addWidget(self.buttonBox)
        ##################

        self.button_send.setEnabled(self.data.data_type == DataType.Tx)

        self.updateUi()
        # connect before the first reload: reload may start a block tip fetch that completes
        # before the remaining connections below, and the signal is only emitted on a change
        self.signal_tracker.connect(
            self.mempool_manager.signal_block_tip_height_changed, self._on_block_tip_height_changed
        )
        self.reload(UpdateFilter(refresh_all=True))
        self.fill_button_group()
        self.utxo_list.update_content()

        # signals
        self.signal_tracker.connect(self.signals.language_switch, self._on_lang_switch)
        # after the wallet loads the transactions, then i have to reload again to
        # ensure that the linking warning bar appears (needs all tx loaded)
        self.signal_tracker.connect(self.signals.any_wallet_updated, self.on_any_wallet_update)
        self.signal_tracker.connect(self.signals.signal_broadcast_complete, self.on_broadcast_complete)
        self.signal_tracker.connect(self.signals.currency_switch, self.update_all_totals)
        self.signal_tracker.connect(self.utxo_list.signal_finished_update, self.update_all_totals)
        self.column_fee.fee_group.mempool_buttons.signal_rbf_icon.connect(self._on_rbf_icon)
        self.column_fee.fee_group.mempool_buttons.signal_cpfp_icon.connect(self._on_cpfp_icon)
        self.column_fee.fee_group.mempool_buttons.signal_edit_with_fee_icon.connect(
            self._on_edit_with_fee_icon
        )

    def resizeEvent(self, a0: QResizeEvent | None) -> None:
        """Keep the signer list from dominating the transaction viewer."""
        super().resizeEvent(a0)
        if a0:
            self.tx_singning_steps_container.setMaximumHeight(a0.size().height() // 3)

    def _on_lang_switch(self):
        """On lang switch."""
        self.updateUi()
        # this must be after  updateUi because it takes the button text from other elements
        self.fill_button_group()

    def _on_edit_with_fee_icon(self, index: int) -> None:
        """On edit with fee icon."""
        rate = self.mempool_manager.median_block_fee_rate(
            index, decimal_precision=self.column_fee.fee_group.mempool_buttons.decimal_precision
        )
        self.edit(new_fee_rate=rate)

    def _on_rbf_icon(self, index: int) -> None:
        """On rbf icon."""
        rate = self.mempool_manager.median_block_fee_rate(
            index, decimal_precision=self.column_fee.fee_group.mempool_buttons.decimal_precision
        )
        self.rbf(new_fee_rate=rate)

    def _on_cpfp_icon(self, index: int) -> None:
        """On cpfp icon."""
        rate = self.mempool_manager.median_block_fee_rate(
            index, decimal_precision=self.column_fee.fee_group.mempool_buttons.decimal_precision
        )
        self.cpfp(fee_rate=rate)

    def update_recipients_totals(self):
        """Update recipients totals."""
        amount = self._get_total_non_change_output_amount(
            self.recipients.recipients,
        )
        self.column_recipients.totals.set_amount(amount)
        self.column_sankey.totals.set_amount(amount)

    def get_total(self) -> int | None:
        """Get total."""
        fee_info = self.fee_info if self.fee_info else self._fetch_cached_feeinfo(self.txid())
        fee_amount = None

        if fee_info and not fee_info.fee_amount_is_estimated:
            fee_amount = fee_info.fee_amount

        if fee_amount is not None:
            if self._cached_output_sum is not None and self._cached_output_sum[0] is self.data:
                outputs = self._cached_output_sum[1]
            else:
                outputs = sum(txout.value.to_sat() for txout in self.extract_tx().output())
                self._cached_output_sum = (self.data, outputs)
            return outputs + fee_amount

        return None

    def update_sending_source_totals(self):
        """Update sending source totals."""
        total = self.get_total()
        self.column_inputs.totals.set_amount(total)
        self.column_sankey.totals.set_amount(total, alignment=Qt.Edge.LeftEdge)

    def update_all_totals(self):
        """Update all totals."""
        self.update_sending_source_totals()
        self.update_recipients_totals()
        self.column_fee.updateUi()

    def fill_button_group(self):
        """Fill button group."""
        self.header_button_group.clear()
        for i in range(self.splitter.count()):
            widget = self.splitter.widget(i)
            if not isinstance(widget, BaseColumn) or not widget.is_available():
                continue
            if isinstance(widget, ColumnFee):
                continue
            button = QPushButton()
            button.setText(widget.header_widget.label_title.text())
            button.setIcon(svg_tools.get_QIcon(widget.header_widget.icon_name))
            self.header_button_group.addButton(button)
            if not widget.isHidden():
                self.header_button_group.setCurrentButton(button)
            button.clicked.connect(partial(self.focus_tab, widget))

    def focus_tab(self, focus_widget: BaseColumn):
        """Focus tab."""
        for i in range(self.splitter.count()):
            widget = self.splitter.widget(i)
            if not isinstance(widget, BaseColumn):
                continue
            if isinstance(widget, ColumnFee):
                continue
            widget.setHidden(focus_widget != widget)
            if focus_widget == widget:
                self.header_button_group.setCurrentIndex(i)

        self._place_header_controls(focus_widget.header_widget)
        focus_widget.header_widget.label_title.setVisible(False)
        focus_widget.header_widget.icon.setVisible(False)

        if focus_widget == self.column_sankey:
            self.update_all_totals()

    def _on_export_file_menu_updated(self) -> None:
        """Keep the file export menu aligned with the available viewer exports."""
        menu = self.export_data_simple.button_export_file.menu()
        if not menu:
            return

        for action in list(menu.actions()):
            if action.objectName() == "action_export_svg":
                menu.removeAction(action)
                action.deleteLater()

        if not self.column_sankey.is_available():
            return

        export_svg_action = QAction(self.tr("SVG"), menu)
        export_svg_action.setObjectName("action_export_svg")
        export_svg_action.setIcon(svg_tools.get_QIcon("bi--filetype-svg.svg"))
        export_svg_action.triggered.connect(self.column_sankey.sankey_bitcoin.export_to_svg)

        separator_action = next((action for action in menu.actions() if action.isSeparator()), None)
        if separator_action:
            menu.insertAction(separator_action, export_svg_action)
            return

        menu.addAction(export_svg_action)

    def _place_header_controls(self, header_widget) -> None:
        """Place txid and actions on opposite sides of the header stretch."""
        header_widget.h_laylout.insertWidget(2, self.txid_label)
        header_widget.h_laylout.addWidget(self.header_button_group)

    def set_presentation(self, presentation: ViewerPresentation) -> None:
        """Adjust the viewer chrome for its host presentation."""
        self.presentation = presentation
        embedded = self.presentation == ViewerPresentation.embedded_card
        self.set_fee_notification_bars_enabled(not embedded)
        self.container_label.setVisible(not embedded)
        self.header_button_group.setVisible(not embedded)
        self.button_back.setVisible(False if embedded else self.button_back.isVisible())

    def _update_txid_controls(self) -> None:
        """Refresh txid text and txid-related actions."""
        self.txid_label.set_txid(self.txid())

    def _refresh_action_button_icons(self) -> None:
        """Rebuild palette-aware icons for tx viewer action buttons."""
        button_icons: list[tuple[QPushButton, str]] = [
            (self.button_edit_tx, button_info(ButtonInfoType.edit).icon_name),
            (self.button_cpfp_tx, button_info(ButtonInfoType.cpfp).icon_name),
            (self.button_rbf, button_info(ButtonInfoType.rbf).icon_name),
            (self.button_back, "bi--arrow-left-short-padded.svg"),
            (self.button_save_local_tx, "offline_tx-padded.svg"),
        ]
        for button, icon_name in button_icons:
            button.setIcon(svg_tools.get_QIcon(icon_name))
        if not self._broadcast_requests:
            self.button_send.enabled_icon = svg_tools.get_QIcon("bi--send-padded.svg")
            self.button_send.setIcon(self.button_send.enabled_icon)

    def _refresh_theme_icons(self) -> None:
        """Refresh icons that depend on the current palette."""
        required_attributes = (
            "button_edit_tx",
            "button_cpfp_tx",
            "button_rbf",
            "button_back",
            "button_save_local_tx",
            "button_send",
            "export_data_simple",
            "header_button_group",
        )
        if not all(hasattr(self, attribute) for attribute in required_attributes):
            return
        self._refresh_action_button_icons()
        self.fill_button_group()
        self.export_data_simple.refresh_theme_icons()

    def changeEvent(self, a0: QEvent | None) -> None:
        """Refresh theme-colored icons when the application palette changes."""
        super().changeEvent(a0)
        if should_process_theme_change(self, a0, include_style_change=True, include_enabled_change=True):
            self._refresh_theme_icons()

    def updateUi(self) -> None:
        """UpdateUi."""
        super().updateUi()
        edits: list[tuple[ButtonInfoType, QPushButton]] = [
            (ButtonInfoType.edit, self.button_edit_tx),
            (ButtonInfoType.cpfp, self.button_cpfp_tx),
            (ButtonInfoType.rbf, self.button_rbf),
        ]
        for info_type, edit in edits:
            edit.setText(button_info(info_type).text)
            edit.setToolTip(button_info(info_type).tooltip)

        self.button_back.setText(self.tr("Back"))
        self.button_send.setText(self.tr("Send"))
        self.button_send.setToolTip("Broadcasts the transaction to the bitcoin network.")
        self.label_label.setText(self.tr("Label: "))
        self.button_save_local_tx.setText(self.tr("Save in wallet"))
        self.address_poisoning_warning_bar.updateUi()
        self.column_inputs.updateUi()
        self.column_recipients.updateUi()
        self.column_fee.updateUi()
        self.column_sankey.updateUi()
        self.column_fee.header_widget.syncWith(
            self.column_inputs.header_widget,
            self.column_recipients.header_widget,
            self.column_sankey.header_widget,
        )
        self._update_txid_controls()
        self.export_data_simple.updateUi()
        self.update_all_totals()
        self._refresh_action_button_icons()

    def save_local_tx(self, tx: bdk.Transaction | bool | None = None):
        """Save local tx."""
        transaction = tx if isinstance(tx, bdk.Transaction) else self.extract_tx()
        self.signals.apply_txs_to_wallets.emit([transaction], LOCAL_TX_LAST_SEEN)

    def extract_tx(self) -> bdk.Transaction:
        """Extract tx."""
        if self.data.data_type == DataType.Tx:
            if not isinstance(self.data.data, bdk.Transaction):
                raise Exception(f"{self.data.data} is not of type bdk.Transaction")
            return self.data.data
        if self.data.data_type == DataType.PSBT:
            if not isinstance(self.data.data, bdk.Psbt):
                raise Exception(f"{self.data.data} is not of type bdk.Psbt")
            return self.data.data.extract_tx()
        raise Exception(f"invalid data type {self.data.data}")

    def navigate_tab_history_backward(self) -> None:
        """Return to the previously active tab."""

        self.signals.tab_history_backward.emit()

    def cpfp(
        self, fee_rate: float | None = None, target_total_unconfirmed_fee_rate: float | None = None
    ) -> None:
        """Cpfp."""
        tx = self.extract_tx()
        tx_details, wallet = get_tx_details(
            txid=str(tx.compute_txid()), wallet_functions=self.wallet_functions
        )
        if not wallet or not tx_details:
            return
        TxTools.cpfp_tx(
            tx_details=tx_details,
            wallet=wallet,
            wallet_functions=self.wallet_functions,
            fee_rate=fee_rate,
            target_total_unconfirmed_fee_rate=target_total_unconfirmed_fee_rate,
            parent=self,
        )

    def _infos_for_edit_or_rbf(
        self,
        new_fee_rate: float | None,
    ):
        """Infos for edit or rbf."""
        tx = self.extract_tx()
        wallets = get_wallets(self.wallet_functions)
        txinfos = ToolsTxUiInfo.from_tx(
            tx,
            self.fee_info,
            self.network,
            wallets,
            current_height=self._get_robust_height(),
        )
        if isinstance(self.data.data, bdk.Psbt):
            for txin, psbt_input in zip(tx.input(), self.data.data.input(), strict=True):
                outpoint = OutPoint.from_bdk(txin.previous_output)
                txinfos.source_tx_inputs[outpoint] = psbt_input
        if new_fee_rate is not None:
            txinfos.fee_rate = new_fee_rate

        txid = tx.compute_txid()
        tx_details, wallet = get_tx_details(txid=str(txid), wallet_functions=self.wallet_functions)

        if not wallet and txinfos.main_wallet_id:
            wallet = self.wallet_functions.get_wallets().get(txinfos.main_wallet_id)
        return txid, wallet, tx_details, txinfos

    def edit(self, new_fee_rate: float | None = None) -> None:
        """Edit."""
        txid, wallet, tx_details, txinfos = self._infos_for_edit_or_rbf(
            new_fee_rate=new_fee_rate,
        )

        if not wallet:
            wallets = get_wallets(self.wallet_functions)
            if wallets:
                wallet = wallets[0]
                txinfos.main_wallet_id = wallet.id

        if not wallet:
            Message(
                self.tr("Wallet of transaction inputs could not be found"),
                type=MessageType.Error,
                parent=self,
            )
            return

        tx_status = TxStatus.from_wallet(txid=txid, wallet=wallet)
        if tx_details and tx_status.is_local():
            Message(
                self.tr("Please remove the existing local transaction of the wallet first."),
                type=MessageType.Error,
                parent=self,
            )
        else:
            TxTools.edit_tx(
                replace_tx=tx_details,
                txinfos=txinfos,
                tx_status=tx_status,
                wallet_functions=self.wallet_functions,
            )

    def rbf(self, new_fee_rate: float | None = None) -> None:
        """Rbf."""
        txid, wallet, tx_details, txinfos = self._infos_for_edit_or_rbf(
            new_fee_rate=new_fee_rate,
        )

        if not wallet and txinfos.main_wallet_id:
            wallet = self.wallet_functions.get_wallets().get(txinfos.main_wallet_id)

        if not wallet:
            Message(
                self.tr("Wallet of transaction inputs could not be found"),
                type=MessageType.Error,
                parent=self,
            )
            return

        if not tx_details:
            Message(
                self.tr("Not all necessary transaction details are available for RBF"),
                type=MessageType.Error,
                parent=self,
            )
            return

        tx_status = TxStatus.from_wallet(txid=txid, wallet=wallet)
        TxTools.rbf_tx(
            replace_tx=tx_details.transaction,
            txinfos=txinfos,
            tx_status=tx_status,
            wallet_functions=self.wallet_functions,
        )

    def showEvent(self, a0: QShowEvent | None) -> None:
        """ShowEvent."""
        super().showEvent(a0)
        if a0 and a0.isAccepted() and self._pending_update:
            self._forced_update = True
            self.reload(UpdateFilter(refresh_all=True))
            self._forced_update = False

    def maybe_defer_update(self) -> bool:
        """Returns whether we should defer an update/refresh."""
        defer = (
            not self._forced_update
            and not self.isVisible()
            and not needs_frequent_flag(self.get_tx_status(chain_position=self.chain_position))
        )
        # side-effect: if we decide to defer update, the state will become stale:
        self._pending_update = defer
        if not defer:
            self._forced_update = False
        return defer

    def on_any_wallet_update(self, update_filter: UpdateFilter) -> None:
        if update_filter.reason in {UpdateFilterReason.WalletClosed}:
            self._set_blockchain()

        self.reload(update_filter=update_filter)

    def reload(self, update_filter: UpdateFilter) -> None:
        """Reload."""
        self.set_tab_properties(chain_position=self.chain_position)

        should_update = False
        if should_update or update_filter.refresh_all:
            should_update = True
        if should_update or update_filter.outpoints:
            should_update = True
        if (
            should_update
            or update_filter.reason == UpdateFilterReason.ChainHeightAdvanced
            and (tx_status := self.get_tx_status(chain_position=self.chain_position)).is_confirmed()
            and tx_status.do_icon_check_on_chain_height_change()
        ):
            should_update = True
        if (
            should_update
            or update_filter.reason == UpdateFilterReason.TransactionChange
            and self.txid() in update_filter.txids
        ):
            should_update = True
        if should_update or update_filter.reason in {
            UpdateFilterReason.WalletOpened,
            UpdateFilterReason.WalletClosed,
        }:
            should_update = True

        if not should_update:
            return

        if self.maybe_defer_update():
            return

        logger.debug(f"{self.__class__.__name__} update_with_filter")

        if self.data.data_type == DataType.PSBT:
            if not self.set_psbt(self.data.data):
                return
            if isinstance(self.data.data, bdk.Psbt):
                result = self.data.data.finalize()
                finalized_tx = result.psbt.extract_tx() if result.could_finalize else None
                if finalized_tx:
                    assert unsigned_tx_bytes(finalized_tx) == unsigned_tx_bytes(
                        self.data.data.extract_tx()
                    ), "The transaction changed during finalization."
                    self.set_tx(
                        finalized_tx,
                        fee_info=self.fee_info,
                        chain_position=self.chain_position,
                    )
                    return

        elif self.data.data_type == DataType.Tx:
            self.set_tx(
                self.data.data,
                fee_info=self.fee_info,
                chain_position=self.chain_position,
            )

    def set_tab_properties(self, chain_position: bdk.ChainPosition | None):
        """Set tab properties."""
        title = ""
        icon_text = ""
        txid = self.txid()
        tooltip = ""
        if self.data.data_type == DataType.PSBT and isinstance(self.data.data, bdk.Psbt):
            title = self.tr("PSBT {txid}").format(txid=short_tx_id(txid))
            tooltip = self.tr("PSBT {txid}").format(txid=txid)
            icon_text = "bi--qr-code-padded.svg"
        elif self.data.data_type == DataType.Tx and isinstance(self.data.data, bdk.Transaction):
            title = self.tr("Transaction {txid}").format(txid=short_tx_id(txid))
            tooltip = self.tr("Transaction {txid}").format(txid=txid)
            status = self.get_tx_status(chain_position=chain_position)
            icon_text = sort_id_to_icon(status.sort_id())

        if title or icon_text or tooltip:
            self.signals.signal_set_tab_properties.emit(self, title, icon_text, tooltip)

    def txid(self) -> str:
        """Txid."""
        return str(self.extract_tx().compute_txid())

    def _get_height(self) -> int | None:
        """Get height."""
        for wallet in get_wallets(self.wallet_functions):
            return wallet.get_height()
        return None

    def _broadcast(self, tx: bdk.Transaction) -> bool:
        """Queue a broadcast request without blocking the GUI thread."""
        request = BroadcastRequest.create(tx)
        self._broadcast_requests[request.request_id] = tx
        self.button_send.start_spin()
        self.signals.signal_broadcast_request.emit(request)
        return True

    def on_broadcast_complete(self, completion: BroadcastCompletion) -> None:
        """Handle completion only for requests initiated by this viewer."""
        owned_ids = [
            request_id for request_id in completion.request_ids if request_id in self._broadcast_requests
        ]
        if not owned_ids:
            return
        transactions = [self._broadcast_requests.pop(request_id) for request_id in owned_ids]
        self.signal_broadcast_finished.emit()

        if completion.outcome is not BroadcastOutcome.success:
            if completion.wallet_timeout:
                self._show_broadcast_timeout()
            elif completion.outcome is BroadcastOutcome.no_routes:
                self._show_no_broadcast_routes()
            else:
                caught_exception_message(
                    RuntimeError(self.tr("Could not broadcast transaction")), parent=self
                )
            return

        for tx in transactions:
            self._on_broadcast_success(tx)

    def _on_broadcast_success(self, tx: bdk.Transaction) -> None:
        """Run local actions owned by one successful broadcast request."""
        if self.hidden_tx_infos and self.hidden_tx_infos.save_local_on_send:
            self.save_local_tx(tx)
        txid = str(tx.compute_txid())
        if (
            self.post_broadcast_action == PostBroadcastEnum.open_hist_list
            and self._post_broadcast_consumed_txid != txid
        ):
            self.signals.signal_open_history_for_tx.emit(tx)
            self._post_broadcast_consumed_txid = txid
        logger.info(f"Successfully broadcasted tx {short_tx_id(txid)}")

    def _show_no_broadcast_routes(self) -> None:
        """Show the existing guidance when no broadcast routes are available."""
        Message(
            self.tr(
                "Please open a wallet first to broadcast the transaction.\nOr you can broadcast via {url}"
            ).format(url="https://blockstream.info/tx/push"),
            type=MessageType.Error,
            parent=self,
        )

    def _show_broadcast_timeout(self) -> None:
        tx_url = self.txid_label.get_tx_url()
        if tx_url:
            message = self.tr(
                "<p>The broadcast request timed out. This can happen when the transaction fee is "
                "too low or when the transaction was already broadcast.</p>"
                '<p>Check whether it was broadcast: <a href="{url}">View in block explorer</a>. '
                "If it is not listed, the fee may need to be increased before retrying.</p>"
            ).format(url=escape(tx_url, quote=True))
        else:
            message = self.tr(
                "The broadcast request timed out. This can happen when the transaction fee is too "
                "low or when the transaction was already broadcast. If the transaction is not "
                "listed in a block explorer, the fee may need to be increased before retrying."
            )

        dialog = Message(
            message,
            title=self.tr("Broadcast status unknown"),
            type=MessageType.Warning,
            parent=self,
            buttons=QMessageBox.StandardButton.Close,
            no_show=True,
        ).create()
        view_button: QPushButton | None = None
        if tx_url:
            view_button = dialog.addButton(
                self.tr("View in block explorer"), QMessageBox.ButtonRole.AcceptRole
            )
            dialog.setDefaultButton(view_button)

        dialog.exec()
        if view_button and dialog.clickedButton() is view_button:
            self.txid_label.open_txid_in_block_explorer()

    def _set_blockchain(self):
        """Set blockchain."""
        for wallet in get_wallets(self.wallet_functions):
            if wallet.client:
                self.client = wallet.client
                logger.error(f"Using {self.client} from wallet {wallet.id}")

    def broadcast(self) -> None:
        """Broadcast."""
        if not self.data.data_type == DataType.Tx:
            return
        if not isinstance(self.data.data, bdk.Transaction):
            logger.error("data is not of type bdk.Transaction and cannot be broadcastet")
            return
        tx = self.data.data
        if self._broadcast_requests:
            logger.info("Broadcast already in progress for this transaction, ignoring repeated send")
            return

        if not is_nlocktime_already_valid(tx.lock_time(), self._get_robust_height()) and not question_dialog(
            self.tr(
                "This transaction is not valid yet (nLocktime set). Broadcasting will fail.\n"
                "Do you want to broadcast anyway?"
            )
        ):
            return

        if not self.client:
            self._set_blockchain()

        logger.debug(f"queuing broadcast tx {short_tx_id(tx.compute_txid())}")
        self._broadcast(tx)

    def enrich_signing_inputs(self, inputs: list[SigningInput]) -> list[SigningInput]:
        """Enrich signing progress with local wallet data."""
        for simple_input in inputs:
            wallet = get_wallet_for_psbt_input(simple_input.source, self.wallet_functions)
            if not wallet:
                continue
            unresolved = [info for info in simple_input.pubkeys if info.pubkey and not info.fingerprint]
            if unresolved and (previous_txout := simple_input.previous_txout()):
                derivation = wallet.bdkwallet.derivation_of_spk(previous_txout.script_pubkey)
                if derivation:
                    for info in unresolved:
                        try:
                            pubkey = bytes.fromhex(info.pubkey or "")
                            fingerprint = fingerprint_for_pubkey(
                                pubkey, derivation, wallet.keystores, wallet.network
                            )
                            if fingerprint:
                                simple_input.set_verified_fingerprint(info, fingerprint)
                        except ValueError:
                            logger.warning("Could not match a PSBT public key to the wallet descriptor")
            wallet_pubkeys = [
                PubKeyInfo(
                    fingerprint=keystore.fingerprint,
                    label=keystore.technical_hardware_signer_label(),
                )
                for keystore in wallet.keystores
            ]
            simple_input.enrich(wallet.id, wallet.get_mn_tuple(), wallet_pubkeys)

        return inputs

    @staticmethod
    def _normalize_fingerprint(fingerprint: str | None) -> str:
        if not fingerprint:
            return ""
        if not KeyStore.is_fingerprint_valid(fingerprint):
            return ""
        return KeyStore.format_fingerprint(fingerprint)

    def _normalize_fingerprints(self, fingerprints: list[str]) -> list[str]:
        normalized_fingerprints: list[str] = []
        for fingerprint in fingerprints:
            normalized_fingerprint = self._normalize_fingerprint(fingerprint)
            if normalized_fingerprint and normalized_fingerprint not in normalized_fingerprints:
                normalized_fingerprints.append(normalized_fingerprint)
        return normalized_fingerprints

    def _wallet_signing_fingerprints(self, wallet: Wallet, fingerprints: list[str]) -> list[str]:
        signing_fingerprints = self._normalize_fingerprints(
            [keystore.fingerprint for keystore in wallet.keystores if keystore.mnemonic]
        )
        requested_fingerprints = set(self._normalize_fingerprints(fingerprints))
        return [fingerprint for fingerprint in signing_fingerprints if fingerprint in requested_fingerprints]

    def get_combined_signature_importers(
        self, psbt: bdk.Psbt, *, signing_inputs: list[SigningInput] | None = None
    ) -> dict[str, list[AbstractSignatureImporter]]:
        """Get combined signature importers."""
        signature_importers: dict[str, list[AbstractSignatureImporter]] = {}
        completed_steps: list[tuple[str, list[AbstractSignatureImporter]]] = []
        pending_steps: list[tuple[str, list[AbstractSignatureImporter]]] = []

        def get_wallets_with_seed(
            fingerprints: list[str], wallet_id: str | None
        ) -> list[tuple[Wallet, list[str]]]:
            """Get wallets with seed."""
            result: list[tuple[Wallet, list[str]]] = []
            if not wallet_id:
                return result
            for wallet in wallets:
                if wallet.id != wallet_id:
                    continue
                matching_fingerprints = self._wallet_signing_fingerprints(wallet, fingerprints)
                if matching_fingerprints:
                    result.append((wallet, matching_fingerprints))
            return result

        if signing_inputs is None:
            signing_inputs = self.enrich_signing_inputs(analyze_signing_inputs(psbt))

        wallets: list[Wallet] = get_wallets(self.wallet_functions)

        for input_group in group_signing_inputs(signing_inputs):
            m, _n = input_group.m_of_n
            signed_signers = list(input_group.completed_signers.items())
            unsigned_signers = input_group.pending_signers
            unsigned_fingerprints = self._normalize_fingerprints(unsigned_signers)

            # only add a maximum of m *(all_signature_importers) for each wallet
            for i in range(m):
                signer_list: list[AbstractSignatureImporter] = []
                step_key = f"{input_group.group_id}.{i}"
                if signed_signers:
                    signer_id, signatures = signed_signers.pop(0)
                    normalized_fingerprint = self._normalize_fingerprint(signer_id)
                    display_label = normalized_fingerprint or signer_id
                    signer_identity = SignerIdentity(
                        id=signer_id,
                        fingerprint=normalized_fingerprint,
                        label=display_label,
                    )

                    signer_list.append(
                        SignatureImporterFile(
                            self.network,
                            display_label=display_label,
                            signer_identities=[signer_identity],
                            signatures=signatures,
                            label=self.tr("Import file"),
                            close_all_video_widgets=self.signals.close_all_video_widgets,
                            loop_in_thread=self.loop_in_thread,
                        )
                    )
                    completed_steps.append((step_key, signer_list))
                    continue

                # check if any wallet has keys for this fingerprint
                for wallet_with_seed, matching_fingerprints in get_wallets_with_seed(
                    unsigned_fingerprints, input_group.wallet_id
                ):
                    if DEMO_MODE:
                        break
                    signer_list.append(
                        SignatureImporterWallet(
                            wallet_with_seed,
                            self.network,
                            display_label=input_group.group_id,
                            signer_identities=[
                                SignerIdentity(id=fingerprint, fingerprint=fingerprint)
                                for fingerprint in matching_fingerprints
                            ],
                            loop_in_thread=self.loop_in_thread,
                            close_all_video_widgets=self.signals.close_all_video_widgets,
                        )
                    )
                    # 1 seed signer is enough
                    break

                classes: list[type[AbstractSignatureImporter]] = [
                    SignatureImporterQR,
                    SignatureImporterFile,
                    SignatureImporterClipboard,
                    SignatureImporterUSB,
                ]
                for cls in classes:
                    signer_identities = [
                        SignerIdentity(
                            id=signer_identifier,
                            fingerprint=self._normalize_fingerprint(signer_identifier),
                            label=signer_identifier,
                        )
                        for signer_identifier in unsigned_signers
                    ]
                    if not signer_identities:
                        signer_identities = [
                            SignerIdentity(id=input_group.group_id, label=self.tr("Unknown signer"))
                        ]
                    signer_list.append(
                        cls(
                            self.network,
                            display_label=input_group.group_id,
                            signer_identities=signer_identities,
                            loop_in_thread=self.loop_in_thread,
                            close_all_video_widgets=self.signals.close_all_video_widgets,
                        )
                    )
                pending_steps.append((step_key, signer_list))

        for step_key, signer_list in completed_steps + pending_steps:
            signature_importers[step_key] = signer_list
        # connect signals
        for importers in signature_importers.values():
            for importer in importers:
                importer.signal_signature_added.connect(self.import_trusted_psbt)
                importer.signal_final_tx_received.connect(self.tx_received)
        return signature_importers

    def update_tx_progress(self) -> TxSigningSteps | None:
        """Update tx progress."""
        if self.data.data_type != DataType.PSBT:
            return None
        if not isinstance(self.data.data, bdk.Psbt):
            logger.error("data is not of type bdk.Psbt")
            return None

        # this approach to clearning the layout
        # and then recreating the ui object is prone
        # to problems with multithreading.
        clear_layout(self.tx_singning_steps_container_layout)

        signing_inputs = self.enrich_signing_inputs(analyze_signing_inputs(self.data.data))
        signature_importers = self.get_combined_signature_importers(
            self.data.data, signing_inputs=signing_inputs
        )

        tx_singning_steps = TxSigningSteps(
            signature_importer_dict=signature_importers,
            signing_inputs=signing_inputs,
            psbt=self.data.data,
            network=self.network,
            wallet_functions=self.wallet_functions,
            loop_in_thread=self.loop_in_thread,
            wizard_send_test_signer_groups=(
                self.hidden_tx_infos.wizard_send_test_signer_groups if self.hidden_tx_infos else []
            ),
            wizard_send_test_index=(
                self.hidden_tx_infos.wizard_send_test_index if self.hidden_tx_infos else None
            ),
        )

        self.tx_singning_steps_container_layout.addWidget(tx_singning_steps)
        return tx_singning_steps

    def tx_received(self, tx: bdk.Transaction) -> None:
        """Tx received."""
        if self.data.data_type != DataType.PSBT:
            return
        if not isinstance(self.data.data, bdk.Psbt):
            logger.error("data is not of type bdk.Psbt")
            return

        if self.data.data and unsigned_tx_bytes(tx) != unsigned_tx_bytes(self.data.data.extract_tx()):
            Message(
                self.tr("The txid of the signed psbt doesnt match the original txid"),
                type=MessageType.Error,
                parent=self,
            )
            return

        # Signing legacy and nested SegWit inputs changes the txid, but not the fee.
        self.set_tx(tx, fee_info=self.fee_info)

    def _get_any_signature_importer(self) -> AbstractSignatureImporter | None:
        """Get any signature importer."""
        if not self.tx_singning_steps:
            return None
        for signature_importers in self.tx_singning_steps.signature_importer_dict.values():
            for signature_importer in signature_importers:
                return signature_importer
        return None

    def import_untrusted_psbt(self, import_psbt: bdk.Psbt) -> None:
        """Import untrusted psbt."""
        if isinstance(self.data.data, bdk.Psbt) and (
            signature_importer := self._get_any_signature_importer()
        ):
            signature_importer.handle_data_input(
                original_psbt=self.data.data, data=Data.from_psbt(psbt=import_psbt, network=self.network)
            )
        elif isinstance(self.data.data, bdk.Transaction):
            logger.info(
                "Will not open the tx if the transaction, "
                "since we cannot verify if all signatures are present"
            )
        else:
            logger.warning("Cannot update the psbt. Unclear if more signatures were added")

    def import_trusted_psbt(self, import_psbt: bdk.Psbt) -> None:
        """Import trusted psbt."""
        try:
            previous_psbt = self.data.data
            import_psbt = PsbtInputVerification(
                import_psbt,
                prev_tx_supplier=previous_psbt if isinstance(previous_psbt, bdk.Psbt) else None,
            ).finish()
            parsed = read_psbt(import_psbt)
            if psbt_is_finalized(parsed):
                tx = import_psbt.extract_tx()
                fee_info = FeeInfo(import_psbt.fee(), tx.vsize(), False, False)
            else:
                tx = None
                fee_info = None
        except Exception as exc:
            Message(self.tr("Could not verify PSBT inputs") + f"\n{exc}", type=MessageType.Error, parent=self)
            return

        if tx is not None:
            self.set_tx(tx, fee_info=fee_info)
        else:
            self.set_psbt(import_psbt)

    def is_in_mempool(self, txid: str) -> bool:
        """Is in mempool."""
        wallets = get_wallets(self.wallet_functions)
        for wallet in wallets:
            if wallet.is_in_mempool(txid):
                return True
        return False

    def _set_warning_bars(
        self,
        outpoints: list[OutPoint],
        recipient_addresses: list[str],
        tx_status: TxStatus,
        nlocktime: int | None = None,
    ):
        """Set warning bars."""
        super()._set_warning_bars(
            outpoints=outpoints,
            recipient_addresses=recipient_addresses,
            tx_status=tx_status,
            nlocktime=nlocktime,
        )
        self.set_poisoning_warning_bar(outpoints=outpoints, recipient_addresses=recipient_addresses)
        self.update_high_fee_warning_label(confirmation_status=tx_status.confirmation_status)
        self.high_fee_rate_warning_label.update_fee_rate_warning(
            confirmation_status=tx_status.confirmation_status,
            fee_rate=self.fee_info.fee_rate() if self.fee_info else None,
            fee_rate_is_upper_bound=bool(self.fee_info and self.fee_info.vsize_is_lower_bound),
            max_reasonable_fee_rate=self.mempool_manager.max_reasonable_fee_rate(),
        )

    def update_high_fee_warning_label(self, confirmation_status: TxConfirmationStatus):
        """Update high fee warning label."""
        if confirmation_status not in (TxConfirmationStatus.LOCAL, TxConfirmationStatus.PSBT):
            self.high_fee_warning_label.setVisible(False)
            return

        self._update_high_fee_warning_label(
            recipients=self.recipients,
            fee_info=self.fee_info,
            tx_status=self.column_fee.fee_group.mempool_buttons.tx_status,
        )

    def set_poisoning_warning_bar(self, outpoints: list[OutPoint], recipient_addresses: list[str]):
        # warn if multiple categories are combined
        """Set poisoning warning bar."""
        wallets: list[Wallet] = list(self.wallet_functions.get_wallets.emit().values())

        all_addresses = set(recipient_addresses)
        for wallet in wallets:
            addresses = [wallet.get_address_of_outpoint(outpoint) for outpoint in outpoints]
            for address in addresses:
                if not address:
                    continue
                all_addresses.add(address)

        self._poisoning_generation += 1
        generation = self._poisoning_generation

        async def do() -> list[tuple[str, str, FuzzyMatch]]:
            """Do."""
            start_time = time()
            poisonous_matches = AddressComparer.poisonous(all_addresses)
            logger.debug(
                f"AddressComparer.poisonous {len(poisonous_matches)} results in {time() - start_time}s"
            )
            return poisonous_matches

        def on_done(poisonous_matches: list[tuple[str, str, FuzzyMatch]] | None) -> None:
            """On done."""
            if not poisonous_matches:
                return
            logger.debug(f"finished AddressComparer, found {len(poisonous_matches)=}")

        def on_success(poisonous_matches: list[tuple[str, str, FuzzyMatch]] | None) -> None:
            """On success."""
            if self._viewer_closed or sip.isdeleted(self) or generation != self._poisoning_generation:
                return
            self.address_poisoning_warning_bar.set_poisonous_matches(poisonous_matches or [])

        def on_error(packed_error_info: ExcInfo | None) -> None:
            """On error."""
            logger.error(f"AddressComparer error {packed_error_info}")

        self.loop_in_thread.run_task(
            do(),
            on_done=on_done,
            on_success=on_success,
            on_error=on_error,
            key=f"{id(self)}set_poisoning_warning_bar",
            multiple_strategy=MultipleStrategy.CANCEL_OLD_TASK,
        )

    def calc_finalized_tx_fee_info(self, tx: bdk.Transaction, tx_has_final_size: bool) -> FeeInfo | None:
        "This only should be done for tx, not psbt, since the PSBT.extract_tx size is too low"
        wallets = get_wallets(self.wallet_functions)
        # try via tx details
        for wallet_ in wallets:
            txdetails = wallet_.get_tx(str(tx.compute_txid()))
            if txdetails and txdetails.fee is not None:
                return FeeInfo(
                    fee_amount=txdetails.fee,
                    vsize=tx.vsize(),
                    vsize_is_estimated=False,
                    fee_amount_is_estimated=False,
                )

        #  try via utxos
        pythonutxo_dict: dict[str, PythonUtxo] = {}  # outpoint_str:PythonUTXO
        for wallet_ in wallets:
            pythonutxo_dict.update(wallet_.get_all_txos_dict(include_not_mine=True))

        total_input_value = 0
        for outpoint in get_prev_outpoints(tx):
            python_txo = pythonutxo_dict.get(str(outpoint))
            if not python_txo:
                # ALL inputs must be known with value! Otherwise no fee can be calculated
                return None
            if python_txo.txout.value is None:
                return None
            total_input_value += python_txo.value

        total_output_value = sum(txout.value.to_sat() for txout in tx.output())
        fee_amount = total_input_value - total_output_value
        return FeeInfo(
            fee_amount=fee_amount,
            vsize=tx.vsize(),
            fee_amount_is_estimated=False,
            vsize_is_estimated=not tx_has_final_size,
        )

    def get_chain_position(self, txid: str) -> bdk.ChainPosition | None:
        """Get chain position."""
        for wallet in get_wallets(self.wallet_functions):
            tx_details = wallet.get_tx(txid)
            if tx_details:
                return tx_details.chain_position
        return None

    def set_tx(
        self,
        tx: bdk.Transaction,
        fee_info: FeeInfo | None = None,
        chain_position: bdk.ChainPosition | None = None,
    ) -> None:
        """Set tx."""
        fee_info = fee_info if fee_info else self._fetch_cached_feeinfo(str(tx.compute_txid()))
        self.data = Data.from_tx(tx, network=self.network)
        # Keep an exact fee through finalization and refreshes. Wallet estimates
        # should not replace an amount already authenticated by the PSBT.
        if fee_info is None or fee_info.fee_amount_is_estimated:
            fee_info = self.calc_finalized_tx_fee_info(tx, tx_has_final_size=True) or fee_info
        if fee_info is not None:
            fee_info = FeeInfo(fee_info.fee_amount, tx.vsize(), fee_info.fee_amount_is_estimated, False)
        self.fee_info = fee_info

        # Always prefer the latest wallet view of chain position so open tx viewers
        # update their status/icon correctly across reorg state changes.
        latest_chain_position = self.get_chain_position(str(tx.compute_txid()))
        if latest_chain_position is not None:
            chain_position = latest_chain_position
        self.chain_position = chain_position

        tx_status = self.get_tx_status(chain_position=chain_position)

        tx_details, _wallet = get_tx_details(txid=self.txid(), wallet_functions=self.wallet_functions)

        self.column_fee.fee_group.set_fee_infos(
            fee_info=fee_info,
            tx_status=tx_status,
            can_rbf_safely=bool(
                tx_details and TxTools.can_rbf_safely(tx=tx_details.transaction, tx_status=tx_status)
            ),
        )
        self._set_nlocktime_from_tx(tx)

        if fee_info is not None:
            self.handle_cpfp(tx=tx, this_fee_info=fee_info, chain_position=chain_position)

        recipients = [Recipient.from_txout(TxOut.from_bdk(txout), self.network) for txout in tx.output()]
        self._cached_output_sum = (self.data, sum(recipient.amount for recipient in recipients))
        advance_tip_for_addresses(
            addresses=[recipient.address for recipient in recipients],
            wallet_functions=self.wallet_functions,
        )

        self.recipients.recipients = recipients
        self.set_visibility(chain_position=chain_position)
        self.set_psbt_already_broadcasted_bar()
        self.set_tab_properties(chain_position=chain_position)
        self.update_all_totals()
        self.export_data_simple.set_data(
            data=self.data, sync_client=get_clients(wallet_functions=self.wallet_functions, cls=SyncClient)
        )
        self.export_data_simple.add_meta_data(self.recipients.get_address_labels_dict())
        self._update_txid_controls()

        self._set_warning_bars(
            outpoints=[OutPoint.from_bdk(inp.previous_output) for inp in tx.input()],
            recipient_addresses=[recipient.address for recipient in self.recipients.recipients],
            tx_status=tx_status,
            nlocktime=tx.lock_time(),
        )
        self.set_sankey(tx, fee_info=fee_info, txo_dict=self._get_python_txos())
        self._set_signed_by_column(tx)
        self.label_line_edit.updateUi()
        self.label_line_edit.autofill_label_and_category()
        self.container_label.setHidden(True)
        self.signal_updated_content.emit(self.data)

    def _set_signed_by_column(self, tx: bdk.Transaction) -> None:
        """Show per input the keystores whose keys produced valid signatures."""
        names_by_fingerprint: dict[str, str] = {}
        signers_by_outpoint: dict[OutPoint, dict[str, str]] = {}
        for wallet_ in get_wallets(self.wallet_functions):
            for index, keystore in enumerate(wallet_.keystores):
                names_by_fingerprint.setdefault(
                    keystore.fingerprint,
                    keystore.hardware_signer_label(fallback_name=wallet_.signer_fallback_name(index)),
                )
            try:
                signers_per_input = wallet_.signers_of_tx_inputs(tx)
            except Exception:
                logger.exception(f"Failed to attribute signers of transaction {tx.compute_txid()}")
                continue
            for tx_in, fingerprints in zip(tx.input(), signers_per_input, strict=True):
                outpoint = OutPoint.from_bdk(tx_in.previous_output)
                if fingerprints and outpoint not in signers_by_outpoint:
                    signers_by_outpoint[outpoint] = {
                        fingerprint: names_by_fingerprint.get(fingerprint, fingerprint)
                        for fingerprint in fingerprints
                    }
        self.utxo_list.set_signers_by_outpoint(signers_by_outpoint)

    def _get_python_txos(self):
        """Get python txos."""
        txo_dict: dict[str, PythonUtxo] = {}  # outpoint_str:PythonUTXO
        for wallet_ in get_wallets(self.wallet_functions):
            txo_dict.update(wallet_.get_all_txos_dict(include_not_mine=True))
        return txo_dict

    def set_sankey(
        self,
        tx: bdk.Transaction,
        fee_info: FeeInfo | None = None,
        txo_dict: dict[str, PythonUtxo] | None = None,
    ):
        """Set sankey."""

        sankey = self.column_sankey.sankey_bitcoin
        serialized_tx = tx.serialize()
        known_fee = fee_info.fee_amount if fee_info and not fee_info.fee_amount_is_estimated else None
        txo_snapshot = {
            outpoint: (utxo.value, bool(utxo.is_spent_by_txid)) for outpoint, utxo in (txo_dict or {}).items()
        }
        self._sankey_generation += 1
        generation = self._sankey_generation
        was_available = sankey.has_data
        builder = sankey.prepare_update(tx, fee_info, txo_dict)
        if was_available != sankey.has_data:
            self._update_sankey_availability(was_available)

        async def do() -> SankeyData | None:
            """Do."""
            try:
                return builder.build(serialized_tx, known_fee, txo_snapshot)
            except Exception as e:
                logger.warning(str(e))
            return None

        def on_success(data: SankeyData | None) -> None:
            """On success."""
            if self._viewer_closed or sip.isdeleted(self) or generation != self._sankey_generation:
                return
            was_available = sankey.has_data
            try:
                if not sankey.apply_data(data):
                    return
            except Exception:
                logger.exception("Could not display transaction diagram")
                sankey.apply_data(None)
            self._update_sankey_availability(was_available)

        def on_error(packed_error_info: ExcInfo | None) -> None:
            """On error."""
            logger.warning(str(packed_error_info))
            on_success(None)

        self.loop_in_thread.run_task(
            do(),
            on_success=on_success,
            on_error=on_error,
            key=f"{id(self)}set_sankey",
            multiple_strategy=MultipleStrategy.CANCEL_OLD_TASK,
        )

    def _refresh_sankey(self) -> None:
        sankey = self.column_sankey.sankey_bitcoin
        if sankey.tx is not None:
            self.set_sankey(sankey.tx, fee_info=sankey.fee_info, txo_dict=sankey.txo_dict)

    def _update_sankey_availability(self, was_available: bool) -> None:
        if was_available != self.column_sankey.is_available():
            self._on_export_file_menu_updated()
            self.fill_button_group()
        if not self.column_sankey.is_available() and not self.column_sankey.isHidden():
            self.set_tab_focus(UiElements.default)

    def set_tab_focus(self, focus_ui_element: UiElements):
        """Set tab focus."""
        self.focus_ui_element = focus_ui_element
        if self.focus_ui_element == UiElements.default:
            self.focus_tab(self.column_recipients)
        if self.focus_ui_element == UiElements.diagram:
            self.focus_tab(self.column_sankey)

        self.focus_ui_element = UiElements.none

    def get_tx_status(self, chain_position: bdk.ChainPosition | None) -> TxStatus:
        """Get tx status."""
        tx = self.extract_tx()
        return TxStatus(
            tx=tx,
            chain_position=chain_position,
            get_height=self._get_robust_height,
            fallback_confirmation_status=(
                TxConfirmationStatus.PSBT
                if self.data.data_type == DataType.PSBT
                else TxConfirmationStatus.LOCAL
            ),
        )

    def set_visibility(self, chain_position: bdk.ChainPosition | None) -> None:
        """Set visibility."""
        is_psbt = self.data.data_type == DataType.PSBT
        self.export_data_simple.setVisible(not is_psbt)
        embedded = self.presentation == ViewerPresentation.embedded_card
        self.tx_singning_steps_container.setVisible(is_psbt)

        tx_status = self.get_tx_status(chain_position=chain_position)
        tx_details, wallet = get_tx_details(txid=self.txid(), wallet_functions=self.wallet_functions)

        show_send = bool(tx_status.can_do_initial_broadcast() and self.data.data_type == DataType.Tx)
        logger.debug(
            f"set_visibility {show_send=} {tx_status.can_do_initial_broadcast()=} {self.data.data_type=}"
        )
        self.button_save_local_tx.setVisible(show_send and not tx_status.is_in_mempool())
        self.button_send.setEnabled(show_send)

        edit_button_visible = TxTools.can_edit_safely(tx_status=tx_status)
        self.button_edit_tx.setVisible(edit_button_visible)
        # having a back button next to the edit button is confusing
        self.button_back.setVisible(not embedded and not edit_button_visible)

        self.button_rbf.setVisible(
            bool(tx_details and TxTools.can_rbf_safely(tx=tx_details.transaction, tx_status=tx_status))
        )
        self.button_cpfp_tx.setVisible(
            TxTools.can_cpfp(tx_status=tx_status, wallet_functions=self.wallet_functions)
        )
        self.header_button_group.setVisible(not embedded)
        self.container_label.setVisible(not embedded)

    def _fetch_cached_feeinfo(self, txid: str) -> FeeInfo | None:
        """Fetch cached feeinfo."""
        if isinstance(self.data.data, bdk.Psbt) and str(self.data.data.extract_tx().compute_txid()) == txid:
            return self.fee_info
        elif isinstance(self.data.data, bdk.Transaction) and str(self.data.data.compute_txid()) == txid:
            return self.fee_info
        return None

    def set_psbt(self, psbt: bdk.Psbt) -> bool:
        """Show a PSBT and calculate its current fee and size."""
        try:
            previous_psbt = self.data.data
            psbt = PsbtInputVerification(
                psbt,
                prev_tx_supplier=previous_psbt if isinstance(previous_psbt, bdk.Psbt) else None,
            ).finish()
            parsed = read_psbt(psbt)
            tx = psbt.extract_tx()
            fee_info = FeeInfo.estimate_segwit_fee_rate_from_psbt(psbt)
            if fee_info is None:
                raise ValueError(self.tr("Could not calculate the verified PSBT fee"))
        except Exception as exc:
            Message(self.tr("Could not verify PSBT inputs") + f"\n{exc}", type=MessageType.Error, parent=self)
            return False
        self.data = Data.from_psbt(psbt, network=self.network)
        tx_status = self.get_tx_status(chain_position=None)
        self.fee_info = fee_info

        self.column_fee.fee_group.set_fee_infos(
            fee_info=fee_info,
            tx_status=tx_status,
            can_rbf_safely=False,  # Since RBF doesnt apply for PSBT
        )
        self._set_nlocktime_from_tx(tx)

        recipients = [Recipient.from_txout(TxOut.from_bdk(txout), self.network) for txout in tx.output()]
        self._cached_output_sum = (self.data, sum(recipient.amount for recipient in recipients))
        advance_tip_for_addresses(
            addresses=[recipient.address for recipient in recipients],
            wallet_functions=self.wallet_functions,
        )

        self.recipients.recipients = recipients

        self.tx_singning_steps = self.update_tx_progress()
        self.set_visibility(None)
        self.set_psbt_already_broadcasted_bar()
        self.set_tab_properties(chain_position=None)
        self.update_all_totals()
        self.export_data_simple.set_data(
            data=self.data, sync_client=get_clients(wallet_functions=self.wallet_functions, cls=SyncClient)
        )
        self.export_data_simple.add_meta_data(self.recipients.get_address_labels_dict())
        self.handle_cpfp(tx=tx, this_fee_info=fee_info, chain_position=None)
        self._update_txid_controls()
        self._set_warning_bars(
            outpoints=[OutPoint.from_bdk(inp.previous_output) for inp in tx.input()],
            recipient_addresses=[recipient.address for recipient in self.recipients.recipients],
            tx_status=tx_status,
            nlocktime=tx.lock_time(),
        )
        txo_dict = self._get_python_txos()
        txo_dict.update(psbt_input_utxos(parsed, self.network))
        self.set_sankey(tx, fee_info=fee_info, txo_dict=txo_dict)
        self._set_signed_by_column(tx)
        self.label_line_edit.autofill_label_and_category()
        self.container_label.setHidden(True)
        self.signal_updated_content.emit(self.data)
        return True

    def set_psbt_already_broadcasted_bar(self):
        """Set psbt already broadcasted bar."""
        tx, wallet = get_tx_details(self.txid(), wallet_functions=self.wallet_functions)
        self.psbt_already_broadcasted_bar.set(wallet_tx_details=tx, wallet=wallet, data=self.data)

    def _on_block_tip_height_changed(self, _height: int) -> None:
        """Re-evaluate the nlocktime warning once a fresh mempool block tip height arrived."""
        self._set_nlocktime_from_tx(self.extract_tx())

    def _set_nlocktime_from_tx(self, tx: bdk.Transaction) -> None:
        """Set nlocktime info from transaction."""
        locktime = tx.lock_time()
        nlocktime = locktime if locktime > 0 else None
        chain_height = self._get_robust_height()
        self.column_fee.set_nlocktime(nlocktime, current_height=chain_height)
        if nlocktime is None:
            self.column_fee.set_nlocktime_visibility(False, current_height=chain_height, reset_on_hide=False)
        else:
            is_valid = is_nlocktime_already_valid(nlocktime, chain_height)
            self.column_fee.set_nlocktime_visibility(
                not is_valid, current_height=chain_height, reset_on_hide=False
            )
        self.update_nlocktime_warning(nlocktime, chain_height)
        self.column_fee.nlocktime_group.set_current_block_height(
            current_height=chain_height,
        )

    def handle_cpfp(
        self, tx: bdk.Transaction, this_fee_info: FeeInfo, chain_position: bdk.ChainPosition | None
    ) -> None:
        """Handle cpfp."""
        parent_txids = set(str(txin.previous_output.txid) for txin in tx.input())
        self.set_cpfp_labels(
            parent_txids=parent_txids,
            this_fee_info=this_fee_info,
            fee_group=self.column_fee.fee_group,
            chain_position=chain_position,
        )

    def close(self):
        """Close."""
        self._viewer_closed = True
        self._sankey_generation += 1
        self._poisoning_generation += 1
        self.signal_tracker.disconnect_all()
        SignalTools.disconnect_all_signals_from(self)
        self.label_line_edit.close()
        self.column_sankey.close()
        self.column_recipients.close()
        self.utxo_list_with_toolbar.close()
        self.searchable_list = None
        self.setVisible(False)
        self.setParent(None)
        return super().close()
