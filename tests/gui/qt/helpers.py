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

import gc
import inspect
import json
import logging
import os
import platform
import re
import shutil
from collections.abc import Callable, Generator
from contextlib import contextmanager
from datetime import datetime
from functools import partial
from pathlib import Path
from time import monotonic, sleep
from typing import Any
from unittest.mock import patch

import bdkpython as bdk
import objgraph
import pytest
from PyQt6 import QtCore
from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QAction
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QDialogButtonBox,
    QFileDialog,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QWidget,
)
from pytestqt.qtbot import QtBot

from bitcoin_safe.config import UserConfig
from bitcoin_safe.gui.qt.dialogs import PasswordCreation, WalletIdDialog
from bitcoin_safe.gui.qt.keystore_ui import KeyStoreUI
from bitcoin_safe.gui.qt.main import MainWindow
from bitcoin_safe.gui.qt.qt_wallet import QTProtoWallet, QTWallet
from bitcoin_safe.gui.qt.tx_signing_steps import TxSigningDeviceList
from bitcoin_safe.gui.qt.ui_tx.ui_tx_viewer import UITx_Viewer
from bitcoin_safe.hardware_signers import HardwareSigners
from bitcoin_safe.wallet import TxStatus

from ...faucet import Faucet
from ...helpers import TestConfig
from ...util import wait_for_sync

logger = logging.getLogger(__name__)


def select_manual_entry_signer(key: KeyStoreUI) -> None:
    """Select the generic signer to enable direct manual entry in tests."""
    key.select_hardware_signer(HardwareSigners.generic)


def get_current_test_name() -> str | None:
    """Traverse the call stack and return the name of the current test function."""
    stack = inspect.stack()
    for frame_info in stack:
        function_name = frame_info.function
        if function_name.startswith("test_"):
            return function_name
    return None


@pytest.fixture(scope="session")
def mytest_start_time() -> datetime:
    """Fixture to capture the start time of the test session."""
    return datetime.now()


@contextmanager
def main_window_context(test_config: UserConfig) -> Generator[MainWindow, None, None]:
    """Context manager that manages the MainWindow lifecycle."""
    # regularly collect garbage to detect unattached objects in test
    garbe_collect_timer = QTimer()
    garbe_collect_timer.timeout.connect(gc.collect)  # connect signal to slot
    garbe_collect_timer.start(100)  # 100 ms interval

    window = MainWindow(config=test_config)
    window.show()
    try:
        yield window
    finally:
        with patch("bitcoin_safe.gui.qt.main.question_dialog", return_value=True):
            window.close()


# Define a Type Variable


class Shutter:
    def __init__(self, qtbot: QtBot, name: str) -> None:
        """Initialize instance."""
        self.qtbot = qtbot
        self.name = name

    def save(self, widget: QWidget, delay: float = 0.2) -> None:
        """Save."""
        QApplication.processEvents()
        sleep(delay)
        QApplication.processEvents()
        self.save_screenshot(widget, self.qtbot, self.name)

    @staticmethod
    def directory(name: str) -> Path:
        """Saves a screenshot of the given main window using qtbot to the 'screenshots'
        directory with a timestamp."""
        # Ensure the 'screenshots' directory exists
        screenshots_dir = Path("tests") / "output" / f"screenshots_{name}"
        screenshots_dir.mkdir(exist_ok=True, parents=True)
        return screenshots_dir

    def used_directory(self) -> Path:
        """Used directory."""
        return Shutter.directory(self.name)

    @staticmethod
    def save_screenshot(widget: QMainWindow, qtbot: QtBot, name: str) -> Path:
        """Saves a screenshot of the given main window using qtbot to the 'screenshots'
        directory with a timestamp."""
        # Ensure the 'screenshots' directory exists
        screenshots_dir = Shutter.directory(name)

        # Take a screenshot using qtbot, which returns the path to the temporary saved file
        temp_filepath: Path = qtbot.screenshot(widget)
        final_filepath = (
            screenshots_dir / f"{datetime.now().timestamp()}_{get_current_test_name()}_{temp_filepath.name}"
        )

        # Copy the screenshot from the temporary location to the desired directory
        shutil.move(str(temp_filepath), str(final_filepath))

        return final_filepath

    def create_symlink(self, test_config: UserConfig) -> None:
        """Create symlink."""
        screenshots_dir = Shutter.directory(self.name)
        link_name = screenshots_dir / "config_dir"

        if platform.system() == "Windows":
            # Use mklink to create a directory junction on Windows
            if os.system(f'mklink /J "{link_name}" "{test_config.config_dir}"') != 0:
                raise OSError(
                    f"Failed to create directory junction from {link_name} to {test_config.config_dir}"
                )
        else:
            link_name.symlink_to(test_config.config_dir)


def fund_wallet(
    qtbot: QtBot, faucet: Faucet, qt_wallet: QTWallet, amount: int, address: str | None = None
) -> str:
    """Fund wallet."""
    address = address if address else str(qt_wallet.wallet.get_address().address)
    tx = faucet.send(destination_address=address, amount=amount, qtbot=qtbot)
    wait_for_sync(wallet=qt_wallet, txid=str(tx.compute_txid()), timeout=60_000, qtbot=qtbot)
    return address


def setup_single_sig_wallet(
    main_window: MainWindow,
    qtbot: QtBot,
    shutter: Shutter,
    test_config: TestConfig,
    wallet_name: str,
    seed: str,
) -> QTWallet:
    """Create and save a single-sig wallet in the main window."""

    def on_wallet_id_dialog(dialog: WalletIdDialog) -> None:
        shutter.save(dialog)
        dialog.name_input.setText(wallet_name)
        dialog.buttonbox.button(QDialogButtonBox.StandardButton.Ok).click()

    do_modal_click(
        main_window.welcome_screen.pushButton_custom_wallet,
        on_wallet_id_dialog,
        qtbot,
        cls=WalletIdDialog,
    )

    qt_protowallet = main_window.tab_wallets.root.findNodeByTitle(wallet_name).data
    assert isinstance(qt_protowallet, QTProtoWallet)

    qt_protowallet.wallet_descriptor_ui.spin_req.setValue(1)
    qt_protowallet.wallet_descriptor_ui.spin_signers.setValue(1)
    key = list(qt_protowallet.wallet_descriptor_ui.keystore_uis.getAllTabData().values())[0]
    select_manual_entry_signer(key)
    key.edit_seed.setText(seed)
    shutter.save(main_window)

    save_wallet(
        test_config=test_config,
        wallet_name=wallet_name,
        save_button=get_apply_button(qt_protowallet.wallet_descriptor_ui.button_box),
    )

    qt_wallet = main_window.tab_wallets.root.findNodeByTitle(wallet_name).data
    assert isinstance(qt_wallet, QTWallet)
    return qt_wallet


def sign_tx(qtbot: QtBot, shutter: Shutter, viewer: UITx_Viewer, qt_wallet: QTWallet) -> None:
    """Sign tx."""
    assert viewer.button_send.isVisible()
    assert not viewer.button_send.isEnabled()
    shutter.save(viewer)

    assert viewer.tx_singning_steps
    importers = list(viewer.tx_singning_steps.signature_importer_dict.values())[0]
    assert [importer.__class__.__name__ for importer in importers] == [
        "SignatureImporterWallet",
        "SignatureImporterQR",
        "SignatureImporterFile",
        "SignatureImporterClipboard",
        "SignatureImporterUSB",
    ]

    for _ in qt_wallet.wallet.keystores:
        if viewer.button_send.isEnabled():
            break
        assert viewer.tx_singning_steps
        widget = viewer.tx_singning_steps.stacked_widget.currentWidget()
        assert isinstance(widget, TxSigningDeviceList)
        seed_card = next(
            card
            for card in widget.cards
            if card.device.has_seed and not card.device.signature_available and card.guidance.expandable
        )
        seed_card.expand()
        seed_button = next(
            button for button in seed_card.findChildren(QPushButton) if button.text() == "Sign now"
        )
        seed_importer = seed_card._wallet_importer()
        assert seed_importer and seed_button.isEnabled()
        with qtbot.waitSignal(seed_importer.signal_signature_added, timeout=10_000):
            seed_button.click()

    assert viewer.button_send.isVisible() and viewer.button_send.isEnabled()

    # send it away now
    shutter.save(viewer)


def broadcast_tx(qtbot: QtBot, shutter: Shutter, viewer: UITx_Viewer, qt_wallet: QTWallet) -> None:
    # send it away now
    """Broadcast tx."""
    shutter.save(viewer)

    viewer.button_send.click()
    if isinstance((tx := viewer.data.data), bdk.Transaction):
        txid = str(tx.compute_txid())

        def is_in_mempool():
            QApplication.processEvents()
            qtbot.wait(100)  # to allow the ui to update
            return TxStatus.from_wallet(txid=txid, wallet=qt_wallet.wallet).is_in_mempool()

        qtbot.waitUntil(is_in_mempool, timeout=40_000)
        qtbot.wait(1000)  # to allow the ui to update

    shutter.save(viewer)


def _get_widget_top_level[T: QWidget](cls: type[T], title: str | None = None) -> T | None:
    """Find the top-level widget of the specified class and title among the active
    widgets.

    Args:
    cls (QWidget): The class type to look for.
    title (str): The window title to match. Optional.

    Returns:
    QWidget or False: The widget if found, otherwise False.
    """
    for widget in QApplication.topLevelWidgets():
        logger.debug(str(widget))
        # Check instance and, if a title is provided, whether the title matches
        if (
            isinstance(widget, cls)
            and (title is None or widget.windowTitle() == title)
            and widget.isVisible()
        ):
            print(f'Widget {widget} of class {cls} with title "{widget.windowTitle()}" is open.')
            return widget

    print(f'No open widget found of class {cls} with title "{title}".')
    return None


def get_widget_top_level[T: QWidget](
    cls: type[T], qtbot: QtBot, title: str | None = None, wait: bool = True, timeout: int = 10_000
) -> T | None:
    """Find the top-level widget of the specified class and title among the active
    widgets.

    Args:
    cls (QWidget): The class type to look for.
    title (str): The window title to match. Optional.

    Returns:
    QWidget or False: The widget if found, otherwise False.
    """
    deadline = monotonic() + timeout / 1000.0
    while True:
        QApplication.processEvents()
        widget = _get_widget_top_level(cls=cls)
        if widget:
            return widget
        if monotonic() >= deadline:
            raise TimeoutError(f"Timed out waiting for top-level widget {cls.__name__}")
        sleep(0.01)


def do_modal_click[T: QWidget](
    click_pushbutton: Callable | QWidget | QAction,
    on_open: Callable[[T], None],
    qtbot: QtBot,
    button: QtCore.Qt.MouseButton = QtCore.Qt.MouseButton.LeftButton,
    cls: type[T] = QWidget,
    timeout=5000,
    timer_delay=500,
) -> None:
    """Do modal click."""
    dialog_was_opened = False

    def click() -> None:
        """Click."""
        QApplication.processEvents()
        print("\nwaiting for is_dialog_open")

        try:
            dialog = get_widget_top_level(cls=cls, qtbot=qtbot, timeout=timeout)
            nonlocal dialog_was_opened
            dialog_was_opened = True
        except Exception as e:
            logger.error(f"Failed to get {cls.__name__}")
            raise e
        assert dialog, f"Failed to get {cls.__name__}"

        print("is_dialog_open = True")
        print("Do on_open")
        on_open(dialog)

    QtCore.QTimer.singleShot(timer_delay, click)
    if callable(click_pushbutton):
        click_pushbutton()
    elif isinstance(click_pushbutton, QAction):
        click_pushbutton.trigger()
    else:
        qtbot.mouseClick(click_pushbutton, button)

    deadline = monotonic() + 10.0
    while not dialog_was_opened:
        QApplication.processEvents()
        if dialog_was_opened:
            break
        if monotonic() >= deadline:
            raise TimeoutError(f"Timed out waiting for modal dialog {cls.__name__}")
        sleep(0.01)


def get_called_args_message_box(
    patch_str: str,
    click_pushbutton: QPushButton,
    repeat_clicking_until_message_box_called=False,
    max_attempts: int = 100,
) -> list[Any]:
    """Get called args message box."""
    with patch(patch_str) as mock_message:
        attempts = 0
        while not mock_message.called:
            click_pushbutton.click()
            QApplication.processEvents()
            sleep(0.2)
            if not repeat_clicking_until_message_box_called:
                break
            attempts += 1
            if attempts >= max_attempts:
                raise TimeoutError(f"{patch_str} was not called after {attempts} attempts")

        called_args, called_kwargs = mock_message.call_args
        return called_args


def simulate_user_response(
    main_window: QMainWindow, qtbot: QtBot, button_type: QMessageBox.StandardButton
) -> bool | None:
    # You have to find the dialog window among the active widgets
    """Simulate user response."""
    for widget in QApplication.topLevelWidgets():
        if isinstance(widget, QMessageBox):
            # Simulate clicking 'Yes'
            print("do click")
            qtbot.mouseClick(widget.button(button_type), QtCore.Qt.MouseButton.LeftButton)
            return True
    return None


def type_text_in_edit(text: str, edit: QLineEdit | QTextEdit) -> None:
    """Simulate typing text into a QLineEdit or QTextEdit widget.

    :param text: The text to type into the edit widget.
    :param edit: The QLineEdit or QTextEdit widget where the text will be typed.
    """
    edit.setFocus()
    QApplication.processEvents()

    # Ensure the widget has focus
    if not edit.hasFocus():
        edit.setFocus()
        QApplication.processEvents()

    # Simulate typing each character
    for char in text:
        QTest.keyClick(edit, char)
        QApplication.processEvents()


def save_wallet(
    test_config: UserConfig,
    wallet_name: str,
    save_button: QAbstractButton,
    password: str | None = None,
    qtbot: QtBot | None = None,
) -> Path:
    """Save wallet."""
    wallet_file = Path(test_config.config_dir) / f"{wallet_name}.wallet"
    with patch.object(
        QFileDialog, "getSaveFileName", return_value=(str(wallet_file), "All Files (*)")
    ) as mock_open:
        if password is None:
            with patch.object(PasswordCreation, "get_password", return_value="") as mock_password:
                save_button.click()

                QApplication.processEvents()
                mock_password.assert_called_once()
        else:
            assert qtbot is not None

            def enter_password(dialog: PasswordCreation) -> None:
                dialog.password_input1.setText(password)
                dialog.password_input2.setText(password)
                dialog.submit_button.click()

            do_modal_click(save_button, enter_password, qtbot, cls=PasswordCreation)

        mock_open.assert_called_once()
    return wallet_file


def get_apply_button(button_box: QDialogButtonBox) -> QAbstractButton:
    """Return the apply button for both standard and custom button-box layouts."""
    if button := button_box.button(QDialogButtonBox.StandardButton.Apply):
        return button

    for candidate in button_box.buttons():
        if button_box.buttonRole(candidate) == QDialogButtonBox.ButtonRole.AcceptRole:
            return candidate

    raise AssertionError("Apply button not found in dialog button box")


def close_wallet(
    shutter: Shutter, test_config: UserConfig, wallet_name: str, qtbot: QtBot, main_window: MainWindow
) -> None:
    # check that you cannot go further without import xpub
    """Close wallet."""

    def dialog(dialog: QMessageBox) -> None:
        """Password creation."""
        shutter.save(dialog)
        for button in dialog.buttons():
            if button.text() == "Close":
                button.click()
                break

    node = main_window.tab_wallets.root.findNodeByTitle(wallet_name)
    assert node

    tab_data = node.data
    if isinstance(tab_data, QTWallet):
        do_modal_click(partial(main_window.close_tab, node), dialog, qtbot, cls=QMessageBox)

    gc.collect()


def clean_and_shorten(input_string, max_filename_len=50):
    # Remove characters problematic for filenames
    """Clean and shorten."""
    cleaned_string = re.sub(r'[\/:*?"<>|]', "", input_string)

    # Truncate the string to a maximum of 30 characters
    shortened_string = cleaned_string[:max_filename_len]

    return shortened_string


class CheckedDeletionContext:
    def __init__(
        self,
        qt_wallet: QTWallet,
        qtbot: QtBot,
        caplog: pytest.LogCaptureFixture,
        graph_directory: Path | None = None,
        timeout=1_000,
        list_references=None,
    ):
        """Initialize instance."""
        self.graph_directory = graph_directory
        self.caplog = caplog
        self.timeout = timeout
        self.qtbot = qtbot
        self.d = list_references
        self.check_for_destruction: list[QtCore.QObject] = [
            qt_wallet,
            # qt_wallet.address_list,
            # qt_wallet.address_list_with_toolbar,
            # qt_wallet.history_list,
            # qt_wallet.uitx_creator,
            # qt_wallet.uitx_creator.category_list,
            # qt_wallet.address_tab_category_editor,
        ]

    @classmethod
    def serialize_referrers(cls, obj: Any):
        """Serialize referrers."""
        referrers = gc.get_referrers(obj)

        # Simplify referrers to a list of strings or simple dicts
        simple_referrers = []
        for ref in referrers:
            if isinstance(ref, dict):
                # Provide a simple representation for dictionaries
                simple_referrers.append({str(k): str(v) for k, v in ref.items()})
            elif isinstance(ref, list):
                # Simplify lists by providing the type of elements or simple str representation
                simple_referrers.append([str(item) for item in ref])
            else:
                # Use a string representation for other types
                simple_referrers.append(str(ref))

        return simple_referrers

    @classmethod
    def save_single_referrers_to_json(cls, obj: Any, path: Path):
        """Save single referrers to json."""
        filename = str(path / f"{cls.__name__}_{clean_and_shorten(str(obj))}.json")
        simplified_data = cls.serialize_referrers(obj)
        with open(filename, "w") as f:
            json.dump(simplified_data, f, indent=4)

    @classmethod
    def save_referrers_to_json(cls, objects: list[Any], path: Path):
        """Save referrers to json."""
        for o in objects:
            cls.save_single_referrers_to_json(o, path=path)

    @classmethod
    def show_backrefs(cls, objects: list[Any], path: Path):
        """Show backrefs."""
        for o in objects:
            objgraph.show_backrefs(
                [o],
                shortnames=False,
                refcounts=True,
                max_depth=2,
                too_many=30,
                filename=str(path / f"{cls.__name__}_{clean_and_shorten(str(o))}.png"),
            )

    def __enter__(self):
        """Enter context manager."""
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        """Exit context manager."""
        with self.qtbot.waitSignals([q.destroyed for q in self.check_for_destruction], timeout=self.timeout):
            if self.graph_directory:
                self.show_backrefs(self.check_for_destruction, self.graph_directory)
                self.save_referrers_to_json(self.check_for_destruction, self.graph_directory)

            self.check_for_destruction.clear()
            QApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
            QApplication.processEvents()
            gc.collect()

        ##### for_debug_only
        if self.d:
            # with qtbot.waitSignal(d, timeout=1000):
            gc.collect()
            logger.warning(str(gc.get_referrers(self.d)))
            del self.d
            gc.collect()
            # import gc
            # import types
            # # the function gets cell (lambda function) references
            # gx.collect()
            # def get_cell_referrers(obj):
            #     # Get all objects that refer to 'obj'
            #     referrers = gc.get_referrers(obj)
            #     # Filter to retain only cell objects
            #     cell_referrers = [ref for ref in referrers if isinstance(ref, types.CellType)]
            #     return cell_referrers
            # runt eh line below separately
            # len(get_cell_referrers(self))
        ##### for_debug_only


def running_on_github() -> bool:
    return os.getenv("GITHUB_ACTIONS") == "true"
