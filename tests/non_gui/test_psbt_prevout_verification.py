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

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call, patch

import bdkpython as bdk
import pytest
from btclib.tx import Tx, TxOut
from btclib_wallet.psbt import Psbt, PsbtIn

from bitcoin_safe.foreign_utxo_resolver import resolve_psbt_inputs
from bitcoin_safe.gui.qt.main import MainWindow
from bitcoin_safe.gui.qt.util import approve_previous_transaction_download
from bitcoin_safe.mempool_manager import explorer_settings, fetch_missing_previous_transactions
from bitcoin_safe.psbt_util import PsbtInputVerification, read_psbt, unsigned_tx_bytes
from bitcoin_safe.pythonbdk_types import OutPoint
from tests.non_gui.test_foreign_utxo import transaction
from tests.non_gui.test_psbt_util import p2wsh_psbt_0_2of3


def missing_parent() -> tuple[Psbt, bdk.Transaction]:
    parsed = read_psbt(p2wsh_psbt_0_2of3)
    parent = parsed.inputs[0].non_witness_utxo
    assert parent is not None
    parsed.inputs[0].non_witness_utxo = None
    parsed.inputs[0].unknown[b"\xfc\x01x\x01"] = b"preserve metadata"
    return parsed, bdk.Transaction(parent.serialize(include_witness=True))


def test_missing_parent_and_local_resolution() -> None:
    parsed, parent = missing_parent()
    psbt = bdk.Psbt(parsed.b64encode(check_validity=False))
    with pytest.raises(ValueError, match="Full previous transactions"):
        PsbtInputVerification(psbt).finish()
    wallet = Mock()
    point = OutPoint(txid=parent.compute_txid(), vout=parsed.inputs[0].prev_out.vout)
    wallet.get_known_outputs_and_transactions.return_value = ({point: None}, {point.txid_str: parent})
    result = resolve_psbt_inputs(PsbtInputVerification(psbt), [wallet]).finish()
    wallet.get_known_outputs_and_transactions.assert_called_once_with({point})
    assert result.fee() == p2wsh_psbt_0_2of3.fee()
    assert unsigned_tx_bytes(result.extract_tx()) == unsigned_tx_bytes(psbt.extract_tx())
    assert read_psbt(result).inputs[0].non_witness_utxo is not None
    assert read_psbt(result).inputs[0].unknown[b"\xfc\x01x\x01"] == b"preserve metadata"
    assert read_psbt(psbt).inputs[0].non_witness_utxo is None


@pytest.mark.parametrize("field", ["amount", "script"])
def test_parent_rejects_conflicting_metadata(field: str) -> None:
    parsed, parent = missing_parent()
    witness = parsed.inputs[0].witness_utxo
    assert witness is not None
    parsed.inputs[0].witness_utxo = (
        TxOut(witness.value - 1, witness.script_pub_key)
        if field == "amount"
        else TxOut(witness.value, b"\x51")
    )
    verification = PsbtInputVerification(bdk.Psbt(parsed.b64encode(check_validity=False)))
    with pytest.raises(ValueError, match="Conflicting PSBT UTXO metadata"):
        verification.add_transactions([parent])


def test_shared_download_cache_and_wrong_txid() -> None:
    parent = transaction([b"\x51"])
    txid = str(parent.compute_txid())
    config = SimpleNamespace(
        network=bdk.Network.REGTEST, mempool_url="https://example.invalid", proxy_url=None
    )
    manager = SimpleNamespace(network_config=config, fetch_transaction=AsyncMock(return_value=parent))
    settings = explorer_settings(config)
    results = asyncio.run(fetch_missing_previous_transactions([txid, txid, "11" * 32], manager, settings))
    assert results[txid] is parent
    assert isinstance(results["11" * 32], ValueError)
    assert manager.fetch_transaction.await_count == 2


@pytest.mark.parametrize("approved", [True, False])
def test_download_consent_returns_bool(approved: bool) -> None:
    explorer = "https://example.invalid"
    with patch("bitcoin_safe.gui.qt.util.question_dialog", return_value=approved) as consent:
        assert approve_previous_transaction_download(2, explorer) is approved
    consent.assert_called_once()
    assert "Previous transactions still missing: 2." in consent.call_args.args[0]
    assert explorer in consent.call_args.args[0]
    assert consent.call_args.kwargs["default_is_true_button"] is False


def test_download_stops_when_settings_change() -> None:
    config = SimpleNamespace(
        network=bdk.Network.REGTEST, mempool_url="https://example.invalid", proxy_url=None
    )
    parent = transaction([b"\x51"])
    txid = str(parent.compute_txid())

    async def fetch(_txid: bdk.Txid) -> bdk.Transaction:
        config.proxy_url = "changed"
        return parent

    manager = SimpleNamespace(network_config=config, fetch_transaction=AsyncMock(side_effect=fetch))
    settings = explorer_settings(config)
    results = asyncio.run(fetch_missing_previous_transactions([txid, "11" * 32], manager, settings))
    assert results[txid] is parent
    assert isinstance(results["11" * 32], ValueError)
    manager.fetch_transaction.assert_awaited_once_with(bdk.Txid.from_string(txid))


def test_signer_parent_reuse_and_wrong_parent() -> None:
    parsed, parent = missing_parent()
    psbt = bdk.Psbt(parsed.b64encode(check_validity=False))
    verified = PsbtInputVerification(psbt, prev_tx_supplier=p2wsh_psbt_0_2of3).finish()
    assert verified.fee() == p2wsh_psbt_0_2of3.fee()
    wrong = Tx.parse(bytes(parent.serialize()), check_validity=False)
    wrong.lock_time += 1
    verification = PsbtInputVerification(psbt)
    verification.add_transactions(
        [bdk.Transaction(wrong.serialize(include_witness=True, check_validity=False))]
    )
    with pytest.raises(ValueError, match="Full previous transactions"):
        verification.finish()


@pytest.mark.parametrize(
    ("approve", "missing", "arrives_during_consent"),
    [(False, False, False), (False, True, False), (True, True, False), (True, True, True)],
)
def test_only_download_missing_parents_with_consent(
    approve: bool, missing: bool, arrives_during_consent: bool
) -> None:
    # Parent A is embedded in just one of two input maps; B is local; C may need a download.
    parents = [transaction([b"\x00\x14" + bytes([i]) * 20] * 2) for i in range(1, 4)]
    embedded, local, remote = [Tx.parse(bytes(tx.serialize()), check_validity=False) for tx in parents]
    parsed = read_psbt(p2wsh_psbt_0_2of3)
    parsed.inputs = [
        PsbtIn(
            previous_tx_id=parent.id,
            output_index=vout,
            witness_utxo=parent.vout[vout],
            non_witness_utxo=parent if include else None,
            check_validity=False,
        )
        for parent, vout, include in [
            (embedded, 0, True),
            (embedded, 1, False),
            (local, 0, False),
            (remote, 0, not missing),
            (remote, 1, False),
        ]
    ]
    psbt = bdk.Psbt(parsed.b64encode(check_validity=False))
    wallet = Mock()
    local_result = {local.id.hex(): parents[1]}
    second_result = {remote.id.hex(): parents[2]} if arrives_during_consent else {}
    wallet.get_known_outputs_and_transactions.side_effect = [({}, local_result), ({}, second_result)]
    network_config = SimpleNamespace(
        network=bdk.Network.REGTEST, mempool_url="https://example.invalid", proxy_url=None
    )
    fetch = AsyncMock(return_value=parents[2])
    window = SimpleNamespace(
        config=SimpleNamespace(network=bdk.Network.REGTEST, network_config=network_config),
        mempool_manager=SimpleNamespace(network_config=network_config, fetch_transaction=fetch),
        wallet_functions=Mock(),
        loop_in_thread=Mock(),
        get_tx_viewer=Mock(return_value=None),
        _open_verified_psbt_in_tab=Mock(),
        _before_close_was_run=False,
        tr=lambda text: text,
    )
    window._reuse_psbt_viewer = lambda psbt: MainWindow._reuse_psbt_viewer(window, psbt)
    window._download_psbt_parents = lambda verification, hidden: MainWindow._download_psbt_parents(
        window, verification, hidden
    )
    with (
        patch("bitcoin_safe.gui.qt.main.get_wallets", return_value=[wallet]),
        patch("bitcoin_safe.gui.qt.util.question_dialog", return_value=approve) as consent,
        patch("bitcoin_safe.gui.qt.main.Message") as message,
    ):
        MainWindow.open_psbt_in_tab(window, psbt)  # type: ignore[arg-type]
        message.assert_not_called()
        local_point = OutPoint(txid=parents[1].compute_txid(), vout=0)
        remote_points = {OutPoint(txid=parents[2].compute_txid(), vout=vout) for vout in (0, 1)}
        expected_calls = [call({local_point} | remote_points if missing else {local_point})]
        if missing and approve:
            expected_calls.append(call(remote_points))
        assert wallet.get_known_outputs_and_transactions.call_args_list == expected_calls
        fetch.assert_not_awaited()
        if not missing:
            consent.assert_not_called()
            window.loop_in_thread.run_task.assert_not_called()
            window._open_verified_psbt_in_tab.assert_called_once()
        elif not approve:
            consent.assert_called_once()
            window.loop_in_thread.run_task.assert_not_called()
            window._open_verified_psbt_in_tab.assert_not_called()
        elif arrives_during_consent:
            consent.assert_called_once()
            window.loop_in_thread.run_task.assert_not_called()
            window._open_verified_psbt_in_tab.assert_called_once()
        else:
            consent.assert_called_once()
            assert consent.call_args.kwargs["default_is_true_button"] is False
            assert "Previous transactions still missing: 1." in consent.call_args.args[0]
            task = window.loop_in_thread.run_task.call_args
            result = asyncio.run(task.args[0])
            task.kwargs["on_success"](result)
            fetch.assert_awaited_once_with(bdk.Txid.from_string(remote.id.hex()))
            window._open_verified_psbt_in_tab.assert_called_once()
            message.assert_not_called()
        if not missing or approve:
            verified = window._open_verified_psbt_in_tab.call_args.args[0]
            assert all(inp.non_witness_utxo is not None for inp in read_psbt(verified).inputs)
        else:
            fetch.assert_not_awaited()


@pytest.mark.parametrize("data_type", ["PSBT", "Tx"])
def test_existing_viewer_does_not_resolve_or_download(data_type: str) -> None:
    from bitcoin_qr_tools.data import DataType

    parsed, _ = missing_parent()
    psbt = bdk.Psbt(parsed.b64encode(check_validity=False))
    existing = Mock()
    existing.data.data_type = DataType.PSBT if data_type == "PSBT" else DataType.Tx
    window = SimpleNamespace(get_tx_viewer=Mock(return_value=existing), tab_wallets=Mock())
    window._reuse_psbt_viewer = lambda psbt: MainWindow._reuse_psbt_viewer(window, psbt)
    with (
        patch("bitcoin_safe.gui.qt.main.resolve_psbt_inputs") as resolve,
        patch("bitcoin_safe.gui.qt.util.question_dialog") as consent,
    ):
        MainWindow.open_psbt_in_tab(window, psbt)  # type: ignore[arg-type]
        resolve.assert_not_called()
        consent.assert_not_called()
    window.tab_wallets.setCurrentWidget.assert_called_once_with(existing)
    if data_type == "PSBT":
        existing.import_untrusted_psbt.assert_called_once_with(psbt)
    else:
        existing.import_untrusted_psbt.assert_not_called()
