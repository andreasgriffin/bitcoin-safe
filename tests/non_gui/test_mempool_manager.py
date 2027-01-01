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
import datetime
import json
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urljoin

import bdkpython as bdk

from bitcoin_safe.constants import MIN_RELAY_FEE
from bitcoin_safe.mempool_data import MempoolData
from bitcoin_safe.mempool_manager import MempoolManager, TxPrio
from bitcoin_safe.network_config import NetworkConfig, get_mempool_url
from bitcoin_safe.signals import SignalsMin


class FakeLoopInThread:
    def __init__(self) -> None:
        self._loop = None

    async def run_parallel(self, coros):
        return [await coro for coro in coros]


def test_fee_rate_to_projected_block_index() -> None:
    manager = MempoolManager(NetworkConfig(network=bdk.Network.SIGNET), SignalsMin(), FakeLoopInThread())
    manager.data.mempool_blocks = [
        {"feeRange": [20.0, 30.0]},
        {"feeRange": [15.0, 24.0]},
        {"feeRange": [8.0, 10.0]},
    ]
    manager.data.mempool_dict["vsize"] = 3_000_000
    for rate, expected_index in [(35.0, 0), (24.0, 0), (19.0, 1), (12.0, 2), (0.5, 2)]:
        assert manager.fee_rate_to_projected_block_index(rate) == expected_index

    manager.data.mempool_dict["vsize"] = 2_000_000
    assert manager.fee_rate_to_projected_block_index(0.5) == 1
    manager.data.mempool_blocks = []
    assert manager.fee_rate_to_projected_block_index(0.5) == 0


def test_urljoin_handles_slashless_network_paths() -> None:
    assert (
        urljoin("https://mempool.space/signet/", "api/v1/fees/recommended")
        == "https://mempool.space/signet/api/v1/fees/recommended"
    )
    assert (
        urljoin("https://mempool.space/testnet4/", "api/v1/fees/recommended")
        == "https://mempool.space/testnet4/api/v1/fees/recommended"
    )


def test_mempool_manager_ignores_html_fee_payload(monkeypatch) -> None:
    manager = MempoolManager(
        network_config=NetworkConfig(network=bdk.Network.SIGNET),
        signals_min=SignalsMin(),
        loop_in_thread=FakeLoopInThread(),
    )
    manager.network_config.mempool_url = "https://mempool.space/signet"
    original_recommended = dict(manager.data.recommended)

    fetched_urls: list[str] = []

    async def fake_fetch(url: str, proxies=None, timeout="default"):
        del proxies, timeout
        fetched_urls.append(url)
        payloads = {
            "https://mempool.space/signet/api/v1/fees/mempool-blocks": [
                {
                    "blockSize": 975_000,
                    "blockVSize": 975_000,
                    "nTx": 1_800,
                    "totalFees": 1_200_000,
                    "medianFee": 12.0,
                    "feeRange": [12.0, 20.0],
                }
            ],
            "https://mempool.space/signet/api/v1/fees/recommended": "<html>not json</html>",
            "https://mempool.space/signet/api/mempool": {
                "count": 4_500,
                "vsize": 2_825_000,
                "total_fee": 2_500_000,
                "fee_histogram": [],
            },
        }
        return payloads[url]

    monkeypatch.setattr("bitcoin_safe.mempool_manager.fetch_from_url", fake_fetch)

    asyncio.run(manager._set_data_from_mempoolspace())

    assert fetched_urls == [
        "https://mempool.space/signet/api/v1/fees/mempool-blocks",
        "https://mempool.space/signet/api/v1/fees/recommended",
        "https://mempool.space/signet/api/mempool",
    ]
    assert manager.data.recommended == original_recommended
    assert manager.get_prio_fee_rates()[TxPrio.low] == float(MIN_RELAY_FEE)
    assert manager.data.mempool_blocks[0]["medianFee"] == 12.0
    assert manager.data.mempool_dict["count"] == 4_500


def test_mempool_manager_normalizes_empty_mempool_blocks_payload(monkeypatch) -> None:
    manager = MempoolManager(
        network_config=NetworkConfig(network=bdk.Network.SIGNET),
        signals_min=SignalsMin(),
        loop_in_thread=FakeLoopInThread(),
    )
    manager.network_config.mempool_url = "https://mempool.space/signet"

    async def fake_fetch(url: str, proxies=None, timeout="default"):
        del proxies, timeout
        payloads = {
            "https://mempool.space/signet/api/v1/fees/mempool-blocks": [],
            "https://mempool.space/signet/api/v1/fees/recommended": {
                "fastestFee": 2.0,
                "halfHourFee": 1.5,
                "hourFee": float(MIN_RELAY_FEE),
                "economyFee": float(MIN_RELAY_FEE),
                "minimumFee": float(MIN_RELAY_FEE),
            },
            "https://mempool.space/signet/api/mempool": {
                "count": 0,
                "vsize": 0,
                "total_fee": 0,
                "fee_histogram": [],
            },
        }
        return payloads[url]

    monkeypatch.setattr("bitcoin_safe.mempool_manager.fetch_from_url", fake_fetch)

    asyncio.run(manager._set_data_from_mempoolspace())

    assert manager.data.mempool_blocks == [
        {
            "blockSize": 1,
            "blockVSize": 1,
            "nTx": 0,
            "totalFees": MIN_RELAY_FEE,
            "medianFee": MIN_RELAY_FEE,
            "feeRange": [MIN_RELAY_FEE, MIN_RELAY_FEE],
        }
    ]
    assert manager.fee_rates_min_max(0) == (MIN_RELAY_FEE, MIN_RELAY_FEE)
    assert manager.median_block_fee_rate(0) == MIN_RELAY_FEE
    assert manager.block_info(0).median_fee == MIN_RELAY_FEE
    assert manager.max_reasonable_fee_rate() == MIN_RELAY_FEE * 1.2


def test_mempool_manager_ignores_invalid_fee_range_payload(monkeypatch) -> None:
    manager = MempoolManager(
        network_config=NetworkConfig(network=bdk.Network.SIGNET),
        signals_min=SignalsMin(),
        loop_in_thread=FakeLoopInThread(),
    )
    manager.network_config.mempool_url = "https://mempool.space/signet"
    original_mempool_blocks = [dict(block) for block in manager.data.mempool_blocks]

    async def fake_fetch(url: str, proxies=None, timeout="default"):
        del proxies, timeout
        payloads = {
            "https://mempool.space/signet/api/v1/fees/mempool-blocks": [
                {
                    "blockSize": 975_000,
                    "blockVSize": 975_000,
                    "nTx": 1_800,
                    "totalFees": 1_200_000,
                    "medianFee": 12.0,
                    "feeRange": [],
                }
            ],
            "https://mempool.space/signet/api/v1/fees/recommended": manager.data.recommended,
            "https://mempool.space/signet/api/mempool": manager.data.mempool_dict,
        }
        return payloads[url]

    monkeypatch.setattr("bitcoin_safe.mempool_manager.fetch_from_url", fake_fetch)

    asyncio.run(manager._set_data_from_mempoolspace())

    assert manager.data.mempool_blocks == original_mempool_blocks


def test_mempool_manager_rejects_unreasonable_fee_payload(monkeypatch) -> None:
    manager = MempoolManager(
        network_config=NetworkConfig(network=bdk.Network.SIGNET),
        signals_min=SignalsMin(),
        loop_in_thread=FakeLoopInThread(),
    )
    manager.network_config.mempool_url = "https://mempool.space/signet"
    original_recommended = dict(manager.data.recommended)
    original_mempool_blocks = [dict(block) for block in manager.data.mempool_blocks]

    async def fake_fetch(url: str, proxies=None, timeout="default"):
        del proxies, timeout
        payloads = {
            "https://mempool.space/signet/api/v1/fees/mempool-blocks": [
                {
                    "blockSize": 975_000,
                    "blockVSize": 975_000,
                    "nTx": 1_800,
                    "totalFees": 1_200_000,
                    "medianFee": 2_000.0,
                    "feeRange": [1_500.0, 2_500.0],
                }
            ],
            "https://mempool.space/signet/api/v1/fees/recommended": {
                "fastestFee": 2_500.0,
                "halfHourFee": 2_200.0,
                "hourFee": 2_000.0,
                "economyFee": 1_800.0,
                "minimumFee": 1_500.0,
            },
            "https://mempool.space/signet/api/mempool": manager.data.mempool_dict,
        }
        return payloads[url]

    monkeypatch.setattr("bitcoin_safe.mempool_manager.fetch_from_url", fake_fetch)

    asyncio.run(manager._set_data_from_mempoolspace())

    assert manager.data.recommended == original_recommended
    assert manager.data.mempool_blocks == original_mempool_blocks
    assert manager.get_prio_fee_rates()[TxPrio.low] == float(MIN_RELAY_FEE)
    assert manager.max_reasonable_fee_rate() == MIN_RELAY_FEE * 1.2


def test_mempool_manager_accessors_fallback_when_blocks_are_empty() -> None:
    manager = MempoolManager(
        network_config=NetworkConfig(network=bdk.Network.SIGNET),
        signals_min=SignalsMin(),
        loop_in_thread=FakeLoopInThread(),
    )
    manager.data.mempool_blocks = []

    assert manager.fee_rates_min_max(0) == (MIN_RELAY_FEE, MIN_RELAY_FEE)
    assert manager.median_block_fee_rate(0) == MIN_RELAY_FEE
    block_info = manager.block_info(0)
    assert block_info.min_fee == MIN_RELAY_FEE
    assert block_info.max_fee == MIN_RELAY_FEE
    assert block_info.median_fee == MIN_RELAY_FEE
    assert manager.max_reasonable_fee_rate() == MIN_RELAY_FEE * 1.2


def test_mempool_defaults_are_normalized_and_legacy_slashless_values_still_work() -> None:
    assert get_mempool_url(bdk.Network.SIGNET)["default"] == "https://mempool.space/signet/"
    assert get_mempool_url(bdk.Network.TESTNET4)["default"] == "https://mempool.space/testnet4/"

    data = json.loads(Path("tests/data/config_0.1.6_rpc.conf").read_text(encoding="utf-8"))
    legacy_signet_url = data["network_configs"]["configs"]["SIGNET"]["mempool_url"]
    assert legacy_signet_url == "https://mempool.space/signet"
    assert (
        urljoin(f"{legacy_signet_url.rstrip('/')}/", "api/v1/fees/recommended")
        == "https://mempool.space/signet/api/v1/fees/recommended"
    )


def test_mempool_manager_handles_blockstream_testnet4_responses(monkeypatch) -> None:
    """Blockstream testnet4 returns 404 plain-text bodies for the fee endpoints.

    The fetch must keep the default fee rates and not crash ``get_prio_fee_rates``.
    """
    manager = MempoolManager(
        network_config=NetworkConfig(network=bdk.Network.TESTNET4),
        signals_min=SignalsMin(),
        loop_in_thread=FakeLoopInThread(),
    )
    manager.network_config.mempool_url = "https://blockstream.info/testnet4/"

    async def fake_fetch(url: str, proxies=None, timeout="default"):
        del proxies, timeout
        payloads = {
            "https://blockstream.info/testnet4/api/v1/fees/mempool-blocks": 'endpoint does not exist "/mempool-blocks"',
            "https://blockstream.info/testnet4/api/v1/fees/recommended": 'endpoint does not exist "/recommended"',
            "https://blockstream.info/testnet4/api/mempool": {
                "count": 5,
                "vsize": 3873,
                "total_fee": 6510,
                "fee_histogram": [[1.0000855066267635, 3873]],
            },
        }
        return payloads[url]

    monkeypatch.setattr("bitcoin_safe.mempool_manager.fetch_from_url", fake_fetch)

    asyncio.run(manager._set_data_from_mempoolspace())

    assert isinstance(manager.data.recommended, dict)
    assert manager.get_prio_fee_rates()[TxPrio.low] == float(MIN_RELAY_FEE)
    assert manager.data.mempool_dict["count"] == 5


def test_persisted_non_dict_recommended_fees_fall_back_to_defaults() -> None:
    """Regression: a non-dict ``recommended`` restored from saved state crashed
    ``get_prio_fee_rates`` with ``TypeError: string indices must be integers``.
    """
    data = MempoolData.from_dump({"__class__": "MempoolData", "VERSION": "0.0.0", "recommended": "<html>"})
    manager = MempoolManager(
        network_config=NetworkConfig(network=bdk.Network.TESTNET4, mempool_data=data),
        signals_min=SignalsMin(),
        loop_in_thread=FakeLoopInThread(),
    )

    assert manager.get_prio_fee_rates()[TxPrio.high] == float(MIN_RELAY_FEE)
    assert manager.get_min_relay_fee_rate() == float(MIN_RELAY_FEE)


def test_block_tip_height_is_non_blocking_and_refreshed_in_background(monkeypatch) -> None:
    """block_tip_height never waits on the network, emits only its own signal, and is throttled."""
    from concurrent.futures import Future

    from bitcoin_safe.mempool_manager import MempoolManager as Manager

    manager = Manager.__new__(Manager)
    manager.network_config = SimpleNamespace(mempool_url="https://mempool.example/", proxy_url=None)
    manager._block_tip_height = 0
    manager._block_tip_height_fetched_at = None
    manager._task_block_tip_height = None
    fee_emitted: list[bool] = []
    height_emitted: list[int] = []
    manager.signal_data_updated = type("Sig", (), {"emit": lambda self: fee_emitted.append(True)})()
    manager.signal_block_tip_height_changed = type(
        "Sig", (), {"emit": lambda self, h: height_emitted.append(h)}
    )()

    scheduled: list[object] = []

    class LoopStub:
        _loop = object()

        def run_background(self, coro, key=None, multiple_strategy=None):
            scheduled.append(coro)
            coro.close()
            return Future()

    manager.loop_in_thread = LoopStub()
    monkeypatch.setattr(Manager, "_loop_is_running", lambda self: True)

    assert manager.block_tip_height() == 0  # nothing known yet, returns immediately
    assert len(scheduled) == 1
    # a fetch that is still pending must not schedule another one
    assert manager.block_tip_height() == 0
    assert len(scheduled) == 1
    assert fee_emitted == [] and height_emitted == []

    # a completed fetch updates the height and emits only the block tip signal
    async def fake_fetch(url, proxies=None):
        return "850000"

    monkeypatch.setattr("bitcoin_safe.mempool_manager.fetch_from_url", fake_fetch)
    asyncio.run(manager._fetch_block_tip_height())
    assert manager._block_tip_height == 850000
    assert height_emitted == [850000]
    assert fee_emitted == []

    # within the throttle window no new request is started, even though no fetch is pending
    manager._task_block_tip_height = Future()
    manager._task_block_tip_height.set_result(None)
    assert manager.block_tip_height() == 850000
    assert len(scheduled) == 1

    # once the window has passed a new request starts; a forced refresh always starts one
    manager._block_tip_height_fetched_at = datetime.datetime.now() - datetime.timedelta(seconds=11)
    manager.block_tip_height()
    assert len(scheduled) == 2
    manager._task_block_tip_height = Future()
    manager._task_block_tip_height.set_result(None)
    manager.refresh_block_tip_height(force=True)
    assert len(scheduled) == 3


def test_block_tip_change_does_not_emit_fee_data_signal(monkeypatch) -> None:
    """A block tip height change must not trigger signal_data_updated, which consumers use to
    initialize the fee rate once after the fee data arrived."""
    from concurrent.futures import Future

    manager = MempoolManager.__new__(MempoolManager)
    manager.network_config = SimpleNamespace(mempool_url="https://mempool.example/", proxy_url=None)
    manager._block_tip_height = 0
    manager._block_tip_height_fetched_at = None
    manager._task_block_tip_height = Future()
    manager._task_block_tip_height.set_result(None)
    fee_emitted: list[bool] = []
    height_emitted: list[int] = []
    manager.signal_data_updated = type("Sig", (), {"emit": lambda self: fee_emitted.append(True)})()
    manager.signal_block_tip_height_changed = type(
        "Sig", (), {"emit": lambda self, h: height_emitted.append(h)}
    )()

    async def fake_fetch(url, proxies=None):
        return "123"

    monkeypatch.setattr("bitcoin_safe.mempool_manager.fetch_from_url", fake_fetch)
    asyncio.run(manager._fetch_block_tip_height())

    assert height_emitted == [123]
    assert fee_emitted == []
