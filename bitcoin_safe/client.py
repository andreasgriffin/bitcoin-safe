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

import asyncio
import logging
from concurrent.futures import Future
from datetime import datetime, timedelta
from pathlib import Path

import bdkpython as bdk
from bitcoin_safe_lib.async_tools.loop_in_thread import LoopInThread
from bitcoin_safe_lib.proxy_info import ProxyInfo

from bitcoin_safe.cbf.cbf_sync import CbfSync
from bitcoin_safe.client_helpers import ProgressInfo, SyncStatus, UpdateInfo
from bitcoin_safe.i18n import translate
from bitcoin_safe.network_config import ElectrumConfig, Peer, Peers
from bitcoin_safe.network_utils import clean_electrum_url
from bitcoin_safe.p2p.peer_discovery import (
    CBF_REQUIRED_SERVICE_FLAGS,
    PeerDiscovery,
)
from bitcoin_safe.psbt_util import FeeRate

logger = logging.getLogger(__name__)


class Client:
    MAX_PROGRESS_WHILE_SYNC = 0.99
    BROADCAST_TIMEOUT = 3
    MIN_BROADCAST_FEE_QUERY_TIMEOUT = 0.5
    CBF_PEER_INFO_TIMEOUT = 0.2
    CBF_PEER_DISCOVERY_MIN_INTERVAL = 60

    def __init__(
        self,
        client: bdk.ElectrumClient | bdk.EsploraClient | CbfSync,
        electrum_config: ElectrumConfig | None,
        proxy_info: ProxyInfo | None,
        loop_in_thread: LoopInThread,
        cbf_peer_discovery: PeerDiscovery | None = None,
        cbf_known_peers: set[Peer] | None = None,
    ) -> None:
        """Initialize instance."""
        self.client = client
        self.proxy_info = proxy_info
        self.electrum_config = electrum_config
        self.loop_in_thread = loop_in_thread

        self.start_time = datetime.now()
        self.progress: float = 0  # a number   "Between 0 and 1"
        self.status_msg = ""
        self._downloaded_blocks: set[str] = set()
        self._sync_status: SyncStatus = SyncStatus.unknown
        self._update_queue: asyncio.Queue[UpdateInfo] = asyncio.Queue()
        self._cbf_update_task: Future[None] | None = None
        self._cbf_peer_discovery_task: Future[None] | None = None
        self._stop_event: asyncio.Event = asyncio.Event()
        self._cbf_peer_discovery = cbf_peer_discovery
        self._cbf_known_peers = set(cbf_known_peers or ())

        if isinstance(client, CbfSync):
            self.status_msg = translate("Client", "Connecting to nodes")
            self._sync_status = SyncStatus.syncing
            self._cbf_update_task = self.loop_in_thread.run_background(self._cbf_update_to_update_queue())

    @property
    def sync_status(self) -> SyncStatus:
        """Sync status."""
        return self._sync_status

    def set_sync_status(self, status: SyncStatus) -> bool:
        """Set sync status and returns if it was changed."""
        if status == self._sync_status:
            return False
        self._sync_status = status
        if self._sync_status == SyncStatus.synced:
            self.progress = 1
            self.status_msg = ""
        return True

    def handle_log_warning(self, warning: bdk.Warning) -> bool:
        """Handle log warning and returns and returns if the sync_status was changed."""
        if isinstance(warning, (bdk.Warning.NEED_CONNECTIONS, bdk.Warning.COULD_NOT_CONNECT)):
            self.status_msg = translate("Client", "Connecting to nodes")
            if isinstance(warning, bdk.Warning.NEED_CONNECTIONS):
                self._discover_cbf_peers()
            return self.set_sync_status(SyncStatus.syncing)
        else:
            self.status_msg = warning.__class__.__name__
        if isinstance(self.client, CbfSync) and not self.client.node_running():
            return self.set_sync_status(SyncStatus.error)
        return False

    def _discover_cbf_peers(self) -> None:
        """Schedule discovery and connection of additional CBF peers."""
        if not self._cbf_peer_discovery:
            return
        if self._cbf_peer_discovery_task and not self._cbf_peer_discovery_task.done():
            return

        self._cbf_peer_discovery_task = self.loop_in_thread.run_background(
            self._discover_and_connect_cbf_peers()
        )

    @staticmethod
    async def _get_cbf_peers(
        discovery: PeerDiscovery,
        proxy_info: ProxyInfo | None,
        timeout: float,
        minimum_interval: float = 0,
    ) -> set[Peer]:
        """Discover peers with the service flags required by compact filters."""
        return await discovery.get_bitcoin_peers(
            lower_bound=200,
            required_services=CBF_REQUIRED_SERVICE_FLAGS,
            proxy_info=proxy_info,
            timeout=timeout,
            minimum_interval=minimum_interval,
        )

    async def _discover_and_connect_cbf_peers(self) -> None:
        """Connect newly discovered peers to the running CBF client."""
        cbf_sync = self.client
        if not isinstance(cbf_sync, CbfSync) or not cbf_sync.client:
            return
        discovery = self._cbf_peer_discovery
        if not discovery:
            return

        try:
            peers = await self._get_cbf_peers(
                discovery,
                self.proxy_info,
                timeout=5,
                minimum_interval=self.CBF_PEER_DISCOVERY_MIN_INTERVAL,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("%s - failed to discover CBF peers", cbf_sync.wallet_id)
            return

        for peer in peers - self._cbf_known_peers:
            bdk_peer = peer.to_bdk(v2_transport=True)
            if bdk_peer is None:
                continue
            try:
                cbf_sync.client.connect(bdk_peer)
            except Exception:
                logger.exception("%s - failed to add discovered CBF peer %s", cbf_sync.wallet_id, peer)
            else:
                self._cbf_known_peers.add(peer)

    def handle_log_info(self, info: bdk.Info) -> bool:
        """Handle log info and returns if the sync_status was changed ."""
        if isinstance(info, bdk.Info.NEW_CHAIN_HEIGHT):
            self.status_msg = translate("Client", "Chain height {height}").format(height=info.height)
            if isinstance(self.client, CbfSync):
                return self._update_cbf_sync_status()
        elif isinstance(info, (bdk.Info.CF_HEADERS_ADDED, bdk.Info.FILTER_ADDED)) and isinstance(
            self.client, CbfSync
        ):
            height = self.client.get_height()
            if isinstance(info, bdk.Info.CF_HEADERS_ADDED):
                # Reserve the second half of the bar for scanning compact filters.
                if height:
                    self.progress = 0.5 * min(1.0, info.height / height)
                self.status_msg = translate("Client", "Compact filter headers: {height}").format(
                    height=info.height
                )
            else:
                if height:
                    self.progress = min(self.MAX_PROGRESS_WHILE_SYNC, 0.5 + 0.5 * info.height / height)
                self.status_msg = translate("Client", "Compact filters: {height}").format(height=info.height)

        if isinstance(info, bdk.Info.BLOCK_RECEIVED):
            if self._sync_status is SyncStatus.synced:
                return False

            self.progress = min(self.progress, self.MAX_PROGRESS_WHILE_SYNC)
            self._downloaded_blocks.update([str(v) for v in info._values])
            self.status_msg = translate("Client", "Downloaded {count} blocks").format(
                count=len(self._downloaded_blocks)
            )

        if isinstance(self.client, CbfSync):
            return self._update_cbf_sync_status()
        return self.set_sync_status(SyncStatus.syncing if self.progress < 1 else SyncStatus.synced)

    def _update_cbf_sync_status(self) -> bool:
        """Only report synced when the applied wallet checkpoint reaches the header tip."""
        assert isinstance(self.client, CbfSync)
        height = self.client.get_height()
        if height and self.client.wallet.latest_checkpoint().height >= height:
            self.progress = 1
            self.status_msg = ""
            return self.set_sync_status(SyncStatus.synced)
        self.progress = min(self.progress, self.MAX_PROGRESS_WHILE_SYNC)
        return self.set_sync_status(SyncStatus.syncing)

    @property
    def passed_time(self):
        """Passed time."""
        return datetime.now() - self.start_time

    @property
    def remaining_time(
        self,
    ):
        """Remaining time."""
        if self.progress == 0:
            return self.passed_time
        return timedelta(
            seconds=self.passed_time.total_seconds() / max(0.001, self.progress) * (1 - self.progress)
        )

    @property
    def progress_info(self):
        """Progress info."""
        return ProgressInfo(
            progress=self.progress,
            passed_time=self.passed_time,
            remaining_time=self.remaining_time,
            status_msg=self.status_msg,
            sync_status=self.sync_status,
        )

    def on_update(self, update_info: UpdateInfo):
        """On update  and returns if the sync_status was changed ."""
        if isinstance(self.client, CbfSync):
            self._update_cbf_sync_status()
            return
        self.progress = 1
        self.status_msg = ""
        self.set_sync_status(SyncStatus.synced)

    def queue_update(self, update_info: UpdateInfo) -> None:
        """Queue update."""
        self._update_queue.put_nowait(update_info)
        if not isinstance(self.client, CbfSync):
            self.on_update(update_info)

    def needs_progress_bar(
        self,
    ) -> bool:
        """Needs progress bar."""
        return isinstance(self.client, CbfSync)

    @classmethod
    def from_electrum(
        cls, url: str, use_ssl: bool, proxy_info: ProxyInfo | None, loop_in_thread: LoopInThread
    ) -> Client:
        """From electrum."""
        url = clean_electrum_url(url, use_ssl)
        client = bdk.ElectrumClient(
            url=url,
            socks5=(proxy_info.get_url_no_h() if proxy_info else None),
        )
        return cls(
            client=client,
            electrum_config=ElectrumConfig(url=url, use_ssl=use_ssl),
            proxy_info=proxy_info,
            loop_in_thread=loop_in_thread,
        )

    @classmethod
    def from_esplora(cls, url: str, proxy_info: ProxyInfo | None, loop_in_thread: LoopInThread) -> Client:
        """From esplora."""
        client = bdk.EsploraClient(url=url, proxy=(proxy_info.get_url_no_h() if proxy_info else None))
        return cls(client=client, electrum_config=None, proxy_info=proxy_info, loop_in_thread=loop_in_thread)

    @classmethod
    def from_cbf(
        cls,
        configured_peers: Peers | list[Peer] | None,
        only_configured_peers: bool,
        bdkwallet: bdk.Wallet,
        proxy_info: ProxyInfo | None,
        data_dir: Path,
        cbf_connections: int,
        wallet_id: str,
        gap: int,
        loop_in_thread: LoopInThread,
        is_new_wallet=False,
    ):
        """From cbf."""
        peers: set[Peer] = set()
        p2p_discovery: PeerDiscovery | None = None

        if configured_peers:
            peers.update(configured_peers)

        if not only_configured_peers:
            p2p_discovery = PeerDiscovery(
                network=bdkwallet.network(),
                loop_in_thread=loop_in_thread,
            )

        client = CbfSync(
            wallet_id=wallet_id,
            gap=gap,
            data_dir=data_dir,
            wallet=bdkwallet,
            peers=[bdk_peer for peer in peers if (bdk_peer := peer.to_bdk(v2_transport=True))],
            proxy_info=proxy_info,
            cbf_connections=cbf_connections,
            only_configured_peers=only_configured_peers,
            is_new_wallet=is_new_wallet,
        )

        client.build_node()
        cbf_client = cls(
            client=client,
            proxy_info=proxy_info,
            electrum_config=None,
            loop_in_thread=loop_in_thread,
            cbf_peer_discovery=p2p_discovery,
            cbf_known_peers=peers,
        )
        # discover additional peers right away in the background (never blocks opening the wallet);
        # NEED_CONNECTIONS triggers it again later, throttled by CBF_PEER_DISCOVERY_MIN_INTERVAL
        cbf_client._discover_cbf_peers()
        return cbf_client

    async def broadcast(self, tx: bdk.Transaction):
        """Broadcast without blocking the event loop.

        CBF is awaited directly on the loop. Electrum and Esplora are blocking, so they run in a worker thread.
        """
        if isinstance(self.client, CbfSync):
            assert self.client.client, "Not initialized"
            try:
                return await asyncio.wait_for(
                    self.client.client.broadcast(tx), timeout=self.BROADCAST_TIMEOUT
                )
            except TimeoutError:
                logger.error(f"Broadcast timed out after {self.BROADCAST_TIMEOUT} seconds")
                raise
        if isinstance(self.client, bdk.ElectrumClient):
            return await asyncio.to_thread(self.client.transaction_broadcast, tx)
        if isinstance(self.client, bdk.EsploraClient):
            return await asyncio.to_thread(self.client.broadcast, tx)
        raise NotImplementedError(f"Client is of type {type(self.client)}")

    def get_min_broadcast_fee_rate(self) -> FeeRate | None:
        """Return the backend's minimum broadcast fee rate when available."""
        try:
            fee_rate: FeeRate | None = None

            if isinstance(self.client, bdk.ElectrumClient):
                relay_fee = self.loop_in_thread.run_foreground(
                    asyncio.wait_for(
                        self._get_electrum_relay_fee(),
                        timeout=self.MIN_BROADCAST_FEE_QUERY_TIMEOUT,
                    )
                )
                fee_rate = FeeRate.from_btc_per_kb(relay_fee)
            elif isinstance(self.client, CbfSync):
                if not self.client.client:
                    return None
                fee_rate = FeeRate.from_fee_rate(
                    self.loop_in_thread.run_foreground(
                        asyncio.wait_for(
                            self.client.client.min_broadcast_feerate(),
                            timeout=self.MIN_BROADCAST_FEE_QUERY_TIMEOUT,
                        )
                    )
                )

            return fee_rate
        except TimeoutError as exc:
            logger.warning(f"Could not determine backend min broadcast fee rate: {exc}")
            return None
        except Exception as exc:
            logger.warning(f"Could not determine backend min broadcast fee rate: {exc}")
            return None

    def get_connected_cbf_peer_hosts(self) -> list[str]:
        """Return connected compact block filter peer hosts when available."""
        if not isinstance(self.client, CbfSync):
            return []
        if not self.client.client:
            return self.client.connected_peer_hosts()

        try:
            return self.loop_in_thread.run_foreground(
                asyncio.wait_for(self.client.peer_info(), timeout=self.CBF_PEER_INFO_TIMEOUT)
            )
        except TimeoutError as exc:
            logger.debug(f"Could not refresh CBF peer info before timeout: {exc}")
            return self.client.connected_peer_hosts()
        except Exception as exc:
            logger.debug(f"Could not refresh CBF peer info: {exc}")
            return self.client.connected_peer_hosts()

    async def _get_electrum_relay_fee(self) -> float:
        """Fetch Electrum relay fee on the background loop thread."""
        assert isinstance(self.client, bdk.ElectrumClient)
        return self.client.relay_fee()

    def full_scan(self, full_request: bdk.FullScanRequest, stop_gap: int) -> None:
        """Full scan."""
        if isinstance(self.client, bdk.ElectrumClient):
            self.start_time = datetime.now()
            self.progress = 0
            self.status_msg = translate("Client", "Syncing via Electrum")
            self.set_sync_status(SyncStatus.syncing)
            update = self.client.full_scan(
                request=full_request,
                stop_gap=stop_gap,
                batch_size=100,
                fetch_prev_txouts=True,
            )
            update_info = UpdateInfo(update, UpdateInfo.UpdateType.full_sync)
            self.queue_update(update_info)
            return None
        elif isinstance(self.client, bdk.EsploraClient):
            self.start_time = datetime.now()
            self.progress = 0
            self.status_msg = translate("Client", "Syncing via Esplora")
            self.set_sync_status(SyncStatus.syncing)
            update = self.client.full_scan(
                request=full_request,
                stop_gap=stop_gap,
                parallel_requests=2,
            )
            update_info = UpdateInfo(update, UpdateInfo.UpdateType.full_sync)
            self.queue_update(update_info)
            return None
        elif isinstance(self.client, CbfSync):
            return None
        else:
            raise ValueError("Unknown blockchain client type.")

    def sync(
        self, request: bdk.SyncRequest, update_type: UpdateInfo.UpdateType = UpdateInfo.UpdateType.full_sync
    ) -> None:
        """Sync."""
        if isinstance(self.client, bdk.ElectrumClient):
            self.start_time = datetime.now()
            self.progress = 0
            self.status_msg = translate("Client", "Syncing via Electrum")
            self.set_sync_status(SyncStatus.syncing)
            update = self.client.sync(
                request=request,
                batch_size=100,
                fetch_prev_txouts=True,
            )
            update_info = UpdateInfo(update, update_type)
            self.queue_update(update_info)
            return None

        elif isinstance(self.client, bdk.EsploraClient):
            self.start_time = datetime.now()
            self.progress = 0
            self.status_msg = translate("Client", "Syncing via Esplora")
            self.set_sync_status(SyncStatus.syncing)
            update = self.client.sync(
                request=request,
                parallel_requests=2,
            )
            update_info = UpdateInfo(update, update_type)
            self.queue_update(update_info)
            return None
        elif isinstance(self.client, CbfSync):
            return None
        else:
            raise ValueError("Unknown blockchain client type.")

    async def _cbf_update_to_update_queue(self):
        "Put the updates from cbf into _update_queue"
        if not isinstance(self.client, CbfSync):
            return
        while True:
            update_info = await self.client.next_update_info()
            if not update_info:
                continue
            self.queue_update(update_info)

    async def update(self) -> UpdateInfo | None:
        """Update."""
        return await self._update_queue.get()

    async def next_info(self) -> bdk.Info | None:
        """Next info."""
        if isinstance(self.client, CbfSync):
            return await self.client.next_info()
        await self._stop_event.wait()
        return None

    async def next_warning(self) -> bdk.Warning | None:
        """Next warning."""
        if isinstance(self.client, CbfSync):
            return await self.client.next_warning()
        await self._stop_event.wait()
        return None

    def stop(self) -> None:
        """Stop background tasks."""
        self._stop_event.set()
        if self._cbf_update_task and not self._cbf_update_task.done():
            self._cbf_update_task.cancel()
        self._cbf_update_task = None

    def close(self):
        """Close."""
        self.stop()
        if self._cbf_peer_discovery_task and not self._cbf_peer_discovery_task.done():
            self._cbf_peer_discovery_task.cancel()
        if self._cbf_peer_discovery:
            self._cbf_peer_discovery.stop()
        if isinstance(self.client, bdk.ElectrumClient):
            pass
        elif isinstance(self.client, bdk.EsploraClient):
            pass
        elif isinstance(self.client, CbfSync):
            self.client.close()
        else:
            raise NotImplementedError(f"Client is of type {type(self.client)}")
