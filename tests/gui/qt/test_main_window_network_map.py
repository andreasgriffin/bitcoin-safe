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

import logging
from unittest.mock import Mock

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from bitcoin_safe.gui.qt.cbf_progress_bar import CBFProgressBar
from bitcoin_safe.gui.qt.main import MainWindow
from bitcoin_safe.gui.qt.network_map_widget import NetworkMapWidget
from bitcoin_safe.gui.qt.qt_wallet import QTWallet
from bitcoin_safe.network_config import P2pListenerType

from ...helpers import TestConfig
from .helpers import main_window_context


def test_network_map_tool_tab_is_lazy_and_reusable(qtbot: QtBot, test_config: TestConfig) -> None:
    with main_window_context(test_config=test_config) as main_window:
        assert main_window.global_network_map_widget is None

        progress_bar = CBFProgressBar(config=test_config)
        qtbot.addWidget(progress_bar)
        assert not progress_bar.actions()
        progress_bar.enable_network_map_menu()
        progress_bar.enable_network_map_menu()  # Reused history toolbar must not duplicate the action.
        assert progress_bar.contextMenuPolicy() == Qt.ContextMenuPolicy.ActionsContextMenu
        (action,) = progress_bar.actions()
        assert action.text() == progress_bar.tr("Open Network Map")
        progress_bar.signal_request_open_network_map.connect(main_window.open_network_map)
        action.trigger()
        QApplication.processEvents()

        first_widget = main_window.global_network_map_widget
        assert isinstance(first_widget, NetworkMapWidget)
        assert main_window.global_network_map_node is not None
        assert main_window.tab_wallets.root.findNodeByWidget(first_widget) is not None

        main_window.open_network_map()
        QApplication.processEvents()

        assert main_window.global_network_map_widget is first_widget
        assert [node for node in main_window.tab_wallets.roots if node.widget is first_widget] == [
            main_window.global_network_map_node
        ]

        node = main_window.global_network_map_node
        assert node is not None
        main_window.close_tab(node)
        QApplication.processEvents()

        assert main_window.global_network_map_widget is first_widget
        assert main_window.global_network_map_node is node
        assert not node.isVisible()

        main_window.open_network_map()
        QApplication.processEvents()

        assert isinstance(main_window.global_network_map_widget, NetworkMapWidget)
        assert main_window.global_network_map_widget is first_widget
        assert main_window.global_network_map_node is node
        assert node.isVisible()
        assert [root for root in main_window.tab_wallets.roots if root.widget is first_widget] == [node]

        main_window.refresh_global_network_map()
        QApplication.processEvents()


@pytest.mark.parametrize(
    ("proxy_url", "expected"),
    [
        ("socks5h://alice:secret@proxy.example:9050", "proxy.example:9050"),
        ("socks5h://ali%40ce:p%3Aass@[::1]:9050", "[::1]:9050"),
        ("socks5h://alice:secret@proxy.example:bad", "invalid proxy"),
        (None, "Monitoring the p2p bitcoin network"),
    ],
)
def test_wallet_tooltip_and_log_do_not_expose_proxy_credentials(
    caplog: pytest.LogCaptureFixture, proxy_url: str | None, expected: str
) -> None:
    test_config = TestConfig()
    test_config.network_config.proxy_url = proxy_url
    test_config.network_config.p2p_listener_type = P2pListenerType.automatic
    wallet = Mock(spec=QTWallet)
    root = Mock()
    root.data = wallet
    window = Mock()
    window.config = test_config
    window.tab_wallets.roots = [root]
    window.tr.side_effect = lambda text: text

    with caplog.at_level(logging.DEBUG, logger="bitcoin_safe.gui.qt.main"):
        MainWindow.on_set_tab_properties(window, wallet, "Wallet", "connected.svg", "Connected")

    tooltip = root.setToolTip.call_args.args[0]
    assert expected in tooltip
    assert expected in caplog.text
    for secret in ("alice", "secret", "ali%40ce", "p%3Aass"):
        assert secret not in tooltip
        assert secret not in caplog.text
