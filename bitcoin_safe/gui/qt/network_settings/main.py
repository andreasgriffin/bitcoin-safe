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
from dataclasses import dataclass
from functools import partial
from typing import cast
from urllib.parse import urljoin

import bdkpython as bdk
import requests
from bitcoin_safe_lib.async_tools.loop_in_thread import LoopInThread
from bitcoin_safe_lib.gui.qt.signal_tracker import SignalProtocol
from bitcoin_safe_lib.gui.qt.util import question_dialog
from bitcoin_safe_lib.proxy_info import ProxyInfo
from bitcoin_safe_lib.util import unique_elements
from bitcoin_safe_lib.util_os import webopen
from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QKeyEvent, QShowEvent
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from bitcoin_safe.constants import FORM_LABEL_FIELD_SPACING, LOGO_NAME
from bitcoin_safe.execute_config import IS_PRODUCTION
from bitcoin_safe.gui.qt.buttonedit import SquareButton
from bitcoin_safe.gui.qt.custom_edits import QCompleterLineEdit
from bitcoin_safe.gui.qt.network_combobox import NetworkComboBox
from bitcoin_safe.gui.qt.notification_bar import NotificationBar
from bitcoin_safe.gui.qt.notification_bar_cbf import get_p2p_tooltip_text
from bitcoin_safe.gui.qt.util import (
    Message,
    configure_combobox_popup,
    ensure_scheme,
    get_host_and_port,
    remove_scheme,
    svg_tools,
)
from bitcoin_safe.network_config import (
    NetworkConfig,
    NetworkConfigs,
    P2pListenerType,
    Peer,
    Peers,
    PeerSelectionMode,
    get_default_p2p_node_urls,
    get_default_port,
    get_default_rpc_hosts,
    get_description,
    get_electrum_configs,
    get_esplora_urls,
    get_mempool_url,
)
from bitcoin_safe.network_utils import (
    get_electrum_server_version,
)
from bitcoin_safe.p2p.p2p_client import (
    PeerConnectionResult,
    validate_peer_connections,
)
from bitcoin_safe.p2p.peer_discovery import PeerDiscovery
from bitcoin_safe.pythonbdk_types import BlockchainType
from bitcoin_safe.signals import Signals
from bitcoin_safe.util import default_timeout

from ..icon_label import IconLabel

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ConnectionTestResult:
    """Result of testing one network data source."""

    success: bool
    details: str = ""
    peer_results: tuple[PeerConnectionResult, ...] = ()
    required_connections: int | None = None

    def format_details(self) -> str:
        """Return informative details, including individual peer results."""
        details = [self.details] if self.details else []
        if self.peer_results:
            successful = sum(result.connected for result in self.peer_results)
            required = self.required_connections or 0
            details.append(f"Connected to {successful}/{len(self.peer_results)} peers; {required} required.")
            details.extend(
                f"  {'Connected' if result.connected else 'Failed'}: {result.peer}"
                + (f" ({result.error})" if result.error else "")
                for result in self.peer_results
            )
        return "\n".join(details)


def test_mempool_space_server(url: str, proxies: dict | None) -> bool:
    """Test mempool space server."""
    try:
        mempool_url = f"{url.rstrip('/')}/"
        response = requests.get(
            urljoin(mempool_url, "api/blocks/tip/height"),
            timeout=default_timeout(proxies),
            proxies=proxies,
        )
        return response.status_code == 200
    except Exception as e:
        logger.warning(f"Mempool.space server connection test failed: {e}")
        return False


def merge_configured_peers(existing: Peers, discovered: Peers) -> Peers:
    """Append discovered peers while preserving existing order and uniqueness."""
    merged = Peers(existing)
    known_peers = set(existing)
    for peer in discovered:
        if peer not in known_peers:
            known_peers.add(peer)
            merged.append(peer)
    return merged


def parse_network_proxy(network_config: NetworkConfig) -> ProxyInfo | None:
    """Validate the proxy against the selected network backend."""
    proxy_info = ProxyInfo.parse(network_config.proxy_url) if network_config.proxy_url else None
    if proxy_info and network_config.server_type == BlockchainType.CompactBlockFilter:
        if proxy_info.scheme not in ("socks5", "socks5h"):
            raise ValueError(f"BDK only supports SOCKS5 proxies, got {proxy_info.scheme}")
        if proxy_info.username is not None or proxy_info.password is not None:
            raise ValueError("BDK does not support proxy authentication for Compact Block Filters")
    if (
        proxy_info
        and proxy_info.scheme == "https"
        and (proxy_info.username is not None or proxy_info.password is not None)
        and network_config.p2p_listener_type != P2pListenerType.deactive
    ):
        raise ValueError("P2P connections do not support HTTPS proxy authentication")
    return proxy_info


def test_connection(network_config: NetworkConfig) -> ConnectionTestResult:
    """Test connection."""
    try:
        proxy_info = parse_network_proxy(network_config)
    except ValueError as e:
        return ConnectionTestResult(False, str(e))

    if network_config.server_type == BlockchainType.Electrum:
        try:
            host, port = get_host_and_port(network_config.electrum_url)
            if host is None or port is None:
                logger.warning("No host or port given")
                return ConnectionTestResult(False, "No host or port given")
            version = get_electrum_server_version(
                host=host,
                port=port,
                use_ssl=network_config.electrum_use_ssl,
                proxy_info=proxy_info,
            )
            return ConnectionTestResult(version is not None, str(version) if version else "No response")
        except Exception as e:
            logger.warning(f"Electrum connection test failed: {e}")
            return ConnectionTestResult(False, str(e))

    elif network_config.server_type == BlockchainType.Esplora:
        try:
            # Assuming Esplora's REST API for testing connection
            proxies = proxy_info.get_requests_proxy_dict() if proxy_info else None
            response = requests.get(
                f"{network_config.esplora_url}/blocks/tip/height",
                timeout=default_timeout(proxies),
                proxies=proxies,
            )
            if response.status_code == 200:
                return ConnectionTestResult(True, str(response.json()))
            else:
                return ConnectionTestResult(False, f"HTTP status {response.status_code}")

        except Exception as e:
            logger.warning(f"Esplora API connection test failed: {e}")
            return ConnectionTestResult(False, str(e))

    elif network_config.server_type == BlockchainType.RPC:
        try:
            # Assuming Bitcoin RPC interface for testing connection
            headers = {"content-type": "application/json"}
            payload = {"jsonrpc": "1.0", "id": "curltest", "method": "getblockchaininfo", "params": []}
            proxies = proxy_info.get_requests_proxy_dict() if proxy_info else None
            response = requests.post(
                f"{network_config.rpc_ip}:{network_config.rpc_port}",
                json=payload,
                headers=headers,
                auth=(network_config.rpc_username, network_config.rpc_password),
                timeout=default_timeout(proxies),
            )
            if response.status_code == 200 and "result" in response.json():
                return ConnectionTestResult(True, str(response.json()))
            else:
                return ConnectionTestResult(False, f"HTTP status {response.status_code}")
        except Exception as e:
            logger.warning(f"RPC connection test failed: {e}")
            return ConnectionTestResult(False, str(e))

    elif network_config.server_type == BlockchainType.CompactBlockFilter:
        if network_config.peer_selection_mode == PeerSelectionMode.only_configured:
            peer_result = validate_peer_connections(
                peers=network_config.get_configured_peers(),
                network=network_config.network,
                proxy_info=proxy_info,
                required_connections=network_config.cbf_connections,
            )
            return ConnectionTestResult(
                success=peer_result.success,
                peer_results=peer_result.results,
                required_connections=peer_result.required_connections,
            )
        return ConnectionTestResult(True, "CompactBlockFilter")
    raise Exception(f"Invalud {network_config.server_type}")


class NetworkSettingsUI(QWidget):
    signal_apply_and_shutdown = cast(SignalProtocol[[bdk.Network]], pyqtSignal(bdk.Network))
    signal_cancel = cast(SignalProtocol[[]], pyqtSignal())

    ignored_missing_in_UI = ["mempool_data"]

    def __init__(
        self,
        network: bdk.Network,
        network_configs: NetworkConfigs,
        signals: Signals | None,
        loop_in_thread: LoopInThread,
        parent=None,
    ):
        """Initialize instance."""
        super().__init__(parent)
        self.signals = signals
        self.network_configs = network_configs
        self.loop_in_thread = loop_in_thread
        self._layout = QVBoxLayout(self)
        # Prevent shrinking below the natural size of contained widgets without hard-coded dimensions
        self._layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)

        self.setWindowIcon(svg_tools.get_QIcon(LOGO_NAME))
        self.network_combobox = NetworkComboBox(network=network, parent=self)
        self._layout.addWidget(self.network_combobox)

        self.groupbox_connection = QGroupBox(parent=self)
        self._layout.addWidget(self.groupbox_connection)
        self.groupbox_connection_layout = QVBoxLayout(self.groupbox_connection)

        self.server_type_comboBox = QComboBox(self)
        configure_combobox_popup(self.server_type_comboBox)
        for blockchain_type in BlockchainType.active_types(network=network):
            self.server_type_comboBox.addItem(BlockchainType.to_text(blockchain_type))

        self.groupbox_connection_layout.addWidget(self.server_type_comboBox)

        self.stackedWidget = QStackedWidget(self)
        self.groupbox_connection_layout.addWidget(self.stackedWidget)

        # Compact Block Filters
        self.compactBlockFiltersTab = QWidget()
        self.compactBlockFiltersLayout = QGridLayout(self.compactBlockFiltersTab)
        self.compactBlockFiltersLayout.setColumnMinimumWidth(1, FORM_LABEL_FIELD_SPACING)

        self.cbf_connection_label = IconLabel()
        self.cbf_connection_label.textLabel.setVisible(True)
        self.cbf_connection_label.set_icon_as_help(tooltip="")
        self.compactBlockFiltersLayout.addWidget(self.cbf_connection_label, 0, 0)

        self.cbf_connections_edit = QSpinBox()
        self.cbf_connections_edit.setRange(1, 16)  # values for kyoto
        self.compactBlockFiltersLayout.addWidget(self.cbf_connections_edit, 0, 2)

        self.cbf_description = QLabel()
        self.cbf_description.setWordWrap(True)
        self.cbf_description.setTextFormat(Qt.TextFormat.RichText)
        self.cbf_description.setOpenExternalLinks(True)  # Enable opening links
        self.compactBlockFiltersLayout.addWidget(self.cbf_description, 1, 0, 1, 3)

        self.stackedWidget.addWidget(self.compactBlockFiltersTab)

        # Electrum Server
        self.electrumServerTab = QWidget()
        self.electrumServerLayout = QFormLayout(self.electrumServerTab)
        self.electrumServerLayout.setHorizontalSpacing(FORM_LABEL_FIELD_SPACING)
        self.electrumServerLayout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        #
        self.electrum_url_edit = QCompleterLineEdit(
            network=network,
            suggestions={
                network: unique_elements(
                    [electrum_config.url for electrum_config in get_electrum_configs(network).values()]
                )
                for network in bdk.Network
            },
        )
        self.electrum_url_edit.editingFinished.connect(self.on_electrum_url_editing_finished)
        self.electrum_use_ssl_checkbox = QCheckBox()

        self.electrum_url_edit_url_label = QLabel()
        self.electrumServerLayout.addRow(self.electrum_url_edit_url_label, self.electrum_url_edit)
        self.electrum_use_ssl_checkbox_label = QLabel()
        self.electrumServerLayout.addRow(self.electrum_use_ssl_checkbox_label, self.electrum_use_ssl_checkbox)

        self.electrum_description = QLabel()
        self.electrum_description.setWordWrap(True)
        self.electrum_description.setTextFormat(Qt.TextFormat.RichText)
        self.electrum_description.setOpenExternalLinks(True)  # Enable opening links
        self.electrumServerLayout.addRow("", self.electrum_description)

        self.stackedWidget.addWidget(self.electrumServerTab)

        # Esplora Server
        self.esploraServerTab = QWidget()
        self.esploraServerLayout = QFormLayout(self.esploraServerTab)
        self.esploraServerLayout.setHorizontalSpacing(FORM_LABEL_FIELD_SPACING)
        self.esploraServerLayout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.esplora_url_edit = QCompleterLineEdit(
            network=network,
            suggestions={
                network: unique_elements(get_esplora_urls(network).values()) for network in bdk.Network
            },
        )

        self.esplora_url_edit_label = QLabel()
        self.esploraServerLayout.addRow(self.esplora_url_edit_label, self.esplora_url_edit)

        self.esplora_description = QLabel()
        self.esplora_description.setWordWrap(True)
        self.esplora_description.setTextFormat(Qt.TextFormat.RichText)
        self.esplora_description.setOpenExternalLinks(True)  # Enable opening links
        self.esploraServerLayout.addRow("", self.esplora_description)

        self.stackedWidget.addWidget(self.esploraServerTab)

        # RPC
        self.rpcTab = QWidget()
        self.rpcTabLayout = QFormLayout(self.rpcTab)
        self.rpcTabLayout.setHorizontalSpacing(FORM_LABEL_FIELD_SPACING)
        self.rpcTabLayout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)

        self.rpc_ip_address_edit = QCompleterLineEdit(
            network=network,
            suggestions={
                network: list(get_default_rpc_hosts(network=network).values()) for network in bdk.Network
            },
        )
        self.rpc_port_edit = QCompleterLineEdit(
            network=network,
            suggestions={
                network: [str(get_default_port(network, server_type=BlockchainType.CompactBlockFilter))]
                for network in bdk.Network
            },
        )
        self.rpc_username_edit = QCompleterLineEdit(network=network)
        self.rpc_password_edit = QCompleterLineEdit(network=network)

        self.rpc_ip_address_edit_label = QLabel()
        self.rpcTabLayout.addRow(self.rpc_ip_address_edit_label, self.rpc_ip_address_edit)
        self.rpc_port_edit_label = QLabel()
        self.rpcTabLayout.addRow(self.rpc_port_edit_label, self.rpc_port_edit)
        self.rpc_username_edit_label = QLabel()
        self.rpcTabLayout.addRow(self.rpc_username_edit_label, self.rpc_username_edit)
        self.rpc_password_edit_label = QLabel()
        self.rpcTabLayout.addRow(self.rpc_password_edit_label, self.rpc_password_edit)

        self.rpc_description = QLabel()
        self.rpc_description.setWordWrap(True)
        self.rpc_description.setTextFormat(Qt.TextFormat.RichText)
        self.rpc_description.setOpenExternalLinks(True)  # Enable opening links
        self.rpcTabLayout.addRow("", self.rpc_description)

        self.stackedWidget.addWidget(self.rpcTab)

        # mempool
        self.groupbox_blockexplorer = QGroupBox(self)
        self.groupbox_blockexplorer_layout = QHBoxLayout(self.groupbox_blockexplorer)
        self.mempool_icon_label_help = IconLabel()
        self.mempool_icon_label_help.textLabel.setVisible(False)
        self.mempool_icon_label_help.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.edit_mempool_url = QCompleterLineEdit(
            network=network,
            suggestions={network: list(get_mempool_url(network).values()) for network in bdk.Network},
        )
        self.button_mempool = QPushButton(self)
        self.button_mempool.setIcon(svg_tools.get_QIcon("lucide--external-link.svg"))
        self.button_mempool.clicked.connect(self.on_button_mempool_clicked)
        self.groupbox_blockexplorer_layout.addWidget(self.mempool_icon_label_help)
        self.groupbox_blockexplorer_layout.addWidget(self.edit_mempool_url)
        self.groupbox_blockexplorer_layout.addWidget(self.button_mempool)
        self._layout.addWidget(self.groupbox_blockexplorer)

        # Shared peer configuration
        self.groupbox_peers = QGroupBox(self)
        self.groupbox_peers_layout = QGridLayout(self.groupbox_peers)

        self.peer_selection_mode_combo = QComboBox()
        configure_combobox_popup(self.peer_selection_mode_combo)
        self.peer_selection_mode_combo.addItem(self.tr("Preferred peers"), PeerSelectionMode.additional)
        self.peer_selection_mode_combo.addItem(
            self.tr("Configured peers only"), PeerSelectionMode.only_configured
        )
        self.peer_selection_mode_combo.currentIndexChanged.connect(self.on_peer_selection_mode_changed)
        self.peer_selection_mode_label = IconLabel()
        self.peer_selection_mode_label.textLabel.setVisible(False)
        self.peer_selection_mode_label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.peer_configured_peers_button = SquareButton(svg_tools.get_QIcon("pen.svg"), parent=self)
        self.peer_configured_peers_button.clicked.connect(self.on_edit_configured_peers)
        self.peer_configured_peers_button.setToolTip(self.tr("Edit configured peers"))
        self.configured_peers_data: Peers = Peers()
        self.peer_selection_help = QLabel()
        self.peer_selection_help.setWordWrap(True)
        self.groupbox_peers_layout.addWidget(self.peer_selection_mode_label, 0, 0)
        self.groupbox_peers_layout.addWidget(self.peer_selection_mode_combo, 0, 1, 1, 2)
        self.groupbox_peers_layout.addWidget(self.peer_configured_peers_button, 0, 3)
        self.groupbox_peers_layout.addWidget(self.peer_selection_help, 1, 1, 1, 3)
        self.groupbox_peers_layout.setColumnStretch(1, 1)
        self._layout.addWidget(self.groupbox_peers)

        # p2p listener
        self.groupbox_p2p = QGroupBox(self)
        self.groupbox_p2p_layout = QGridLayout(self.groupbox_p2p)
        self.groupbox_p2p_layout.setColumnMinimumWidth(2, FORM_LABEL_FIELD_SPACING)

        self.p2p_typeComboBox = QComboBox()
        configure_combobox_popup(self.p2p_typeComboBox)
        self.p2p_typeComboBox.addItem(self.tr("Automatic"), P2pListenerType.automatic)
        self.p2p_typeComboBox.addItem(self.tr("Deactive"), P2pListenerType.deactive)
        self.p2p_typeComboBox.setCurrentIndex(0)
        self.p2p_typeComboBox.currentIndexChanged.connect(self.on_p2p_type_combobox_Changed)

        self.p2p_parallel_label = IconLabel()
        self.p2p_parallel_spinbox = QSpinBox()
        self.p2p_parallel_spinbox.setRange(1, 10)
        self.p2p_parallel_spinbox.setValue(2)
        self.p2p_parallel_spinbox.setToolTip(
            self.tr("Maximum number of peers to monitor concurrently via the p2p listener.")
        )

        self.p2p_listener_status_label = QLabel()

        self._layout.addWidget(self.groupbox_p2p)
        self.p2p_listener_icon_label_help = IconLabel()
        self.p2p_listener_icon_label_help.textLabel.setVisible(False)
        self.p2p_listener_icon_label_help.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.p2p_listener_refresh_button = SquareButton(
            svg_tools.get_QIcon("bi--arrow-clockwise.svg"), parent=self
        )
        if IS_PRODUCTION:
            self.p2p_listener_refresh_button.setVisible(False)
        self.p2p_listener_refresh_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.p2p_listener_refresh_button.setToolTip(self.tr("Connect to a different peer"))

        self.groupbox_p2p_layout.addWidget(self.p2p_listener_icon_label_help, 1, 0)
        self.groupbox_p2p_layout.addWidget(self.p2p_typeComboBox, 1, 1, 1, 3)
        self.groupbox_p2p_layout.addWidget(self.p2p_parallel_label, 2, 1)
        self.groupbox_p2p_layout.addWidget(self.p2p_parallel_spinbox, 2, 3)
        self.groupbox_p2p_layout.addWidget(self.p2p_listener_status_label, 5, 1)
        self.groupbox_p2p_layout.addWidget(self.p2p_listener_refresh_button, 5, 3)

        # proxy
        self.groupbox_proxy = QGroupBox(self)
        self.groupbox_proxy_layout = QHBoxLayout(self.groupbox_proxy)

        self.proxy_url_edit = QCompleterLineEdit(
            network=network,
            suggestions={network: ["127.0.0.1:9050"] for network in bdk.Network},
        )
        self.proxy_url_edit.textChanged.connect(self.on_proxy_url_changed)
        self.proxy_url_edit_label = IconLabel()
        self.proxy_url_edit_label.textLabel.setVisible(False)
        self.groupbox_proxy_layout.addWidget(self.proxy_url_edit_label)
        self.groupbox_proxy_layout.addWidget(self.proxy_url_edit)

        self._layout.addWidget(self.groupbox_proxy)
        self.proxy_warning_label = NotificationBar("")
        self.proxy_warning_label.set_background_base_color(QColor("#FFDF00"))
        self.proxy_warning_label.set_icon("warning.svg")
        self._layout.addWidget(self.proxy_warning_label)

        # Create buttons and layout
        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Help
            | QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        self.button_box.accepted.connect(self.on_apply_click)
        self.button_box.rejected.connect(self.on_cancel_click)

        if help_button := self.button_box.button(QDialogButtonBox.StandardButton.Help):
            help_button.setText(self.tr("Test Connection"))
        self.button_box.helpRequested.connect(self.test_connection)

        self._layout.addWidget(self.button_box)

        # Signals and Slots
        self.network_combobox.currentIndexChanged.connect(self.on_network_change)
        self.server_type_comboBox.currentIndexChanged.connect(self.set_server_type_comboBox)
        self.p2p_typeComboBox.currentIndexChanged.connect(self.on_p2p_type_combobox_Changed)

        self.original_network = network
        self.update_ui_from_config()  # uses self.original_network

        self._edits_set_network(self.network)
        if self.signals:
            self.signals.language_switch.connect(self.updateUi)
        self.updateUi()

    def showEvent(self, a0: QShowEvent | None) -> None:
        """ShowEvent."""
        super().showEvent(a0)
        self.update_ui_from_config()

    def update_ui_from_config(self):
        """Update ui from config."""
        self.set_ui(self.network_configs.configs[self.original_network.name])

    def on_p2p_type_combobox_Changed(self):
        """On p2p type combobox Changed."""
        mode = self.p2p_typeComboBox.currentData()
        show_controls = mode != P2pListenerType.deactive

        self.p2p_parallel_label.setVisible(show_controls)
        self.p2p_parallel_spinbox.setVisible(show_controls)

    def on_peer_selection_mode_changed(self):
        """Update peer selection help text."""
        only_configured = self.peer_selection_mode_combo.currentData() == PeerSelectionMode.only_configured
        self.peer_selection_help.setText(
            self.tr(
                "Only the configured peers are used for Compact Block Filters and P2P monitoring."
                if only_configured
                else "Preferred peers are tried first; other peers may be discovered automatically."
            )
        )

    def on_edit_configured_peers(self):
        """Open dialog to edit configured peers list."""
        dialog = QDialog(self)
        dialog.setWindowTitle(self.tr("Configured peers"))
        layout = QVBoxLayout(dialog)

        discover_button = QPushButton(self.tr("Discover local network peers"), dialog)
        discover_status = QLabel(dialog)
        layout.addWidget(discover_button)
        layout.addWidget(discover_status)

        editor = QTextEdit(dialog)
        suggestions = unique_elements(get_default_p2p_node_urls(self.network).values())
        editor.setPlaceholderText("\n".join(suggestions))
        editor.setPlainText("\n".join(str(peer) for peer in self.configured_peers))
        layout.addWidget(editor)

        def discover_local_peers() -> None:
            """Start discovering local peers without blocking the dialog."""
            discover_button.setEnabled(False)
            discover_status.setText(self.tr("Scanning local network…"))
            discovery = PeerDiscovery(network=self.network, loop_in_thread=self.loop_in_thread)
            future = self.loop_in_thread.run_background(discovery.discover_local_peers())
            timer = QTimer(dialog)
            timer.setInterval(100)

            def finish_discovery() -> None:
                if not future.done():
                    return
                timer.stop()
                discover_button.setEnabled(True)
                try:
                    discovered = future.result()
                except Exception as exc:
                    discover_status.setText(self.tr("Local peer discovery failed: {error}").format(error=exc))
                    return

                existing = self._parse_configured_peers(editor.toPlainText())
                if existing is None:
                    discover_status.setText(self.tr("Could not update the peer list."))
                    return
                combined = merge_configured_peers(existing, discovered)
                editor.setPlainText("\n".join(str(peer) for peer in combined))
                discover_status.setText(
                    self.tr("Found {count} local network peer(s).").format(count=len(discovered))
                )

            timer.timeout.connect(finish_discovery)
            timer.start()

        discover_button.clicked.connect(discover_local_peers)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.Reset,
            parent=dialog,
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        reset_button = buttons.button(QDialogButtonBox.StandardButton.Reset)
        if reset_button:
            reset_button.clicked.connect(partial(editor.setPlainText, "\n".join(suggestions)))
        layout.addWidget(buttons)

        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.configured_peers = self._parse_configured_peers(editor.toPlainText()) or Peers()

    def _parse_configured_peers(self, text: str) -> Peers | None:
        """Parse newline separated peers."""
        peers = Peers()
        for line in [line.strip() for line in text.splitlines() if line.strip()]:
            try:
                peers.append(Peer.parse(line, network=self.network))
            except Exception as exc:
                Message(self.tr("Invalid peer '{peer}': {error}").format(peer=line, error=exc), parent=self)
                return None
        return peers

    def on_button_mempool_clicked(self):
        """On button mempool clicked."""
        return webopen(self.edit_mempool_url.text())

    def updateUi(self):
        """UpdateUi."""
        self.setWindowTitle(self.tr("Network Settings"))
        self.groupbox_connection.setTitle(self.tr("Blockchain data source"))
        self.button_mempool.setToolTip(self.tr("Click to open the mempool url"))

        self.esplora_url_edit_label.setText(self.tr("URL:"))
        self.esplora_url_edit.setPlaceholderText(self.tr("Press ⬇ arrow key for suggestions"))

        self.electrum_use_ssl_checkbox.setText(self.tr("Enable SSL"))
        self.electrum_url_edit_url_label.setText(self.tr("URL:"))
        self.electrum_url_edit.setPlaceholderText(self.tr("Press ⬇ arrow key for suggestions"))
        self.electrum_use_ssl_checkbox_label.setText(self.tr("SSL:"))

        self.rpc_ip_address_edit_label.setText(self.tr("IP Address:"))
        self.rpc_ip_address_edit.setPlaceholderText(self.tr("Press ⬇ arrow key for suggestions"))
        self.rpc_port_edit_label.setText(self.tr("Port:"))
        self.rpc_port_edit.setPlaceholderText(self.tr("Press ⬇ arrow key for suggestions"))
        self.rpc_username_edit_label.setText(self.tr("Username:"))
        self.rpc_password_edit_label.setText(self.tr("Password:"))

        self.groupbox_blockexplorer.setTitle(self.tr("Mempool Instance"))
        self.mempool_icon_label_help.set_icon_as_help(
            tooltip=self.tr(
                "The mempool instance provides mempool data and fee estimates used by the application."
            )
        )
        self.edit_mempool_url.setPlaceholderText(self.tr("Press ⬇ arrow key for suggestions"))

        self.proxy_warning_label.icon_label.setText(
            self.tr(
                "The proxy does not apply to Sync&Chat plugin\n"
                "and subscription purchases!\n"
                "Hostname-based server location and DNS-seed discovery\n"
                "are not resolved through the proxy."
            )
        )
        self.groupbox_proxy.setTitle(self.tr("Proxy"))
        self.proxy_url_edit_label.set_icon_as_help(
            tooltip=self.tr("Click here for an example of a Tor proxy configuration."),
            click_url="https://bitcoin-safe.org/en/knowledge/tor-config/",
        )
        if ok_button := self.button_box.button(QDialogButtonBox.StandardButton.Ok):
            ok_button.setText(self.tr("Apply and restart"))
        self.proxy_warning_label.updateUi()
        self.p2p_listener_icon_label_help.set_icon_as_help(
            tooltip=get_p2p_tooltip_text(),
            click_url="https://bitcoin-safe.org/en/knowledge/instant-transactions-notifications/",
        )
        self.p2p_parallel_label.textLabel.setText(self.tr("Number of connections:"))
        self.p2p_parallel_label.set_icon_as_help(
            tooltip=self.tr(
                "This sets how many Bitcoin peers the listener connects to at once.\n"
                "It only hears transactions broadcast while the app is running, so it will miss anything already in mempools before startup.\n"
                "Connected peers do not learn anything about your wallet or your transactions.\n"
                "Using more peers improves coverage but uses more bandwidth and connections."
            )
        )

        self.groupbox_peers.setTitle(self.tr("Peer configuration"))
        self.peer_configured_peers_button.setText(self.tr("Edit"))
        self.groupbox_p2p.setTitle(self.tr("Unconfirmed Transaction monitoring"))
        self.peer_selection_mode_label.set_icon_as_help(
            tooltip=self.tr(
                "Choose whether configured peers are preferred or used as an exclusive whitelist."
            )
        )
        self.peer_configured_peers_button.setToolTip(self.tr("Edit configured peers"))
        self.on_p2p_type_combobox_Changed()
        self.on_peer_selection_mode_changed()

        self.cbf_connection_label.set_icon_as_help(
            tooltip=self.tr("More connections increase privacy but reduce syncing speed.")
        )
        self.cbf_connection_label.textLabel.setText(self.tr("Number of connections:"))

    def on_electrum_url_editing_finished(self):
        """On electrum url editing finished."""

        def get_use_ssl(url: str):
            """Get use ssl."""
            for electrum_config in get_electrum_configs(self.network).values():
                if url.strip() == electrum_config.url.strip():
                    return electrum_config.use_ssl
            return None

        use_ssl = get_use_ssl(self.electrum_url_edit.text())
        if use_ssl is None:
            return
        logger.debug(f"set use_ssl = {use_ssl}")
        self.electrum_use_ssl = use_ssl

    def on_proxy_url_changed(self):
        """On proxy url changed."""
        is_proxy = bool(self.proxy_url_edit.text().strip())
        self.proxy_warning_label.setHidden(not is_proxy)

    def _test_connection(self, network_config: NetworkConfig) -> tuple[ConnectionTestResult, bool]:
        """Test connection."""
        server_connection = test_connection(network_config=network_config)

        mempool_server = test_mempool_space_server(
            url=network_config.mempool_url,
            proxies=(
                ProxyInfo.parse(network_config.proxy_url).get_requests_proxy_dict()
                if network_config.proxy_url
                else None
            ),
        )
        return server_connection, mempool_server

    def _format_test_responses(
        self, network_config: NetworkConfig, server_connection: ConnectionTestResult, mempool_server: bool
    ) -> str:
        """Format test responses."""

        def format_status(response: ConnectionTestResult | bool):
            """Format status."""
            res = None
            if isinstance(response, bool):
                res = response
            if isinstance(response, ConnectionTestResult):
                res = response.success
            return "Success" if res else "Failed"

        response = self.tr("Responses:\n    {name}: {status}\n    Mempool Instance: {server}").format(
            name=network_config.server_type.name,
            status=format_status(server_connection),
            server=format_status(mempool_server),
        )

        if details := server_connection.format_details():
            response += f"\n\n{details}"

        if not server_connection.success and network_config.server_type == BlockchainType.Electrum:
            if network_config.electrum_url.startswith("https://"):
                response += "\n\n" + self.tr("Please remove the '{scheme}' from the electrum url").format(
                    scheme="https://"
                )
            if network_config.electrum_url.startswith("http://"):
                response += "\n\n" + self.tr("Please remove the '{scheme}' from the electrum url").format(
                    scheme="http://"
                )

        if not server_connection.success and network_config.server_type == BlockchainType.Esplora:
            if network_config.esplora_url.startswith("https://"):
                response += "\n\n" + self.tr("Are you sure '{scheme}' is correct in the esplora url?").format(
                    scheme="https://"
                )

        if network_config.proxy_url:
            if not server_connection.success:
                response += "\n\n" + self.tr("The format for tor addresses should be '{scheme}'").format(
                    scheme="xxxxxxx.onion:80"
                )

            if not mempool_server:
                if network_config.mempool_url.startswith("https://"):
                    response += "\n\n" + self.tr(
                        "Please try '{scheme}' at the beginning of the mempool url"
                    ).format(scheme="http://")

        return response

    def test_connection(self):
        """Test connection."""
        new_network_config = self.get_network_settings_from_ui()
        if not self._validate_proxy(new_network_config):
            return
        server_connection, mempool_server = self._test_connection(network_config=new_network_config)

        Message(
            self._format_test_responses(new_network_config, server_connection, mempool_server),
            parent=self,
        )

    def set_server_type_comboBox(self, new_index: int):
        """Set server type comboBox."""
        if self.server_type_comboBox.itemText(new_index) == BlockchainType.to_text(
            BlockchainType.CompactBlockFilter
        ):
            self.stackedWidget.setCurrentWidget(self.compactBlockFiltersTab)
        elif self.server_type_comboBox.itemText(new_index) == BlockchainType.to_text(BlockchainType.Electrum):
            self.stackedWidget.setCurrentWidget(self.electrumServerTab)
        elif self.server_type_comboBox.itemText(new_index) == BlockchainType.to_text(BlockchainType.Esplora):
            self.stackedWidget.setCurrentWidget(self.esploraServerTab)
        elif self.server_type_comboBox.itemText(new_index) == BlockchainType.to_text(BlockchainType.RPC):
            self.stackedWidget.setCurrentWidget(self.rpcTab)

    def on_network_change(self, new_index: int):
        """On network change."""
        new_network: bdk.Network = self.network_combobox.itemData(new_index)

        self._edits_set_network(new_network)
        self.set_ui(self.network_configs.configs[new_network.name])

    def _edits_set_network(self, network: bdk.Network):
        """Edits set network."""
        self.electrum_url_edit.set_network(network)
        self.esplora_url_edit.set_network(network)
        self.rpc_ip_address_edit.set_network(network)
        self.rpc_username_edit.set_network(network)
        self.rpc_password_edit.set_network(network)
        self.edit_mempool_url.set_network(network)
        self.proxy_url_edit.set_network(network)

        prev_text = self.server_type_comboBox.currentText()
        self.server_type_comboBox.clear()
        for blockchain_type in BlockchainType.active_types(network=network):
            self.server_type_comboBox.addItem(BlockchainType.to_text(blockchain_type))
        self.server_type_comboBox.setCurrentText(prev_text)

    def add_to_completer_memory(self):
        """Add to completer memory."""
        self.electrum_url_edit.add_current_to_memory()
        self.esplora_url_edit.add_current_to_memory()
        self.rpc_ip_address_edit.add_current_to_memory()
        self.rpc_username_edit.add_current_to_memory()
        self.rpc_password_edit.add_current_to_memory()
        self.edit_mempool_url.add_current_to_memory()
        self.proxy_url_edit.add_current_to_memory()

    def _validate_proxy(self, network_config: NetworkConfig) -> bool:
        try:
            parse_network_proxy(network_config)
        except ValueError as e:
            Message(self.tr("Invalid proxy settings: {error}").format(error=str(e)), parent=self)
            return False
        return True

    def on_apply_click(self):
        """On apply click."""
        new_network_config = self.get_network_settings_from_ui()
        if not self._validate_proxy(new_network_config):
            return
        if (
            new_network_config.server_type == BlockchainType.CompactBlockFilter
            and new_network_config.peer_selection_mode == PeerSelectionMode.only_configured
            and len(new_network_config.configured_peers) < new_network_config.cbf_connections
        ):
            Message(
                self.tr(
                    "At least {count} configured peers are required when using configured peers only."
                ).format(count=new_network_config.cbf_connections),
                parent=self,
            )
            return
        server_connection, mempool_server = self._test_connection(network_config=new_network_config)

        if not all([server_connection.success, mempool_server]):
            if not question_dialog(
                self.tr("Error in server connection.\n{responses}\n\n Do you want to proceed anyway?").format(
                    responses=self._format_test_responses(
                        new_network_config, server_connection, mempool_server
                    )
                )
            ):
                return

        new_network = self.network

        self.add_to_completer_memory()

        self.network_configs.configs[self.network.name] = new_network_config

        self.signal_apply_and_shutdown.emit(new_network)

    def on_cancel_click(self):
        """On cancel click."""
        self.update_ui_from_config()
        self.signal_cancel.emit()

    # Override keyPressEvent method
    def keyPressEvent(self, a0: QKeyEvent | None):
        # Check if the pressed key is 'Esc'
        """KeyPressEvent."""
        if a0 and a0.key() == Qt.Key.Key_Escape:
            # Close the widget
            self.on_cancel_click()

        super().keyPressEvent(a0)

    def get_network_settings_from_ui(self) -> NetworkConfig:
        "returns current ui as NetworkConfig"
        network_config = NetworkConfig(network=self.network)
        for name in vars(network_config):
            if name.startswith("_"):
                continue
            if not hasattr(self, name):
                logger.error(f"get_network_settings_from_ui: {name} not present in {self.__class__.__name__}")
                continue
            setattr(network_config, name, getattr(self, name))

        return network_config

    def set_ui(self, network_config: NetworkConfig):
        "Sets the ui from a NetworkConfig"

        for name in vars(network_config):
            if name.startswith("_"):
                continue
            if not hasattr(self, name):
                if name not in self.ignored_missing_in_UI:
                    logger.error(f"set_ui: {name} not present in {self.__class__.__name__}")
                continue
            setattr(self, name, getattr(network_config, name))

        self.set_server_type_comboBox(self.server_type_comboBox.currentIndex())
        self._edits_set_network(self.network)

        # set the descriptions
        self.cbf_description.setText(
            get_description(network=self.network, server_type=BlockchainType.CompactBlockFilter)
        )
        self.rpc_description.setText(get_description(network=self.network, server_type=BlockchainType.RPC))
        self.esplora_description.setText(
            get_description(network=self.network, server_type=BlockchainType.Esplora)
        )
        self.electrum_description.setText(
            get_description(network=self.network, server_type=BlockchainType.Electrum)
        )

    # Properties for all user entries
    @property
    def network(self) -> bdk.Network:
        """Network."""
        return self.network_combobox.network

    @network.setter
    def network(self, value: bdk.Network):
        """Network."""
        self.network_combobox.network = value

    @property
    def server_type(self) -> BlockchainType:
        """Server type."""
        return BlockchainType.from_text(self.server_type_comboBox.currentText())

    @server_type.setter
    def server_type(self, server_type: BlockchainType):
        """Server type."""
        self.server_type_comboBox.setCurrentText(BlockchainType.to_text(server_type))

    @property
    def electrum_url(self) -> str:
        """Electrum url."""
        text = self.electrum_url_edit.text().strip()
        return remove_scheme(text)

    @electrum_url.setter
    def electrum_url(self, url: str):
        """Electrum url."""
        self.electrum_url_edit.setText(url if url else "")

    @property
    def electrum_use_ssl(self) -> bool:
        """Electrum use ssl."""
        return self.electrum_use_ssl_checkbox.isChecked()

    @electrum_use_ssl.setter
    def electrum_use_ssl(self, value: bool):
        """Electrum use ssl."""
        self.electrum_use_ssl_checkbox.setChecked(value)

    @property
    def esplora_url(self) -> str:
        """Esplora url."""
        url = self.esplora_url_edit.text().strip()
        return ensure_scheme(url)

    @esplora_url.setter
    def esplora_url(self, url: str):
        """Esplora url."""
        self.esplora_url_edit.setText(url if url else "")

    @property
    def rpc_ip(self) -> str:
        """Rpc ip."""
        return self.rpc_ip_address_edit.text()

    @rpc_ip.setter
    def rpc_ip(self, ip: str):
        """Rpc ip."""
        self.rpc_ip_address_edit.setText(ip if ip else "")

    @property
    def cbf_connections(self) -> int:
        """Cbf connections."""
        try:
            return int(self.cbf_connections_edit.value())
        except Exception as e:
            logger.debug(f"{self.__class__.__name__}: {e}")
            return self.network_configs.configs[self.network.name].cbf_connections

    @cbf_connections.setter
    def cbf_connections(self, value: int):
        """Cbf connections."""
        self.cbf_connections_edit.setValue(value)

    @property
    def rpc_port(self) -> int:
        """Rpc port."""
        try:
            return int(self.rpc_port_edit.text())
        except Exception as e:
            logger.debug(f"{self.__class__.__name__}: {e}")
            return self.network_configs.configs[self.network.name].rpc_port

    @rpc_port.setter
    def rpc_port(self, port: int):
        """Rpc port."""
        self.rpc_port_edit.setText(str(port))

    @property
    def rpc_username(self) -> str:
        """Rpc username."""
        return self.rpc_username_edit.text().strip()

    @rpc_username.setter
    def rpc_username(self, username: str):
        """Rpc username."""
        self.rpc_username_edit.setText(username if username else "")

    @property
    def rpc_password(self) -> str:
        """Rpc password."""
        return self.rpc_password_edit.text()

    @rpc_password.setter
    def rpc_password(self, password: str):
        """Rpc password."""
        self.rpc_password_edit.setText(password if password else "")

    @property
    def mempool_url(self) -> str:
        """Mempool url."""
        url = self.edit_mempool_url.text().strip()
        url = url if url.endswith("/") else f"{url}/"
        url = url.replace("api/", "") if url.endswith("api/") else url
        return ensure_scheme(url)

    @mempool_url.setter
    def mempool_url(self, value: str):
        """Mempool url."""
        self.edit_mempool_url.setText(value)

    @property
    def proxy_url(self) -> str | None:
        """Proxy url."""
        text = self.proxy_url_edit.text().strip()
        return text if text else None

    @proxy_url.setter
    def proxy_url(self, url: str | None):
        """Proxy url."""
        self.proxy_url_edit.setText(url if url else "")
        self.on_proxy_url_changed()

    @property
    def configured_peers(self) -> Peers:
        """Configured peers."""
        return Peers(self.configured_peers_data)

    @configured_peers.setter
    def configured_peers(self, peers: Peers | list[Peer]):
        """Configured peers."""
        self.configured_peers_data = Peers(peers)

    @property
    def peer_selection_mode(self) -> PeerSelectionMode:
        """Peer selection mode."""
        return self.peer_selection_mode_combo.currentData()

    @peer_selection_mode.setter
    def peer_selection_mode(self, mode: PeerSelectionMode):
        """Set peer selection mode."""
        index = self.peer_selection_mode_combo.findData(mode)
        if index >= 0:
            self.peer_selection_mode_combo.setCurrentIndex(index)

    @property
    def p2p_listener_type(self) -> P2pListenerType:
        """P2p listener type."""
        return self.p2p_typeComboBox.currentData()

    @p2p_listener_type.setter
    def p2p_listener_type(self, state: P2pListenerType):
        """P2p listener type."""
        index = self.p2p_typeComboBox.findData(state)
        if index >= 0:
            self.p2p_typeComboBox.setCurrentIndex(index)

    @property
    def p2p_listener_parallel_connections(self) -> int:
        """P2p listener max peers."""
        return self.p2p_parallel_spinbox.value()

    @p2p_listener_parallel_connections.setter
    def p2p_listener_parallel_connections(self, count: int) -> None:
        """Set p2p listener max peers."""
        self.p2p_parallel_spinbox.setValue(count)

    @property
    def discovered_peers(self) -> Peers:
        # dummy because this is not supposed to be set in the UI, but present in NetworkConfig
        # removing this dummy results in an error during setting the ui
        """Discovered peers."""
        return Peers()

    @discovered_peers.setter
    def discovered_peers(self, peer: Peers):
        # dummy because this is not supposed to be set in the UI, but present in NetworkConfig
        # removing this dummy results in an error during setting the ui
        """Discovered peers."""
        pass
