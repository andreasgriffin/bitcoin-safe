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

import datetime
import enum
import logging
from collections.abc import Iterable
from concurrent.futures import Future
from dataclasses import dataclass
from math import ceil, isfinite
from typing import Any, Literal, cast
from urllib.parse import urljoin

import aiohttp
import bdkpython as bdk
import numpy as np
from bitcoin_safe_lib.async_tools.loop_in_thread import LoopInThread
from bitcoin_safe_lib.gui.qt.signal_tracker import SignalProtocol
from bitcoin_safe_lib.proxy_info import ProxyInfo
from PyQt6.QtCore import QObject, pyqtSignal

from bitcoin_safe.constants import MAX_FEE_RATE, MIN_RELAY_FEE
from bitcoin_safe.mempool_data import RECOMMENDED_FEE_KEYS
from bitcoin_safe.network_config import NetworkConfig
from bitcoin_safe.signals import SignalsMin
from bitcoin_safe.util import default_timeout

from .network_utils import _aiohttp_session_kwargs

logger = logging.getLogger(__name__)

feeLevels = [
    0,
    1,
    2,
    3,
    4,
    5,
    6,
    8,
    10,
    12,
    15,
    20,
    30,
    40,
    50,
    60,
    70,
    80,
    90,
    100,
    125,
    150,
    175,
    200,
    250,
    300,
    350,
    400,
    500,
    600,
    700,
    800,
    900,
    1000,
    1200,
    1400,
    1600,
    1800,
    2000,
]

mempoolFeeColors = [
    "#007d3d",
    "#557d00",
    "#5d7d01",
    "#637d02",
    "#6d7d04",
    "#757d05",
    "#7d7d06",
    "#867d08",
    "#8c7d09",
    "#957d0b",
    "#9b7d0c",
    "#a67d0e",
    "#aa7d0f",
    "#b27d10",
    "#bb7d11",
    "#bf7d12",
    "#bf7815",
    "#bf7319",
    "#be6c1e",
    "#be6820",
    "#bd6125",
    "#bd5c28",
    "#bc552d",
    "#bc4f30",
    "#bc4a34",
    "#bb4339",
    "#bb3d3c",
    "#bb373f",
    "#ba3243",
    "#b92b48",
    "#b9254b",
    "#b8214d",
    "#b71d4f",
    "#b61951",
    "#b41453",
    "#b30e55",
    "#b10857",
    "#b00259",
    "#ae005b",
]


def fee_to_color(fee, colors=mempoolFeeColors) -> str:
    """Fee to color."""
    if fee == 0:
        # for 0 just use the same color as 1
        fee = 1
    indizes = np.where(np.array(feeLevels) <= fee)[0]
    if len(indizes) == 0:
        return "#000000"
    return colors[indizes[-1]]


async def _read_response(resp: aiohttp.ClientResponse):
    try:
        if resp.content_type == "application/json":
            return await resp.json()
    except Exception:
        pass

    if resp.content_type.startswith("text/") or resp.content_type.endswith("xml"):
        return await resp.text(errors="replace")

    return await resp.read()


async def fetch_from_url(
    url: str,
    proxies: dict[str, str] | None = None,
    timeout: float | Literal["default"] = "default",
) -> Any | None:
    """Fetch from url."""
    logger.debug(f"fetch_from_url session.get({url}, timeout={timeout})")

    # If you have an HTTP/HTTPS proxy, aiohttp wants e.g. proxy="http://user:pass@host:port"
    conn_kwargs: dict[str, Any] = {"timeout": aiohttp.ClientTimeout(total=default_timeout(proxies, timeout))}
    if proxies:
        # prefer HTTP proxy but fall back to HTTPS
        proxy_url = proxies.get("http") or proxies.get("https")
        if proxy_url:
            conn_kwargs["proxy"] = proxy_url

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, **conn_kwargs) as resp:
                if resp.status == 200:
                    return await _read_response(resp)
                else:
                    logger.error(f"Request failed with status code: {resp.status}")
                    return None

    except TimeoutError:
        logger.error(f"fetch_from_url {url} timed out")
        return None
    except Exception as e:
        logger.debug(str(e))
        logger.error(f"fetch_from_url {url} failed")
        return None


def _is_fee_rate(value: Any) -> bool:
    return (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and isfinite(value)
        and 0 <= value <= MAX_FEE_RATE
    )


def _validated_mempool_blocks(data: Any) -> list[dict[str, Any]] | None:
    if not isinstance(data, list):
        return None
    if not data:
        return [
            {
                "blockSize": 1,
                "blockVSize": 1,
                "nTx": 0,
                "totalFees": MIN_RELAY_FEE,
                "medianFee": MIN_RELAY_FEE,
                "feeRange": [MIN_RELAY_FEE, MIN_RELAY_FEE],
            }
        ]

    validated_blocks: list[dict[str, Any]] = []
    for block in data:
        if not isinstance(block, dict):
            return None
        fee_range = block.get("feeRange")
        median_fee = block.get("medianFee")
        if not isinstance(fee_range, list) or not fee_range:
            return None
        if not all(_is_fee_rate(fee_rate) for fee_rate in fee_range):
            return None
        if not _is_fee_rate(median_fee):
            return None
        validated_blocks.append(dict(block))
    return validated_blocks


def _validated_recommended_fees(
    data: Any, mempool_blocks: list[dict[str, Any]] | None
) -> dict[str, float] | None:
    if not isinstance(data, dict):
        return None

    missing_keys = [key for key in RECOMMENDED_FEE_KEYS if key not in data]
    if missing_keys:
        return None

    recommended: dict[str, float] = {}
    for key in RECOMMENDED_FEE_KEYS:
        value = data[key]
        if not _is_fee_rate(value):
            return None
        recommended[key] = float(value)

    if mempool_blocks is None:
        return None
    first_block_max_fee = max(mempool_blocks[0]["feeRange"])
    if recommended["hourFee"] > first_block_max_fee:
        return None

    return recommended


def _validated_mempool_dict(data: Any) -> dict[str, Any] | None:
    if not isinstance(data, dict):
        return None
    return dict(data)


class TxPrio(enum.Enum):
    low = enum.auto()
    medium = enum.auto()
    high = enum.auto()


class BlockType(enum.Enum):
    mempool = enum.auto()
    confirmed = enum.auto()


@dataclass
class BlockInfo:
    block_type: BlockType
    min_fee: float = MIN_RELAY_FEE
    max_fee: float = MIN_RELAY_FEE
    median_fee: float = MIN_RELAY_FEE


ExplorerSettings = tuple[bdk.Network, str, str | None]


def explorer_settings(config: NetworkConfig) -> ExplorerSettings:
    return config.network, config.mempool_url, config.proxy_url


async def fetch_missing_previous_transactions(
    txids: Iterable[str], manager: MempoolManager, settings: ExplorerSettings
) -> dict[str, bdk.Transaction | Exception]:
    """Fetch each approved parent once; retain individual failures."""
    parents: dict[str, bdk.Transaction | Exception] = {}
    for txid in dict.fromkeys(txids):
        try:
            if explorer_settings(manager.network_config) != settings:
                raise ValueError("Network settings changed; retry the download")
            parent = await manager.fetch_transaction(bdk.Txid.from_string(txid))
            if str(parent.compute_txid()) != txid:
                raise ValueError("invalid previous transaction ID")
            parents[txid] = parent
        except Exception as exc:
            parents[txid] = exc
    return parents


class MempoolManager(QObject):
    signal_data_updated = cast(SignalProtocol[[]], pyqtSignal())  # fee / mempool data only
    signal_block_tip_height_changed = cast(SignalProtocol[[int]], pyqtSignal(int))
    BLOCK_TIP_HEIGHT_MIN_REFRESH = datetime.timedelta(seconds=10)

    def __init__(
        self,
        network_config: NetworkConfig,
        signals_min: SignalsMin,
        loop_in_thread: LoopInThread | None,
    ) -> None:
        """Initialize instance."""
        super().__init__()
        self.signals_min = signals_min
        self.loop_in_thread = loop_in_thread or LoopInThread()
        self._owns_loop_in_thread = loop_in_thread is None

        self.network_config = network_config
        self.data = network_config.mempool_data
        self.time_of_data = datetime.datetime.fromtimestamp(0)
        self._block_tip_height = 0
        self._block_tip_height_fetched_at: datetime.datetime | None = None
        self._task_block_tip_height: Future[Any] | None = None
        logger.debug(f"initialized {self.__class__.__name__}")

    def _fallback_mempool_block(self) -> dict[str, Any]:
        return dict(self.data._empty_mempool_blocks()[0])

    def _effective_mempool_block(self, block_index: int) -> dict[str, Any]:
        blocks = self.data.mempool_blocks if self.data.mempool_blocks else [self._fallback_mempool_block()]
        clamped_index = min(block_index, len(blocks) - 1)
        return blocks[clamped_index]

    def block_info(self, block_index: int, decimal_precision=1) -> BlockInfo:
        """Block info."""
        min_fee, max_fee = self.fee_rates_min_max(block_index)
        median_fee = self.median_block_fee_rate(block_index, decimal_precision=decimal_precision)
        return BlockInfo(
            max_fee=max_fee, min_fee=min_fee, median_fee=median_fee, block_type=BlockType.mempool
        )

    def fee_rates_min_max(self, block_index: int) -> tuple[int, float]:
        """Fee rates min max."""
        fee_rates = self._effective_mempool_block(block_index)["feeRange"]
        return min(fee_rates), max(fee_rates)

    def median_block_fee_rate(self, block_index: int, decimal_precision=1) -> float:
        """Median block fee rate."""
        block = self._effective_mempool_block(block_index)
        # mempool returns media fee of 0, even though the minimum feein feeRange is 1
        median = round(block["medianFee"], decimal_precision)
        min_in_feerange = round(min(block["feeRange"]), decimal_precision)
        max_in_feerange = round(max(block["feeRange"]), decimal_precision)
        if median < min_in_feerange:
            median = min_in_feerange
        if median > max_in_feerange:
            median = max_in_feerange
        return median

    def num_mempool_blocks(self) -> int:
        """Num mempool blocks."""
        vBytes_per_block = 1e6
        return ceil(self.data.mempool_dict["vsize"] / vBytes_per_block)

    def get_prio_fee_rates(self) -> dict[TxPrio, float]:
        """Get prio fee rates."""
        return {
            prio: min(self.data.recommended[key], MAX_FEE_RATE)
            for prio, key in zip(
                [TxPrio.high, TxPrio.medium, TxPrio.low],
                ["fastestFee", "halfHourFee", "hourFee"],
                strict=False,
            )
        }

    def get_min_relay_fee_rate(self) -> float:
        """Get min relay fee rate."""
        return min(self.data.recommended["minimumFee"], MAX_FEE_RATE)

    def max_reasonable_fee_rate(self) -> float:
        "Average fee of the 0 projected block"
        average_fee_rate = sum(self.fee_rates_min_max(0)) / 2

        # allow for up to 20% more then the average_fee_rate
        slack = 0.2

        return min(average_fee_rate * (1 + slack), MAX_FEE_RATE)

    def close(self):
        """Close."""
        if self._owns_loop_in_thread:
            self.loop_in_thread.stop()
        logger.debug(f"{self.__class__.__name__} close")

    async def fetch_transaction(self, txid: bdk.Txid) -> bdk.Transaction:
        """Fetch and verify a transaction from the configured block explorer."""
        base_url = self.network_config.mempool_url
        if not base_url:
            raise ValueError("No block explorer is configured")
        proxy = ProxyInfo.parse(self.network_config.proxy_url) if self.network_config.proxy_url else None
        session_kwargs, request_kwargs = _aiohttp_session_kwargs(proxy, default_timeout(proxy))
        url = urljoin(base_url.rstrip("/") + "/", f"api/tx/{txid}/hex")
        try:
            async with aiohttp.ClientSession(**session_kwargs) as session:
                async with session.get(url, allow_redirects=False, **request_kwargs) as response:
                    response.raise_for_status()
                    raw = await response.text()
            transaction = bdk.Transaction(bytes.fromhex(raw.strip()))
        except Exception as exc:
            raise ValueError(f"Previous transaction could not be downloaded or parsed: {exc}") from exc
        if str(transaction.compute_txid()) != str(txid):
            raise ValueError("Downloaded transaction ID does not match the requested transaction")
        return transaction

    def set_data_from_mempoolspace(self, force=False) -> None:
        """Set data from mempoolspace."""
        if not force and datetime.datetime.now() - self.time_of_data < datetime.timedelta(minutes=9):
            logger.debug(
                f"Do not fetch data from {self.network_config.mempool_url} "
                f"because data is only {datetime.datetime.now() - self.time_of_data} old."
            )
            return None

        self._task_set_data = self.loop_in_thread.run_background(
            self._set_data_from_mempoolspace(), key=f"{id(self)}"
        )

    async def _set_data_from_mempoolspace(self) -> None:
        """Set data from mempoolspace."""
        self.time_of_data = datetime.datetime.now()
        mempool_url = f"{self.network_config.mempool_url.rstrip('/')}/"

        urls = [
            urljoin(mempool_url, "api/v1/fees/mempool-blocks"),
            urljoin(mempool_url, "api/v1/fees/recommended"),
            urljoin(mempool_url, "api/mempool"),
        ]

        coroutines = [
            fetch_from_url(
                url,
                proxies=(
                    ProxyInfo.parse(self.network_config.proxy_url).get_requests_proxy_dict()
                    if self.network_config.proxy_url
                    else None
                ),
            )
            for url in urls
        ]
        results = await self.loop_in_thread.run_parallel(coroutines)
        if not results:
            return
        mempool_blocks, recommended, mempool_dict = results

        validated_mempool_blocks = _validated_mempool_blocks(mempool_blocks)
        if validated_mempool_blocks is not None:
            self.data.mempool_blocks = validated_mempool_blocks
        elif mempool_blocks is not None:
            logger.warning(
                "Ignoring invalid mempool blocks payload from %s: %s",
                self.network_config.mempool_url,
                type(mempool_blocks).__name__,
            )

        validated_recommended = _validated_recommended_fees(recommended, validated_mempool_blocks)
        if validated_recommended is not None:
            self.data.recommended = validated_recommended
        elif recommended is not None:
            logger.warning(
                "Ignoring invalid recommended fees payload from %s: %s",
                self.network_config.mempool_url,
                type(recommended).__name__,
            )

        validated_mempool_dict = _validated_mempool_dict(mempool_dict)
        if validated_mempool_dict is not None:
            self.data.mempool_dict = validated_mempool_dict
            logger.info(f"Updated mempool_dict {validated_mempool_dict}")

            self.signal_data_updated.emit()
        elif mempool_dict is not None:
            logger.warning(
                "Ignoring invalid mempool summary payload from %s: %s",
                self.network_config.mempool_url,
                type(mempool_dict).__name__,
            )

    def _loop_is_running(self) -> bool:
        """Check whether the background asyncio loop is running."""
        loop = self.loop_in_thread._loop
        return loop is not None and loop.is_running()

    def block_tip_height(self) -> int:
        """Return the last known mempool block tip height without blocking.

        The value is refreshed in the background (see refresh_block_tip_height), so this
        is safe to call from the gui thread. Returns 0 while no height is known yet.
        """
        self.refresh_block_tip_height()
        return self._block_tip_height

    def refresh_block_tip_height(self, force: bool = False) -> None:
        """Fetch the block tip height in the background and emit signal_block_tip_height_changed when it changed.

        Unless forced, a fetch is skipped while one is pending or while the cached height is
        younger than BLOCK_TIP_HEIGHT_MIN_REFRESH.
        """
        if self._task_block_tip_height and not self._task_block_tip_height.done():
            return
        if (
            not force
            and self._block_tip_height_fetched_at is not None
            and datetime.datetime.now() - self._block_tip_height_fetched_at
            < self.BLOCK_TIP_HEIGHT_MIN_REFRESH
        ):
            return
        if not self._loop_is_running():
            logger.warning("Loop is not running; skipping mempool tip height fetch.")
            return
        self._task_block_tip_height = self.loop_in_thread.run_background(
            self._fetch_block_tip_height(), key=f"{id(self)}-tip-height"
        )

    async def _fetch_block_tip_height(self) -> None:
        """Fetch the block tip height from the mempool server and store it."""
        mempool_url = f"{self.network_config.mempool_url.rstrip('/')}/"
        response = await fetch_from_url(
            urljoin(mempool_url, "api/blocks/tip/height"),
            proxies=(
                ProxyInfo.parse(self.network_config.proxy_url).get_requests_proxy_dict()
                if self.network_config.proxy_url
                else None
            ),
        )
        try:
            height = int(response) if response else self._block_tip_height
        except Exception:
            return
        self._block_tip_height_fetched_at = datetime.datetime.now()
        if height != self._block_tip_height:
            self._block_tip_height = height
            self.signal_block_tip_height_changed.emit(height)

    def fee_rate_to_projected_block_index(self, fee_rate: float) -> int:
        """Find the matching projected block, or the closest upper fee limit."""
        block_count = max(1, min(self.num_mempool_blocks(), len(self.data.mempool_blocks)))
        ranges = [self.fee_rates_min_max(i) for i in range(block_count)]
        for i, (v_min, v_max) in enumerate(ranges):
            if v_min <= fee_rate <= v_max:
                return i
        return min(range(block_count), key=lambda i: abs(ranges[i][1] - fee_rate))
