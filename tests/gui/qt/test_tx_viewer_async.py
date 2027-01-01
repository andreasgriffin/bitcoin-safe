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

import asyncio
from pathlib import Path
from threading import Event, get_ident
from unittest.mock import Mock

import bdkpython as bdk
import pytest
from bitcoin_safe_lib.async_tools.loop_in_thread import LoopInThread
from bitcoin_safe_lib.bitcoin_data.data import Data
from PyQt6.QtCore import Qt
from pytestqt.qtbot import QtBot

from bitcoin_safe.address_comparer import AddressComparer, FuzzyMatch
from bitcoin_safe.fx import FX
from bitcoin_safe.gui.qt.qt_wallet import create_tx_viewer
from bitcoin_safe.gui.qt.sankey_bitcoin import SankeyBuilder, SankeyData
from bitcoin_safe.gui.qt.sankey_widget import FlowIndex, FlowType
from bitcoin_safe.gui.qt.ui_tx.ui_tx_viewer import UITx_Viewer
from bitcoin_safe.mempool_manager import MempoolManager
from bitcoin_safe.pythonbdk_types import OutPoint, PythonUtxo, TxOut
from bitcoin_safe.signals import Signals, UpdateFilter, WalletFunctions, WalletSignals
from bitcoin_safe.wallet import Wallet
from tests.helpers import TestConfig as ConfigForTest
from tests.non_gui.test_psbt_util import p2wsh_psbt_0_1of1, tr_psbt_singlesig


@pytest.fixture
def viewer(qtbot: QtBot, loop_in_thread: LoopInThread) -> UITx_Viewer:
    config = ConfigForTest()
    config.network = bdk.Network.REGTEST
    signals = Signals()
    fx = FX(config=config, loop_in_thread=loop_in_thread, update_rates=False)
    mempool = MempoolManager(config.network_config, signals, loop_in_thread)
    widget = create_tx_viewer(
        config,
        WalletFunctions(signals),
        fx,
        mempool,
        bdk.Network.REGTEST,
        Data.from_psbt(p2wsh_psbt_0_1of1, bdk.Network.REGTEST),
        None,
        None,
    )
    qtbot.addWidget(widget)
    loop_in_thread.run_background(asyncio.sleep(0)).result(timeout=10)
    qtbot.wait(50)
    yield widget
    widget.close()
    mempool.close()
    fx.close()


def test_sankey_builder_reconstructs_unknown_input_from_exact_fee() -> None:
    tx = p2wsh_psbt_0_1of1.extract_tx_unchecked_fee_rate()
    builder = SankeyBuilder(bdk.Network.REGTEST, [], "BTC", "<-", "->", "Fee")
    data = builder.build(tx.serialize(), 500, {})

    assert data is not None
    total_outputs = sum(output.value.to_sat() for output in tx.output())
    assert data.in_flows == [total_outputs + 500]
    assert data.out_flows == [*(output.value.to_sat() for output in tx.output()), 500]
    assert data.labels[FlowIndex(FlowType.OutFlow, len(tx.output()))] == "Fee"
    incomplete = builder.build(tx.serialize(), None, {})
    assert incomplete.in_flows is None
    assert incomplete.addresses


def test_sankey_builder_uses_known_wallet_input() -> None:
    tx = p2wsh_psbt_0_1of1.extract_tx_unchecked_fee_rate()
    total_outputs = sum(output.value.to_sat() for output in tx.output())
    outpoint = OutPoint.from_bdk(tx.input()[0].previous_output)
    txout = TxOut(value=bdk.Amount.from_sat(total_outputs + 500), script_pubkey=tx.output()[0].script_pubkey)
    wallet = Mock(spec=Wallet)
    wallet.get_label_for_address.return_value = None
    wallet.is_my_address_with_peek.return_value = None
    wallet.get_all_txos_dict.return_value = {str(outpoint): PythonUtxo("", outpoint, txout)}
    builder = SankeyBuilder(bdk.Network.REGTEST, [(wallet, WalletSignals())], "BTC", "<-", "->", "Fee")

    output = OutPoint(txid=tx.compute_txid(), vout=0)
    data = builder.build(tx.serialize(), None, {str(output): (tx.output()[0].value.to_sat(), True)})

    assert data.in_flows == [total_outputs + 500]
    assert data.out_flows[-1] == 500
    assert data.clickable_labels == {FlowIndex(FlowType.InFlow, 0), FlowIndex(FlowType.OutFlow, 0)}


def test_sankey_builder_rejects_inputs_smaller_than_outputs() -> None:
    tx = p2wsh_psbt_0_1of1.extract_tx_unchecked_fee_rate()
    total_outputs = sum(output.value.to_sat() for output in tx.output())
    outpoint = OutPoint.from_bdk(tx.input()[0].previous_output)
    builder = SankeyBuilder(bdk.Network.REGTEST, [], "BTC", "<-", "->", "Fee")

    data = builder.build(tx.serialize(), None, {str(outpoint): (total_outputs - 1, False)})

    assert data.in_flows is None


def test_sankey_applies_clickable_labels(viewer: UITx_Viewer) -> None:
    flow = FlowIndex(FlowType.InFlow, 0)
    sankey = viewer.column_sankey.sankey_bitcoin
    assert sankey.apply_data(SankeyData([], [100], [100], {}, {flow: "<- 100"}, {}, {flow}))
    assert sankey.clickable_labels == {flow}


def test_sankey_results_are_applied_on_gui_thread_only_if_current(
    viewer: UITx_Viewer, qtbot: QtBot, loop_in_thread: LoopInThread, monkeypatch: pytest.MonkeyPatch
) -> None:
    threads: list[int] = []
    calls: list[int] = []
    applied: list[tuple[int, int]] = []

    def build(
        self: SankeyBuilder,
        serialized_tx: bytes,
        known_fee: int | None,
        txo_data: dict[str, tuple[int, bool]],
    ) -> SankeyData:
        threads.append(get_ident())
        calls.append(len(calls) + 1)
        value = calls[-1]
        return SankeyData([], [value], [value], {}, {}, {})

    sankey = viewer.column_sankey.sankey_bitcoin
    apply_data = sankey.apply_data

    def apply(data: SankeyData | None) -> bool:
        assert data is not None and data.in_flows is not None
        applied.append((get_ident(), data.in_flows[0]))
        return apply_data(data)

    monkeypatch.setattr(SankeyBuilder, "build", build)
    monkeypatch.setattr(sankey, "apply_data", apply)
    tx = p2wsh_psbt_0_1of1.extract_tx_unchecked_fee_rate()

    # Queue the first result without processing GUI events, then request a new one.
    viewer.set_sankey(tx)
    loop_in_thread.run_background(asyncio.sleep(0)).result(timeout=10)
    viewer.set_sankey(tx)
    qtbot.waitUntil(lambda: bool(applied), timeout=10_000)
    assert applied == [(get_ident(), 2)]
    assert len(threads) == 2 and all(thread != get_ident() for thread in threads)

    sankey.refresh(UpdateFilter(refresh_all=True))
    qtbot.waitUntil(lambda: len(applied) == 2, timeout=10_000)
    assert applied == [(get_ident(), 2), (get_ident(), 3)]

    viewer.set_sankey(tx)
    loop_in_thread.run_background(asyncio.sleep(0)).result(timeout=10)
    viewer.close()
    qtbot.wait(50)
    assert applied == [(get_ident(), 2), (get_ident(), 3)]


@pytest.mark.parametrize("result_queued", [False, True])
def test_address_update_during_sankey_calculation_rebuilds_latest_labels(
    viewer: UITx_Viewer,
    qtbot: QtBot,
    loop_in_thread: LoopInThread,
    monkeypatch: pytest.MonkeyPatch,
    result_queued: bool,
) -> None:
    started, release = Event(), Event()
    label = ["old"]
    calculated_labels: list[str] = []
    displayed_labels: list[str] = []
    sankey = viewer.column_sankey.sankey_bitcoin
    previous_tx = p2wsh_psbt_0_1of1.extract_tx_unchecked_fee_rate()
    current_tx = tr_psbt_singlesig.extract_tx_unchecked_fee_rate()
    flow = FlowIndex(FlowType.OutFlow, 0)
    sankey.prepare_update(previous_tx, None, {})
    sankey.apply_data(SankeyData(["previous-address"], [100], [100], {}, {flow: "previous"}, {}))

    def build(
        self: SankeyBuilder,
        serialized_tx: bytes,
        known_fee: int | None,
        txo_data: dict[str, tuple[int, bool]],
    ) -> SankeyData:
        captured_label = label[0]
        calculated_labels.append(captured_label)
        if len(calculated_labels) == 1:
            started.set()
            if not result_queued:
                release.wait(timeout=10)
        return SankeyData(["current-address"], [100], [100], {}, {flow: captured_label}, {})

    apply_data = sankey.apply_data

    def apply(data: SankeyData | None) -> bool:
        applied = apply_data(data)
        if applied and data:
            displayed_labels.append(data.labels[flow])
        return applied

    monkeypatch.setattr(SankeyBuilder, "build", build)
    monkeypatch.setattr(sankey, "apply_data", apply)
    try:
        viewer.set_sankey(current_tx)
        if result_queued:
            # Finish the worker without processing its queued GUI callback.
            loop_in_thread.run_background(asyncio.sleep(0)).result(timeout=10)
            assert started.is_set()
        else:
            qtbot.waitUntil(started.is_set, timeout=5_000)
        label[0] = "new"
        sankey.refresh(UpdateFilter(addresses={"current-address"}))
        sankey.refresh(UpdateFilter(addresses={"another-address"}))
    finally:
        release.set()

    qtbot.waitUntil(lambda: sankey.labels == {flow: "new"}, timeout=5_000)
    assert calculated_labels == ["old", "new"]
    assert displayed_labels == ["new"]

    sankey.refresh(UpdateFilter(addresses={"unrelated-address"}))
    qtbot.wait(50)
    assert calculated_labels == ["old", "new"]


def test_sankey_stays_interactive_during_same_transaction_refresh(
    viewer: UITx_Viewer, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    started, release = Event(), Event()
    clicked: list[FlowIndex] = []
    calls: list[int] = []
    sankey = viewer.column_sankey.sankey_bitcoin
    tx = p2wsh_psbt_0_1of1.extract_tx_unchecked_fee_rate()
    flow = FlowIndex(FlowType.InFlow, 0)
    sankey.prepare_update(tx, None, {})
    sankey.apply_data(SankeyData([], [100], [100], {}, {flow: "source"}, {}))
    sankey.resize(800, 200)
    sankey._update_label_positions()
    rect = next(rect for rect, index in sankey.text_rects if index == flow)
    sankey.signal_on_label_click.connect(clicked.append)

    def build(
        self: SankeyBuilder,
        serialized_tx: bytes,
        known_fee: int | None,
        txo_data: dict[str, tuple[int, bool]],
    ) -> SankeyData:
        calls.append(1)
        started.set()
        release.wait(timeout=10)
        if len(calls) == 1:
            return SankeyData([], [200], [200], {}, {flow: "refreshed"}, {})
        return SankeyData([], None, [], {}, {}, {})

    monkeypatch.setattr(SankeyBuilder, "build", build)
    try:
        # A different Transaction object with the same txid is still a refresh.
        viewer.set_sankey(bdk.Transaction(tx.serialize()))
        qtbot.waitUntil(started.is_set, timeout=5_000)
        assert sankey.has_data
        assert sankey.render_for_pdf() is not None
        qtbot.mouseClick(sankey, Qt.MouseButton.LeftButton, pos=rect.center().toPoint())
        assert clicked == [flow]
    finally:
        release.set()

    qtbot.waitUntil(lambda: sankey.labels == {flow: "refreshed"}, timeout=5_000)
    assert sankey.render_for_pdf() is not None
    sankey._update_label_positions()
    assert sankey.text_rects

    viewer.set_sankey(bdk.Transaction(tx.serialize()))
    qtbot.waitUntil(lambda: not sankey.has_data, timeout=5_000)
    assert not sankey.text_rects
    assert sankey.render_for_pdf() is None


def test_sankey_clears_when_switching_transactions(
    viewer: UITx_Viewer, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    started, release = Event(), Event()
    sankey = viewer.column_sankey.sankey_bitcoin
    tx = p2wsh_psbt_0_1of1.extract_tx_unchecked_fee_rate()
    other_tx = tr_psbt_singlesig.extract_tx_unchecked_fee_rate()
    assert tx.compute_txid() != other_tx.compute_txid()
    flow = FlowIndex(FlowType.InFlow, 0)
    sankey.prepare_update(tx, None, {})
    sankey.apply_data(SankeyData([], [100], [100], {}, {flow: "source"}, {}))
    sankey.resize(800, 200)
    sankey._update_label_positions()
    assert sankey.text_rects
    viewer._on_export_file_menu_updated()
    menu = viewer.export_data_simple.button_export_file.menu()
    assert menu is not None
    assert any(action.objectName() == "action_export_svg" for action in menu.actions())

    def build(
        self: SankeyBuilder,
        serialized_tx: bytes,
        known_fee: int | None,
        txo_data: dict[str, tuple[int, bool]],
    ) -> SankeyData:
        started.set()
        release.wait(timeout=10)
        return SankeyData([], [200], [200], {}, {flow: "new"}, {})

    monkeypatch.setattr(SankeyBuilder, "build", build)
    try:
        viewer.set_sankey(other_tx)
        qtbot.waitUntil(started.is_set, timeout=5_000)
        assert not sankey.has_data
        assert not sankey.text_rects
        assert sankey.render_for_pdf() is None
        assert not any(action.objectName() == "action_export_svg" for action in menu.actions())
        svg_file = tmp_path / "stale.svg"
        sankey._export_to_svg(svg_file)
        assert not svg_file.exists()
    finally:
        release.set()

    qtbot.waitUntil(lambda: sankey.has_data, timeout=5_000)
    assert sankey.labels == {flow: "new"}
    assert any(action.objectName() == "action_export_svg" for action in menu.actions())


def test_sankey_apply_failure_is_contained(
    viewer: UITx_Viewer, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    tx = p2wsh_psbt_0_1of1.extract_tx_unchecked_fee_rate()
    sankey = viewer.column_sankey.sankey_bitcoin
    sankey.prepare_update(tx, None, {})
    sankey.apply_data(SankeyData([], [100], [100], {}, {}, {}))

    def build(
        self: SankeyBuilder,
        serialized_tx: bytes,
        known_fee: int | None,
        txo_data: dict[str, tuple[int, bool]],
    ) -> SankeyData:
        return SankeyData([], [1], [2], {}, {}, {})

    monkeypatch.setattr(SankeyBuilder, "build", build)
    viewer.set_sankey(tx)
    qtbot.waitUntil(lambda: "Could not display transaction diagram" in caplog.text, timeout=5_000)
    assert not sankey.has_data
    assert sankey.render_for_pdf() is None


def test_svg_export_does_not_write_a_diagram_invalidated_by_the_save_dialog(
    viewer: UITx_Viewer, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    tx = p2wsh_psbt_0_1of1.extract_tx_unchecked_fee_rate()
    other_tx = tr_psbt_singlesig.extract_tx_unchecked_fee_rate()
    sankey = viewer.column_sankey.sankey_bitcoin
    sankey.prepare_update(tx, None, {})
    sankey.apply_data(SankeyData([], [100], [100], {}, {}, {}))
    svg_file = tmp_path / "stale.svg"

    def choose_file(*args: object) -> tuple[str, str]:
        sankey.prepare_update(other_tx, None, {})
        return str(svg_file), ""

    monkeypatch.setattr("bitcoin_safe.gui.qt.sankey_widget.QFileDialog.getSaveFileName", choose_file)
    sankey.export_to_svg()
    assert not svg_file.exists()


@pytest.mark.parametrize(
    ("initially_available", "diagram_selected", "still_available"),
    [(False, False, False), (True, True, False), (True, False, False), (True, True, True)],
)
def test_wallet_refresh_preserves_selection_unless_diagram_becomes_unavailable(
    viewer: UITx_Viewer,
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    initially_available: bool,
    diagram_selected: bool,
    still_available: bool,
) -> None:
    tx = p2wsh_psbt_0_1of1.extract_tx_unchecked_fee_rate()
    sankey = viewer.column_sankey.sankey_bitcoin
    sankey.prepare_update(tx, None, {})
    if initially_available:
        sankey.apply_data(SankeyData([], [100], [100], {}, {}, {}))
        viewer.fill_button_group()
    else:
        sankey.apply_data(None)
    viewer.focus_tab(viewer.column_sankey if diagram_selected else viewer.column_inputs)

    applied: list[bool] = []
    apply_data = sankey.apply_data

    def apply(data: SankeyData | None) -> bool:
        result = apply_data(data)
        applied.append(True)
        return result

    def build(
        self: SankeyBuilder,
        serialized_tx: bytes,
        known_fee: int | None,
        txo_data: dict[str, tuple[int, bool]],
    ) -> SankeyData:
        return SankeyData([], [100] if still_available else None, [100], {}, {}, {})

    monkeypatch.setattr(sankey, "apply_data", apply)
    monkeypatch.setattr(SankeyBuilder, "build", build)
    refresh_buttons = Mock(wraps=viewer.fill_button_group)
    monkeypatch.setattr(viewer, "fill_button_group", refresh_buttons)
    viewer._refresh_sankey()
    qtbot.waitUntil(lambda: bool(applied), timeout=5_000)
    selected = (
        viewer.column_recipients
        if diagram_selected and not still_available
        else viewer.column_sankey
        if diagram_selected
        else viewer.column_inputs
    )
    assert not selected.isHidden()
    assert refresh_buttons.call_count == int(initially_available != still_available)


def test_poisoning_results_are_discarded_after_refresh_or_close(
    viewer: UITx_Viewer, qtbot: QtBot, loop_in_thread: LoopInThread, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = [("old", "similar", FuzzyMatch(False, 1, []))]
    applied: list[list[tuple[str, str, FuzzyMatch]]] = []
    bar = viewer.address_poisoning_warning_bar
    apply_matches = bar.set_poisonous_matches

    def apply(matches: list[tuple[str, str, FuzzyMatch]]) -> None:
        applied.append(matches)
        apply_matches(matches)

    monkeypatch.setattr(AddressComparer, "poisonous", lambda addresses: found if "old" in addresses else [])
    monkeypatch.setattr(bar, "set_poisonous_matches", apply)
    viewer.set_poisoning_warning_bar([], ["old"])
    loop_in_thread.run_background(asyncio.sleep(0)).result(timeout=10)
    viewer.set_poisoning_warning_bar([], ["new"])
    qtbot.waitUntil(lambda: bool(applied), timeout=10_000)
    assert applied == [[]]

    viewer.set_poisoning_warning_bar([], ["old"])
    loop_in_thread.run_background(asyncio.sleep(0)).result(timeout=10)
    viewer.close()
    qtbot.wait(50)
    assert applied == [[]]


def test_file_tool_button_avoids_eager_json_and_recipient_decoding(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bitcoin_safe.gui.qt import export_data
    from bitcoin_safe.gui.qt.export_data import FileToolButton

    tx = p2wsh_psbt_0_1of1.extract_tx_unchecked_fee_rate()
    data = Data.from_tx(tx, bdk.Network.REGTEST)

    json_calls: list[int] = []
    recipient_calls: list[int] = []
    real_tx_to_dict = export_data.transaction_to_dict
    real_get_recipients = export_data.get_recipients_from_data

    def tracked_tx_to_dict(*args, **kwargs):
        json_calls.append(1)
        return real_tx_to_dict(*args, **kwargs)

    def tracked_get_recipients(*args, **kwargs):
        recipient_calls.append(1)
        return real_get_recipients(*args, **kwargs)

    monkeypatch.setattr(export_data, "transaction_to_dict", tracked_tx_to_dict)
    monkeypatch.setattr(export_data, "get_recipients_from_data", tracked_get_recipients)

    button = FileToolButton(data=data, network=bdk.Network.REGTEST)
    qtbot.addWidget(button)
    button.set_data(data)

    assert not json_calls
    assert not recipient_calls
    assert button.action_export_recipients_csv is not None

    copied: list[str] = []
    monkeypatch.setattr(export_data, "do_copy", copied.append)
    button.on_action_json()
    assert len(json_calls) == 1
    assert copied and tx.compute_txid().__str__() in copied[0]


def test_sankey_builder_marks_spent_outputs_from_txo_data() -> None:
    tx = p2wsh_psbt_0_1of1.extract_tx_unchecked_fee_rate()
    txid_str = str(tx.compute_txid())
    builder = SankeyBuilder(bdk.Network.REGTEST, [], "BTC", "<-", "->", "Fee")
    data = builder.build(
        tx.serialize(),
        500,
        {f"{txid_str}:0": (tx.output()[0].value.to_sat(), True)},
    )

    assert data.labels[FlowIndex(FlowType.OutFlow, 0)].endswith(" ->")
    if len(tx.output()) > 1:
        assert not data.labels[FlowIndex(FlowType.OutFlow, 1)].endswith(" ->")


def test_export_data_simple_reloads_when_reopened_after_early_close(
    qtbot: QtBot, loop_in_thread: LoopInThread, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bitcoin_safe.gui.qt import export_data
    from bitcoin_safe.gui.qt.export_data import ExportDataSimple

    started = Event()
    release = Event()
    calls: list[int] = []
    real_generate = export_data.generate_qr_fragments

    def tracked_generate(serialized, data_type, network, qr_export_type, wallet_id):
        calls.append(1)
        if len(calls) == 1:
            started.set()
            release.wait(timeout=10)
        return real_generate(serialized, data_type, network, qr_export_type, wallet_id)

    monkeypatch.setattr(export_data, "generate_qr_fragments", tracked_generate)
    widget = ExportDataSimple(
        data=Data.from_psbt(tr_psbt_singlesig, network=bdk.Network.REGTEST),
        signals_min=Signals(),
        network=bdk.Network.REGTEST,
        loop_in_thread=loop_in_thread,
    )
    qtbot.addWidget(widget)

    widget.show()
    try:
        qtbot.waitUntil(started.is_set, timeout=5_000)
        widget.close()
    finally:
        release.set()

    loop_in_thread.run_background(asyncio.sleep(0)).result(timeout=10)
    qtbot.wait(50)
    assert not widget.qr_label.svg_renderers

    # Reopening after closing mid-generation must generate QR images cleanly.
    widget.show()
    qtbot.waitUntil(lambda: bool(widget.qr_label.svg_renderers), timeout=10_000)
    assert len(calls) == 2


def test_viewer_get_total_uses_transaction_outputs_not_mutable_recipients(
    viewer: UITx_Viewer,
) -> None:
    tx = p2wsh_psbt_0_1of1.extract_tx_unchecked_fee_rate()
    expected_outputs = sum(output.value.to_sat() for output in tx.output())
    fee = 500
    from bitcoin_safe.psbt_util import FeeInfo

    viewer.set_tx(tx, fee_info=FeeInfo(fee, tx.vsize(), False, False))
    assert viewer.get_total() == expected_outputs + fee

    # Mutating the recipient UI list must not change the transaction total.
    viewer.recipients.recipients = []
    assert viewer.get_total() == expected_outputs + fee

    # Replacing viewer.data must invalidate the cached output sum.
    other_tx = tr_psbt_singlesig.extract_tx_unchecked_fee_rate()
    other_outputs = sum(output.value.to_sat() for output in other_tx.output())
    viewer.data = Data.from_tx(other_tx, bdk.Network.REGTEST)
    viewer.fee_info = FeeInfo(fee, other_tx.vsize(), False, False)
    assert viewer.get_total() == other_outputs + fee
