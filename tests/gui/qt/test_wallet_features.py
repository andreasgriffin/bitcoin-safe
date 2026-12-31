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

import inspect
import logging
import tempfile
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import bdkpython as bdk
import platformdirs
import pytest
from bitcoin_qr_tools.gui.bitcoin_video_widget import BitcoinVideoWidget
from bitcoin_qr_tools.unified_encoder import QrExportType
from bitcoin_safe_lib.async_tools.loop_in_thread import LoopInThread
from bitcoin_usb.address_types import AddressTypes
from bitcoin_usb.tool_gui import ToolGui
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialogButtonBox
from pytestqt.qtbot import QtBot

from bitcoin_safe.gui.qt.block_change_signals import BlockChangesSignals
from bitcoin_safe.gui.qt.descriptor_edit import DescriptorExport
from bitcoin_safe.gui.qt.dialog_import import ImportDialog
from bitcoin_safe.gui.qt.dialogs import PasswordCreation, WalletIdDialog
from bitcoin_safe.gui.qt.export_data import FileToolButton
from bitcoin_safe.gui.qt.qt_wallet import QTProtoWallet, QTWallet
from bitcoin_safe.gui.qt.register_multisig import (
    RegisterMultisigInteractionWidget,
    preferred_register_multisig_qr_type,
)
from bitcoin_safe.gui.qt.settings import Settings
from bitcoin_safe.gui.qt.update_notification_bar import CheckState
from bitcoin_safe.gui.qt.usb_register_multisig import USBRegisterMultisigWidget
from bitcoin_safe.hardware_signers import DescriptorQrExportTypes, HardwareSigner, HardwareSigners
from bitcoin_safe.signals import Signals, WalletFunctions
from bitcoin_safe.util import filename_clean
from bitcoin_safe.wallet import Wallet

from ...faucet import Faucet
from ...helpers import TestConfig
from ...non_gui.test_signers import test_seeds
from ...non_gui.utils import create_multisig_protowallet
from .helpers import (
    CheckedDeletionContext,
    Shutter,
    close_wallet,
    do_modal_click,
    get_apply_button,
    main_window_context,
    save_wallet,
    select_manual_entry_signer,
)

logger = logging.getLogger(__name__)


def _create_register_multisig_wallet(test_config: TestConfig, loop_in_thread: LoopInThread) -> Wallet:
    protowallet = create_multisig_protowallet(
        threshold=2,
        signers=2,
        key_origins=["m/48h/1h/0h/2h", "m/48h/1h/0h/2h"],
        wallet_id="register-multisig-test",
        network=test_config.network,
    )
    return Wallet.from_protowallet(
        protowallet=protowallet,
        config=test_config,
        loop_in_thread=loop_in_thread,
    )


@pytest.mark.marker_qt_1
def test_register_multisig_closes_on_escape(qtbot: QtBot) -> None:
    loop_in_thread = LoopInThread()
    dialog = RegisterMultisigInteractionWidget(
        wallet_functions=None,
        wallet=None,
        loop_in_thread=loop_in_thread,
    )
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.activateWindow()
    dialog.setFocus()

    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    qtbot.waitUntil(lambda: not dialog.isVisible())

    loop_in_thread.stop()


def test_preferred_register_multisig_qr_type_prefers_coldcard_legacy() -> None:
    assert preferred_register_multisig_qr_type(HardwareSigners.q) == DescriptorQrExportTypes.coldcard_legacy


def test_preferred_register_multisig_qr_type_returns_default_descriptor_qr() -> None:
    assert preferred_register_multisig_qr_type(HardwareSigners.passport) == DescriptorQrExportTypes.default
    assert preferred_register_multisig_qr_type(HardwareSigners.goldfish) == DescriptorQrExportTypes.default
    assert preferred_register_multisig_qr_type(HardwareSigners.generic) == DescriptorQrExportTypes.default


def test_preferred_register_multisig_qr_type_returns_none_without_descriptor_qr() -> None:
    assert preferred_register_multisig_qr_type(HardwareSigners.seedsigner) is None


@pytest.mark.marker_qt_1
@pytest.mark.parametrize(
    ("hardware_signer", "expected_qr_type"),
    [
        (HardwareSigners.q, DescriptorQrExportTypes.coldcard_legacy),
        (HardwareSigners.generic, DescriptorQrExportTypes.default),
    ],
)
def test_register_multisig_dialog_uses_hardware_signer_default_qr(
    qtbot: QtBot,
    loop_in_thread: LoopInThread,
    test_config: TestConfig,
    hardware_signer: HardwareSigner,
    expected_qr_type: QrExportType,
) -> None:
    wallet = _create_register_multisig_wallet(test_config=test_config, loop_in_thread=loop_in_thread)
    dialog = RegisterMultisigInteractionWidget(
        wallet_functions=WalletFunctions(Signals()),
        wallet=wallet,
        loop_in_thread=loop_in_thread,
        hardware_signer=hardware_signer,
    )
    qtbot.addWidget(dialog)

    export_widget = dialog.export_qr_button.export_qr_widget
    assert export_widget.combo_qr_type.getCurrentExportType() == expected_qr_type
    if hardware_signer == HardwareSigners.generic:
        assert export_widget.generate_qr_fragments(export_widget.data)[0].lower().startswith("ur:")


@pytest.mark.marker_qt_1
def test_register_multisig_help_window_reopens_cleanly(qtbot: QtBot, loop_in_thread: LoopInThread) -> None:
    hardware_signer = HardwareSigners.jade
    dialog = RegisterMultisigInteractionWidget(
        wallet_functions=None,
        wallet=None,
        loop_in_thread=loop_in_thread,
        hardware_signer=hardware_signer,
    )
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)

    qtbot.mouseClick(dialog.help_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog._help_widget is not None and dialog._help_widget.isVisible())

    assert dialog._help_widget is not None
    assert dialog._help_widget.parentWidget() is None
    assert dialog._help_widget.isWindow()
    assert dialog._help_widget.sync_tab.count() == 1
    assert dialog._help_widget.sync_tab.tabText(0) == hardware_signer.display_name

    dialog._help_widget.close()
    qtbot.waitUntil(lambda: dialog._help_widget is None)

    qtbot.mouseClick(dialog.help_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog._help_widget is not None and dialog._help_widget.isVisible())

    assert dialog._help_widget is not None
    assert dialog._help_widget.parentWidget() is None
    assert dialog._help_widget.isWindow()
    assert dialog._help_widget.sync_tab.count() == 1
    assert dialog._help_widget.sync_tab.tabText(0) == hardware_signer.display_name


@pytest.mark.marker_qt_1
def test_usb_register_multisig_help_window_reopens_cleanly(
    qtbot: QtBot, loop_in_thread: LoopInThread
) -> None:
    hardware_signer = HardwareSigners.jade
    widget = USBRegisterMultisigWidget(
        network=bdk.Network.REGTEST,
        wallet_functions=WalletFunctions(Signals()),
        loop_in_thread=loop_in_thread,
        hardware_signer=hardware_signer,
    )
    qtbot.addWidget(widget)
    widget.show()
    qtbot.waitExposed(widget)

    qtbot.mouseClick(widget.button_help, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: widget._help_widget is not None and widget._help_widget.isVisible())

    assert widget._help_widget is not None
    assert widget._help_widget.parentWidget() is None
    assert widget._help_widget.isWindow()
    assert widget._help_widget.sync_tab.count() == 1
    assert widget._help_widget.sync_tab.tabText(0) == hardware_signer.display_name

    widget._help_widget.close()
    qtbot.waitUntil(lambda: widget._help_widget is None)

    qtbot.mouseClick(widget.button_help, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: widget._help_widget is not None and widget._help_widget.isVisible())

    assert widget._help_widget is not None
    assert widget._help_widget.parentWidget() is None
    assert widget._help_widget.isWindow()
    assert widget._help_widget.sync_tab.count() == 1
    assert widget._help_widget.sync_tab.tabText(0) == hardware_signer.display_name


@pytest.mark.marker_qt_2
def test_wallet_features_multisig(
    qapp: QApplication,
    qtbot: QtBot,
    mytest_start_time: datetime,
    test_config: TestConfig,
    faucet: Faucet,
    caplog: pytest.LogCaptureFixture,
    wallet_name: str = "test_custom_wallet_setup_custom_single_sig2",
    amount: int = int(1e6),
) -> None:
    """Test wallet features multisig."""
    frame = inspect.currentframe()
    assert frame
    shutter = Shutter(qtbot, name=f"{mytest_start_time.timestamp()}_{inspect.getframeinfo(frame).function}")

    shutter.create_symlink(test_config=test_config)
    with main_window_context(test_config=test_config) as main_window:
        # Wait for the main window to render before interacting.
        QTest.qWaitForWindowExposed(main_window, timeout=10000)  # type: ignore
        assert main_window.windowTitle() == "Bitcoin-Safe - REGTEST"
        assert main_window.notification_bar_testnet.isVisible()

        shutter.save(main_window)

        button = main_window.welcome_screen.pushButton_custom_wallet

        def on_wallet_id_dialog(dialog: WalletIdDialog) -> None:
            """On wallet id dialog."""
            # Provide a deterministic wallet name in the modal.
            shutter.save(dialog)
            dialog.name_input.setText(wallet_name)
            shutter.save(dialog)

            dialog.buttonbox.button(QDialogButtonBox.StandardButton.Ok).click()
            shutter.save(main_window)

        do_modal_click(button, on_wallet_id_dialog, qtbot, cls=WalletIdDialog)

        # Ensure exactly one proto wallet is created after the dialog.
        count_qt_protowallets = 0
        for child in main_window.tab_wallets.root.child_nodes:
            count_qt_protowallets += 1 if isinstance(child.data, QTProtoWallet) else 0
        assert count_qt_protowallets == 1

        qt_protowallet = main_window.tab_wallets.root.findNodeByTitle(wallet_name).data
        assert isinstance(qt_protowallet, QTProtoWallet)

        def test_block_change_signals() -> None:
            """Test block change signals."""
            # BlockChangesSignals should temporarily block UI signals on entry.
            with BlockChangesSignals([qt_protowallet.wallet_descriptor_ui]):
                assert qt_protowallet.wallet_descriptor_ui.spin_req.signalsBlocked()
            with BlockChangesSignals([qt_protowallet.wallet_descriptor_ui]):
                with BlockChangesSignals([qt_protowallet.wallet_descriptor_ui]):
                    assert qt_protowallet.wallet_descriptor_ui.spin_req.signalsBlocked()
                assert qt_protowallet.wallet_descriptor_ui.spin_req.signalsBlocked()

        def check_consistent() -> None:
            """Check consistent."""
            # Ensure UI signers tab count and labels match the proto wallet state.
            assert isinstance(qt_protowallet, QTProtoWallet)
            signers = qt_protowallet.wallet_descriptor_ui.spin_signers.value()
            qt_protowallet.wallet_descriptor_ui.spin_req.value()

            assert signers == qt_protowallet.wallet_descriptor_ui.keystore_uis.count()
            for i in range(signers):
                assert qt_protowallet.wallet_descriptor_ui.keystore_uis.tabText(
                    i
                ) == qt_protowallet.protowallet.hardware_signer_label(i)

            if qt_protowallet.protowallet.is_multisig():
                # Multisig should expose p2wsh in address types.
                assert AddressTypes.p2wsh in [
                    qt_protowallet.wallet_descriptor_ui.comboBox_address_type.itemData(i)
                    for i in range(qt_protowallet.wallet_descriptor_ui.comboBox_address_type.count())
                ]
            else:
                # Single-sig should expose legacy p2pkh in address types.
                assert AddressTypes.p2pkh in [
                    qt_protowallet.wallet_descriptor_ui.comboBox_address_type.itemData(i)
                    for i in range(qt_protowallet.wallet_descriptor_ui.comboBox_address_type.count())
                ]

        def page1() -> None:
            """Page1."""
            shutter.save(main_window)

            # Verify the default 3-of-5 multisig configuration for the fixture.
            assert qt_protowallet.wallet_descriptor_ui.spin_req.value() == 2
            assert qt_protowallet.wallet_descriptor_ui.spin_signers.value() == 3
            assert (
                qt_protowallet.wallet_descriptor_ui.comboBox_address_type.currentData() == AddressTypes.p2wsh
            )
            assert qt_protowallet.wallet_descriptor_ui.spin_gap.value() == 20
            assert qt_protowallet.wallet_descriptor_ui.keystore_uis.count() == 3

            shutter.save(main_window)
            check_consistent()
            test_block_change_signals()

        page1()

        def set_simple_multisig() -> None:
            """Set simple multisig."""
            # Reduce to 1-of-2 while remaining in multisig mode.
            assert qt_protowallet.protowallet.is_multisig()
            qt_protowallet.wallet_descriptor_ui.spin_req.setValue(1)
            assert qt_protowallet.wallet_descriptor_ui.spin_req.value() == 1

            # change to single sig
            qt_protowallet.wallet_descriptor_ui.spin_signers.setValue(2)
            assert qt_protowallet.wallet_descriptor_ui.spin_signers.value() == 2

            assert qt_protowallet.protowallet.is_multisig()

            shutter.save(main_window)
            check_consistent()

        set_simple_multisig()

        def set_mnemonic(index: int) -> None:
            """Set mnemonic."""
            # Fill the seed fields for a signer tab and validate derived fields.
            key = list(qt_protowallet.wallet_descriptor_ui.keystore_uis.getAllTabData().values())[index]
            select_manual_entry_signer(key)

            shutter.save(main_window)

            key.edit_seed.setText(test_seeds[index])

            assert key.edit_seed.text()
            assert key.edit_xpub.text()
            assert key.edit_fingerprint.text()
            assert (
                key.edit_key_origin.text()
                == f"m/48h/{0 if bdk.Network.REGTEST == bdk.Network.BITCOIN else 1}h/0h/2h"
            )

            shutter.save(main_window)

        def do_save_wallet() -> None:
            """Do save wallet."""
            # Fill two signers and persist the wallet.
            set_mnemonic(0)
            set_mnemonic(1)

            save_button = get_apply_button(qt_protowallet.wallet_descriptor_ui.button_box)
            wallet_file = save_wallet(
                test_config=test_config,
                wallet_name=wallet_name,
                save_button=save_button,
            )

            assert wallet_file.exists()
            assert len(main_window.tab_wallets.root.child_nodes) == 1, "there should be only 1 wallet open"

        do_save_wallet()

        # Get the new QTWallet created after saving.
        qt_wallet = main_window.tab_wallets.root.findNodeByTitle(wallet_name).data
        assert isinstance(qt_wallet, QTWallet)
        assert len(main_window.qt_wallets) == 1
        assert qt_wallet == list(main_window.qt_wallets.values())[0]

        def do_all(qt_wallet: QTWallet) -> None:
            # Keep all operations in one scope to avoid lingering references to qt_wallet.
            shutter.save(main_window)
            # Check wallet address matches the fixture.
            assert (
                qt_wallet.wallet.get_addresses()[0]
                == "bcrt1qklm7yyvyu2av4f35ve6tm8mpn6mkr8e3dpjd3jp9vn77vu670g7qu9cznl"
            )

            # From here starts testing features via menu actions.

            old_wallet_name = qt_wallet.wallet.id
            wallet_name = old_wallet_name + " new"

            def menu_action_rename_wallet() -> None:
                """Menu action rename wallet."""

                def callback(dialog: WalletIdDialog) -> None:
                    """Callback."""
                    # Enter new wallet name in the dialog.
                    shutter.save(dialog)
                    dialog.name_input.setText(wallet_name)
                    shutter.save(dialog)

                    dialog.buttonbox.button(QDialogButtonBox.StandardButton.Ok).click()
                    shutter.save(main_window)

                do_modal_click(main_window.menu_action_rename_wallet, callback, qtbot, cls=WalletIdDialog)

            menu_action_rename_wallet()

            qt_wallet.address_node.select()
            address_list = qt_wallet.address_list
            qtbot.waitUntil(address_list.isVisible)
            address_count = address_list._source_model.rowCount()
            create_address_button = qt_wallet.address_list_with_toolbar.button_create_address
            assert create_address_button.isEnabled()
            create_address_button.click()
            qtbot.waitUntil(lambda: address_list._source_model.rowCount() == address_count + 1)
            assert wallet_name in qt_wallet.wallet_functions.wallet_signals
            assert old_wallet_name not in qt_wallet.wallet_functions.wallet_signals
            assert wallet_name in qt_wallet.wallet_functions.get_wallets()
            assert old_wallet_name not in qt_wallet.wallet_functions.get_wallets()

            def menu_action_change_password() -> None:
                """Menu action change password."""
                with patch("bitcoin_safe.gui.qt.qt_wallet.Message") as mock_message:

                    def callback(dialog: PasswordCreation) -> None:
                        """Callback."""
                        # Fill matching passwords and submit.
                        shutter.save(dialog)
                        dialog.password_input1.setText("new password")
                        dialog.password_input2.setText("new password")
                        shutter.save(dialog)

                        shutter.save(main_window)
                        dialog.submit_button.click()

                    do_modal_click(
                        main_window.menu_action_change_password, callback, qtbot, cls=PasswordCreation
                    )

                    # Allow UI message to be emitted after submission.
                    QTest.qWait(200)

                    # Inspect the call arguments for each call
                    calls = mock_message.call_args_list

                    first_call_args = calls[0][0]  # args of the first call
                    assert first_call_args == ("Wallet saved",)

            menu_action_change_password()

            def menu_action_export_pdf() -> None:
                """Menu action export pdf."""
                with patch("bitcoin_safe.pdfrecovery.xdg_open_file") as mock_open:
                    # Trigger export and verify an xdg open request is issued.
                    main_window.menu_action_export_pdf.trigger()

                    mock_open.assert_called_once()

                    # Clean up the generated PDFs in the cache directory.
                    cache_dir = Path(platformdirs.user_cache_dir("bitcoin_safe"))
                    prefix = f"Seed backup of {wallet_name}".replace(" ", "_")
                    temp_files = list(cache_dir.glob(f"{prefix}-*.pdf"))
                    assert temp_files
                    for temp_file in temp_files:
                        temp_file.unlink()

            menu_action_export_pdf()

            def menu_action_export_descriptor() -> None:
                """Menu action export descriptor."""

                def callback(dialog: DescriptorExport) -> None:
                    """Callback."""
                    # Open and close the descriptor export dialog.
                    shutter.save(dialog)
                    dialog.close()

                do_modal_click(
                    main_window.menu_action_export_descriptor, callback, qtbot, cls=DescriptorExport
                )

            menu_action_export_descriptor()

            def menu_action_register_multisig() -> None:
                """Menu action register multisig."""

                def callback(dialog: RegisterMultisigInteractionWidget) -> None:
                    """Callback."""
                    shutter.save(dialog)

                    with tempfile.TemporaryDirectory() as temp_dir:
                        # Export descriptor data via copy actions and files.
                        tool_button = dialog.button_export_file
                        assert isinstance(tool_button, FileToolButton)
                        for action in tool_button._menu.actions():
                            if (
                                action
                                in [
                                    tool_button.action_copy_txid,
                                    tool_button.action_json,
                                ]
                                or action.isSeparator()
                            ):
                                pass
                            elif action in [tool_button.action_copy_data]:
                                action.trigger()

                                # Copying should place the descriptor in the clipboard.
                                clipboard = QApplication.clipboard()
                                assert clipboard
                                assert (
                                    clipboard.text()
                                    == "wsh(sortedmulti(1,[5aa39a43/48'/1'/0'/2']tpubDDyGGnd9qGbDsccDSe2imVHJPd96WysYkMVAf95PWzbbCmmKHSW7vLxvrTW3HsAau9MWirkJsyaALGJwqwcReu3LZVMg6XbRgBNYTtKXeuD/<0;1>/*,[5459f23b/48'/1'/0'/2']tpubDF5XHNeYNBkmPio8Zkw8zz6hBFoQ5BgXthUENZ7x51nbgNeC7exH6ZR8ZHSLEkLrKLxL1ELarJoDcZ1ZCAVCGALKA2V2KrNfegb2dPvdY5K/<0;1>/*))#4e59znyp"
                                )
                            else:
                                # Export to a file (including incomplete extensions).
                                filename = Path(temp_dir) / filename_clean(
                                    f"file_{action.text()}",
                                    file_extension=".t",
                                )  # check that it also works with incomplete extensions
                                with patch(
                                    "bitcoin_safe.descriptor_export_tools.save_file_dialog"
                                ) as mock_dialog:
                                    mock_dialog.return_value = str(filename)
                                    action.trigger()

                                    mock_dialog.assert_called_once()
                                assert filename.exists()

                        # Export QR (PNG or GIF) for each QR type.
                        assert dialog.export_qr_button.export_qr_widget
                        dialog.export_qr_button.export_qr_widget.show()
                        for i in reversed(
                            range(dialog.export_qr_button.export_qr_widget.combo_qr_type.count())
                        ):  # reversed to it always has to set the widget to trigger signal_set_qr_images
                            text = dialog.export_qr_button.export_qr_widget.combo_qr_type.itemText(i)
                            basename = (
                                f"file_{text}.png"
                                if text.startswith(DescriptorQrExportTypes.text.display_name)
                                else f"file_{text}.gif"
                            )
                            filename = Path(temp_dir) / basename
                            with patch("bitcoin_safe.gui.qt.export_data.save_file_dialog") as mock_dialog:
                                mock_dialog.return_value = str(filename)
                                # set the qr code
                                with qtbot.waitSignal(
                                    dialog.export_qr_button.export_qr_widget.signal_set_qr_images,
                                    timeout=5000,
                                ):
                                    dialog.export_qr_button.export_qr_widget.combo_qr_type.setCurrentIndex(i)
                                dialog.export_qr_button.export_qr_widget.button_save_qr.click()

                                mock_dialog.assert_called_once()
                            assert filename.exists()

                    dialog.export_qr_button.export_qr_widget.close()
                    dialog.close()

                do_modal_click(
                    main_window.menu_action_register_multisig,
                    callback,
                    qtbot,
                    cls=RegisterMultisigInteractionWidget,
                )

            menu_action_register_multisig()

            def menu_action_open_hwi_manager() -> None:
                """Menu action open hwi manager."""

                def callback(dialog: ToolGui) -> None:
                    """Callback."""
                    # Open and close the HWI manager dialog.
                    shutter.save(dialog)
                    dialog.close()

                do_modal_click(
                    main_window.menu_action_open_hwi_manager,
                    callback,
                    qtbot,
                    cls=ToolGui,
                )

            menu_action_open_hwi_manager()

            def menu_action_open_tx_from_str() -> None:
                """Menu action open tx from str."""

                def callback(dialog: ImportDialog) -> None:
                    """Callback."""
                    # Open and close the import dialog without data.
                    shutter.save(dialog)
                    dialog.close()

                do_modal_click(
                    main_window.menu_action_open_tx_from_str,
                    callback,
                    qtbot,
                    cls=ImportDialog,
                )

            menu_action_open_tx_from_str()

            def menu_action_load_tx_from_qr() -> None:
                """Menu action load tx from qr."""

                def callback(dialog: BitcoinVideoWidget) -> None:
                    """Callback."""
                    # Open and close the QR scanning dialog.
                    shutter.save(dialog)
                    dialog.close()

                with patch("bitcoin_qr_tools.gui.video_widget.CameraManager.start"):
                    do_modal_click(
                        main_window.menu_action_load_tx_from_qr,
                        callback,
                        qtbot,
                        cls=BitcoinVideoWidget,
                    )

            menu_action_load_tx_from_qr()

            def menu_action_network_settings() -> None:
                """Menu action network settings."""

                def callback(dialog: Settings) -> None:
                    """Callback."""
                    # Open and close settings dialog.
                    shutter.save(dialog)
                    dialog.close()

                do_modal_click(
                    main_window.menu_action_settings_ui,
                    callback,
                    qtbot,
                    cls=Settings,
                )

            menu_action_network_settings()

            def menu_action_check_update() -> None:
                """Menu action check update."""
                with qtbot.waitSignal(
                    main_window.update_notification_bar.signal_check_finished, timeout=10_000
                ):
                    main_window.menu_action_check_update.trigger()
                shutter.save(main_window)
                assert main_window.update_notification_bar.isVisible()
                assert main_window.update_notification_bar.check_state == CheckState.checked
                assert main_window.update_notification_bar.upstream_version == "99.0.0"
                assert main_window.update_notification_bar.is_new_version_available()

            menu_action_check_update()

            def menu_action_license() -> None:
                """Menu action license."""

                def callback(dialog: Settings) -> None:
                    """Callback."""
                    # Open and close the about/license dialog.
                    shutter.save(dialog)
                    dialog.close()

                do_modal_click(
                    main_window.menu_action_about,
                    callback,
                    qtbot,
                    cls=Settings,
                )

            menu_action_license()

            def switch_languages() -> None:
                """Switch languages."""
                # Cycle through all languages and return to English.
                for lang in main_window.language_chooser.availableLanguages.keys():
                    main_window.language_chooser.switchLanguage(lang)
                    shutter.save(main_window)
                main_window.language_chooser.switchLanguage("en_US")
                shutter.save(main_window)

            switch_languages()

        do_all(qt_wallet)

        with CheckedDeletionContext(
            qt_wallet=qt_wallet, qtbot=qtbot, caplog=caplog, graph_directory=shutter.used_directory()
        ):
            # Delete and close the wallet to ensure cleanup paths are exercised.
            wallet_id = qt_wallet.wallet.id
            del qt_wallet

            close_wallet(
                shutter=shutter,
                test_config=test_config,
                wallet_name=wallet_id,
                qtbot=qtbot,
                main_window=main_window,
            )
            assert wallet_id not in main_window.wallet_functions.wallet_signals
            shutter.save(main_window)

        # Final screenshot after assertions.
        shutter.save(main_window)
