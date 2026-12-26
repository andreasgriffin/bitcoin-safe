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

import inspect
import logging
import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

import bdkpython as bdk
import pytest
from PyQt6.QtCore import QEvent, QPoint, QTimer
from PyQt6.QtGui import QContextMenuEvent, QPalette
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from bitcoin_safe.gui.qt.address_dialog import AddressDialog
from bitcoin_safe.gui.qt.bitcoin_quick_receive import BitcoinQuickReceive
from bitcoin_safe.gui.qt.invisible_scroll_area import InvisibleScrollArea
from bitcoin_safe.gui.qt.qr_components.quick_receive import QuickReceive, ReceiveGroup
from bitcoin_safe.gui.qt.qt_wallet import QTWallet
from bitcoin_safe.pythonbdk_types import AddressInfoMin, Balance
from bitcoin_safe.signals import SignalsMin, UpdateFilter, WalletSignals
from bitcoin_safe.theme import create_dark_palette, create_light_palette
from bitcoin_safe.wallet import Wallet

from ...helpers import TestConfig
from ...setup_bitcoin_core import mine_blocks
from .helpers import Shutter, main_window_context

logger = logging.getLogger(__name__)


def _strip_invisible(text: str) -> str:
    # Remove zero-width or BOM characters that can appear in rendered labels.
    return text.replace("\u200b", "").replace("\ufeff", "")


def test_quick_receive_uses_invisible_scroll_area(qtbot: QtBot) -> None:
    widget = QuickReceive()
    qtbot.addWidget(widget)

    assert isinstance(widget.scroll_area, InvisibleScrollArea)
    assert widget.content_widget is widget.scroll_area.content_widget
    assert "border: none;" in widget.scroll_area.styleSheet()


def test_quick_receive_category_menu_and_rows(qtbot: QtBot) -> None:
    widget = QuickReceive()
    qtbot.addWidget(widget)
    groups = [
        ReceiveGroup(category, AddressInfoMin(address, 0, bdk.KeychainKind.EXTERNAL), address)
        for category, address in (
            ("Default", "bcrt1qdleexg0p4f0v88a4f5sdcw36xuqet"),
            ("Business", "bcrt1q3uhy5wf5p0f4a4k8dnv2gh06qct0"),
        )
    ]
    for group in groups:
        widget.add_box(group)
    widget.resize(250, 200)
    widget.show()
    qtbot.waitExposed(widget)

    assert groups[0].geometry().bottom() < groups[1].geometry().top()
    assert all(group.details_button.isVisible() and group.label.width() > 0 for group in groups)
    assert all(group.label.text() == group.address for group in groups)
    qtbot.waitUntil(lambda: groups[0].actions_widget.y() > groups[0].title.mapTo(groups[0], QPoint()).y())
    widget.resize(460, 200)
    qtbot.waitUntil(lambda: groups[0].actions_widget.y() < groups[0].label.mapTo(groups[0], QPoint()).y())
    assert groups[0].qr_code.svg_renderers[0].isValid()

    def close_qr_dialog() -> None:
        assert groups[0].qr_code.enlarged_image.isVisible()
        groups[0].qr_code.enlarged_image.accept()

    QTimer.singleShot(0, close_qr_dialog)
    groups[0].qr_button.click()

    for target in (groups[0].category_icon, groups[0].title):
        point = target.rect().center()
        event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, target.mapToGlobal(point))
        QApplication.sendEvent(target, event)
        assert widget.category_menu.isVisible()
        widget.category_menu.hide()

    with qtbot.waitSignal(widget.signal_add_category_requested):
        widget.add_category_action.trigger()
    with qtbot.waitSignal(widget.signal_manage_categories_requested):
        widget.manage_categories_action.trigger()

    widget.set_manage_categories_visible(False)
    widget.show_category_menu(QPoint(0, 0))
    assert not widget.category_menu.isVisible()
    assert not widget.manage_categories_button.isVisible()


def test_quick_receive_rethemes_with_application_palette(qapp: QApplication, qtbot: QtBot) -> None:
    original_palette = QPalette(qapp.palette())
    widget = QuickReceive()
    qtbot.addWidget(widget)
    widget.show()
    try:
        for palette in (create_light_palette(original_palette), create_dark_palette(original_palette)):
            qapp.setPalette(palette)
            QApplication.sendEvent(widget, QEvent(QEvent.Type.ApplicationPaletteChange))
            assert not widget.styleSheet()
            assert not widget.header_icon.pixmap().isNull()
    finally:
        qapp.setPalette(original_palette)


def test_funded_address_summary_updates_for_multiple_categories(qtbot: QtBot) -> None:
    wallet = MagicMock(spec=Wallet)
    wallet.labels = MagicMock()
    wallet.labels.categories = ["Default"]
    wallet.get_receiving_addresses.return_value = ["receive", "empty"]
    wallet.get_change_addresses.return_value = ["change"]
    wallet.get_address_balances.return_value = {
        "receive": Balance(confirmed=100),
        "empty": Balance(),
        "change": Balance(untrusted_pending=50),
    }
    signals = WalletSignals()
    widget = BitcoinQuickReceive(signals, wallet, SignalsMin())
    qtbot.addWidget(widget)
    widget.resize(250, 250)
    widget.show()
    signals.updated.emit(UpdateFilter(addresses=["another address"]))
    assert widget.funded_summary.isVisible()
    assert widget.funded_receive_count.text() == "1"
    assert widget.funded_change_count.text() == "1"
    assert widget.funded_receive_button.isVisible()
    assert widget.funded_change_button.isVisible()
    assert widget.funded_summary.width() <= widget.scroll_area.viewport().width()

    wallet.get_address_balances.return_value = {"change": Balance(confirmed=50)}
    signals.updated.emit(UpdateFilter(addresses=["receive"]))
    assert widget.funded_receive_count.text() == "0"
    assert widget.funded_change_count.text() == "1"
    assert not widget.funded_receive_button.isVisible()
    assert widget.funded_change_button.isVisible()

    wallet.get_address_balances.return_value = {"receive": Balance(confirmed=100)}
    signals.updated.emit(UpdateFilter(addresses=["change"]))
    assert widget.funded_receive_button.isVisible()
    assert not widget.funded_change_button.isVisible()

    wallet.get_address_balances.return_value = {}
    signals.updated.emit(UpdateFilter(addresses=["receive"]))
    assert not widget.funded_summary.isVisible()

    wallet.get_address_balances.return_value = {"receive": Balance(confirmed=100)}
    signals.updated.emit(UpdateFilter(addresses=["receive"]))
    assert widget.funded_summary.isVisible()
    assert widget.funded_receive_button.isVisible()
    assert not widget.funded_change_button.isVisible()

    wallet.labels.categories.append("Business")
    wallet.get_address_balances.return_value = {
        "receive": Balance(confirmed=100),
        "change": Balance(confirmed=50),
    }
    signals.updated.emit(UpdateFilter())
    assert widget.funded_summary.isVisible()
    assert widget.funded_receive_button.isVisible()
    assert widget.funded_change_button.isVisible()
    assert widget.funded_receive_count.text() == "1"
    assert widget.funded_change_count.text() == "1"
    assert widget.funded_receive_title.text() == "Funded receive addresses"


@pytest.mark.marker_qt_3
def test_quick_receive_copy_and_next_address(
    qapp: QApplication,
    qtbot: QtBot,
    mytest_start_time: datetime,
    test_config: TestConfig,
    bitcoin_core: Path,
    wallet_file: str = "0.2.0.wallet",
) -> None:
    """Test quick receive renders QR, copies address, and advances to next address."""
    frame = inspect.currentframe()
    assert frame
    shutter = Shutter(qtbot, name=f"{mytest_start_time.timestamp()}_{inspect.getframeinfo(frame).function}")

    shutter.create_symlink(test_config=test_config)
    mine_blocks(bitcoin_core)
    with main_window_context(test_config=test_config) as main_window:
        # Wait for the main window to render before interacting.
        QTest.qWaitForWindowExposed(main_window, timeout=10_000)  # type: ignore
        assert main_window.windowTitle() == "Bitcoin-Safe - REGTEST"

        shutter.save(main_window)

        # Copy fixture wallet into a temp path so we can modify it safely.
        temp_dir = Path(tempfile.mkdtemp()) / wallet_file
        wallet_path = Path("tests") / "data" / wallet_file
        shutil.copy(str(wallet_path), str(temp_dir))

        # Open the wallet and navigate to a stable tab before inspecting quick receive.
        qt_wallet = main_window.open_wallet(str(temp_dir))
        assert isinstance(qt_wallet, QTWallet)

        qt_wallet.tabs.setCurrentWidget(qt_wallet.history_tab)
        qtbot.waitUntil(lambda: qt_wallet.tabs.currentWidget() is qt_wallet.history_tab, timeout=5_000)

        quick_receive = qt_wallet.quick_receive
        # The initial-sync overlay can hide the receive panel while its boxes are
        # already populated. Wait until the controls can actually be used.
        qtbot.waitUntil(
            lambda: (
                bool(quick_receive.group_boxes)
                and quick_receive.isVisible()
                and quick_receive.group_boxes[0].copy_button.isVisible()
            ),
            timeout=30_000,
        )

        group_box = quick_receive.group_boxes[0]
        assert isinstance(group_box, ReceiveGroup)

        shutter.save(main_window)

        # Label should display the exact receive address (minus invisible chars).
        label_address = _strip_invisible(group_box.label.text())
        assert label_address == group_box.address

        # Ensure the QR widget is visible so rendering can occur.
        quick_receive.scroll_area.ensureWidgetVisible(group_box)
        QTest.qWait(200)
        QApplication.processEvents()

        def qr_ready() -> bool:
            # QR is "ready" if visible in viewport or an SVG renderer is valid.
            viewport = quick_receive.scroll_area.viewport()
            visible_in_viewport = bool(viewport) and group_box.qr_code.isVisibleTo(viewport)
            renderer_ready = (
                bool(group_box.qr_code.svg_renderers) and group_box.qr_code.svg_renderers[0].isValid()
            )
            return visible_in_viewport or renderer_ready

        qtbot.waitUntil(qr_ready, timeout=10_000)
        assert group_box.qr_code.svg_renderers
        assert group_box.qr_code.svg_renderers[0].isValid()

        # Sync updates can replace the box while the event loop is running.
        group_box = quick_receive.group_boxes[0]

        # Address details use the same dialog as the address list.
        with qtbot.waitSignal(qt_wallet.wallet_signals.show_address) as details_signal:
            group_box.details_button.click()
        assert details_signal.args == [group_box.address, qt_wallet.wallet.id]
        dialogs = [window for window in QApplication.topLevelWidgets() if isinstance(window, AddressDialog)]
        assert any(dialog.isVisible() for dialog in dialogs)
        main_window.close_address_dialogs_of_wallet(qt_wallet.wallet.id)

        # Copy button should place the address on the clipboard.
        clipboard = QApplication.clipboard()
        assert clipboard
        group_box.copy_button.click()
        qtbot.waitUntil(lambda: clipboard.text() == group_box.address, timeout=5_000)

        # "Force new" should advance to a different unused address.
        group_box = quick_receive.group_boxes[0]
        previous_address = group_box.address
        group_box.force_new_button.click()

        def address_updated() -> bool:
            if not quick_receive.group_boxes:
                return False
            return quick_receive.group_boxes[0].address != previous_address

        qtbot.waitUntil(address_updated, timeout=10_000)
        shutter.save(main_window)
