#
# Bitcoin-Safe
# Copyright (C) 2024-2027 Andreas Griffin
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

import base64
import logging
import os
import platform
import signal as syssignal
import sys
import traceback
from collections.abc import Iterable
from datetime import datetime
from functools import partial
from json import JSONDecodeError
from pathlib import Path
from types import FrameType
from typing import cast

import bdkpython as bdk
from bitcoin_qr_tools.gui.bitcoin_video_widget import BitcoinVideoWidget, DecodingException
from bitcoin_safe_lib.async_tools.loop_in_thread import ExcInfo, LoopInThread
from bitcoin_safe_lib.bitcoin_data.data import Data, DataType
from bitcoin_safe_lib.bitcoin_data.multipath_descriptor import convert_to_multipath_descriptor
from bitcoin_safe_lib.gui.qt.signal_tracker import SignalProtocol, SignalTools, SignalTracker
from bitcoin_safe_lib.gui.qt.util import question_dialog
from bitcoin_safe_lib.proxy_info import ProxyInfo
from bitcoin_safe_lib.storage import Storage
from bitcoin_safe_lib.util import fast_version, rel_home_path_to_abs_path
from bitcoin_safe_lib.util_os import show_file_in_explorer, webopen, xdg_open_file
from bitcoin_usb.seed_tools import derive
from bitcoin_usb.tool_gui import ToolGui
from cryptography.fernet import InvalidToken
from PyQt6.QtCore import (
    QCoreApplication,
    QEvent,
    QLocale,
    QPoint,
    QSettings,
    Qt,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QAction,
    QCloseEvent,
    QColor,
    QKeySequence,
    QPalette,
    QShortcut,
    QShowEvent,
)
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QSizePolicy,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from bitcoin_safe.broadcast_types import BroadcastCompletion, BroadcastOutcome, BroadcastRequest
from bitcoin_safe.client import Client, ProgressInfo
from bitcoin_safe.client_helpers import SyncStatus
from bitcoin_safe.constants import APP_NAME, LOGO_NAME
from bitcoin_safe.execute_config import DEMO_MODE, IS_PRODUCTION
from bitcoin_safe.foreign_utxo_resolver import resolve_psbt_inputs
from bitcoin_safe.gui.qt.about_tab import UpdateStatus
from bitcoin_safe.gui.qt.broadcast import BroadcastCoordinator, unique_wallet_routes
from bitcoin_safe.gui.qt.btcpay_web_button import DonateDialog
from bitcoin_safe.gui.qt.demo_testnet_wallet import copy_testnet_demo_wallet
from bitcoin_safe.gui.qt.descriptor_edit import DescriptorExport
from bitcoin_safe.gui.qt.descriptor_ui import KeyStoreUIs
from bitcoin_safe.gui.qt.language_chooser import LanguageChooser
from bitcoin_safe.gui.qt.my_treeview import MyItemDataRole, needs_frequent_flag
from bitcoin_safe.gui.qt.network_combobox import NetworkComboBox
from bitcoin_safe.gui.qt.notification_bar import NotificationBar
from bitcoin_safe.gui.qt.notification_bar_cbf import NotificationBarCBF
from bitcoin_safe.gui.qt.notification_bar_regtest import NotificationBarRegtest
from bitcoin_safe.gui.qt.packaged_tx_like import PackagedTxLike, UiElements
from bitcoin_safe.gui.qt.password_cache import PasswordCache
from bitcoin_safe.gui.qt.settings import Settings
from bitcoin_safe.gui.qt.sidebar.help_links import SidebarHelpLinks
from bitcoin_safe.gui.qt.sidebar.search_sidebar_tree import SearchSidebarTree
from bitcoin_safe.gui.qt.sidebar.search_wallets import SearchWallets
from bitcoin_safe.gui.qt.sidebar.sidebar_tree import TT, SidebarNode, SidebarTree
from bitcoin_safe.gui.qt.simple_qr_scanner import SimpleQrScanner
from bitcoin_safe.gui.qt.tx_util import are_txs_identical
from bitcoin_safe.gui.qt.ui_tx.ui_tx_viewer import UITx_Viewer
from bitcoin_safe.gui.qt.update_notification_bar import CheckState, UpdateNotificationBar
from bitcoin_safe.gui.qt.util import svg_tools
from bitcoin_safe.gui.qt.website import open_homepage
from bitcoin_safe.gui.qt.wizard.wizard import ImportXpubs, TutorialStep, WalletSetupOptions, Wizard
from bitcoin_safe.gui.qt.wrappers import Menu, MenuBar
from bitcoin_safe.inheritance_overview import InheritanceOverviewPDF
from bitcoin_safe.keystore import KeyStore, KeyStoreImporterTypes
from bitcoin_safe.logging_handlers import mail_feedback, mail_help_contact
from bitcoin_safe.logging_setup import get_log_file
from bitcoin_safe.network_config import P2pListenerType, Peer, Peers, PeerSelectionMode
from bitcoin_safe.p2p.p2p_client import ConnectionInfo
from bitcoin_safe.p2p.p2p_listener import P2pListener
from bitcoin_safe.p2p.tools import transaction_table
from bitcoin_safe.pdfrecovery import make_and_open_pdf, write_and_open_temp_pdf
from bitcoin_safe.plugin_framework.external_plugin_registry import ExternalPluginRegistry
from bitcoin_safe.plugin_framework.plugin_display import PLUGINS_ICON_NAME
from bitcoin_safe.pyqt6_restart import restart_application
from bitcoin_safe.theme import apply_theme_mode
from bitcoin_safe.tx import HiddenTxUiInfos, TxBuilderInfos, TxUiInfos, short_tx_id
from bitcoin_safe.util import OptExcInfo, filename_clean
from bitcoin_safe.wallet import ProtoWallet, ToolsTxUiInfo, Wallet, get_wallets
from bitcoin_safe.wallet_aggregation import prevouts_from_wallets
from bitcoin_safe.wallet_import.bitcoin_safe_bridge import apply_bip329_labels
from bitcoin_safe.wallet_import.model import WalletExchange
from bitcoin_safe.wallet_util import get_default_categories

from ...config import UserConfig
from ...fx import FX
from ...mempool_manager import MempoolManager, explorer_settings, fetch_missing_previous_transactions
from ...psbt_util import FeeInfo, PsbtInputVerification
from ...pythonbdk_types import BlockchainType, TransactionDetails
from ...signals import Signals, UpdateFilter, UpdateFilterReason, WalletFunctions
from . import address_dialog
from .attached_widgets import AttachedWidgets
from .dialog_import import ImportDialog, file_to_str
from .dialogs import PasswordQuestion, WalletIdDialog, show_textedit_message
from .loading_wallet_tab import LoadingWalletTab
from .network_map_widget import NetworkMapWidget, NetworkMapWidgetMode
from .new_wallet_welcome_screen import NetworkChoiceWelcomeScreen, NewWalletWelcomeScreen
from .qt_wallet import QTProtoWallet, QTWallet, QtWalletBase, create_tx_viewer
from .recent_wallets_sidebar import RecentlyOpenedWalletsGroup
from .sign_message import SignAndVerifyMessage
from .tray_controller import TrayController
from .unlockable_main_window import UnlockableMainWindow
from .util import (
    ELECTRUM_SERVER_DELAY_BLOCK,
    ELECTRUM_SERVER_DELAY_MEMPOOL_TX,
    Message,
    MessageType,
    approve_previous_transaction_download,
    caught_exception_message,
    center_on_screen,
    delayed_execution,
    do_copy,
    is_theme_change_event,
    propagate_theme_change_to_descendants,
)
from .wallet_file_import import WalletFileImportScreen

logger = logging.getLogger(__name__)

MAC_OPEN_WALLET_LIMIT = 5


def should_show_network_choice_welcome_screen(config: UserConfig) -> bool:
    """Return whether first-time mainnet users should see the network chooser."""
    config.clean_recently_open_wallet()
    return config.network == bdk.Network.BITCOIN and not config.recently_open_wallets[config.network]


class MainWindow(UnlockableMainWindow):
    signal_recently_open_wallet_changed = cast(SignalProtocol[[list[str]]], pyqtSignal(list))
    signal_remove_attached_widget = cast(SignalProtocol[[QWidget]], pyqtSignal(QWidget))

    def __init__(
        self,
        network: bdk.Network | None = None,
        config: UserConfig | None = None,
        open_files_at_startup: list[str] | None = None,
        package_demo: bool = False,
        **kwargs,
    ) -> None:
        "If network == None, then the network from the user config will be taken"
        super().__init__()
        self.open_files_at_startup = open_files_at_startup if open_files_at_startup else []
        config_present = UserConfig.exists() or config
        if config:
            logger.debug("MainWindow was started with config  argument")
        elif UserConfig.exists():
            logger.debug(f"UserConfig file {UserConfig.config_file} exists and will be loaded from there")
        else:
            logger.debug("UserConfig will be created new")
        self.config = config if config else UserConfig.from_file()
        self.config.network = network if network else self.config.network
        self.package_demo = package_demo and self.config.network == bdk.Network.REGTEST
        self.show_network = self.config.network != bdk.Network.BITCOIN and not (
            DEMO_MODE or self.package_demo
        )
        app = QApplication.instance()
        if isinstance(app, QApplication):
            apply_theme_mode(app, self.config.theme_mode)
        if self.config.network_config.proxy_url:
            try:
                self.config.network_config.parse_proxy()
            except ValueError:
                self.config.network_config.proxy_url = None
                self.config.save()
                if (
                    question_dialog(
                        self.tr(
                            "The saved proxy configuration was invalid and has been removed. "
                            "Continuing will make network connections without a proxy.\n\n"
                            "Do you want to shut down the application?"
                        ),
                        false_button=QMessageBox.StandardButton.No,
                    )
                    is not False
                ):
                    sys.exit(0)
        self.external_registry = ExternalPluginRegistry.from_config(self.config)
        self.new_startup_network: bdk.Network | None = None
        self._before_close_was_run = False
        self._was_maximized_before_fullscreen = False
        # i need to keep references of open windows attached
        # to the mainwindow to avoid memory issues
        # however I need to clear them again with signal_remove_attached_widget
        self.attached_widgets = AttachedWidgets(maxlen=10000)
        self.log_color_palette()
        self.password_cache = PasswordCache()

        self.signals = Signals()
        self.wallet_functions = WalletFunctions(self.signals)
        self.loop_in_thread = LoopInThread()
        self.broadcast_coordinator = BroadcastCoordinator(self.loop_in_thread, parent=self)
        self._p2p_listener_signals_connected = False
        self.signal_tracker = SignalTracker()
        self.global_network_map_widget: NetworkMapWidget | None = None
        self.global_network_map_node: SidebarNode[object] | None = None

        self.fx = FX(config=self.config, loop_in_thread=self.loop_in_thread)
        self.fx.signal_data_updated.connect(self.update_fx_rate_in_config)
        self.language_chooser = LanguageChooser(
            config=self.config,
            signals_language_switch=[self.signals.language_switch],
            parent=self,
            signals_currency_switch=self.signals.currency_switch,
        )
        if not config_present:
            self.config.language_code = self.language_chooser.choose_startup_language(self)
            self.config.currency = self.fx.get_currency_iso(QLocale(self.config.language_code))
        self.language_chooser.set_language(self.config.language_code)
        self.hwi_tool_gui = ToolGui(self.config.network, loop_in_thread=self.loop_in_thread)
        self.hwi_tool_gui.setWindowIcon(svg_tools.get_QIcon(LOGO_NAME))
        self.setupUi(config_present=bool(config_present))
        self.sidebar_network_combobox.signal_network_changed.connect(self.restart)

        self.mempool_manager = MempoolManager(
            network_config=self.config.network_config,
            signals_min=self.signals,
            loop_in_thread=self.loop_in_thread,
        )
        self.mempool_manager.set_data_from_mempoolspace()

        self.last_qtwallet: QTWallet | None = None
        # connect the listeners
        self.signals.open_file_path.connect(self.open_file_path)
        self.signals.open_tx_like.connect(self.open_tx_like_in_tab)
        self.signals.apply_txs_to_wallets.connect(self.apply_txs_to_wallets_and_highlight)
        self.signals.evict_txs_from_wallet_id.connect(self.apply_evicted_txs)
        self.signals.get_network.connect(self.get_network)
        self.signals.get_mempool_url.connect(self.get_mempool_url)
        self.signals.get_btc_symbol.connect(self.get_btc_symbol)
        self.signals.plugin_updates_changed.connect(self.refresh_plugin_update_notification_bar)

        self.settings = Settings(
            config=self.config,
            signals=self.signals,
            fx=self.fx,
            language_chooser=self.language_chooser,
            loop_in_thread=self.loop_in_thread,
        )
        self.settings.addAction(self.menu_action_settings_ui)
        self.settings.addAction(self.menu_action_settings_network)
        self.settings.addAction(self.menu_action_about)
        self.settings.langauge_ui.signal_app_lock_password_changed.connect(self.on_app_lock_password_changed)
        self.settings.network_settings_ui.signal_apply_and_shutdown.connect(self.restart)
        self.signals.show_network_settings.connect(self.open_settings_ui)
        self.settings.signal_update_action_requested.connect(
            self.update_notification_bar.check_and_make_visible
        )

        self.welcome_screen = NewWalletWelcomeScreen(
            network=self.config.network,
            signals=self.signals,
            parent=self.tab_wallets,
        )
        self.network_choice_welcome_screen = NetworkChoiceWelcomeScreen(
            signals=self.signals,
            parent=self.tab_wallets,
        )
        self.welcome_screen.signal_remove_me.connect(self.on_create_screen_remove_me)
        self.network_choice_welcome_screen.signal_remove_me.connect(self.on_create_screen_remove_me)
        self.welcome_screen.visibilityChanged.connect(self._sync_recent_wallets_sidebar_visibility)

        self.init_p2p_listening()

        # signals
        self.welcome_screen.signal_onclick_hot_wallet.connect(self.click_create_hot_wallet)
        self.welcome_screen.signal_onclick_connect_devices.connect(self.click_connect_devices)
        self.welcome_screen.signal_onclick_custom_signature.connect(self.click_custom_signature)
        self.welcome_screen.signal_onclick_import_wallet.connect(self.click_import_wallet)
        self.welcome_screen.signal_onclick_demo_wallet.connect(self.open_demo_wallet)
        self.network_choice_welcome_screen.signal_onclick_secure_wallet.connect(
            self.on_network_choice_secure_wallet
        )
        self.network_choice_welcome_screen.signal_onclick_safe_playground.connect(
            self.on_network_choice_safe_playground
        )
        self.signals.add_qt_wallet.connect(self.add_qt_wallet)
        self.signals.close_qt_wallet.connect(self.remove_qt_wallet_by_id)

        self.signals.chain_data_changed.connect(self.sync)
        self.signals.request_manual_sync.connect(self.manual_sync)
        self.signals.open_wallet.connect(self.open_wallet)
        self.signals.any_wallet_updated.connect(self.on_any_wallet_updated)
        self.signals.signal_broadcast_request.connect(self.on_broadcast_request)
        self.broadcast_coordinator.signal_complete.connect(self.signals.signal_broadcast_complete.emit)
        self.signals.signal_broadcast_complete.connect(self.on_broadcast_complete)
        self.signals.signal_open_history_for_tx.connect(self.on_signal_open_history_for_tx)
        self.signals.language_switch.connect(self.updateUI)
        self.signal_recently_open_wallet_changed.connect(self.populate_recent_wallets_menu)
        self.signals.close_all_video_widgets.connect(self.close_video_widget)
        self.signals.signal_set_tab_properties.connect(self.on_set_tab_properties)
        self.signal_remove_attached_widget.connect(self.on_signal_remove_attached_widget)
        self.signals.signal_close_tabs_with_txids.connect(self.on_signal_close_tabs_with_txids)

        # Populate recent wallets menu
        self.signal_recently_open_wallet_changed.emit(
            list(self.config.recently_open_wallets[self.config.network])
        )

        self.updateUI()
        self.welcome_screen.set_wallet_name(self.make_default_wallet_id())
        self.setup_signal_handlers()

        delayed_execution(self.load_last_state, self)

        # demo wallets
        if self.config.network in [
            bdk.Network.REGTEST,
            bdk.Network.SIGNET,
            bdk.Network.TESTNET,
            bdk.Network.TESTNET4,
        ]:
            demo_wallet_files = copy_testnet_demo_wallet(config=self.config)
            for demo_wallet_file in demo_wallet_files:
                self.add_recently_open_wallet(str(demo_wallet_file))

    @property
    def qt_wallets(self) -> dict[str, QTWallet]:
        """Qt wallets."""
        res: dict[str, QTWallet] = {}
        for tab in self.tab_wallets.roots:
            if isinstance(tab.data, QTWallet):
                res[tab.data.wallet.id] = tab.data
        return res

    def update_fx_rate_in_config(self):
        """Update fx rate in config."""
        self.config.rates.clear()
        self.config.rates.update(self.fx.list_rates())

    def on_create_screen_remove_me(self, tab: QWidget):
        """Remove a create-screen tab when another tab is available."""
        if self.tab_wallets.count() > 1:
            # remove only if there is 1 additional tab besides the create-screen
            node = self.tab_wallets.root.findNodeByWidget(tab)
            if node:
                self.close_tab(node)

    def close_video_widget(self):
        """Close video widget."""
        self.attached_widgets.remove_all_of_type(BitcoinVideoWidget)

    def _register_attached_widget(self, widget: QWidget) -> None:
        self.attached_widgets.append(widget)

    def get_mempool_url(self) -> str:
        """Get mempool url."""
        return self.config.network_config.mempool_url

    def get_btc_symbol(self) -> str:
        """Get mempool url."""
        return self.config.bitcoin_symbol.value

    def get_network(self) -> bdk.Network:
        """Get network."""
        return self.config.network

    def load_last_state(self) -> None:
        """Load last state."""
        opened_qt_wallets = self.open_last_opened_wallets()
        if not opened_qt_wallets:
            self._show_default_create_screen()

        self.open_last_opened_tx()
        for file_path in self.open_files_at_startup:
            self.open_file_path(file_path=file_path)

        self.tab_wallets.root.select_by_titles(self.config.last_tab_title)

    def open_file_path(self, file_path: str):
        """Open file path."""
        if file_path and Path(file_path).exists():
            if file_path.endswith(".wallet"):
                self.open_wallet(file_path=file_path)
            else:
                self.signals.open_tx_like.emit(file_to_str(file_path))

    def on_currentChanged(self, node: SidebarNode[TT]):
        """On currentChanged."""
        self.set_title()
        self.rebuild_current_wallet_tab_menu()
        self.refresh_plugin_notification_bars()
        self.refresh_global_network_map()

        current_node = node or self.tab_wallets.currentNode()
        self._sync_recent_wallets_sidebar_visibility(
            bool(current_node and current_node.widget is self.welcome_screen)
        )

    def _sync_recent_wallets_sidebar_visibility(self, visible: bool) -> None:
        """Show the recent-wallets sidebar only beside the new-wallet welcome screen."""

        self.recent_wallets_sidebar.setVisible(visible)

    def _collect_plugin_notification_bars(self) -> list[NotificationBar]:
        """Gather plugin notification bars from all loaded wallets."""

        bars: list[NotificationBar] = []
        for qt_wallet in self.qt_wallets.values():
            plugin_manager = qt_wallet.plugin_manager
            if plugin_manager is None:
                continue
            for client in plugin_manager.clients:
                if client.enabled:
                    bars.extend(client.notification_bars)
        return bars

    def _existing_plugin_notification_bars(self) -> list[NotificationBar]:
        """Return plugin notification bars currently in the plugin container."""

        return list(
            self.plugin_notification_bars_container.findChildren(
                NotificationBar, options=Qt.FindChildOption.FindDirectChildrenOnly
            )
        )

    def refresh_plugin_notification_bars(self) -> None:
        """Update plugin notification bars shown in the main window."""

        insert_index = self.plugin_notification_bars_layout.count()

        old_plugin_notification_bars = self._existing_plugin_notification_bars()

        for offset, bar in enumerate(self._collect_plugin_notification_bars()):
            # if already present, leave it in place
            if bar in old_plugin_notification_bars:
                old_plugin_notification_bars.remove(bar)
                continue

            # add new ones after the existing static bars
            self.plugin_notification_bars_layout.insertWidget(insert_index + offset, bar)

        # remove bars no longer provided by any plugin
        while old_plugin_notification_bars:
            bar = old_plugin_notification_bars.pop()
            bar.setHidden(True)
            bar.setParent(None)
            try:
                self.plugin_notification_bars_layout.removeWidget(bar)
            except Exception:
                pass

    def _wallet_with_plugin_updates(self) -> QTWallet | None:
        for qt_wallet in self.qt_wallets.values():
            plugin_manager = qt_wallet.plugin_manager
            if plugin_manager and plugin_manager.has_plugin_updates():
                return qt_wallet
        return None

    def refresh_plugin_update_notification_bar(self) -> None:
        self.plugin_update_notification_bar.setVisible(self._wallet_with_plugin_updates() is not None)

    def show_plugin_updates(self) -> None:
        qt_wallet = self._wallet_with_plugin_updates()
        if qt_wallet and qt_wallet.plugin_manager:
            qt_wallet.plugin_manager.node.select()
            return
        self.plugin_update_notification_bar.hide()

    def set_title(self) -> None:
        """Set title."""
        title = APP_NAME
        if self.show_network:
            title += f" - {self.config.network.name}"
        if self.app_is_locked:
            title += f" - {self.tr('Locked')}"
        if qt_wallet := self.get_qt_wallet():
            title += f" - {qt_wallet.wallet.id}"
        self.setWindowTitle(title)

    def setupUi(self, config_present: bool) -> None:
        """SetupUi."""
        logger.debug("start setupUi")
        self.setWindowIcon(svg_tools.get_QIcon(LOGO_NAME))
        w, h = 900, 600
        self.setMinimumSize(w, h)

        # 1) Configure QSettings to use your app’s name/org
        self.qsettings = QSettings(
            str(self.config.window_properties_config_file.absolute()), QSettings.Format.IniFormat, self
        )

        # 2) Restore geometry (size+pos) if we saved it before
        if self.qsettings.contains("window/geometry"):
            self.restoreGeometry(self.qsettings.value("window/geometry"))
        if self.qsettings.contains("window/state"):
            self.restoreState(self.qsettings.value("window/state"))

        #####

        self.tab_wallets = SidebarTree[object](
            parent=self,
        )
        self.tab_wallets.nodeContextMenuRequested.connect(self.tab_wallets_show_context_menu)

        self.search_box = SearchWallets(
            wallet_functions=self.wallet_functions, parent=self.tab_wallets, search_box_on_bottom=True
        )
        self.sidebar_search_tree = SearchSidebarTree(
            sidebar_tree=self.tab_wallets, search_view=self.search_box, parent=self
        )
        self.sidebar_help_links = SidebarHelpLinks(self.sidebar_search_tree.bottom_controls_container)
        self.sidebar_search_tree.bottom_controls_layout.insertWidget(0, self.sidebar_help_links)
        self.sidebar_network_combobox = NetworkComboBox(
            network=self.config.network, parent=self.sidebar_search_tree.bottom_controls_container
        )
        self.sidebar_search_tree.bottom_controls_layout.addWidget(self.sidebar_network_combobox)
        self.sidebar_network_combobox.setVisible(self.show_network)

        self.tab_wallets.setObjectName(f"member of {self.__class__.__name__}")
        self.tab_wallets.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        # Connect signals to slots
        self.tab_wallets.closeClicked.connect(self.close_tab)
        self.tab_wallets.hideClicked.connect(self.hide_tab)
        self.tab_wallets.currentChanged.connect(self.on_currentChanged)
        self.signals.tab_history_backward.connect(self.tab_wallets.navigate_history_backward)
        self.signals.tab_history_forward.connect(self.tab_wallets.navigate_history_forward)

        # central_widget
        central_widget = QWidget(self)
        self._layout = QVBoxLayout(central_widget)
        self._layout.setSpacing(0)
        self._layout.setContentsMargins(0, 0, 0, 0)  # Left, Top, Right, Bottom margins

        self.main_notification_bars_container = QWidget(central_widget)
        self.main_notification_bars_layout = QVBoxLayout(self.main_notification_bars_container)
        self.main_notification_bars_layout.setSpacing(0)
        self.main_notification_bars_layout.setContentsMargins(0, 0, 0, 0)

        self.plugin_notification_bars_container = QWidget(central_widget)
        self.plugin_notification_bars_layout = QVBoxLayout(self.plugin_notification_bars_container)
        self.plugin_notification_bars_layout.setSpacing(0)
        self.plugin_notification_bars_layout.setContentsMargins(0, 0, 0, 0)
        # header bar about testnet coins
        self.notification_bar_testnet = NotificationBarRegtest(
            callback_open_network_setting=self.open_network_settings,
            network=self.config.network,
            signals_min=self.signals,
        )
        if self.config.network != bdk.Network.BITCOIN:
            self.main_notification_bars_layout.addWidget(self.notification_bar_testnet)

        self.notification_bar_cbf = NotificationBarCBF(
            callback_open_network_setting=self.open_network_settings,
            callback_enable_button=self.enable_cbf_and_shutdown,
            network_config=self.config.network_config,
            signals_min=self.signals,
        )
        if (
            (_dump_version := self.config._version_from_dump)
            and fast_version(_dump_version) < fast_version("0.3.8")
            and (self.config.network_config.server_type != BlockchainType.CompactBlockFilter)
        ):
            # only show this for migrating users.
            self.main_notification_bars_layout.addWidget(self.notification_bar_cbf)

        self.update_notification_bar = UpdateNotificationBar(
            signals_min=self.signals,
            loop_in_thread=self.loop_in_thread,
            proxies=(
                ProxyInfo.parse(self.config.network_config.proxy_url).get_requests_proxy_dict()
                if self.config.network_config.proxy_url
                else None
            ),
        )
        self.update_notification_bar.signal_restart_requested.connect(partial(self.restart, None))
        self.update_notification_bar.signal_close_requested.connect(self.close)
        self.update_notification_bar.check()
        self.main_notification_bars_layout.addWidget(self.update_notification_bar)

        self.plugin_update_notification_bar = NotificationBar(
            text=self.tr("Plugin updates are available."),
            optional_button_text=self.tr("Show Plugin updates"),
            callback_optional_button=self.show_plugin_updates,
            has_close_button=True,
            parent=self.main_notification_bars_container,
        )
        self.plugin_update_notification_bar.set_background_base_color(QColor("lightblue"))
        self.plugin_update_notification_bar.set_icon(PLUGINS_ICON_NAME)
        self.plugin_update_notification_bar.set_optional_button_icon("bi--arrow-clockwise-padded.svg")
        self.plugin_update_notification_bar.hide()
        self.main_notification_bars_layout.addWidget(self.plugin_update_notification_bar)

        self._layout.addWidget(self.main_notification_bars_container)
        self._layout.addWidget(self.plugin_notification_bars_container)

        self.content_row = QWidget(central_widget)
        self.content_row_layout = QHBoxLayout(self.content_row)
        self.content_row_layout.setContentsMargins(0, 0, 0, 0)
        self.content_row_layout.setSpacing(0)

        self.recent_wallets_sidebar = RecentlyOpenedWalletsGroup(
            signal_open_wallet=self.signals.open_wallet,
            signal_recently_open_wallet_changed=self.signal_recently_open_wallet_changed,
            wallet_dir=Path(self.config.wallet_dir),
            parent=self.content_row,
        )
        self.recent_wallets_sidebar.setFixedWidth(250)
        self.recent_wallets_sidebar.hide()

        self.content_row_layout.addWidget(self.sidebar_search_tree, stretch=1)
        self.content_row_layout.addWidget(self.recent_wallets_sidebar, stretch=0)
        self._layout.addWidget(self.content_row)
        self.setCentralWidget(central_widget)

        self.setMinimumWidth(800)
        self.setMinimumHeight(600)
        if self.config.is_maximized:
            self.showMaximized()

        self._init_tray()
        self.init_menubar()
        self.sidebar_help_links.consulting_clicked.connect(self.action_book_call.trigger)
        self.sidebar_help_links.community_clicked.connect(self.action_community.trigger)
        self.sidebar_help_links.donate_clicked.connect(self.menu_action_donate.trigger)
        self.set_title()
        logger.debug("done setupUi")

        self.refresh_plugin_notification_bars()

    def changeEvent(self, a0: QEvent | None) -> None:
        """Forward application palette changes to descendants that rely on changeEvent hooks."""
        super().changeEvent(a0)
        if is_theme_change_event(a0):
            central_widget = self.centralWidget()
            if central_widget is not None:
                propagate_theme_change_to_descendants(central_widget)

    def p2p_listening_on_block(self, block_hash: str):
        """P2p listening on block."""
        logger.info(f"Block hash {block_hash} received via the p2p network")

        # When using electrum & similar, we are trusting the server anyway,
        # such that we can trigger a syncing and trust that the server will
        # not forward us invalid transactions

        # for CBF the only source of transactions are Bitcoin core nodes,
        # and we hope they do not forward us invalid transactions.
        # Since we are selecting either a trusted initial, or a random Bitcoin node
        # one would need to compromise/sybill the node list in
        # the DNS seeds to be able to spam

        if self.config.network_config.server_type in [BlockchainType.CompactBlockFilter]:
            # case already handled by CBF Client
            pass
        elif widget := self.any_needs_frequent_flag():
            # the electrum server processing blocks is slower than the bitcoin nodes, such that I have to delay syncing
            logger.info(
                f"Trigger syncing because {widget} has frequent flag somewhere and {block_hash} received via the p2p network"
            )
            delayed_execution(self.sync_all, self, delay=ELECTRUM_SERVER_DELAY_BLOCK)
        elif widget := self.any_has_no_txs():
            # the electrum server processing blocks is slower than the bitcoin nodes, such that I have to delay syncing
            logger.info(
                f"Trigger syncing because {widget} has no txs and {block_hash} received via the p2p network"
            )
            delayed_execution(self.sync_all, self, delay=ELECTRUM_SERVER_DELAY_BLOCK)
        else:
            # trigger no needless syncing
            pass

    def _get_update_status(self) -> UpdateStatus:
        """Get update status for the About tab."""
        bar = self.update_notification_bar
        has_update = bar.is_update_available()
        return UpdateStatus(
            is_checked=bar.check_state == CheckState.checked,
            has_update=has_update,
            latest_version=bar.get_asset_tag(),
            manage_updates=bar.installation.managed,
            no_compatible_update=bar.is_new_version_available() and not has_update,
        )

    def any_has_no_txs(self) -> QWidget | None:
        """Any has no txs."""
        for root in self.tab_wallets.roots:
            if isinstance((_qt_wallet := root.data), QTWallet):
                if not _qt_wallet.wallet.sorted_delta_list_transactions():
                    return _qt_wallet
        return None

    def any_needs_frequent_flag(self) -> QWidget | None:
        """Any needs frequent flag."""
        for root in self.tab_wallets.roots:
            if isinstance((_tx_viewer := root.data), UITx_Viewer):
                if needs_frequent_flag(_tx_viewer.get_tx_status(_tx_viewer.chain_position)):
                    return _tx_viewer
            elif isinstance((_qt_wallet := root.data), QTWallet):
                if _qt_wallet.history_list.any_needs_frequent_flag():
                    return _qt_wallet
        return None

    def p2p_listening_on_tx(self, tx: bdk.Transaction):
        """P2p listening on tx."""
        logger.info(f"Received {short_tx_id(tx.compute_txid())} via the p2p network.")
        if not IS_PRODUCTION:
            print(transaction_table(tx, self.config.network))

        # When using electrum & similar, we are trusting the server anyway,
        # such that we can trigger a syncing and trust that the server will
        # not forward us invalid transactions

        # for CBF the only source of transactions are Bitcoin core nodes,
        # and we hope they do not forward us invalid transactions.
        # Since we are selecting either a trusted initial, or a random Bitcoin node
        # one would need to compromise/sybill the node list in
        # the DNS seeds to be able to spam

        if self.config.network_config.server_type in [BlockchainType.CompactBlockFilter]:
            self.apply_txs_to_wallets([tx], last_seen=int(datetime.now().timestamp()))
        else:
            # the electrum server is slower than the bitcoin nodes, such that I have to delay snycing
            delayed_execution(self.sync_all, self, delay=ELECTRUM_SERVER_DELAY_MEMPOOL_TX)

    def p2p_listening_update_lists(self, update_filter: UpdateFilter):
        """P2p listening update lists."""
        if not self.p2p_listener:
            return
        address_filter: set[str] = set()
        outpoint_filter: set[str] = set()
        for qt_wallet in self.qt_wallets.values():
            address_filter.update(qt_wallet.wallet.get_address_dict_with_peek().keys())
            outpoint_filter.update(qt_wallet.wallet.bdkwallet.list_unspent_outpoints(include_spent=False))
        self.p2p_listener.set_address_filter(address_filter=address_filter)
        self.p2p_listener.set_outpoint_filter(outpoint_filter=outpoint_filter)
        if not self._p2p_listener_signals_connected:
            self.signal_tracker.connect(
                self.p2p_listener.signal_current_peers_change, self.on_p2p_listener_current_peers_change
            )
            self.signal_tracker.connect(
                self.p2p_listener.signal_try_connecting_to, self.on_p2p_listener_try_connecting_to
            )
            self._p2p_listener_signals_connected = True

    def on_p2p_listener_try_connecting_to(self, connection_info: ConnectionInfo):
        """On p2p listener try connecting to."""
        tooltip = ""
        active_count = len(self.p2p_listener.active_connections) if self.p2p_listener else 0
        if self.p2p_listener:
            if connection_info.proxy_info:
                tooltip = self.tr("Try connecting to: {ip} via proxy {proxy}").format(
                    ip=connection_info.peer, proxy=connection_info.proxy_info.get_url()
                )
            else:
                tooltip = self.tr("Try connecting to: {ip}").format(ip=connection_info.peer)
        status_text = (
            self.tr("Trying to connect to bitcoin node...")
            if active_count == 0
            else self.tr("Connecting to additional peer (currently {count} active)").format(
                count=active_count
            )
        )
        status_labels: list[QLabel] = [
            self.settings.network_settings_ui.p2p_listener_status_label,
        ]
        for label in status_labels:
            label.setToolTip(tooltip)
            label.setText(status_text)

    def on_p2p_listener_current_peers_change(self, connections: list[ConnectionInfo]):
        """Update UI when the set of active p2p connections changes."""
        text = self.tr("Status: Disconnected")
        tooltip = ""

        if self.p2p_listener and connections:
            count = len(connections)
            text = (
                self.tr("Status: Connected")
                if count == 1
                else self.tr("Status: Connected to {count} peers").format(count=count)
            )
            lines = []
            for info in connections:
                if info.proxy_info:
                    lines.append(
                        self.tr("{ip} via proxy {proxy}").format(
                            ip=info.peer, proxy=info.proxy_info.get_url()
                        )
                    )
                else:
                    lines.append(str(info.peer))
            tooltip = "\n".join(lines)

        status_labels: list[QLabel] = [
            self.settings.network_settings_ui.p2p_listener_status_label,
        ]
        for label in status_labels:
            label.setText(text)
            label.setToolTip(tooltip)

        self.update_all_history_initial_sync_widgets()

    def update_all_history_initial_sync_widgets(self):
        for qt_wallet in self.qt_wallets.values():
            qt_wallet.update_history_initial_sync_widgets(
                total_discovered_peers=self.p2p_listener.peer_discovery.total_discovered_peers
                if self.p2p_listener
                else None,
                p2p_connections=self.p2p_listener.get_current_peers() if self.p2p_listener else None,
                p2p_tx_rates=self.p2p_listener.tx_rates if self.p2p_listener else None,
            )
        self.refresh_global_network_map()

    def on_signal_close_tabs_with_txids(self, items: list[str]):
        """On signal close tabs with txids."""
        for item in items:
            for root in list(self.tab_wallets.roots):
                if isinstance(root.data, UITx_Viewer):
                    if root.data.txid() == item:
                        self.close_tab(root)

    def enable_cbf_and_shutdown(self):
        # remove this method after most have migrated to the Version 1.6
        self.config.network_configs.enable_compact_block_filters_where_supported()
        self.restart(new_startup_network=self.config.network)

    def init_p2p_listening(self):
        """Init p2p listening."""
        self.p2p_listener: P2pListener | None = None
        self._p2p_listener_signals_connected = False
        self.signal_tracker.disconnect_all()
        if self.config.network_config.p2p_listener_type == P2pListenerType.deactive:
            return
        configured_peers = self.config.network_config.get_configured_peers()
        discovered_peers = Peers(self.config.network_config.discovered_peers)
        known_peers = set(discovered_peers)
        for peer in configured_peers:
            if peer not in known_peers:
                known_peers.add(peer)
                discovered_peers.append(peer)
        only_configured_peers = (
            self.config.network_config.peer_selection_mode == PeerSelectionMode.only_configured
        )
        self.p2p_listener = P2pListener(
            network=self.config.network,
            discovered_peers=discovered_peers,
            loop_in_thread=self.loop_in_thread,
            autodiscover_additional_peers=not only_configured_peers,
            allowed_peers=configured_peers if only_configured_peers else None,
            max_parallel_peers=self.config.network_config.p2p_listener_parallel_connections,
        )
        self.p2p_listener.signal_relevant_tx.connect(self.p2p_listening_on_tx)
        self.p2p_listener.signal_block.connect(self.p2p_listening_on_block)
        self.p2p_listener.signal_peer_tx_rate_change.connect(self.on_p2p_tx_rate_change)
        self.p2p_listener.start(
            preferred_peers=configured_peers if configured_peers else None,
            proxy_info=(
                ProxyInfo.parse(self.config.network_config.proxy_url)
                if self.config.network_config.proxy_url
                else None
            ),
        )
        self.signals.any_wallet_updated.connect(self.p2p_listening_update_lists)
        self.settings.network_settings_ui.p2p_listener_refresh_button.clicked.connect(
            self.on_p2p_listener_refresh_button
        )
        self.p2p_listening_update_lists(UpdateFilter())

    def on_p2p_tx_rate_change(self, _peer: Peer, _rate: float) -> None:
        """Refresh network maps when a peer's transaction rate changes."""
        self.update_all_history_initial_sync_widgets()

    def on_p2p_listener_refresh_button(self):
        """On p2p listener refresh button."""
        if self.p2p_listener:
            self.p2p_listener.signal_break_current_connection.emit()

    def tab_wallets_show_context_menu(self, node: SidebarNode[object], position: QPoint) -> None:
        """Tab wallets show context menu."""
        menu = Menu()
        self.action_close_tab = menu.add_action(self.tr("Close Tab"), slot=partial(self.close_tab, node))
        self.action_close_tab.setShortcut(self.key_sequence_close_tab)
        self.action_close_all_tx_tabs = menu.add_action(
            self.tr("Close all transactions"), slot=self.on_close_all_tx_tabs
        )

        if isinstance((qt_wallet := node.data), QTWallet):
            menu.addSeparator()
            self.context_menu_action_sync_wallet = menu.add_action(
                self.tr("Sync"),
                slot=qt_wallet.sync,
                icon=svg_tools.get_QIcon("bi--arrow-clockwise-padded.svg"),
            )
            self.action_reveal_file_explorer = menu.add_action(
                self.tr("Reveal in file explorer"),
                slot=partial(self.reveal_wallet_in_file_explorer, qt_wallet),
            )
            self.action_reveal_file_explorer.setShortcut(self.key_sequence_reveral_wallet_in_file_explorer)

            menu.addSeparator()
            self.context_menu_action_rename_wallet = menu.add_action(
                self.menu_action_rename_wallet.text(),
                slot=partial(self.change_wallet_id, qt_wallet),
                icon=self.menu_action_rename_wallet.icon(),
            )
            self.context_menu_action_rename_wallet = menu.add_action(
                self.menu_action_change_password.text(),
                slot=partial(self.change_wallet_password, qt_wallet),
                icon=self.menu_action_change_password.icon(),
            )

            menu.addSeparator()
            self.context_menu_action_toggle_tutorial = menu.add_action(
                self.tr("&Show/Hide Wizard"),
                slot=partial(self.toggle_tutorial, qt_wallet),
            )

        menu.exec(position)

    def reveal_wallet_in_file_explorer(self, qt_wallet: QTWallet | None):
        """Reveal wallet in file explorer."""
        qt_wallet = qt_wallet if qt_wallet else self.get_qt_wallet()
        if qt_wallet:
            show_file_in_explorer(filename=Path(qt_wallet.file_path))

    def on_close_all_tx_tabs(self) -> None:
        """On close all tx tabs."""
        self.close_all_tabs_of_type(cls=UITx_Viewer)

    def close_all_tabs_of_type(self, cls) -> None:
        """Close all tabs of type."""
        for root in reversed(self.tab_wallets.roots):
            if isinstance(root.data, cls):
                self.close_tab(root)

    def log_color_palette(self) -> None:
        """Log color palette."""
        pal = self.palette()
        d = {}
        for role in QPalette.ColorRole:
            d[f"{role}"] = f"{pal.color(role).name()}"
        logger.debug(f"QColors QPalette {d}")

    def init_menubar(self) -> None:
        """Init menubar."""
        self.menubar = MenuBar()

        # menu wallet
        self.menu_wallet = self.menubar.add_menu("")
        self.menu_action_new_wallet = self.menu_wallet.add_action("", self.new_wallet)
        self.menu_action_new_wallet.setShortcut(QKeySequence("CTRL+N"))
        self.menu_action_new_wallet.setIcon(
            (self.style() or QStyle()).standardIcon(QStyle.StandardPixmap.SP_FileDialogNewFolder)
        )

        self.menu_action_open_wallet = self.menu_wallet.add_action("", self.open_wallets)
        self.menu_action_open_wallet.setShortcut(QKeySequence("CTRL+O"))
        self.menu_action_open_wallet.setIcon(
            (self.style() or QStyle()).standardIcon(QStyle.StandardPixmap.SP_DirOpenIcon)
        )

        self.menu_wallet_recent = self.menu_wallet.add_menu("")

        self.menu_load_transaction = self.menu_wallet.add_menu("")
        self.menu_action_open_tx_file = self.menu_load_transaction.add_action(
            "",
            self.open_tx_file,
            icon=(self.style() or QStyle()).standardIcon(QStyle.StandardPixmap.SP_DirOpenIcon),
        )
        self.menu_action_open_tx_from_str = self.menu_load_transaction.add_action(
            "",
            self.dialog_open_tx_from_str,
            icon=(self.style() or QStyle()).standardIcon(QStyle.StandardPixmap.SP_FileIcon),
        )
        self.menu_action_open_tx_from_str.setShortcut(QKeySequence("CTRL+L"))

        self.menu_action_load_tx_from_qr = self.menu_load_transaction.add_action(
            "", self.load_tx_like_from_qr, icon=svg_tools.get_QIcon(KeyStoreImporterTypes.qr.icon_filename)
        )

        self.menu_action_save_current_wallet = self.menu_wallet.add_action("", self.save_qt_wallet)
        self.menu_action_save_current_wallet.setShortcut(QKeySequence("CTRL+S"))
        self.menu_action_save_current_wallet.setIcon(svg_tools.get_QIcon("bi--download-padded.svg"))

        # export wallet
        self.menu_wallet_export = self.menu_wallet.add_menu("")
        self.menu_action_export_pdf = self.menu_wallet_export.add_action(
            "", self.export_wallet_pdf, icon=svg_tools.get_QIcon("bi--filetype-pdf-padded.svg")
        )
        self.menu_action_export_inheritance_overview = self.menu_wallet_export.add_action(
            "", self.open_inheritance_overview, icon=svg_tools.get_QIcon("bi--filetype-pdf-padded.svg")
        )
        self.menu_action_export_balance_statement = self.menu_wallet_export.add_action(
            "", self.export_balance_statement, icon=svg_tools.get_QIcon("bi--filetype-pdf-padded.svg")
        )
        self.menu_action_export_descriptor = self.menu_wallet_export.add_action(
            "", self.show_descriptor_export_window
        )
        self.menu_action_register_multisig = self.menu_wallet_export.add_action(
            "", self.show_register_multisig
        )

        self.menu_action_print_overview = self.menu_wallet.add_action(
            "", self.print_current_view, icon=svg_tools.get_QIcon("bi--filetype-pdf-padded.svg")
        )
        self.menu_action_print_overview.setShortcut(QKeySequence("CTRL+P"))

        self.menu_action_close_wallet = self.menu_wallet.add_action("", self.close_current_tab)
        self.key_sequence_close_tab = "Ctrl+W"
        self.menu_action_close_wallet.setShortcut(QKeySequence(self.key_sequence_close_tab))

        self.menu_wallet.addSeparator()
        self.menu_action_quit = self.menu_wallet.add_action("", self.quit_application)
        self.menu_action_quit.setShortcut(QKeySequence.StandardKey.Quit)

        # menu edit
        self.menu_edit = self.menubar.add_menu("")
        self.tab_history_back_shortcut = QKeySequence("Alt+Left")
        self.tab_history_forward_shortcut = QKeySequence("Alt+Right")

        self.menu_action_settings_ui = self.menu_edit.add_action(
            "",
            self.open_settings_ui,
            icon=svg_tools.get_QIcon("bi--three-dots-vertical-padded.svg"),
        )
        self.menu_action_settings_ui.setShortcut(QKeySequence("CTRL+,"))

        self.menu_action_settings_network = self.menu_edit.add_action(
            "",
            self.open_network_settings,
            icon=svg_tools.get_QIcon("bi--three-dots-vertical-padded.svg"),
        )
        self.menu_action_settings_network.setShortcut(QKeySequence("CTRL+."))

        self.menu_edit.addSeparator()

        # change wallet
        self.menu_action_rename_wallet = self.menu_edit.add_action("", self.change_wallet_id)
        self.menu_action_rename_wallet.setIcon(svg_tools.get_QIcon("bi--input-cursor-text-padded.svg"))
        self.menu_action_change_password = self.menu_edit.add_action("", self.change_wallet_password)
        self.menu_action_change_password.setIcon(svg_tools.get_QIcon("ic--outline-password-padded.svg"))

        self.menu_action_category_manager = self.menu_edit.add_action(
            "",
            self.open_category_manager,
            icon=svg_tools.get_QIcon("categories-padded.svg"),
        )

        self.menu_edit.addSeparator()
        self.menu_action_search = self.menu_edit.add_action("", self.focus_search_box)
        self.menu_action_search.setShortcut(QKeySequence("CTRL+F"))
        self.menu_action_search.setIcon(svg_tools.get_QIcon("bi--search-padded.svg"))

        self.menu_action_search_next = self.menu_edit.add_action(
            "", self.search_box.shortcut_next.activated.emit
        )
        self.menu_action_search_next.setIcon(svg_tools.get_QIcon("bi--search-padded.svg"))

        self.menu_action_search_previous = self.menu_edit.add_action(
            "", self.search_box.shortcut_next.activated.emit
        )
        self.menu_action_search_previous.setIcon(svg_tools.get_QIcon("bi--search-padded.svg"))

        # menu view
        self.menu_view = self.menubar.add_menu("")

        self.menu_action_tab_history_backward = self.menu_view.add_action(
            "",
            self.signals.tab_history_backward.emit,
            icon=svg_tools.get_QIcon("bi--arrow-left-short-padded.svg"),
        )
        self.menu_action_tab_history_backward.setShortcut(self.tab_history_back_shortcut)

        self.menu_action_tab_history_forward = self.menu_view.add_action(
            "",
            self.signals.tab_history_forward.emit,
            icon=svg_tools.get_QIcon("bi--arrow-right-short-padded.svg"),
        )
        self.menu_action_tab_history_forward.setShortcut(self.tab_history_forward_shortcut)

        self.menu_view.addSeparator()

        self.menu_action_current_wallet = self.menu_view.add_action(
            "",
            partial(self.select_wallet_tab, title=None),
        )
        self.menu_action_current_wallet.setShortcut(QKeySequence("CTRL+0"))

        self.menu_current_wallet_tabs = Menu(parent=self.menu_view)
        self.menu_action_current_wallet.setMenu(self.menu_current_wallet_tabs)
        self.wallet_tab_shortcut_actions: list[QAction] = []

        self.menu_action_next_tab = self.menu_view.add_action(
            "",
            partial(self.select_relative_tab, delta=1),
            icon=svg_tools.get_QIcon("bi--arrow-down-short-padded.svg"),
        )
        self.menu_action_next_tab.setShortcut(QKeySequence("CTRL+D"))

        self.menu_action_previous_tab = self.menu_view.add_action(
            "",
            partial(self.select_relative_tab, delta=-1),
            icon=svg_tools.get_QIcon("bi--arrow-up-short-padded.svg"),
        )
        self.menu_action_previous_tab.setShortcut(QKeySequence("CTRL+SHIFT+D"))

        self.menu_view.addSeparator()

        self.menu_action_toggle_app_lock = self.menu_view.add_action(
            "",
            self.toggle_app_lock,
            icon=svg_tools.get_QIcon("ic--outline-password-padded.svg"),
        )
        self.menu_action_toggle_app_lock.setShortcut(QKeySequence("CTRL+SHIFT+L"))

        self.menu_action_minimize_to_tray = self.menu_view.add_action(
            "",
            self.tray_controller.minimize_to_tray_from_menu,
        )
        self.menu_action_minimize_to_tray.setShortcut(QKeySequence("CTRL+H"))
        self.menu_action_toggle_fullscreen = self.menu_view.add_action(
            "",
            self.toggle_fullscreen,
        )
        self.menu_action_toggle_fullscreen.setShortcut(QKeySequence("F11"))

        # menu tools
        self.menu_tools = self.menubar.add_menu("")

        self.menu_action_open_qr_scanner = self.menu_tools.add_action(
            "",
            self.dialog_open_qr_scanner,
            icon=svg_tools.get_QIcon(KeyStoreImporterTypes.qr.icon_filename),
        )
        self.menu_action_open_qr_scanner.setShortcut(QKeySequence("CTRL+Y"))
        self.menu_action_message_signatures = self.menu_tools.add_action(
            "",
            self.show_message_signatures,
            icon=svg_tools.get_QIcon("material-symbols--signature-padded.svg"),
        )
        self.menu_action_open_hwi_manager = self.menu_tools.add_action(
            "",
            self.show_usb_gui,
            icon=svg_tools.get_QIcon(KeyStoreImporterTypes.hwi.icon_filename),
        )
        self.menu_action_open_hwi_manager.setShortcut(QKeySequence("CTRL+M"))
        self.menu_action_open_plugins = self.menu_tools.add_action(
            "",
            self.select_plugins_tab,
        )
        self.menu_action_open_network_map = self.menu_tools.add_action(
            "",
            self.open_network_map,
            icon=svg_tools.get_QIcon("bi--map.svg"),
        )

        self.menu_action_check_update = self.menu_tools.add_action(
            "",
            self.update_notification_bar.check_and_make_visible,
            icon=svg_tools.get_QIcon("bi--arrow-clockwise-padded.svg"),
        )
        self.menu_action_check_update.setShortcut(QKeySequence("CTRL+U"))

        # menu help
        self.menu_help = self.menubar.add_menu("")

        self.menu_action_about = self.menu_help.add_action("", self.open_about_tab)
        self.menu_action_about.setShortcut(QKeySequence("CTRL+?"))
        self.menu_action_donate = self.menu_help.add_action("", self.show_donate_dialog)

        self.action_knowledge_website = self.menu_help.add_action("", partial(open_homepage, "knowledge/"))
        self.action_knowledge_website.setShortcut(QKeySequence("F1"))
        self.menu_show_logs = self.menu_help.add_action("", self.menu_action_show_log)

        self.menu_feedback = self.menu_help.add_menu("")
        self.action_community = self.menu_feedback.add_action(
            "",
            partial(
                webopen,
                "https://signal.group/#CjQKIDPsmxN0ganTjU0_lvTxQHfz4-9MiQMbDY6B5wBb4nOHEhAHMbP9FlVtGIgwbbb4caem",
            ),
        )
        self.action_mail_feedback = self.menu_feedback.add_action("", mail_feedback)
        self.action_open_issue_github = self.menu_feedback.add_action(
            "", partial(webopen, "https://github.com/andreasgriffin/bitcoin-safe/issues/new")
        )

        self.menu_contact = self.menu_help.add_menu("")
        self.action_book_call = self.menu_contact.add_action("", partial(open_homepage, "consulting/"))
        self.action_help_contact_email = self.menu_contact.add_action(
            "",
            mail_help_contact,
        )
        self.action_contact_via_nostr = self.menu_contact.add_action(
            "",
            partial(
                webopen,
                "https://yakihonne.com/profile/nprofile1qqsyz7tjgwuarktk88qvlnkzue3ja52c3e64s7pcdwj52egphdfll0cq9934g",
            ),
        )

        self.action_contact_via_X = self.menu_contact.add_action(
            "",
            partial(
                webopen,
                "https://x.com/BitcoinSafeOrg",
            ),
        )

        # assigning menu bar
        self.setMenuBar(self.menubar)

        # other shortcuts (not in menu)

        self.key_sequence_reveral_wallet_in_file_explorer: str = "Ctrl+Alt+R"
        self.shortcut_reveral_wallet_in_file_explorer = QShortcut(
            self.key_sequence_reveral_wallet_in_file_explorer, self
        )
        self.shortcut_reveral_wallet_in_file_explorer.activated.connect(
            partial(self.reveal_wallet_in_file_explorer, None)
        )

    def show_usb_gui(self):
        """Show usb gui."""
        proxy_url = self.config.network_config.proxy_url
        self.hwi_tool_gui.set_proxy_info(ProxyInfo.parse(proxy_url) if proxy_url else None)
        center_on_screen(self.hwi_tool_gui)
        self.hwi_tool_gui.show()
        self.hwi_tool_gui.raise_()

    def show_message_signatures(self):
        """Open the combined message signing and verification tool."""

        dialog = QDialog(self)
        dialog.setWindowTitle(self.tr("Message Signatures"))
        dialog.setWindowIcon(svg_tools.get_QIcon(LOGO_NAME))
        dialog.setMinimumWidth(520)

        layout = QVBoxLayout(dialog)
        widget = SignAndVerifyMessage(
            network=self.config.network,
            signals_min=self.signals,
            close_all_video_widgets=self.signals.close_all_video_widgets,
            loop_in_thread=self.loop_in_thread,
            wallet_functions=self.wallet_functions,
            parent=dialog,
        )
        layout.addWidget(widget)

        dialog.setLayout(layout)
        center_on_screen(dialog)
        dialog.show()
        dialog.raise_()

    def on_signed_message_created(self, signed_message: str) -> None:
        """Display and copy a newly signed message."""

        do_copy(signed_message, title=self.tr("Signed Message"))
        show_textedit_message(text=signed_message, label_description="", title=self.tr("Signed Message"))

    def open_category_manager(self):
        """Open category manager."""
        if not (qt_wallet := self.get_qt_wallet(if_none_serve_last_active=True)):
            return
        qt_wallet.category_manager.show()
        qt_wallet.category_manager.raise_()

    def menu_action_show_log(self):
        """Menu action show log."""
        xdg_open_file(get_log_file(), is_text_file=True)

    def quit_application(self) -> None:
        """Quit the application and terminate all processes."""
        self.close()
        QCoreApplication.quit()

    def show_donate_dialog(self) -> None:
        d = DonateDialog(
            fx=self.fx,
            loop_in_thread=self.loop_in_thread,
            signal_currency_changed=self.signals.currency_switch,
            signal_language_switch=self.signals.language_switch,
            on_about_to_close=self.signal_remove_attached_widget,
        )

        self._register_attached_widget(d)
        d.aboutToClose.connect(self.signal_remove_attached_widget)
        d.show()
        d.raise_()
        center_on_screen(d)

    def close_current_tab(self):
        """Close current tab."""
        current_node = self.tab_wallets.currentNode()
        if not current_node:
            return

        if current_node.closable:
            self.close_tab(current_node)
            return

        if current_node.hidable:
            current_node.hideClicked.emit(current_node)
            return

        if qt_wallet := self.get_qt_wallet(if_none_serve_last_active=False):
            self._remove_qt_wallet(qt_wallet)
            return

    def showEvent(self, a0: QShowEvent | None) -> None:
        """ShowEvent."""
        super().showEvent(a0)
        logger.info("mainwindow showevent")  # do not remove, since it is used for flatpakt startup smoke test
        # self.updateUI()

    def updateUI(self) -> None:
        # menu
        """UpdateUI."""
        self.menu_wallet.setTitle(self.tr("&File"))
        self.menu_action_new_wallet.setText(self.tr("&New Wallet"))
        self.menu_action_open_wallet.setText(self.tr("&Open Wallet"))
        self.menu_wallet_recent.setTitle(self.tr("Open &Recent"))
        self.menu_action_save_current_wallet.setText(self.tr("&Save"))
        self.menu_action_search.setText(self.tr("&Search"))
        self.menu_action_search_next.setText(
            self.tr("Search &next\t{shortcut}").format(
                shortcut=self.search_box.shortcut_next.key().toString()
            )
        )
        self.menu_action_search_previous.setText(
            self.tr("Search &previous\t{shortcut}").format(
                shortcut=self.search_box.shortcut_prev.key().toString()
            )
        )
        self.menu_edit.setTitle(self.tr("&Edit"))
        self.menu_view.setTitle(self.tr("&View"))
        self.menu_action_tab_history_backward.setText(
            self.tr("Tab history: &Backward\t{shortcut}").format(
                shortcut=self.tab_history_back_shortcut.toString()
            )
        )
        self.menu_action_tab_history_forward.setText(
            self.tr("Tab history: &Forward\t{shortcut}").format(
                shortcut=self.tab_history_forward_shortcut.toString()
            )
        )
        self.menu_wallet_export.setTitle(self.tr("&Export"))
        self.menu_action_rename_wallet.setText(self.tr("&Wallet name"))
        self.menu_action_change_password.setText(self.tr("&Wallet password"))
        self.menu_action_export_pdf.setText(self.tr("&PDF Wallet"))
        self.menu_action_export_inheritance_overview.setText(self.tr("Inheritance overview"))
        self.menu_action_export_balance_statement.setText(self.tr("Balance statement"))
        self.menu_action_print_overview.setText(self.tr("Print overview"))
        self.menu_action_close_wallet.setText(self.tr("&Close"))
        self.menu_action_export_descriptor.setText(self.tr("&Descriptor for hardware signers"))
        self.menu_action_register_multisig.setText(self.tr("&Register Multisig with hardware signers"))
        self.menu_tools.setTitle(self.tr("&Tools"))
        self.menu_action_open_hwi_manager.setText(self.tr("&USB Signer Tools"))
        self.menu_action_open_plugins.setText(self.tr("&Plugins"))
        self.menu_action_open_network_map.setText(self.tr("&Network Map"))
        self.update_app_lock_action_text()
        self.menu_action_minimize_to_tray.setText(self.tr("&Minimize to tray"))
        self.update_fullscreen_action_text()
        self.menu_load_transaction.setTitle(self.tr("&Load Transaction or PSBT"))
        self.menu_action_open_tx_file.setText(self.tr("From &file"))
        self.menu_action_open_qr_scanner.setText(self.tr("QR &Scanner"))
        self.menu_action_message_signatures.setText(self.tr("&Message Signatures"))
        self.menu_action_open_tx_from_str.setText(self.tr("From &text"))
        self.menu_action_load_tx_from_qr.setText(self.tr("From &QR Code"))
        self.menu_action_settings_ui.setText(self.tr("&Settings"))
        self.menu_action_settings_network.setText(self.tr("&Network"))
        self.menu_action_category_manager.setText(self.tr("&Manage Categories"))
        self.menu_action_current_wallet.setText(self.tr("&Current Wallet"))
        self.rebuild_current_wallet_tab_menu()
        self.menu_action_next_tab.setText(self.tr("&Next Wallet/Tab"))
        self.menu_action_previous_tab.setText(self.tr("&Previous Wallet/Tab"))
        self.menu_action_check_update.setText(self.tr("&Check for update"))
        self.menu_show_logs.setText(self.tr("&Show Logs"))
        self.menu_action_quit.setText(self.tr("Quit"))

        self.menu_feedback.setTitle(self.tr("&Feedback"))
        self.menu_contact.setTitle(self.tr("&Contact"))
        self.action_community.setText(self.tr("&Signal community"))
        self.action_book_call.setText(self.tr("&Book a call"))
        self.action_help_contact_email.setText(self.tr("&Send Email"))
        self.action_contact_via_nostr.setText(self.tr("&Nostr DM"))
        self.action_contact_via_X.setText(self.tr("&X/Twitter DM"))
        self.action_open_issue_github.setText(self.tr("&Open issue in github"))
        self.action_mail_feedback.setText(self.tr("&Send via Email"))

        self.menu_help.setTitle(self.tr("&Help"))
        self.action_knowledge_website.setText(self.tr("&Documentation"))
        self.menu_action_about.setText(self.tr("&About"))

        self.menu_action_donate.setText(self.tr("&Donate"))

        self.notification_bar_testnet.updateUi()
        self.update_notification_bar.updateUi()
        self.notification_bar_cbf.updateUi()
        self.plugin_update_notification_bar.updateUi()

        self.search_box.updateUi()
        self.sidebar_help_links.updateUi()

    def focus_search_box(self):
        """Focus search box."""
        self.search_box.search_field.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def on_app_lock_password_changed(self) -> None:
        if not self.config.has_app_lock_password() and self.app_is_locked:
            self._set_app_locked(False)
        self.update_app_lock_action_text()

    def on_app_lock_state_changed(self, locked: bool) -> None:
        self.tray_controller.set_locked(locked)
        self.update_app_lock_action_text()
        self.set_title()

    def verify_app_lock_password(self, password: str) -> bool:
        return self.config.verify_app_lock_password(password)

    def lock_application(self) -> None:
        if not self.config.has_app_lock_password():
            Message(
                self.tr("Set an app lock password first in Settings -> General."),
                type=MessageType.Warning,
                parent=self,
            )
            return
        self._set_app_locked(True)
        self.tray_controller.minimize_to_tray_from_menu()

    def toggle_app_lock(self) -> None:
        if self.app_is_locked:
            self._ask_for_unlock()
            return
        self.lock_application()

    def toggle_fullscreen(self) -> None:
        """Toggle between full screen and the previous window state."""

        if self.isFullScreen():
            self.showNormal()
            if self._was_maximized_before_fullscreen:
                self.showMaximized()
        else:
            self._was_maximized_before_fullscreen = self.isMaximized()
            self.showFullScreen()

    def rebuild_current_wallet_tab_menu(self) -> None:
        """Rebuild the Current Wallet submenu from the active wallet's tabs."""
        self.menu_current_wallet_tabs.clear()
        self.wallet_tab_shortcut_actions = []
        self.menu_action_open_plugins.setVisible(bool(self.qt_wallets))

        if not (qt_wallet := self.get_qt_wallet(if_none_serve_last_active=True)):
            return

        if plugins_node := qt_wallet.get_plugins_node():
            plugin_node_icon = plugins_node.icon
            if plugin_node_icon:
                self.menu_action_open_plugins.setIcon(
                    svg_tools.get_QIcon(str(plugin_node_icon))
                    if isinstance(plugin_node_icon, (str, Path))
                    else plugin_node_icon
                )

        tab_nodes = [node for node in qt_wallet.tabs.child_nodes if node.widget and not node.isHidden()]

        for idx, node in enumerate(tab_nodes, start=1):
            action = self.menu_current_wallet_tabs.add_action(
                node.title,
                partial(self.select_wallet_tab, title=node.title),
            )
            action.setShortcut(QKeySequence(f"CTRL+{idx}"))
            self.wallet_tab_shortcut_actions.append(action)

    def select_wallet_tab(self, title: str | None) -> None:
        """Select a tab for the currently active wallet."""

        if not (qt_wallet := self.get_qt_wallet(if_none_serve_last_active=True)):
            return

        if title is None:
            qt_wallet.hist_node.select()
            return

        qt_wallet.tabs.set_current_tab_by_text(title)

    def select_plugins_tab(self) -> None:
        """Select the plugins tab for the currently active wallet."""

        if not (qt_wallet := self.get_qt_wallet(if_none_serve_last_active=True)):
            return
        if plugins_node := qt_wallet.get_plugins_node():
            plugins_node.select()

    def refresh_global_network_map(self, *_args: object) -> None:
        widget = self.global_network_map_widget
        if not widget:
            return

        widget.set_network_config()
        cbf_peer_hosts: list[str] = []
        wallet_progress: dict[str, tuple[str, ProgressInfo]] = {}

        p2p_connections = []
        nodes = set()
        tx_rates = None
        if self.p2p_listener:
            p2p_connections = [connection.peer for connection in self.p2p_listener.get_current_peers()]
            nodes = self.p2p_listener.peer_discovery.total_discovered_peers
            tx_rates = self.p2p_listener.tx_rates

        for qt_wallet in self.qt_wallets.values():
            client = qt_wallet.wallet.client
            if not client:
                continue
            if qt_wallet.config.network_config.server_type != BlockchainType.CompactBlockFilter:
                continue
            wallet_cbf_peer_hosts = client.get_connected_cbf_peer_hosts()
            cbf_peer_hosts.extend(wallet_cbf_peer_hosts)
            if client.sync_status not in [SyncStatus.syncing, SyncStatus.unknown]:
                continue
            wallet_progress[qt_wallet.wallet.id] = (qt_wallet.wallet.id, client.progress_info)

        widget.set_wallet_progresses(wallet_progress)
        widget.set_peer_data(
            p2p_connections=p2p_connections,
            nodes=nodes,
            cbf_peer_hosts=list(dict.fromkeys(cbf_peer_hosts)),
            cbf_peer_count=len(cbf_peer_hosts),
            tx_rates=tx_rates,
        )

    def open_network_map(self) -> None:
        if self.global_network_map_widget:
            existing_node = self.tab_wallets.root.findNodeByWidget(self.global_network_map_widget)
            if existing_node:
                existing_node.show()
                existing_node.select()
                self.refresh_global_network_map()
                return

        self.global_network_map_widget = NetworkMapWidget(
            config=self.config,
            mode=NetworkMapWidgetMode.tools_tab,
            loop_in_thread=self.loop_in_thread,
            parent=self.tab_wallets,
        )
        self.global_network_map_node = SidebarNode[object](
            widget=self.global_network_map_widget,
            data=self.global_network_map_widget,
            icon="bi--map.svg",
            title=self.tr("Network Map"),
            hidable=True,
            closable=False,
            parent=self.tab_wallets,
        )
        self.signal_tracker.connect(
            self.global_network_map_widget.signal_request_open_network_settings,
            self.open_network_settings,
        )
        self.tab_wallets.root.addChildNode(self.global_network_map_node)
        self.refresh_global_network_map()

    def select_relative_tab(self, delta: int) -> None:
        """Select the next or previous *top-level* tab."""

        roots = self.tab_wallets.roots
        if not roots:
            return

        current = self.tab_wallets.currentNode()
        top_level = current

        # Climb to the immediate child of the hidden master root
        while top_level and top_level.parent_node and top_level.parent_node.parent_node:
            top_level = top_level.parent_node

        try:
            current_idx = roots.index(top_level) if top_level else -1
        except ValueError:
            current_idx = -1

        if current_idx < 0:
            roots[0].select()
            return

        new_idx = (current_idx + delta) % len(roots)
        roots[new_idx].select()

    def update_fullscreen_action_text(self) -> None:
        """Update the label for the full screen menu action."""

        if hasattr(self, "menu_action_toggle_fullscreen"):
            self.menu_action_toggle_fullscreen.setText(
                self.tr("&Exit Full Screen") if self.isFullScreen() else self.tr("&Full Screen")
            )

    def update_app_lock_action_text(self) -> None:
        if self.app_is_locked:
            self.menu_action_toggle_app_lock.setText(self.tr("&Unlock app"))
            return
        self.menu_action_toggle_app_lock.setText(self.tr("&Lock and minimize to tray"))

    def populate_recent_wallets_menu(self, recently_open_wallets: Iterable[str]) -> None:
        """Populate recent wallets menu."""
        self.menu_wallet_recent.clear()

        for filepath in reversed(list(recently_open_wallets)):
            if not Path(filepath).exists():
                continue
            action = partial(self.signals.open_file_path.emit, filepath)
            self.menu_wallet_recent.add_action(os.path.basename(filepath), action)

    def change_wallet_id(self, qt_wallet: QTWallet | None = None) -> str | None:
        """Change wallet id."""
        qt_wallet = qt_wallet if qt_wallet else self.get_qt_wallet()
        if not qt_wallet:
            Message(self.tr("Please select the wallet"), parent=self)
            return None

        old_id = qt_wallet.wallet.id

        # ask for wallet name
        dialog = WalletIdDialog(Path(self.config.wallet_dir), parent=self, prefilled=old_id)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            new_wallet_id = dialog.wallet_id
            logger.info(f"new wallet name: {new_wallet_id}")
        else:
            return None

        new_file_path = qt_wallet.change_wallet_id(new_wallet_id)
        if not new_file_path:
            logger.warning("Failed change_wallet_id")
            return None

        self.save_qt_wallet(qt_wallet)
        logger.info(f"Moved wallet to {qt_wallet.file_path}")
        self.set_title()
        return new_wallet_id

    def change_wallet_password(self, qt_wallet: QTWallet | None = None) -> None:
        """Change wallet password."""
        qt_wallet = qt_wallet if qt_wallet else self.get_qt_wallet()
        if not qt_wallet:
            Message(self.tr("Please select the wallet"), parent=self)
            return

        qt_wallet.change_password()

    def on_broadcast_request(self, request: BroadcastRequest) -> None:
        """Submit a transaction broadcast using current wallet and P2P routes."""
        routes = unique_wallet_routes(
            (qt_wallet.wallet.id, qt_wallet.wallet.client) for qt_wallet in self.qt_wallets.values()
        )
        self.broadcast_coordinator.submit(request, routes, self.p2p_listener)

    def on_broadcast_complete(self, completion: BroadcastCompletion) -> None:
        """Schedule wallet sync after a successful route write."""
        if completion.outcome is not BroadcastOutcome.success:
            return
        # due to fulcrum delay,
        # syncing immediately after broadcast will not see the new tx.
        # So I have to wait until it is taken into the electrum server index
        delayed_execution(self.sync_all, self, delay=2000)
        # # the second sync is a backup, in case the first didnt catch
        # delayed_execution(self.sync_all, self, delay=6000)

    def on_signal_open_history_for_tx(self, transaction: bdk.Transaction) -> None:
        """Open the history tab and select the given transaction when possible."""
        last_qt_wallet_involved: QTWallet | None = None
        for qt_wallet in self.qt_wallets.values():
            if qt_wallet.wallet.transaction_related_to_my_addresses(transaction):
                last_qt_wallet_involved = qt_wallet

        if not last_qt_wallet_involved:
            return

        last_qt_wallet_involved.hist_node.select()
        last_qt_wallet_involved.history_list.select_row_by_key(
            str(transaction.compute_txid()), scroll_to_last=True
        )

    def sync_all(self):
        """Sync all."""
        for qt_wallet in self.qt_wallets.values():
            qt_wallet.sync()

    def _init_tray(self) -> None:
        """Init tray."""
        self.tray_controller = TrayController(parent=self)
        self.tray_controller.signal_on_close.connect(self.close)
        if not self.package_demo:
            self.signals.notification.connect(self.tray_controller.show_message)

    def _show_settings_window(self):
        self.settings.set_update_status(self._get_update_status())
        self.settings.show()
        self.settings.raise_()

    def open_settings_ui(self) -> None:
        """Open settings."""
        if not self._ask_for_unlock():
            return
        self._show_settings_window()
        self.settings.setCurrentWidget(self.settings.langauge_ui)

    def open_network_settings(self) -> None:
        if not self._ask_for_unlock():
            return
        self._show_settings_window()
        self.settings.setCurrentWidget(self.settings.network_settings_ui)

    def open_about_tab(self) -> None:
        """Open the About tab in settings."""
        if not self._ask_for_unlock():
            return
        self._show_settings_window()
        self.settings.setCurrentWidget(self.settings.about_tab)

    def show_descriptor_export_window(self, wallet: Wallet | None = None) -> None:
        """Show descriptor export window."""
        qt_wallet = self.get_qt_wallet(if_none_serve_last_active=True)
        if not qt_wallet or not qt_wallet.wallet:
            Message(self.tr("Please select the wallet first."), type=MessageType.Warning, parent=self)
            return

        edit = qt_wallet.wallet_descriptor_ui.edit_descriptor
        d = DescriptorExport(
            convert_to_multipath_descriptor(edit.edit.text().strip(), qt_wallet.wallet.network),
            qt_wallet.signals,
            parent=self,
            network=self.config.network,
            loop_in_thread=self.loop_in_thread,
            wallet_id=qt_wallet.wallet.id,
        )
        self._register_attached_widget(d)
        d.aboutToClose.connect(self.signal_remove_attached_widget)
        d.show()
        d.raise_()

    def show_register_multisig(self, wallet: Wallet | None = None) -> None:
        """Show register multisig."""
        qt_wallet = self.get_qt_wallet(if_none_serve_last_active=True)
        if not qt_wallet or not qt_wallet.wallet:
            Message(self.tr("Please select the wallet first."), type=MessageType.Warning, parent=self)
            return
        if not qt_wallet.wallet.is_multisig():
            Message(
                self.tr("Please select a Multisignature wallet first"), type=MessageType.Warning, parent=self
            )
            return

        edit = qt_wallet.wallet_descriptor_ui.edit_descriptor
        edit.show_register_multisig()

    def on_signal_remove_attached_widget(self, widget: QWidget):
        """On signal remove attached widget."""
        if widget in self.attached_widgets:
            self.attached_widgets.remove(widget)

    def export_balance_statement(self) -> None:
        """Export the selected wallet's balance statement."""
        qt_wallet = self.get_qt_wallet(if_none_serve_last_active=True)
        if not qt_wallet or not qt_wallet.wallet:
            Message(self.tr("Please select the wallet first."), type=MessageType.Warning, parent=self)
            return
        qt_wallet.export_pdf_statement()

    def export_wallet_pdf(self, wallet: Wallet | None = None) -> None:
        """Export wallet pdf."""
        qt_wallet = self.get_qt_wallet(if_none_serve_last_active=True)
        if not qt_wallet or not qt_wallet.wallet:
            Message(self.tr("Please select the wallet first."), type=MessageType.Warning, parent=self)
            return

        make_and_open_pdf(qt_wallet.wallet, lang_code=QLocale().name())

    def print_current_view(self) -> None:
        """Print the active transaction or the inheritance overview."""
        current_widget = self.tab_wallets.currentWidget()
        if isinstance(current_widget, UITx_Viewer):
            current_widget.export_data_simple.button_export_file.export_to_pdf()
            return
        self.open_inheritance_overview()

    def open_inheritance_overview(self) -> None:
        """Export the relationships between all currently open wallets."""
        wallets = get_wallets(self.wallet_functions)
        if not wallets:
            Message(self.tr("Please open a wallet first."), type=MessageType.Warning, parent=self)
            return
        try:
            pdf = InheritanceOverviewPDF(wallets, QLocale().name())
            write_and_open_temp_pdf(pdf, self.tr("Wallet graph"))
        except Exception as exc:
            logger.exception("Failed to export wallet graph")
            Message(
                self.tr("Could not export the wallet graph: {error}").format(error=str(exc)),
                type=MessageType.Error,
                parent=self,
            )

    def open_tx_file(self, file_path: str | None = None) -> None:
        """Open tx file."""
        if not file_path:
            file_path, _ = QFileDialog.getOpenFileName(
                self,
                self.tr("Open Transaction/PSBT"),
                "",
                self.tr("All Files (*);;PSBT (*.psbt);;Transaction (*.tx)"),
            )
            if not file_path:
                logger.info(self.tr("No file selected"))
                return

        logger.info(self.tr("Selected file: {file_path}").format(file_path=file_path))
        string_content = file_to_str(file_path)
        self.signals.open_tx_like.emit(string_content)

    def fetch_txdetails(self, txid: str) -> TransactionDetails | None:
        """Fetch txdetails."""
        for qt_wallet in self.qt_wallets.values():
            tx_details = qt_wallet.wallet.get_tx(txid)
            if tx_details:
                return tx_details
        return None

    def apply_txs_to_wallets(self, txs: list[bdk.Transaction], last_seen: int) -> None:
        qt_wallets = list(self.qt_wallets.values())
        prevouts = prevouts_from_wallets(txs, [qt_wallet.wallet for qt_wallet in qt_wallets])
        for qt_wallet in qt_wallets:
            qt_wallet.apply_txs(txs, last_seen=last_seen, known_prevouts=prevouts)

    def apply_txs_to_wallets_and_highlight(self, txs: list[bdk.Transaction], last_seen: int) -> None:
        """Apply txs to wallets."""

        self.apply_txs_to_wallets(txs=txs, last_seen=last_seen)

        for qt_wallet in self.qt_wallets.values():
            txids = [str(tx.compute_txid()) for tx in txs]
            for txid in txids:
                if qt_wallet.wallet.get_tx(txid=txid):
                    self.tab_wallets.setCurrentWidget(qt_wallet)
                    qt_wallet.hist_node.select()

                    qt_wallet.history_list.select_rows(
                        txids,
                        qt_wallet.history_list.key_column,
                        role=MyItemDataRole.ROLE_KEY,
                        scroll_to_last=True,
                    )

    def apply_evicted_txs(self, txids: list[str], wallet_id: str, last_seen: int):
        qt_wallet = self.qt_wallets.get(wallet_id)
        if not qt_wallet:
            return
        qt_wallet.apply_evicted_txs(txids=txids, last_seen=last_seen)

    def open_tx_like_in_tab(
        self,
        txlike: TransactionDetails
        | bdk.Transaction
        | bdk.Psbt
        | PackagedTxLike
        | TxBuilderInfos
        | TxUiInfos
        | bdk.Txid
        | bytes
        | str,
    ) -> None:
        """Open tx like in tab."""
        logger.info(f"Trying to open tx with type {type(txlike)}")
        focus_ui_element = UiElements.none

        # unpackage PackagedTxLike
        if isinstance(txlike, PackagedTxLike):
            focus_ui_element = txlike.focus_ui_elements
            txlike = txlike.tx_like

        # first do the bdk instance cases
        if isinstance(txlike, (TransactionDetails, bdk.Transaction)):
            self.open_tx_in_tab(txlike, focus_ui_element=focus_ui_element)
            return None

        if isinstance(txlike, (bdk.Psbt, TxBuilderInfos)):
            self.open_psbt_in_tab(txlike)
            return None

        if isinstance(txlike, TxUiInfos):
            wallet = ToolsTxUiInfo.get_likely_source_wallet(txlike, self.wallet_functions)

            if not wallet:
                if txlike.utxos_read_only:
                    Message(
                        self.tr("Could not identify the wallet belonging to the transaction inputs."),
                        type=MessageType.Warning,
                    )
                    return
                else:
                    logger.info(
                        "Could not identify the wallet belonging to the transaction inputs. Trying to open anyway..."
                    )
                    current_qt_wallet = self.get_qt_wallet(if_none_serve_last_active=True)
                    wallet = current_qt_wallet.wallet if current_qt_wallet else None
            if not wallet:
                Message(
                    self.tr("No wallet open. Please open the sender wallet to edit this transaction."),
                    parent=self,
                )
                return None

            qt_wallet = self.qt_wallets.get(wallet.id)
            if not qt_wallet:
                Message(self.tr(" Please open the sender wallet to edit this transaction."), parent=self)
                return None

            ToolsTxUiInfo.pop_change_recipient(txlike, wallet)

            qt_wallet.uitx_creator.set_ui(txlike)

            if txlike.auto_create:
                qt_wallet.uitx_creator.create_tx()
                return None

            self.tab_wallets.setCurrentWidget(qt_wallet)
            qt_wallet.tabs.setCurrentWidget(qt_wallet.uitx_creator)
            return None

        # try to convert a bytes like object to a string
        if isinstance(txlike, bytes):
            if txlike[:5] == b"psbt\xff":
                # convert a psbt in the default base64 encoding
                txlike = base64.encodebytes(txlike).decode()
                txlike = txlike.replace("\n", "").strip()
            else:
                # try to convert to str
                txlike = str(txlike)

        if isinstance(txlike, bdk.Txid):
            txlike = str(txlike)

        if isinstance(txlike, str):
            try:
                res = Data.from_str(txlike, network=self.config.network)
            except Exception as e:
                logger.debug(f"{self.__class__.__name__}: {e}")
                Message(self.tr("Could not decode this string"), type=MessageType.Error, parent=self)
                return None
            if res.data_type == DataType.Txid:
                txdetails = self.fetch_txdetails(res.data)
                if txdetails:
                    self.open_tx_in_tab(txdetails, focus_ui_element=focus_ui_element)
                    return None
                if not txlike:
                    raise Exception(f"txid {res.data} could not be found in wallets")
            elif res.data_type == DataType.PSBT:
                self.open_psbt_in_tab(res.data)
                return None
            elif res.data_type == DataType.Tx:
                self.open_tx_in_tab(res.data, focus_ui_element=focus_ui_element)
                return None
            else:
                logger.warning(f"DataType {res.data_type.name} was not handled.")
        return None

    def _result_callback_load_tx_like_from_qr(self, data: Data) -> None:
        """Result callback load tx like from qr."""
        if data.data_type in [
            DataType.PSBT,
            DataType.Tx,
            DataType.Txid,
        ]:
            self.signals.open_tx_like.emit(data.data)

    def load_tx_like_from_qr(self) -> None:
        """Load tx like from qr."""
        self.signals.close_all_video_widgets.emit()
        d = BitcoinVideoWidget()
        d.aboutToClose.connect(self.signal_remove_attached_widget.emit)
        self._register_attached_widget(d)
        d.signal_data.connect(self._result_callback_load_tx_like_from_qr)
        d.signal_recognize_exception.connect(self._load_tx_like_from_qr_exception_callback)
        center_on_screen(d)
        d.show()
        d.raise_()
        return None

    def _load_tx_like_from_qr_exception_callback(self, e: Exception) -> None:
        """Load tx like from qr exception callback."""
        if isinstance(e, DecodingException):
            if question_dialog(
                f"{self.tr('Could not recognize the input. Do you want to scan again?')}\n\n{e}"
            ):
                self.load_tx_like_from_qr()
            else:
                return
        else:
            Message(f"{type(e).__name__}\n{e}", type=MessageType.Error, parent=self)

    def dialog_open_qr_scanner(self) -> None:
        """Dialog open qr scanner."""
        self._qr_scanner = SimpleQrScanner(
            network=self.config.network,
            close_all_video_widgets=self.signals.close_all_video_widgets,
            title=self.tr("QR Scanner"),
        )
        self._register_attached_widget(self._qr_scanner)
        self._qr_scanner.aboutToClose.connect(self.signal_remove_attached_widget.emit)

    def dialog_open_tx_from_str(self) -> ImportDialog:
        """Dialog open tx from str."""
        tx_dialog = ImportDialog(
            network=self.config.network,
            on_open=self.signals.open_tx_like.emit,
            window_title=self.tr("Open Transaction or PSBT"),
            text_instruction_label=self.tr(
                "Please paste your Bitcoin Transaction or PSBT in here, or drop a file"
            ),
            text_placeholder=self.tr("Paste your Bitcoin Transaction or PSBT in here or drop a file"),
            close_all_video_widgets=self.signals.close_all_video_widgets,
        )
        tx_dialog.aboutToClose.connect(self.signal_remove_attached_widget)
        self._register_attached_widget(tx_dialog)
        tx_dialog.show()
        tx_dialog.raise_()
        return tx_dialog

    def get_tx_viewer(self, txid: str) -> UITx_Viewer | None:
        """Get tx viewer."""
        for root in self.tab_wallets.roots:
            if isinstance(root.data, UITx_Viewer) and txid == root.data.txid():
                return root.data
        return None

    def open_tx_in_tab(self, txlike: bdk.Transaction | TransactionDetails, focus_ui_element=UiElements.none):
        """Open tx in tab."""
        tx: bdk.Transaction | None = None
        fee = None
        chain_position = None

        if isinstance(txlike, bdk.Transaction):
            # try to get all details from wallets
            tx_details = self.fetch_txdetails(str(txlike.compute_txid()))
            if tx_details and are_txs_identical(tx_details.transaction, txlike):
                txlike = tx_details

        if isinstance(txlike, TransactionDetails):
            logger.debug("Got a PartiallySignedTransaction")
            tx = txlike.transaction
            fee = txlike.fee
            if fee is None and txlike.transaction.is_coinbase():
                fee = 0
            chain_position = txlike.chain_position
        elif isinstance(txlike, bdk.Transaction):
            tx = txlike

        if not tx:
            logger.error("could not open tx")
            return None

        data = Data.from_tx(tx, network=self.config.network)
        existing_tx_viewer = self.get_tx_viewer(txid=str(tx.compute_txid()))

        # check if the same tab with exactly the same data is open already
        if existing_tx_viewer:
            # if the tab_data is a tx, then just dismiss the tx
            if existing_tx_viewer.data.data_type == DataType.Tx:
                existing_tx_viewer.set_tab_focus(focus_ui_element=focus_ui_element)
                self.tab_wallets.setCurrentWidget(existing_tx_viewer)
                return None
            # if tab_data is a psbt, then add the signature from tx
            if existing_tx_viewer.data.data_type == DataType.PSBT:
                existing_tx_viewer.tx_received(tx)
                existing_tx_viewer.set_tab_focus(focus_ui_element=focus_ui_element)
                self.tab_wallets.setCurrentWidget(existing_tx_viewer)
                return None

        viewer = create_tx_viewer(
            config=self.config,
            wallet_functions=self.wallet_functions,
            fx=self.fx,
            mempool_manager=self.mempool_manager,
            network=self.config.network,
            data=data,
            client=self.get_client_of_any_wallet(),
            parent=self.tab_wallets,
            fee_info=(
                FeeInfo(fee, tx.vsize(), vsize_is_estimated=False, fee_amount_is_estimated=False)
                if fee is not None
                else None
            ),
            chain_position=chain_position,
            focus_ui_element=focus_ui_element,
        )

        self.tab_wallets.root.addChildNode(
            SidebarNode(icon=None, title="", data=viewer, widget=viewer, closable=True)
        )
        viewer.set_tab_properties(chain_position=chain_position)

    def open_psbt_in_tab(self, tx: bdk.Psbt | TxBuilderInfos | str) -> None:
        """Open a new PSBT or import signatures into its existing viewer."""
        hidden_tx_infos: HiddenTxUiInfos | None = None
        try:
            if isinstance(tx, TxBuilderInfos):
                hidden_tx_infos = tx.hidden_tx_infos
                tx = tx.psbt
            psbt = bdk.Psbt(tx) if isinstance(tx, str) else tx
            if self._reuse_psbt_viewer(psbt):
                return

            verification = resolve_psbt_inputs(
                PsbtInputVerification(psbt), get_wallets(self.wallet_functions)
            )
            if verification.missing_txids:
                self._download_psbt_parents(verification, hidden_tx_infos)
            else:
                self._open_verified_psbt_in_tab(verification.finish(), hidden_tx_infos)
        except Exception as exc:
            Message(self.tr("Could not verify PSBT inputs") + f"\n{exc}", type=MessageType.Error, parent=self)

    def _reuse_psbt_viewer(self, psbt: bdk.Psbt) -> bool:
        """The existing viewer's signature importer verifies the incoming PSBT."""
        existing = self.get_tx_viewer(txid=str(psbt.extract_tx_unchecked_fee_rate().compute_txid()))
        if not existing or existing.data.data_type not in (DataType.Tx, DataType.PSBT):
            return False
        if existing.data.data_type == DataType.PSBT:
            existing.import_untrusted_psbt(psbt)
        self.tab_wallets.setCurrentWidget(existing)
        return True

    def _download_psbt_parents(
        self, verification: PsbtInputVerification, hidden_tx_infos: HiddenTxUiInfos | None
    ) -> None:
        """Ask before fetching missing parents; never download for an existing viewer."""
        approved_txids = verification.missing_txids
        network = self.config.network
        settings = explorer_settings(self.mempool_manager.network_config)
        _, explorer, _ = settings
        if not explorer:
            raise ValueError(
                self.tr("Previous transactions are missing and no block explorer is configured.")
            )
        if not approve_previous_transaction_download(sorted(approved_txids), explorer):
            return

        def current() -> bool:
            return (
                not self._before_close_was_run
                and self.config.network == network
                and explorer_settings(self.mempool_manager.network_config) == settings
            )

        # A wallet may have synced while the consent dialog was open.
        if not current() or self._reuse_psbt_viewer(verification.psbt):
            return
        resolve_psbt_inputs(verification, get_wallets(self.wallet_functions))
        if not verification.missing_txids:
            self._open_verified_psbt_in_tab(verification.finish(), hidden_tx_infos)
            return

        async def download_psbt_inputs() -> bdk.Psbt:
            parents = await fetch_missing_previous_transactions(
                sorted(approved_txids & verification.missing_txids), self.mempool_manager, settings
            )
            for parent in parents.values():
                if isinstance(parent, Exception):
                    raise parent
                verification.add_transactions([parent])
            return verification.finish()

        def downloaded(psbt: bdk.Psbt) -> None:
            if current():
                self._open_verified_psbt_in_tab(psbt, hidden_tx_infos)

        def on_error(error: ExcInfo) -> None:
            if not self._before_close_was_run and self.config.network == network:
                Message(
                    self.tr("Could not verify PSBT inputs") + f"\n{error[1]}",
                    type=MessageType.Error,
                    parent=self,
                )

        self.loop_in_thread.run_task(download_psbt_inputs(), on_success=downloaded, on_error=on_error)

    def _open_verified_psbt_in_tab(self, psbt: bdk.Psbt, hidden_tx_infos: HiddenTxUiInfos | None) -> None:
        try:
            # A viewer may have been opened while the download was in progress.
            if self._reuse_psbt_viewer(psbt):
                return
            viewer = create_tx_viewer(
                config=self.config,
                wallet_functions=self.wallet_functions,
                fx=self.fx,
                mempool_manager=self.mempool_manager,
                network=self.config.network,
                data=Data.from_psbt(psbt, network=self.config.network),
                client=self.get_client_of_any_wallet(),
                parent=self.tab_wallets,
                hidden_tx_infos=hidden_tx_infos,
            )
        except Exception as exc:
            Message(self.tr("Could not verify PSBT inputs") + f"\n{exc}", type=MessageType.Error, parent=self)
            return
        self.tab_wallets.root.addChildNode(
            SidebarNode(icon=None, title="", data=viewer, widget=viewer, closable=True)
        )
        viewer.set_tab_properties(chain_position=None)

    def open_last_opened_wallets(self) -> list[QTWallet]:
        """Open last opened wallets."""
        opened_wallets: list[QTWallet] = []
        wallet_files = self.config.last_wallet_files.get(str(self.config.network), [])
        if platform.system().lower() == "darwin" and len(wallet_files) > MAC_OPEN_WALLET_LIMIT:
            logger.info(
                f"macOS detected. Limiting restored wallets on startup to {MAC_OPEN_WALLET_LIMIT} to avoid file descriptor limits."
            )
            wallet_files = wallet_files[:MAC_OPEN_WALLET_LIMIT]

        for file_path in wallet_files:
            qt_wallet = self.open_wallet(file_path=str(rel_home_path_to_abs_path(file_path)), focus=False)
            if qt_wallet:
                opened_wallets.append(qt_wallet)
        return opened_wallets

    def open_last_opened_tx(self) -> None:
        """Open last opened tx."""
        for serialized in self.config.opened_txlike.get(str(self.config.network), []):
            self.open_tx_like_in_tab(serialized)

    def open_wallets(self, focus=True):
        """Open wallets."""
        if platform.system().lower() == "darwin":
            file_path, _ = QFileDialog.getOpenFileName(
                self,
                self.tr("Open Wallet"),
                self.config.wallet_dir,
                self.tr("Wallet Files (*.wallet);;All Files (*)"),
            )
            file_paths = [file_path] if file_path else []
        else:
            file_paths, _ = QFileDialog.getOpenFileNames(
                self,
                self.tr("Open Wallet"),
                self.config.wallet_dir,
                self.tr("Wallet Files (*.wallet);;All Files (*)"),
            )
        if not file_paths:
            logger.info(self.tr("No file selected"))
            return None
        for file_path in file_paths:
            self.open_wallet(file_path=file_path, focus=focus)

    def open_wallet(self, file_path: str | None = None, focus=True) -> QTWallet | None:
        """Open wallet."""
        if platform.system().lower() == "darwin" and len(self.qt_wallets) >= MAC_OPEN_WALLET_LIMIT:
            Message(
                self.tr("On macOS only {n} wallets can be opened at the same time").format(
                    n=MAC_OPEN_WALLET_LIMIT
                ),
                type=MessageType.Warning,
                parent=self,
            )
            return None

        if not file_path:
            file_path, _ = QFileDialog.getOpenFileName(
                self,
                self.tr("Open Wallet"),
                self.config.wallet_dir,
                self.tr("Wallet Files (*.wallet);;All Files (*)"),
            )
            if not file_path:
                logger.info(self.tr("No file selected"))
                return None

        # make sure this wallet isn't open already by this instance
        opened_file_paths = [qt_wallet.file_path for qt_wallet in self.qt_wallets.values()]
        if file_path in opened_file_paths:
            Message(
                self.tr("The wallet {file_path} is already open.").format(file_path=file_path), parent=self
            )
            return None

        wallet_file_path = Path(file_path)
        wallet_lockfile_path = QTWallet.get_wallet_lockfile_path(wallet_file_path)
        if wallet_lockfile_path.exists():
            if not question_dialog(
                self.tr(
                    "The wallet {file_path} is already open.  Do you want to open the wallet anyway?"
                ).format(file_path=file_path),
                title=self.tr("Wallet already open"),
                true_button=self.tr("Open anyway"),
            ):
                return None

        logger.info(f"Selected file: {file_path}")
        if not os.path.isfile(file_path):
            Message(
                self.tr("There is no such file: {file_path}").format(file_path=file_path),
                type=MessageType.Error,
                parent=self,
            )
            return None

        def is_likely_password_error(exc: Exception, password_attempt: str | None) -> bool:
            if password_attempt and isinstance(exc, InvalidToken):
                return True

            if isinstance(exc, JSONDecodeError):
                return True
            return False

        def try_load_without_error(password: str | None) -> QTWallet | tuple[Exception, OptExcInfo]:
            """Try load without error."""
            try:
                return QTWallet.from_file(
                    file_path=file_path,
                    config=self.config,
                    password=password,
                    wallet_functions=self.wallet_functions,
                    mempool_manager=self.mempool_manager,
                    fx=self.fx,
                    loop_in_thread=self.loop_in_thread,
                    external_registry=self.external_registry,
                )
            except Exception as e:
                logger.error(f"Wallet load traceback for '{file_path}':\n{traceback.format_exc()}")
                return e, sys.exc_info()

        def try_load(file_path: str) -> tuple[QTWallet | None, str | None]:
            """Try load."""

            password = None

            # if no password, then try loading
            if not Storage().has_password(file_path):
                result = try_load_without_error(password=None)
                if isinstance(result, QTWallet):
                    return result, password

            # try loading with a cached password
            if password := self.password_cache.get_password("wallet"):
                result = try_load_without_error(password=password)
                if isinstance(result, QTWallet):
                    return result, password

            _, filename = os.path.split(file_path)
            ui_password_question = PasswordQuestion(
                label_text=self.tr("Please enter the password for {filename}:").format(filename=filename)
            )
            while True:
                password = ui_password_question.ask_for_password()
                if password is None:
                    return None, None

                result = try_load_without_error(password=password)
                if isinstance(result, QTWallet):
                    return result, password
                # the file could also be corrupted, but the "wrong password" is by far the likliest
                if isinstance(result, tuple):
                    e, exc_info = result
                    if is_likely_password_error(e, password_attempt=password):
                        Message(
                            self.tr("Wrong password. Wallet could not be loaded."),
                            title=self.tr("Wrong password"),
                            type=MessageType.Error,
                        )
                        continue
                    caught_exception_message(
                        e,
                        self.tr("Wallet could not be loaded. See logs for details."),
                        exc_info=exc_info,
                        parent=self,
                    )
                    return None, password
                return None, password  # type: ignore[unreachable]

        if (_guess_wallet_id := Path(file_path).stem) in self.qt_wallets:
            Message(
                self.tr("A wallet with id {name} is already open. Please close it first.").format(
                    name=_guess_wallet_id
                ),
                parent=self,
            )
            return None

        # one loading state for the whole operation: decrypting, parsing and building the wallet ui
        # all block the gui thread
        with LoadingWalletTab(self.tab_wallets, Path(file_path).stem, focus=focus):
            qt_wallet, password = try_load(file_path=file_path)
            if not qt_wallet:
                return None

            if password:
                # successfuly load, then cache the password
                self.password_cache.set_password("wallet", password)

            if not QTWallet.get_wallet_lockfile(wallet_file_path):
                logger.warning(
                    f"Could not create lock file {wallet_lockfile_path} after loading wallet {file_path}"
                )

            qt_wallet = self.add_qt_wallet(qt_wallet, file_path=file_path, password=password, focus=focus)
            QApplication.processEvents()
            qt_wallet.restore_last_selected_tab()
            qt_wallet.sync()

        self.add_recently_open_wallet(qt_wallet.file_path)
        return qt_wallet

    def save_qt_wallet(self, qt_wallet: QTWallet | None = None) -> None:
        """Save qt wallet."""
        qt_wallet = qt_wallet if qt_wallet else self.get_qt_wallet()
        if qt_wallet:
            qt_wallet.save()
            self.add_recently_open_wallet(qt_wallet.file_path)

    def write_current_open_txs_to_config(self) -> None:
        """Write current open txs to config."""
        txs = []

        for root in self.tab_wallets.roots:
            if isinstance(root.data, UITx_Viewer):
                txs.append(root.data.data.data_as_string())

        self.config.opened_txlike[str(self.config.network)] = txs
        if current_node := self.tab_wallets.currentNode():
            self.config.last_tab_title = current_node.get_nested_titles()

    def wallet_file_path(self, wallet_id: str) -> Path:
        """Return the expected wallet file path for the given wallet name."""
        return Path(self.config.wallet_dir) / filename_clean(wallet_id)

    def is_wallet_id_available(
        self, wallet_id: str, current_qt_protowallet: QTProtoWallet | None = None
    ) -> bool:
        """Check whether the wallet name can be used safely."""
        normalized_wallet_id = wallet_id.strip()
        if not normalized_wallet_id:
            return False

        if self.wallet_file_path(normalized_wallet_id).exists():
            return False

        for root in self.tab_wallets.roots:
            if isinstance(root.data, QTWallet) and root.data.wallet.id == normalized_wallet_id:
                return False
            if (
                isinstance(root.data, QTProtoWallet)
                and root.data is not current_qt_protowallet
                and root.data.protowallet.id == normalized_wallet_id
            ):
                return False
        return True

    def ensure_wallet_id_available(
        self, wallet_id: str, current_qt_protowallet: QTProtoWallet | None = None
    ) -> bool:
        """Show an error if the wallet name cannot be used."""
        normalized_wallet_id = wallet_id.strip()
        if not normalized_wallet_id:
            Message(self.tr("Please choose a wallet name"), type=MessageType.Warning, parent=self)
            return False
        if self.is_wallet_id_available(normalized_wallet_id, current_qt_protowallet=current_qt_protowallet):
            return True
        Message(
            self.tr("A wallet named {wallet_id} already exists. Please choose a different name.").format(
                wallet_id=normalized_wallet_id
            ),
            type=MessageType.Warning,
            parent=self,
        )
        return False

    def make_default_wallet_id(self) -> str:
        """Create a readable default wallet name."""
        for n in range(1, 1000):
            wallet_id = self.tr("Wallet {n}").format(n=n)
            if self.is_wallet_id_available(wallet_id):
                return wallet_id
        suffix = 1
        while True:
            wallet_id = f"wallet_{suffix}"
            if self.is_wallet_id_available(wallet_id):
                return wallet_id
            suffix += 1

    def preferred_wallet_id(self, proposed_wallet_id: str | None = None) -> str:
        """Return a usable wallet id, keeping the requested one when possible."""
        candidate = (proposed_wallet_id or "").strip()
        if candidate and self.is_wallet_id_available(candidate):
            return candidate
        return self.make_default_wallet_id()

    def click_create_hot_wallet(self) -> None:
        """Create a testnet-only hot wallet with a generated seed."""
        if self.config.network == bdk.Network.BITCOIN:
            Message(
                self.tr(
                    "Hot wallets are disabled on Bitcoin Mainnet.\n"
                    "You can switch to Testnet to test {app_name} without using real Bitcoin."
                ).format(app_name=APP_NAME),
                type=MessageType.Warning,
                parent=self,
            )
            return

        wallet_id = self.preferred_wallet_id(self.welcome_screen.wallet_name)
        protowallet = ProtoWallet(
            threshold=1,
            keystores=[None],
            network=self.config.network,
            wallet_id=wallet_id,
        )
        mnemonic = str(bdk.Mnemonic(bdk.WordCount.WORDS12))
        key_origin = protowallet.address_type.key_origin(self.config.network)
        xpub, fingerprint = derive(mnemonic=mnemonic, key_origin=key_origin, network=self.config.network)
        protowallet.keystores[0] = KeyStore(
            xpub=xpub,
            fingerprint=fingerprint,
            key_origin=key_origin,
            network=self.config.network,
            mnemonic=mnemonic,
        )
        self.create_qtwallet_from_protowallet(
            protowallet=protowallet,
            tutorial_index=None,
            known_new_wallet=True,
        )

    def click_connect_devices(self) -> None:
        """Start the device-guided wallet creation flow."""
        self.open_qtprotowallet_setup(
            (2, 3),
            wallet_id=self.preferred_wallet_id(self.welcome_screen.wallet_name),
            show_tutorial=True,
        )

    def click_custom_signature(self) -> None:
        """Click custom signature."""
        self.open_qtprotowallet_setup(
            (2, 3),
            wallet_id=self.preferred_wallet_id(self.welcome_screen.wallet_name),
            show_tutorial=False,
        )

    def on_network_choice_secure_wallet(self) -> None:
        """Open the standard welcome screen after choosing mainnet."""
        self._show_welcome_screen()

    def on_network_choice_safe_playground(self) -> None:
        """Restart into signet for the playground flow."""
        self.restart(new_startup_network=bdk.Network.SIGNET)

    def open_demo_wallet(self) -> None:
        """Open the bundled demo wallet for the active test network."""
        demo_wallet_files = copy_testnet_demo_wallet(config=self.config)
        demo_wallet_path = demo_wallet_files[0] if demo_wallet_files else None
        if not demo_wallet_path:
            demo_candidates = sorted(Path(self.config.wallet_dir).glob("demo-public-*.wallet"))
            demo_wallet_path = demo_candidates[0] if demo_candidates else None
        if not demo_wallet_path:
            Message(self.tr("No demo wallet is available for this network."), parent=self)
            return
        self.open_wallet(file_path=str(demo_wallet_path))

    def new_wallet(self) -> None:
        """New wallet."""
        self._show_default_create_screen()

    def _show_default_create_screen(self) -> None:
        """Open the correct create screen for the current network and history state."""
        if should_show_network_choice_welcome_screen(self.config):
            self._show_network_choice_welcome_screen()
            return
        self._show_welcome_screen()

    def _show_welcome_screen(self) -> None:
        """Show the existing new-wallet welcome screen."""
        if not self.tab_wallets.root.findNodeByWidget(self.welcome_screen):
            self.welcome_screen.set_wallet_name(self.make_default_wallet_id())
        self.welcome_screen.add_new_wallet_welcome_tab(self.tab_wallets)

    def _show_network_choice_welcome_screen(self) -> None:
        """Show the mainnet first-run network chooser."""
        self.network_choice_welcome_screen.add_network_choice_welcome_tab(self.tab_wallets)

    def _remove_create_screens(self) -> None:
        """Close any visible create-screen tabs once a real wallet is opened."""
        self.welcome_screen.remove_me()
        self.network_choice_welcome_screen.remove_me()

    def click_import_wallet(self) -> None:
        """Open an embedded setup page for importing a wallet file."""
        wallet_id = self.preferred_wallet_id(self.welcome_screen.wallet_name)
        screen = WalletFileImportScreen(
            wallet_id, self.config.network, self.tab_wallets, loop_in_thread=self.loop_in_thread
        )
        node: SidebarNode[object] = SidebarNode(
            title=self.tr("Import wallet file"),
            data=screen,
            widget=screen,
            icon="file-padded.svg",
            closable=True,
        )
        screen.signal_cancel.connect(partial(self.close_tab, node))
        screen.signal_import_ready.connect(partial(self.on_wallet_file_import_ready, node))
        screen.signal_busy_changed.connect(lambda busy: node.setClosable(not busy))
        self.tab_wallets.root.addChildNode(node)

    def on_wallet_file_import_ready(
        self, node: SidebarNode, protowallet: ProtoWallet, exchange: WalletExchange
    ) -> None:
        """Create the wallet and close its import screen on success."""
        if not self.ensure_wallet_id_available(protowallet.id):
            return
        try:
            self.create_qtwallet_from_protowallet(
                protowallet=protowallet,
                tutorial_index=None,
                known_new_wallet=False,
                imported_exchange=exchange,
            )
        except Exception as exc:
            Message(str(exc), type=MessageType.Error, parent=self)
            return
        self.close_tab(node)

    def wallet_import_in_progress(self) -> bool:
        """Keep the application alive until its importer thread has finished."""
        for node in self.tab_wallets.roots:
            if isinstance(node.data, WalletFileImportScreen) and node.data.worker is not None:
                Message(self.tr("Please wait until the wallet file has finished loading."), parent=self)
                return True
        return False

    def _ask_if_full_scan(self) -> bool | None:
        return not question_dialog(
            text=self.tr("Is this a new wallet?"),
            true_button=self.tr("Yes, never used before"),
            false_button=self.tr("No, do a full scan"),
            default_is_true_button=False,
        )

    def create_qtwallet_from_protowallet(
        self,
        protowallet: ProtoWallet,
        tutorial_index: int | None,
        known_new_wallet: bool | None = None,
        imported_exchange: WalletExchange | None = None,
    ) -> QTWallet:
        """Create qtwallet from protowallet."""
        is_new_wallet = bool(known_new_wallet)
        if (
            known_new_wallet is None
            and self.config.network_config.server_type == BlockchainType.CompactBlockFilter
        ):
            answer = self._ask_if_full_scan()
            if answer is False:
                is_new_wallet = True
            else:
                is_new_wallet = False

        wallet = Wallet.from_protowallet(
            protowallet,
            self.config,
            default_category=get_default_categories()[0],
            is_new_wallet=is_new_wallet,
            loop_in_thread=self.loop_in_thread,
        )
        if imported_exchange is not None:
            apply_bip329_labels(wallet, imported_exchange)
        file_path = None
        password = None
        qt_wallet = QTWallet(
            wallet,
            self.config,
            self.wallet_functions,
            self.mempool_manager,
            self.fx,
            file_path=file_path,
            password=password,
            tutorial_index=tutorial_index,
            parent=self,
            loop_in_thread=self.loop_in_thread,
            external_registry=self.external_registry,
        )

        with LoadingWalletTab(self.tab_wallets, qt_wallet.wallet.id, focus=True):
            qt_wallet = self.add_qt_wallet(qt_wallet, file_path=file_path, password=password)
        # adding these should only be done at wallet creation
        qt_wallet.category_core.add_default_categories()
        qt_wallet.uitx_creator.clear_ui()  # after the categories are updtaed, this selected the default category in the send tab
        self.save_qt_wallet(qt_wallet)
        qt_wallet.sync()
        return qt_wallet

    def create_qtwallet_from_ui(
        self,
        root_node: SidebarNode,
        protowallet: ProtoWallet,
        keystore_uis: KeyStoreUIs,
        tutorial_index: int | None,
    ) -> None:
        """Create qtwallet from ui."""
        try:
            if keystore_uis.ask_accept_unexpected_origins():
                qt_wallet = self.create_qtwallet_from_protowallet(
                    protowallet=protowallet, tutorial_index=tutorial_index
                )
                self.close_tab(root_node)
                if qt_wallet.history_tab.isVisible():
                    qt_wallet.hist_node.select()

            else:
                return
        except Exception as e:
            logger.debug(f"{self.__class__.__name__}: {e}")
            Message(str(e), type=MessageType.Error, parent=self)

    def create_qtwallet_from_qtprotowallet(
        self, root_node: SidebarNode, qt_protowallet: QTProtoWallet
    ) -> None:
        """Create qtwallet from qtprotowallet."""
        if not self.ensure_wallet_id_available(
            qt_protowallet.protowallet.id, current_qt_protowallet=qt_protowallet
        ):
            return
        self.create_qtwallet_from_ui(
            root_node=root_node,
            protowallet=qt_protowallet.protowallet,
            keystore_uis=qt_protowallet.wallet_descriptor_ui.keystore_uis,
            tutorial_index=2 if qt_protowallet.tutorial_index is not None else None,
        )

    def open_qtprotowallet_setup(
        self,
        m_of_n: tuple[int, int],
        wallet_id: str | None = None,
        show_tutorial: bool = False,
    ) -> QTProtoWallet | None:
        """Create a proto-wallet tab and open its setup flow."""
        resolved_wallet_id = self.preferred_wallet_id(wallet_id)
        m, n = m_of_n
        protowallet = ProtoWallet(
            threshold=m,
            keystores=[None for i in range(n)],
            network=self.config.network,
            wallet_id=resolved_wallet_id,
        )

        qt_protowallet = QTProtoWallet(
            config=self.config,
            wallet_functions=self.wallet_functions,
            protowallet=protowallet,
            loop_in_thread=self.loop_in_thread,
        )

        qt_protowallet.tabs.setIcon("file-padded.svg")
        qt_protowallet.tabs.setTitle(qt_protowallet.protowallet.id)

        qt_protowallet.signal_close_wallet.connect(
            partial(self.on_signal_close_qtprotowallet_setup, qt_protowallet)
        )
        qt_protowallet.signal_create_wallet.connect(
            partial(self.on_signal_create_qtprotowallet_setup, qt_protowallet)
        )
        self.tab_wallets.root.addChildNode(qt_protowallet.tabs)

        # tutorial
        wizard = Wizard(
            qtwalletbase=qt_protowallet,
        )
        qt_protowallet.wizard = wizard
        qt_protowallet.wizard.signal_create_wallet.connect(
            partial(self.create_qtwallet_from_protowallet_from_wizard_keystore, wizard, qt_protowallet)
        )
        if isinstance(
            wallet_setup := qt_protowallet.wizard.tab_generators.get(TutorialStep.wallet_setup),
            WalletSetupOptions,
        ):
            wallet_setup.edit_wallet_name.setText(resolved_wallet_id)

        if show_tutorial:
            qt_protowallet.wizard.set_current_index(0)
            qt_protowallet.wizard.set_visibilities()
            qt_protowallet.wizard.node.select()
        else:
            qt_protowallet.settings_node.select()

        return qt_protowallet

    def create_qtwallet_from_protowallet_from_wizard_keystore(
        self,
        wizard: Wizard,
        qt_protowallet: QTProtoWallet,
        protowallet_id: str,
    ) -> None:
        """The keystore from the wizard UI are the ones used for walle creation.

        It is checked if qt_protowallet.protowallet  is consitent with the UI of the wizard

        Args:
            protowallet_id (str): _description_

        Returns:
            _type_: _description_
        """
        if qt_protowallet.protowallet.id != protowallet_id:
            logger.warning(
                f"Wizard protowallet id changed during setup: {protowallet_id=} != {qt_protowallet.protowallet.id=}"
            )

        if not isinstance(
            tab_import_xpub := wizard.tab_generators.get(TutorialStep.import_xpub), ImportXpubs
        ):
            logger.error("tab_import_xpub is not of type ImportXpubs")  # type: ignore[unreachable]
            return None

        if not tab_import_xpub.keystore_uis:
            Message(
                "Cannot create wallet, because no keystores are available",
                type=MessageType.Error,
                parent=self,
            )
            return

        org_protowallet = qt_protowallet.protowallet
        tab_import_xpub.keystore_uis.set_protowallet_from_keystore_ui()
        if org_protowallet.get_differences(qt_protowallet.protowallet).has_impact_on_addresses():
            Message("QtProtowallet inconsitent. Cannot create wallet", type=MessageType.Error, parent=self)
            return

        if not self.ensure_wallet_id_available(
            qt_protowallet.protowallet.id, current_qt_protowallet=qt_protowallet
        ):
            return

        node = qt_protowallet.tabs
        self.create_qtwallet_from_ui(
            root_node=node,
            protowallet=qt_protowallet.protowallet,
            keystore_uis=tab_import_xpub.keystore_uis,
            tutorial_index=2 if qt_protowallet.tutorial_index is not None else None,
        )

    def on_signal_close_qtprotowallet_setup(self, qt_protowallet: QTProtoWallet, wallet_id: str) -> None:
        """Close the proto-wallet setup flow."""
        del wallet_id
        self.close_tab(qt_protowallet.tabs)

    def on_signal_create_qtprotowallet_setup(self, qt_protowallet: QTProtoWallet, wallet_id: str) -> None:
        """Finish the proto-wallet setup flow and create the wallet."""
        del wallet_id
        self.create_qtwallet_from_qtprotowallet(root_node=qt_protowallet.tabs, qt_protowallet=qt_protowallet)

    def on_set_tab_properties(self, tab: object, tab_text: str, icon_name: str, tooltip: str) -> None:
        """On set tab properties."""
        for root in self.tab_wallets.roots:
            if root.data == tab:
                root.setTitle(tab_text)
                root.setIcon(icon_name)

                if (
                    isinstance(tab, QTWallet)
                    and self.config.network_config.p2p_listener_type != P2pListenerType.deactive
                ):
                    proxy_description = self.config.network_config.proxy_description()
                    tooltip += "\n" + (
                        self.tr("Monitoring the p2p bitcoin network via the proxy {proxy}").format(
                            proxy=proxy_description
                        )
                        if proxy_description
                        else self.tr("Monitoring the p2p bitcoin network")
                    )

                root.setToolTip(tooltip if tooltip else "")
                logger.debug(f"on_set_tab_properties {tab_text=} {icon_name=} {tooltip=}")

    def add_qt_wallet(
        self,
        qt_wallet: QTWallet,
        file_path: str | None = None,
        password: str | None = None,
        focus: bool = True,
    ) -> QTWallet:
        """Add qt wallet."""
        assert qt_wallet.wallet.id not in self.qt_wallets, self.tr(
            "A wallet with id {name} is already open.  "
        ).format(name=qt_wallet.wallet.id)

        if password is not None:
            qt_wallet.password = password
        if file_path:
            # very important! it saves the (possibly) new location into the qtwallet, such that
            # it can save exactly there again
            qt_wallet.file_path = file_path

        qt_wallet.tabs.setIcon("status_waiting-padded.svg")
        qt_wallet.tabs.setTitle(qt_wallet.wallet.id)

        self._remove_create_screens()
        # tutorial
        wizard = Wizard(
            qtwalletbase=qt_wallet,
            qt_wallet=qt_wallet,
        )
        qt_wallet.wizard = wizard

        self.tab_wallets.root.addChildNode(qt_wallet.tabs, focus=focus)

        if qt_wallet.wizard.should_be_visible:
            qt_wallet.wizard.set_visibilities()
            qt_wallet.wizard.node.select()
        elif focus:
            qt_wallet.hist_node.select()

        self.language_chooser.add_signal_language_switch(self.signals.language_switch)
        self.wallet_functions.wallet_signals[qt_wallet.wallet.id].show_address.connect(self.show_address)
        self.signal_tracker.connect(
            qt_wallet.signal_request_open_network_settings, self.open_network_settings
        )
        self.signal_tracker.connect(qt_wallet.signal_request_open_network_map, self.open_network_map)
        self.signal_tracker.connect(qt_wallet.signal_progress_info, self.refresh_global_network_map)
        self.signal_tracker.connect(qt_wallet.signal_refresh_sync_status, self.refresh_global_network_map)

        self.p2p_listening_update_lists(UpdateFilter())
        qt_wallet.wallet_signals.updated.emit(UpdateFilter(reason=UpdateFilterReason.WalletOpened))
        self.update_all_history_initial_sync_widgets()
        self.refresh_global_network_map()

        self.last_qtwallet = qt_wallet
        self.refresh_plugin_notification_bars()
        self.refresh_plugin_update_notification_bar()
        return qt_wallet

    def toggle_tutorial(self, qt_wallet: QTWallet | None = None) -> None:
        """Toggle tutorial."""
        qt_wallet = qt_wallet if qt_wallet else self.get_qt_wallet()
        if not qt_wallet:
            Message(self.tr("Please complete the wallet setup."), parent=self)
            return

        if qt_wallet.wizard:
            qt_wallet.wizard.toggle_tutorial()

    def _get_qt_base_wallet(
        self,
        qt_base_wallets: Iterable[QtWalletBase],
        if_none_serve_last_active=False,
    ) -> QtWalletBase | None:
        """Get qt base wallet."""
        widget = self.tab_wallets.currentWidget()
        for qt_base_wallet in qt_base_wallets:
            if widget and qt_base_wallet.tabs.findNodeByWidget(widget):
                return qt_base_wallet
        if if_none_serve_last_active:
            return self.last_qtwallet
        return None

    def get_qt_wallet(self, if_none_serve_last_active: bool = False) -> QTWallet | None:
        """Get qt wallet."""
        base_wallet = self._get_qt_base_wallet(
            self.qt_wallets.values(), if_none_serve_last_active=if_none_serve_last_active
        )
        if isinstance(base_wallet, QTWallet):
            return base_wallet
        return None

    def get_client_of_any_wallet(self) -> Client | None:
        """Get client of any wallet."""
        for qt_wallet in self.qt_wallets.values():
            if qt_wallet.wallet.client:
                return qt_wallet.wallet.client
        return None

    def show_address(self, addr: str, wallet_id: str, parent: QWidget | None = None) -> None:
        """Show address."""
        qt_wallet = self.qt_wallets.get(wallet_id)
        if not qt_wallet:
            return

        d = address_dialog.AddressDialog(
            fx=self.fx,
            config=self.config,
            wallet_functions=self.wallet_functions,
            wallet=qt_wallet.wallet,
            address=addr,
            mempool_manager=self.mempool_manager,
            parent=parent,
            loop_in_thread=self.loop_in_thread,
        )
        d.aboutToClose.connect(self.signal_remove_attached_widget)
        self._register_attached_widget(d)
        d.show()
        d.raise_()

    def event_wallet_tab_closed_or_hidden(self, node: SidebarNode[TT] | None) -> None:
        """Event wallet tab closed."""

        def should_count_node(other_node: SidebarNode) -> bool:
            if other_node is node:
                return False
            if other_node.hidable and not other_node.isVisible():
                return False
            return True

        visible_other_nodes = sum([should_count_node(_node) for _node in self.tab_wallets.root.child_nodes])
        if not visible_other_nodes:
            self._show_default_create_screen()
        # necessary to remove old qt_wallets from memory
        self.rebuild_current_wallet_tab_menu()

    def on_any_wallet_updated(self, update_filter: UpdateFilter) -> None:
        if update_filter.reason == UpdateFilterReason.WalletOpened:
            self.rebuild_current_wallet_tab_menu()
            self.refresh_global_network_map()
        elif update_filter.reason == UpdateFilterReason.WalletClosed:
            self.event_wallet_tab_closed_or_hidden(None)

    def remove_qt_wallet_by_id(self, wallet_id: str) -> None:
        """Remove qt wallet by id."""
        qt_wallet = self.qt_wallets.get(wallet_id)
        if not qt_wallet:
            return
        self._remove_qt_wallet(qt_wallet=qt_wallet)

    def _remove_qt_protowallet(self, qt_protowallet: QTProtoWallet | None) -> None:
        """Remove qt protowallet."""
        if not qt_protowallet:
            return
        for root in self.tab_wallets.roots:
            if root.data == qt_protowallet:
                root.removeNode()

        qt_protowallet.close()
        self.signals.any_wallet_updated.emit(UpdateFilter(reason=UpdateFilterReason.WalletClosed))

    def _remove_qt_wallet(self, qt_wallet: QTWallet | None) -> None:
        """Remove qt wallet."""
        if not qt_wallet:
            return
        self.close_address_dialogs_of_wallet(wallet_id=qt_wallet.wallet.id)
        qt_wallet.save()
        for root in self.tab_wallets.roots:
            if root.data == qt_wallet:
                root.removeNode()
                root.data = None

        self.add_recently_open_wallet(qt_wallet.file_path)

        if self.last_qtwallet == qt_wallet:
            self.last_qtwallet = None
        qt_wallet.close()
        QTWallet.remove_lockfile(wallet_file_path=Path(qt_wallet.file_path))
        self.p2p_listening_update_lists(UpdateFilter())
        self.signals.any_wallet_updated.emit(UpdateFilter(reason=UpdateFilterReason.WalletClosed))
        self.refresh_plugin_notification_bars()
        self.refresh_plugin_update_notification_bar()

    def close_address_dialogs_of_wallet(self, wallet_id: str) -> None:
        """Close the address dialogs of a wallet, so no seed-signing action outlives the wallet."""
        for widget in list(self.attached_widgets):
            if isinstance(widget, address_dialog.AddressDialog) and widget.wallet.id == wallet_id:
                widget.close()

    def add_recently_open_wallet(self, file_path: str) -> None:
        """Add recently open wallet."""
        self.config.add_recently_open_wallet(file_path)
        self.signal_recently_open_wallet_changed.emit(
            list(self.config.recently_open_wallets[self.config.network])
        )

    def remove_all_qt_wallet(self) -> None:
        """Remove all qt wallet."""
        for qt_wallet in self.qt_wallets.copy().values():
            self._remove_qt_wallet(qt_wallet)

    def hide_tab(self, node: SidebarNode[TT]) -> None:
        if not (node.hidable or node.widget == self.welcome_screen):
            return
        # other events
        self.event_wallet_tab_closed_or_hidden(node)

    def close_tab(self, node: SidebarNode[TT]) -> None:
        if node.closable:
            self._close_tab(node)
        else:
            self._hide_tab(node)

    def _hide_tab(self, node: SidebarNode[TT]) -> None:

        if not node.hidable:
            return

        logger.info(self.tr("Hiding tab {name}").format(name=node.title))
        node.hide()

        # other events
        self.event_wallet_tab_closed_or_hidden(node)

    def _close_tab(self, node: SidebarNode[TT]) -> None:
        if not node.closable:
            return

        tab_data = node.data
        if isinstance(tab_data, QTWallet):
            if not question_dialog(
                self.tr("Close wallet {id}?").format(id=tab_data.wallet.id),
                self.tr("Close wallet"),
                true_button=self.tr("Close"),
            ):
                return

            logger.info(f"Closing wallet {tab_data.wallet.id}")
            self._remove_qt_wallet(tab_data)
        elif isinstance(tab_data, QTProtoWallet):
            tab_data.close()
            self._remove_qt_protowallet(tab_data)
        elif isinstance(tab_data, WalletFileImportScreen):
            if tab_data.worker is not None:
                return
            tab_data.setParent(None)
            tab_data.hide()
        elif isinstance(tab_data, UITx_Viewer):
            if isinstance(tab_data.data.data, bdk.Psbt) and question_dialog(
                self.tr("Do you want to save the PSBT {id}?").format(
                    id=short_tx_id(tab_data.data.data.extract_tx().compute_txid())
                ),
                self.tr("Save PSBT?"),
                true_button=self.tr("Save"),
                false_button=QMessageBox.StandardButton.No,
            ):
                tab_data.export_data_simple.button_export_file.export_to_file()
            logger.info(self.tr("Closing tab {name}").format(name=node.title))
            tab_data.close()
        else:
            logger.info(self.tr("Closing tab {name}").format(name=node.title))

        node.removeNode()

        # other events
        self.event_wallet_tab_closed_or_hidden(node)

        del node.data

    def manual_sync(self) -> None:
        """Manual sync."""
        self.sync(reason="Manual sync")

    def sync(self, reason: str) -> None:
        """Sync."""
        logger.info(f"{self.__class__.__name__}.sync {reason=}")
        qt_wallet = self.get_qt_wallet()
        if qt_wallet:
            qt_wallet.sync()

    def _before_close(self):
        if self._before_close_was_run:
            # don't save the config twice
            return
        self.config.last_wallet_files[str(self.config.network)] = [
            qt_wallet.file_path for qt_wallet in self.qt_wallets.values()
        ]

        if self.p2p_listener:
            self.config.network_config.discovered_peers = self.p2p_listener.discovered_peers
        self.write_current_open_txs_to_config()
        self.config.save()

        self.broadcast_coordinator.close()
        if self.p2p_listener:
            self.p2p_listener.stop()
        self.remove_all_qt_wallet()
        self.external_registry.close()
        self.mempool_manager.close()
        if self.global_network_map_widget:
            self.global_network_map_widget.close()
        self.fx.close()

        if self.new_startup_network:
            self.config.network = self.new_startup_network
            self.config.save()

        self._disconnect_all_signals_safely()
        self.tray_controller.hide()

        # 3) On close, save both geometry and (optionally) window state
        self.qsettings.setValue("window/geometry", self.saveGeometry())
        self.qsettings.setValue("window/state", self.saveState())
        self.qsettings.sync()

        self.loop_in_thread.stop()
        logger.info(f"Finished close handling of {self.__class__.__name__}")
        self._before_close_was_run = True

    def closeEvent(self, a0: QCloseEvent | None) -> None:
        """CloseEvent."""
        if not a0:
            return
        if self.wallet_import_in_progress():
            a0.ignore()
            return

        self._before_close()

        super().closeEvent(a0)
        QApplication.closeAllWindows()
        QCoreApplication.quit()

    def _disconnect_all_signals_safely(self) -> None:
        """Disconnect Qt signals while ignoring already deleted Qt objects."""

        try:
            SignalTools.disconnect_all_signals_from(self.signals)
        except RuntimeError:
            logger.exception("Failed to disconnect signals from self.signals during shutdown")

        try:
            SignalTools.disconnect_all_signals_from(self)
        except RuntimeError:
            logger.exception("Failed to disconnect signals from self during shutdown")

    def restart(
        self, new_startup_network: bdk.Network | None = None, restart_command: list[str] | None = None
    ) -> None:
        """Restart application."""
        if self.wallet_import_in_progress():
            return
        args: list[str] = []  #  sys.argv[1:]
        self.new_startup_network = new_startup_network

        self._before_close()
        restart_application(args, restart_command=restart_command)

    def shutdown(self, new_startup_network: bdk.Network | None = None) -> None:
        """Shutdown."""
        if self.wallet_import_in_progress():
            return
        self.new_startup_network = new_startup_network
        QCoreApplication.quit()

    def signal_handler(self, signum: int, frame: FrameType | None) -> None:
        """Signal handler."""
        logger.info(f"Handling signal: {signum}")
        close_event = QCloseEvent()
        self.closeEvent(close_event)
        if close_event.isAccepted():
            logger.info(f"Received signal {signum}, exiting.")
            QCoreApplication.quit()

    def setup_signal_handlers(self) -> None:
        """Setup signal handlers."""
        signals: list[int] = [
            getattr(syssignal, attr)
            for attr in ["SIGTERM", "SIGINT", "SIGHUP", "SIGQUIT"]
            if hasattr(syssignal, attr)
        ]
        for sig in signals:
            syssignal.signal(sig, self.signal_handler)
