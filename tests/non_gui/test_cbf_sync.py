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

import asyncio
from unittest.mock import Mock

import bdkpython as bdk
import pytest
from bitcoin_safe_lib.proxy_info import ProxyInfo

from bitcoin_safe.cbf.cbf_sync import CBF_NEW_WALLET_CHECKPOINT, CBF_UPDATE_INTERVAL, CbfSync
from bitcoin_safe.client import Client
from bitcoin_safe.client_helpers import SyncStatus


def test_cbf_sync_close_shuts_down_node() -> None:
    """Closing CBF sync shuts down its running node."""
    cbf_sync = object.__new__(CbfSync)
    cbf_sync.shutdown_node = Mock()

    cbf_sync.close()

    cbf_sync.shutdown_node.assert_called_once_with()


def test_cbf_shutdown_allows_already_stopped_node(caplog: pytest.LogCaptureFixture) -> None:
    cbf_sync = object.__new__(CbfSync)
    cbf_sync.client = Mock()
    cbf_sync._shutdown_requested = False
    cbf_sync.client.shutdown.side_effect = bdk.CbfError.NodeStopped()

    cbf_sync.shutdown_node()

    cbf_sync.client.shutdown.assert_called_once_with()
    assert not caplog.records


def test_cbf_close_only_shuts_down_once(tmp_path) -> None:
    cbf_sync = CbfSync("test", Mock(), [], tmp_path, None, 1)
    client = Mock()
    cbf_sync.client = client

    cbf_sync.close()
    cbf_sync.close()
    asyncio.run(cbf_sync.attempt_restart_node())

    client.shutdown.assert_called_once_with()
    client.is_running.assert_not_called()


def test_cbf_close_cancels_pending_restart(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    cbf_sync = CbfSync("test", Mock(), [], tmp_path, None, 1)
    client = Mock()
    client.is_running.return_value = False
    cbf_sync.client = client
    build_node = Mock()
    monkeypatch.setattr(cbf_sync, "build_node", build_node)

    async def close_during_delay(delay: float) -> None:
        cbf_sync.close()

    monkeypatch.setattr("bitcoin_safe.cbf.cbf_sync.asyncio.sleep", close_during_delay)
    asyncio.run(cbf_sync.attempt_restart_node())

    client.shutdown.assert_called_once_with()
    build_node.assert_not_called()


def test_cbf_builder_uses_bdk_proxy_resolver(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    wallet = Mock()
    wallet.latest_checkpoint.return_value.height = 100
    builder = Mock()
    builder.scan_type.return_value = builder
    builder.emit_update_every_n_blocks.return_value = builder
    builder.socks5_proxy.return_value = builder
    builder.connections.return_value = builder
    monkeypatch.setattr("bitcoin_safe.cbf.cbf_sync.bdk.CbfBuilder", lambda: builder)
    proxy = ProxyInfo("127.0.0.1", 9050)
    resolved_proxy = proxy.to_bdk()
    resolve = Mock(return_value=resolved_proxy)
    monkeypatch.setattr("bitcoin_safe.cbf.cbf_sync.bdk_proxy_resolver.resolve", resolve)

    CbfSync("test", wallet, [], tmp_path, proxy, 1).build_node()

    resolve.assert_called_once_with(proxy)
    builder.socks5_proxy.assert_called_once_with(proxy=resolved_proxy)


@pytest.mark.parametrize(
    ("checkpoint", "is_new_wallet", "network", "checkpoint_enabled", "expected_recovery_point"),
    [
        pytest.param(0, True, bdk.Network.BITCOIN, True, bdk.RecoveryPoint.OTHER, id="new-mainnet"),
        pytest.param(
            0, False, bdk.Network.BITCOIN, True, bdk.RecoveryPoint.GENESIS_BLOCK, id="existing-mainnet"
        ),
        pytest.param(0, True, bdk.Network.TESTNET, True, bdk.RecoveryPoint.GENESIS_BLOCK, id="new-testnet"),
        pytest.param(0, True, bdk.Network.SIGNET, True, bdk.RecoveryPoint.GENESIS_BLOCK, id="new-signet"),
        pytest.param(
            0, True, bdk.Network.BITCOIN, False, bdk.RecoveryPoint.GENESIS_BLOCK, id="checkpoint-disabled"
        ),
        pytest.param(100, True, bdk.Network.BITCOIN, True, None, id="new-with-persisted-checkpoint"),
        pytest.param(100, False, bdk.Network.BITCOIN, True, None, id="existing-with-persisted-checkpoint"),
    ],
)
def test_cbf_builder_selects_scan_type(
    monkeypatch, tmp_path, checkpoint, is_new_wallet, network, checkpoint_enabled, expected_recovery_point
):
    wallet = Mock()
    wallet.latest_checkpoint.return_value.height = checkpoint
    wallet.network.return_value = network
    builder = Mock()
    builder.scan_type.return_value = builder
    builder.emit_update_every_n_blocks.return_value = builder
    builder.connections.return_value = builder
    if not checkpoint_enabled:
        monkeypatch.setattr("bitcoin_safe.cbf.cbf_sync.CBF_NEW_WALLET_CHECKPOINT", None)
    monkeypatch.setattr("bitcoin_safe.cbf.cbf_sync.bdk.CbfBuilder", lambda: builder)
    monkeypatch.setattr("bitcoin_safe.cbf.cbf_sync.DescriptorInfo.from_str", lambda _descriptor: Mock())
    get_recovery_point = Mock(return_value=bdk.RecoveryPoint.GENESIS_BLOCK())
    monkeypatch.setattr("bitcoin_safe.cbf.cbf_sync.get_recovery_point", get_recovery_point)
    cbf = CbfSync("test", wallet, [], tmp_path, None, 1, is_new_wallet=is_new_wallet)

    cbf.build_node()

    scan_type = builder.scan_type.call_args.kwargs["scan_type"]
    if expected_recovery_point is None:
        assert isinstance(scan_type, bdk.ScanType.SYNC)
        get_recovery_point.assert_not_called()
    else:
        assert isinstance(scan_type, bdk.ScanType.RECOVERY)
        assert isinstance(scan_type.checkpoint, expected_recovery_point)
        if expected_recovery_point is bdk.RecoveryPoint.OTHER:
            assert CBF_NEW_WALLET_CHECKPOINT is not None
            height, block_hash = CBF_NEW_WALLET_CHECKPOINT
            assert scan_type.checkpoint.birthday.height == height
            assert str(scan_type.checkpoint.birthday.hash) == block_hash
            get_recovery_point.assert_not_called()
        else:
            get_recovery_point.assert_called_once()
            assert get_recovery_point.call_args.kwargs["network"] == network
    builder.emit_update_every_n_blocks.assert_called_once_with(CBF_UPDATE_INTERVAL)
    builder.build.assert_called_once_with(wallet)


def test_cbf_intermediate_updates_do_not_mark_wallet_synced(tmp_path):
    wallet = Mock()
    wallet.latest_checkpoint.return_value.height = 1_000
    cbf = CbfSync("test", wallet, [], tmp_path, None, 1)
    cbf._height = 2_000
    client = object.__new__(Client)
    client.client = cbf
    client._sync_status = SyncStatus.syncing
    client.progress = 0.5
    client.status_msg = ""
    client._update_queue = asyncio.Queue()
    update = Mock()

    client.queue_update(update)
    client.on_update(update)
    assert client.sync_status == SyncStatus.syncing
    assert client.progress < 1

    wallet.latest_checkpoint.return_value.height = 2_000
    client.on_update(update)
    assert client.sync_status == SyncStatus.synced
    assert client.progress == 1


def test_cbf_header_and_filter_progress(tmp_path):
    wallet = Mock()
    wallet.latest_checkpoint.return_value.height = 0
    cbf = CbfSync("test", wallet, [], tmp_path, None, 1)
    cbf._height = 2_000
    client = object.__new__(Client)
    client.client = cbf
    client._sync_status = SyncStatus.syncing
    client.progress = 0.0
    client.status_msg = ""

    client.handle_log_info(bdk.Info.CF_HEADERS_ADDED(height=1_000))
    assert client.progress == pytest.approx(0.25)
    assert "1000" in client.status_msg
    assert client.sync_status == SyncStatus.syncing

    client.handle_log_info(bdk.Info.CF_HEADERS_ADDED(height=2_000))
    assert client.progress == pytest.approx(0.5)
    assert client.sync_status == SyncStatus.syncing

    client.handle_log_info(bdk.Info.FILTER_ADDED(height=1_000))
    assert client.progress == pytest.approx(0.75)
    assert "1000" in client.status_msg
    assert client.sync_status == SyncStatus.syncing

    client.handle_log_info(bdk.Info.FILTER_ADDED(height=2_000))
    assert client.progress == Client.MAX_PROGRESS_WHILE_SYNC
    assert client.sync_status == SyncStatus.syncing

    wallet.latest_checkpoint.return_value.height = 2_000
    client.on_update(Mock())
    assert client.progress == 1
    assert client.sync_status == SyncStatus.synced
