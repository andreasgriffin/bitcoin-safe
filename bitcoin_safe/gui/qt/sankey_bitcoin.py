#
# Bitcoin-Safe
# Copyright (C) 2024-2026 Andreas Griffin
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
from typing import cast

import bdkpython as bdk
from bitcoin_safe_lib.gui.qt.satoshis import BitcoinSymbol, Satoshis
from bitcoin_safe_lib.gui.qt.signal_tracker import SignalProtocol, SignalTools, SignalTracker
from PyQt6.QtCore import pyqtSignal
from PyQt6.QtGui import QColor

from bitcoin_safe.gui.qt.address_edit import AddressEdit
from bitcoin_safe.gui.qt.packaged_tx_like import PackagedTxLike, UiElements
from bitcoin_safe.gui.qt.sankey_widget import FlowIndex, FlowType, SankeyWidget
from bitcoin_safe.html_utils import html_f
from bitcoin_safe.psbt_util import FeeInfo
from bitcoin_safe.pythonbdk_types import (
    OutPoint,
    PythonUtxo,
    TxOut,
    get_prev_outpoints,
    robust_address_str_from_txout,
)
from bitcoin_safe.signals import UpdateFilter, WalletFunctions, WalletSignals
from bitcoin_safe.wallet import (
    Wallet,
    get_wallets,
)

logger = logging.getLogger(__name__)


@dataclass
class SankeyData:
    addresses: list[str]
    in_flows: list[int] | None
    out_flows: list[int]
    colors: dict[FlowIndex, QColor]
    labels: dict[FlowIndex, str]
    tooltips: dict[FlowIndex, str]
    clickable_labels: set[FlowIndex] = field(default_factory=set)


@dataclass
class SankeyBuilder:
    """Build a diagram from wallet data without accessing its widget."""

    network: bdk.Network
    wallets: list[tuple[Wallet, WalletSignals]]
    btc_symbol: str
    left_arrow: str
    right_arrow: str
    fee_label: str

    def build(
        self,
        serialized_tx: bytes,
        known_fee: int | None,
        txo_data: dict[str, tuple[int, bool]],
    ) -> SankeyData:
        tx = bdk.Transaction(serialized_tx)
        clickable_labels: set[FlowIndex] = set()

        def get_label(
            flow_index: FlowIndex,
            value: int | None,
            label: str | None,
            connect_right: bool = False,
            connect_left: bool = False,
        ) -> str:
            display_label = ""

            if connect_left or connect_right:
                clickable_labels.add(flow_index)
            if connect_left:
                display_label += f"{self.left_arrow} "

            if label:
                display_label += label + "\n"

            if value is not None:
                display_label += Satoshis(value, self.network).str_with_unit(
                    color_formatting=None,
                    btc_symbol=self.btc_symbol,
                )

            if connect_right:
                display_label += f" {self.right_arrow}"
            return display_label.strip("\n")

        addresses: list[str] = []
        wallets = self.wallets

        labels: dict[FlowIndex, str] = {}
        tooltips: dict[FlowIndex, str] = {}
        colors: dict[FlowIndex, QColor] = {}

        # output
        txid_str = str(tx.compute_txid()) if txo_data else ""
        txouts = [TxOut.from_bdk(txout) for txout in tx.output()]
        out_flows: list[int] = [txout.value.to_sat() for txout in txouts]
        for vout, (txout, value) in enumerate(zip(txouts, out_flows, strict=True)):
            flow_index = FlowIndex(flow_type=FlowType.OutFlow, i=vout)
            address = robust_address_str_from_txout(txout, network=self.network)
            addresses.append(address)

            label = self.get_address_label(address)
            color = self.get_address_color(address)

            outpoint = txo_data.get(f"{txid_str}:{vout}") if txo_data else None
            labels[flow_index] = get_label(
                flow_index=flow_index,
                value=value,
                label=label,
                connect_right=bool(outpoint and outpoint[1]),
            )
            tooltips[flow_index] = ""

            if color:
                colors[flow_index] = color

        outpoint_dict = {
            outpoint_str: python_utxo
            for wallet, _ in wallets
            for outpoint_str, python_utxo in wallet.get_all_txos_dict().items()
        }

        # input
        in_flows: list[int | None] = []
        prev_outpoints = get_prev_outpoints(tx)
        for vout, outpoint in enumerate(prev_outpoints):
            outpoint_str = str(outpoint)
            flow_index = FlowIndex(flow_type=FlowType.InFlow, i=vout)

            if outpoint_str in outpoint_dict:
                python_utxo = outpoint_dict[outpoint_str]
                address = python_utxo.address
                value = python_utxo.value
                in_flows.append(value)

                # add labels and colors
                addresses.append(address)

                label = self.get_address_label(address)
                color = self.get_address_color(address)
                labels[flow_index] = get_label(
                    flow_index=flow_index,
                    value=value,
                    label=label,
                    connect_left=bool(
                        python_utxo
                    ),  # if a python utxo is available, it means I know the previous tx
                )
                tooltips[flow_index] = ""
                if color:
                    colors[flow_index] = color
            elif outpoint_str in txo_data:
                value = txo_data[outpoint_str][0]
                in_flows.append(value)
                labels[flow_index] = get_label(flow_index=flow_index, value=value, label=None)
                tooltips[flow_index] = ""
            else:
                # ensure all inputs are known
                in_flows.append(None)
                continue

        # handle cases where i have sufficient info to still construct a diagram
        if None in in_flows and known_fee is not None:
            num_unknown_inputs = in_flows.count(None)
            # For example, 10,000 sats in outputs plus a 500 sat fee implies
            # a 10,500 sat input when exactly one input value is missing.
            missing_inflows = sum(out_flows) + known_fee - sum(v for v in in_flows if v is not None)
            # if there is only 1 input unknown, I can still construct a diagram, if the fee is known
            if num_unknown_inputs == 1:
                for vout, in_flow in enumerate(in_flows):
                    if in_flow is None:
                        in_flows[vout] = missing_inflows
                        flow_index = FlowIndex(flow_type=FlowType.InFlow, i=vout)
                        labels[flow_index] = get_label(
                            flow_index=flow_index, value=missing_inflows, label=None
                        )
                        tooltips[flow_index] = ""
                        break

            elif num_unknown_inputs > 1:
                # if there is fee info, but the inputs are unknown
                # I can make the unknown inputs half transparent
                # to indicate an unknown amount
                remaining_missing_inflows = missing_inflows
                remaining_unknown_inputs = num_unknown_inputs
                for vout, in_flow in enumerate(in_flows):
                    if in_flow is None and remaining_unknown_inputs > 0:
                        amount = remaining_missing_inflows // remaining_unknown_inputs
                        remaining_missing_inflows -= amount
                        remaining_unknown_inputs -= 1

                        in_flows[vout] = amount
                        flow_index = FlowIndex(flow_type=FlowType.InFlow, i=vout)
                        colors[flow_index] = QColor("#00000000")

                if sum(out_flows) + known_fee != sum(v for v in in_flows if v is not None):
                    logger.warning(
                        "Error in sankey bitcoin widget.  "
                        "There should be enough info to construct a partial diagram."
                    )
                    return SankeyData(addresses, None, [], {}, {}, {})

        if None in in_flows:
            return SankeyData(addresses, None, [], {}, {}, {})

        pure_in_flows = [v for v in in_flows if v is not None]
        in_sum = sum(pure_in_flows)
        if any(value < 0 for value in pure_in_flows) or in_sum < sum(out_flows):
            logger.warning("Cannot draw transaction diagram with inconsistent input and output values")
            return SankeyData(addresses, None, [], {}, {}, {})

        # other
        fee = int(in_sum - sum(out_flows))
        if fee > 0:
            out_flows.append(fee)
            flow_index = FlowIndex(FlowType.OutFlow, i=len(txouts))
            labels[flow_index] = self.fee_label
            tooltips[flow_index] = html_f(
                labels[flow_index]
                + "<br>"
                + Satoshis(fee, self.network).str_with_unit(btc_symbol=self.btc_symbol),
                add_html_and_body=True,
            )

        return SankeyData(
            addresses=addresses,
            in_flows=pure_in_flows,
            out_flows=out_flows,
            colors=colors,
            labels=labels,
            tooltips=tooltips,
            clickable_labels=clickable_labels,
        )

    def get_address_label(self, address: str) -> str | None:
        for wallet, _ in self.wallets:
            label = wallet.get_label_for_address(address, autofill_from_txs=False, verbose_label=False)
            if label:
                return label
        return None

    def get_address_color(self, address: str) -> QColor | None:
        if not address:
            return None
        for wallet, signals in self.wallets:
            if wallet.is_my_address_with_peek(address):
                return AddressEdit.color_address(address, wallet, wallet_signals=signals)
        return None


class SankeyBitcoin(SankeyWidget):
    signal_refresh_requested = cast(SignalProtocol[[]], pyqtSignal())

    def __init__(self, network: bdk.Network, wallet_functions: WalletFunctions):
        """Initialize instance."""
        super().__init__()
        self.wallet_functions = wallet_functions
        self.signals = wallet_functions.signals
        self.network = network
        # Resolve glyphs on the GUI thread before building labels in the worker.
        metrics = self.fontMetrics()
        self.left_arrow = "←" if metrics.inFont("←") else "<-"
        self.right_arrow = "→" if metrics.inFont("→") else "->"
        self.tx: bdk.Transaction | None = None
        self.fee_info: FeeInfo | None = None
        self.addresses: list[str] = []
        self.txo_dict: dict[str, PythonUtxo] = {}
        self._calculation_pending = False
        self._refresh_after_calculation = False
        self.signal_tracker = SignalTracker()

        self.signal_tracker.connect(self.signals.any_wallet_updated, self.refresh)
        self.signal_tracker.connect(self.signal_on_label_click, self.on_label_click)

    def refresh(self, update_filter: UpdateFilter):
        """Refresh."""
        if not self.tx:
            return

        if self._calculation_pending and update_filter.addresses:
            # The new transaction's addresses are not known until the result arrives.
            # Coalesce address updates and rebuild before displaying that result.
            self._refresh_after_calculation = True
            return

        should_update = False
        if should_update or update_filter.refresh_all:
            should_update = True
        if should_update or self.tx.compute_txid() in update_filter.txids:
            should_update = True
        if should_update or set(self.outpoints).intersection(update_filter.outpoints):
            should_update = True
        if should_update or set(self.input_outpoints).intersection(update_filter.outpoints):
            should_update = True
        if should_update or set(self.addresses).intersection(update_filter.addresses):
            should_update = True

        if not should_update:
            return

        logger.debug(f"{self.__class__.__name__} update_with_filter")
        self.signal_refresh_requested.emit()

    @property
    def outpoints(self) -> list[OutPoint]:
        """Outpoints."""
        if not self.tx:
            return []
        txid = self.tx.compute_txid()
        return [OutPoint(txid=txid, vout=vout) for vout in range(len(self.tx.output()))]

    @property
    def input_outpoints(self) -> list[OutPoint]:
        """Input outpoints."""
        if not self.tx:
            return []
        return [OutPoint.from_bdk(inp.previous_output) for inp in self.tx.input()]

    def prepare_update(
        self, tx: bdk.Transaction, fee_info: FeeInfo | None, txo_dict: dict[str, PythonUtxo] | None
    ) -> SankeyBuilder:
        """Capture GUI-owned settings before building the diagram in a worker."""
        if self.tx is None or self.tx.compute_txid() != tx.compute_txid():
            self._has_data = False
            self.text_rects.clear()
            self.update()
        self.tx = tx
        self.fee_info = fee_info
        self.txo_dict = txo_dict or {}
        self._calculation_pending = True
        self._refresh_after_calculation = False
        wallets = get_wallets(self.wallet_functions)
        return SankeyBuilder(
            network=self.network,
            wallets=[(wallet, self.wallet_functions.wallet_signals[wallet.id]) for wallet in wallets],
            btc_symbol=self.signals.get_btc_symbol() or BitcoinSymbol.ISO.value,
            left_arrow=self.left_arrow,
            right_arrow=self.right_arrow,
            fee_label=self.tr("Fee"),
        )

    def apply_data(self, data: SankeyData | None) -> bool:
        """Apply the diagram, or request a rebuild and return False if it became stale."""
        self._calculation_pending = False
        if self._refresh_after_calculation:
            self._refresh_after_calculation = False
            self.signal_refresh_requested.emit()
            return False
        self._has_data = False
        self.addresses = data.addresses if data else []
        if data is None or data.in_flows is None:
            self.text_rects.clear()
            self.update()
            return True
        self.set(
            in_flows=data.in_flows,
            out_flows=data.out_flows,
            colors=data.colors,
            labels=data.labels,
            tooltips=data.tooltips,
            clickable_labels=data.clickable_labels,
        )
        return True

    def get_python_txo(self, outpoint: str, wallets: list[Wallet] | None = None) -> PythonUtxo | None:
        """Get python txo."""
        wallets = wallets if wallets else get_wallets(self.wallet_functions)
        for wallet in wallets:
            txo = wallet.get_python_txo(outpoint)
            if txo:
                return txo
        return None

    def on_label_click(self, flow_index: FlowIndex):
        """On label click."""
        if not self.tx:
            return
        if flow_index.flow_type == FlowType.OutFlow:
            # output
            # careful, the last flow_index.i is the fee, so
            # outflow indexes go 1 larger than the actual vout index
            outpoint = OutPoint(txid=self.tx.compute_txid(), vout=flow_index.i)
            txo = self.txo_dict.get(str(outpoint)) or self.get_python_txo(str(outpoint))
            if not txo:
                return
            if txo.is_spent_by_txid:
                # open the spending tx
                self.signals.open_tx_like.emit(
                    PackagedTxLike(tx_like=txo.is_spent_by_txid, focus_ui_elements=UiElements.diagram)
                )

        elif flow_index.flow_type == FlowType.InFlow:
            outpoints = get_prev_outpoints(self.tx)
            if len(outpoints) <= flow_index.i:
                return
            outpoint = outpoints[flow_index.i]
            self.signals.open_tx_like.emit(
                PackagedTxLike(tx_like=outpoint.txid_str, focus_ui_elements=UiElements.diagram)
            )

    def close(self):
        """Close."""
        self.signal_tracker.disconnect_all()
        SignalTools.disconnect_all_signals_from(self)
        self.setVisible(False)
        self.setParent(None)
        return super().close()
