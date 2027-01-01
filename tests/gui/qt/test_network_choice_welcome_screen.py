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

from pathlib import Path
from unittest.mock import Mock

import bdkpython as bdk
import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from bitcoin_safe.gui.qt.main import MainWindow, should_show_network_choice_welcome_screen
from bitcoin_safe.network_config import P2pListenerType
from bitcoin_safe.pythonbdk_types import BlockchainType

from ...helpers import TestConfig
from .helpers import main_window_context


def _set_mainnet(config: TestConfig) -> None:
    config.network = bdk.Network.BITCOIN
    Path(config.wallet_dir).mkdir(parents=True, exist_ok=True)


def _add_recent_wallet(config: TestConfig, wallet_name: str = "existing.wallet") -> str:
    wallet_path = Path(config.wallet_dir) / wallet_name
    wallet_path.touch()
    config.add_recently_open_wallet(str(wallet_path))
    return str(wallet_path)


def _disable_p2p_init(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("bitcoin_safe.gui.qt.main.delayed_execution", lambda f, parent, delay=10: None)
    monkeypatch.setattr(
        "bitcoin_safe.gui.qt.main.MainWindow.init_p2p_listening",
        lambda self: setattr(self, "p2p_listener", None),
    )


@pytest.mark.parametrize("p2p_type", [P2pListenerType.automatic, P2pListenerType.deactive])
@pytest.mark.parametrize(
    ("proxy_url", "server_type"),
    [
        ("ftp://alice:secret@localhost:9050", BlockchainType.Electrum),
        ("socks5h://localhost:bad", BlockchainType.Electrum),
        ("http://localhost:8080", BlockchainType.CompactBlockFilter),
        ("http://localhost:8080", BlockchainType.Electrum),
        ("socks5://alice:secret@localhost:9050", BlockchainType.CompactBlockFilter),
    ],
)
def test_startup_removes_invalid_saved_proxy_before_initializing_network(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    p2p_type: P2pListenerType,
    proxy_url: str,
    server_type: BlockchainType,
) -> None:
    del qapp
    monkeypatch.setattr(TestConfig, "config_dir", tmp_path)
    monkeypatch.setattr(TestConfig, "config_file", tmp_path / "config.conf")
    monkeypatch.setattr("bitcoin_safe.gui.qt.main.delayed_execution", lambda f, parent, delay=10: None)
    start_listener = Mock()
    monkeypatch.setattr("bitcoin_safe.gui.qt.main.P2pListener.start", start_listener)
    ask_shutdown = Mock(return_value=False)
    monkeypatch.setattr("bitcoin_safe.gui.qt.main.question_dialog", ask_shutdown)
    config = TestConfig()
    config.network = bdk.Network.REGTEST
    config.network_config.proxy_url = proxy_url
    config.network_config.server_type = server_type
    config.network_config.p2p_listener_type = p2p_type
    config.save()
    loaded_config = TestConfig.from_file()

    with main_window_context(test_config=loaded_config):
        assert loaded_config.network_config.proxy_url is None
        assert TestConfig.from_file().network_config.proxy_url is None
        ask_shutdown.assert_called_once()
        message = ask_shutdown.call_args.args[0]
        assert "invalid" in message and "without a proxy" in message and "shut down" in message
        assert "alice" not in message and "secret" not in message
        if p2p_type == P2pListenerType.automatic:
            assert start_listener.call_args.kwargs["proxy_info"] is None
        else:
            start_listener.assert_not_called()


def test_startup_preserves_valid_saved_proxy(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del qapp
    monkeypatch.setattr(TestConfig, "config_dir", tmp_path)
    monkeypatch.setattr(TestConfig, "config_file", tmp_path / "config.conf")
    monkeypatch.setattr("bitcoin_safe.gui.qt.main.delayed_execution", lambda f, parent, delay=10: None)
    monkeypatch.setattr("bitcoin_safe.gui.qt.main.P2pListener.start", Mock())
    ask_shutdown = Mock()
    monkeypatch.setattr("bitcoin_safe.gui.qt.main.question_dialog", ask_shutdown)
    config = TestConfig()
    config.network = bdk.Network.REGTEST
    config.network_config.server_type = BlockchainType.Electrum
    config.network_config.proxy_url = "socks5h://alice:secret@localhost:9050"
    config.save()
    loaded_config = TestConfig.from_file()

    with main_window_context(test_config=loaded_config):
        assert loaded_config.network_config.proxy_url == "socks5h://alice:secret@localhost:9050"
        assert TestConfig.from_file().network_config.proxy_url == loaded_config.network_config.proxy_url
        ask_shutdown.assert_not_called()


@pytest.mark.parametrize("answer", [True, None])
def test_invalid_proxy_shutdown_saves_config_before_network_starts(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: bool | None
) -> None:
    del qapp
    monkeypatch.setattr(TestConfig, "config_dir", tmp_path)
    monkeypatch.setattr(TestConfig, "config_file", tmp_path / "config.conf")
    ask_shutdown = Mock(return_value=answer)
    monkeypatch.setattr("bitcoin_safe.gui.qt.main.question_dialog", ask_shutdown)
    fx = Mock()
    monkeypatch.setattr("bitcoin_safe.gui.qt.main.FX", fx)
    config = TestConfig()
    config.network = bdk.Network.REGTEST
    config.network_config.proxy_url = "ftp://localhost:9050"
    config.save()

    with pytest.raises(SystemExit) as exc:
        MainWindow(config=TestConfig.from_file())

    assert exc.value.code == 0
    assert TestConfig.from_file().network_config.proxy_url is None
    ask_shutdown.assert_called_once()
    fx.assert_not_called()


def test_should_show_network_choice_welcome_screen_on_mainnet_without_recent_wallets(
    test_config_main_chain: TestConfig,
) -> None:
    _set_mainnet(test_config_main_chain)

    assert should_show_network_choice_welcome_screen(test_config_main_chain) is True


def test_should_not_show_network_choice_welcome_screen_when_mainnet_has_recent_wallets(
    test_config_main_chain: TestConfig,
) -> None:
    _set_mainnet(test_config_main_chain)
    _add_recent_wallet(test_config_main_chain)

    assert should_show_network_choice_welcome_screen(test_config_main_chain) is False


def test_should_not_show_network_choice_welcome_screen_on_signet(
    test_config_main_chain: TestConfig,
) -> None:
    test_config_main_chain.network = bdk.Network.SIGNET

    assert should_show_network_choice_welcome_screen(test_config_main_chain) is False


@pytest.mark.marker_qt_1
def test_load_last_state_shows_network_choice_screen_for_mainnet_first_run(
    qapp: QApplication,
    qtbot: QtBot,
    test_config_main_chain: TestConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    del qapp
    _set_mainnet(test_config_main_chain)
    _disable_p2p_init(monkeypatch)

    with main_window_context(test_config=test_config_main_chain) as main_window:
        QTest.qWaitForWindowExposed(main_window, timeout=10000)  # type: ignore

        main_window.load_last_state()

        assert main_window.tab_wallets.root.findNodeByWidget(main_window.network_choice_welcome_screen)
        assert not main_window.tab_wallets.root.findNodeByWidget(main_window.welcome_screen)


@pytest.mark.marker_qt_1
def test_load_last_state_shows_existing_welcome_screen_when_mainnet_has_recent_wallets(
    qapp: QApplication,
    qtbot: QtBot,
    test_config_main_chain: TestConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    del qapp, qtbot
    _set_mainnet(test_config_main_chain)
    _add_recent_wallet(test_config_main_chain)
    _disable_p2p_init(monkeypatch)

    with main_window_context(test_config=test_config_main_chain) as main_window:
        QTest.qWaitForWindowExposed(main_window, timeout=10000)  # type: ignore

        main_window.load_last_state()

        assert main_window.tab_wallets.root.findNodeByWidget(main_window.welcome_screen)
        assert not main_window.tab_wallets.root.findNodeByWidget(main_window.network_choice_welcome_screen)


@pytest.mark.marker_qt_1
def test_new_wallet_shows_network_choice_screen_for_mainnet_first_run(
    qapp: QApplication,
    qtbot: QtBot,
    test_config_main_chain: TestConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    del qapp, qtbot
    _set_mainnet(test_config_main_chain)
    _disable_p2p_init(monkeypatch)

    with main_window_context(test_config=test_config_main_chain) as main_window:
        QTest.qWaitForWindowExposed(main_window, timeout=10000)  # type: ignore

        main_window.new_wallet()

        assert main_window.tab_wallets.root.findNodeByWidget(main_window.network_choice_welcome_screen)
        assert not main_window.tab_wallets.root.findNodeByWidget(main_window.welcome_screen)


@pytest.mark.marker_qt_1
def test_network_choice_secure_wallet_opens_existing_welcome_screen(
    qapp: QApplication,
    qtbot: QtBot,
    test_config_main_chain: TestConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    del qapp
    _set_mainnet(test_config_main_chain)
    _disable_p2p_init(monkeypatch)

    with main_window_context(test_config=test_config_main_chain) as main_window:
        QTest.qWaitForWindowExposed(main_window, timeout=10000)  # type: ignore

        main_window.new_wallet()
        qtbot.mouseClick(
            main_window.network_choice_welcome_screen.card_secure_wallet,
            Qt.MouseButton.LeftButton,
        )

        assert main_window.tab_wallets.root.findNodeByWidget(main_window.welcome_screen)
        assert not main_window.tab_wallets.root.findNodeByWidget(main_window.network_choice_welcome_screen)
        assert main_window.welcome_screen.wallet_name == main_window.make_default_wallet_id()


@pytest.mark.marker_qt_1
def test_network_choice_safe_playground_restarts_into_signet(
    qapp: QApplication,
    qtbot: QtBot,
    test_config_main_chain: TestConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    del qapp
    _set_mainnet(test_config_main_chain)
    _disable_p2p_init(monkeypatch)

    with main_window_context(test_config=test_config_main_chain) as main_window:
        QTest.qWaitForWindowExposed(main_window, timeout=10000)  # type: ignore
        restart_mock = Mock()
        monkeypatch.setattr(main_window, "restart", restart_mock)

        main_window.new_wallet()
        qtbot.mouseClick(
            main_window.network_choice_welcome_screen.card_safe_playground,
            Qt.MouseButton.LeftButton,
        )

        restart_mock.assert_called_once_with(new_startup_network=bdk.Network.SIGNET)
