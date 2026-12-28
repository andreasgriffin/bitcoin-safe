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

import logging
from abc import abstractmethod
from functools import partial
from typing import cast

import bdkpython as bdk
from bitcoin_safe_lib.async_tools.loop_in_thread import LoopInThread
from bitcoin_safe_lib.bitcoin_data.data import Data, DataType
from bitcoin_safe_lib.bitcoin_data.sign_message_request import SignMessageRequest
from bitcoin_safe_lib.gui.qt.signal_tracker import SignalProtocol
from bitcoin_safe_lib.gui.qt.spinning_button import SpinningButton
from bitcoin_usb.usb_gui import USBGui
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QDialogButtonBox,
    QGridLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from bitcoin_safe.constants import FORM_LABEL_FIELD_SPACING, LOGO_NAME
from bitcoin_safe.descriptors import get_address_bip32_path
from bitcoin_safe.gui.qt.address_edit import AddressEdit
from bitcoin_safe.gui.qt.export_data import QrFollowUpActionGroup, QrToolButton
from bitcoin_safe.gui.qt.simple_qr_scanner import SimpleQrScanner
from bitcoin_safe.gui.qt.util import svg_tools
from bitcoin_safe.i18n import translate
from bitcoin_safe.keystore import KeyStoreImporterTypes
from bitcoin_safe.message_signing_result import MessageSigningInfo

from ...message_signature_verifyer import MessageSignatureVerifyer
from ...pythonbdk_types import AddressInfoMin
from ...signals import SignalsMin, UpdateFilter, UpdateFilterReason, WalletFunctions
from ...signer import SeedSignOption, seed_sign_options
from ...wallet import Wallet
from .gpg_verify import verify_gpg_signed_message
from .message_signature_dialog import MessageSignatureDialog
from .util import Message, caught_exception_message, delayed_execution

logger = logging.getLogger(__name__)


def get_disclaimer_text():
    return translate(
        "pgp",
        'Security note: verification uses a built-in <a href="https://github.com/wiktor-k/pysequoia">PySequoia</a> '
        "library. It does not honor trust settings, revocations, or expiration times from your keyring. "
        'Please verify high value messages with <a href="https://gnupg.org/">GPG</a>.',
    )


class SignMessageBase(QWidget):
    signal_signed_message = cast(SignalProtocol[[str]], pyqtSignal(str))

    def __init__(
        self,
        network: bdk.Network,
        signals_min: SignalsMin,
        close_all_video_widgets: SignalProtocol[[]],
        loop_in_thread: LoopInThread,
        parent: QWidget | None,
        grid_layout: QGridLayout | None = None,
        seed_sign_options: list[SeedSignOption] | None = None,
    ) -> None:
        """Initialize instance."""
        super().__init__(parent)
        self.network = network
        self.qr_message: str | None = None
        self.qr_signing_info: MessageSigningInfo | None = None
        self.signals_min = signals_min
        self.close_all_video_widgets = close_all_video_widgets
        self.setWindowIcon(svg_tools.get_QIcon(LOGO_NAME))

        self.grid_layout = grid_layout if grid_layout else QGridLayout(self)
        self.grid_layout.setColumnMinimumWidth(1, FORM_LABEL_FIELD_SPACING)
        self.grid_layout.setColumnStretch(2, 1)

        self.usb_gui = USBGui(
            network,
            allow_emulators_only_for_testnet_works=True,
            loop_in_thread=loop_in_thread,
            window_icon=svg_tools.get_QIcon(LOGO_NAME),
        )

        self.sign_usb_button = SpinningButton(
            "",
            signal_stop_spinning=self.usb_gui.signal_end_hwi_blocker,
            enabled_icon=svg_tools.get_QIcon(KeyStoreImporterTypes.hwi.icon_filename),
            timeout=60,
            parent=self,
            svg_tools=svg_tools,
        )
        self.sign_usb_button.setIcon(svg_tools.get_QIcon(KeyStoreImporterTypes.hwi.icon_filename))
        self.sign_usb_button.clicked.connect(self.on_sign_usb_message_button)

        self.seed_menu = QMenu(self)
        self.sign_seed_button = QToolButton()
        self.sign_seed_button.setIcon(svg_tools.get_QIcon(KeyStoreImporterTypes.seed.icon_filename))
        self.sign_seed_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.sign_seed_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.sign_seed_button.setMenu(self.seed_menu)
        self.set_seed_sign_options(seed_sign_options or [])

        # qr
        qr_follow_up_group = self._build_qr_scan_follow_up_group()
        self.sign_qr_button = QrToolButton(
            data=self.get_data(),
            signals_min=signals_min,
            network=network,
            loop_in_thread=loop_in_thread,
            parent=self,
            qr_companion_widget=qr_follow_up_group,
        )
        self.sign_qr_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.sign_qr_button.setText("")
        qr_follow_up_group.signal_action_requested.connect(self._open_qr_scanner_from_popup_follow_up)
        self.sign_qr_button.export_qr_widget.signal_show.connect(self.on_show_export_widget)
        self.sign_qr_button.export_qr_widget.group_qr.setTitle(
            self.tr("1. Scan QR code with hardware signer")
        )

        self.signals_min.language_switch.connect(self.updateUI)
        self.updateUI()

    def get_data(self) -> Data:
        """Get data."""
        return Data(
            SignMessageRequest(msg=self.get_message(), subpath=self.get_bip32_path(), addr_fmt=""),
            data_type=DataType.SignMessageRequest,
            network=self.network,
        )

    @abstractmethod
    def get_message(self) -> str:
        """Return the message to be signed."""

    @abstractmethod
    def get_bip32_path(self) -> str:
        """Return the BIP32 path used for signing."""

    def _build_qr_scan_follow_up_group(self) -> QrFollowUpActionGroup:
        group = QrFollowUpActionGroup(
            title=self.tr("2. Detect signed message"),
            description=self.tr(
                "Once you signed the message, your hardware signer will provide a second QR code you can scan from this computer"
            ),
            button_text=self.tr("Scan QR code"),
            button_icon=svg_tools.get_QIcon(KeyStoreImporterTypes.qr.icon_filename),
            parent=self,
        )
        return group

    def dialog_open_qr_scanner(self) -> None:
        """Dialog open qr scanner."""
        self._qr_scanner = SimpleQrScanner(
            network=self.network,
            close_all_video_widgets=self.close_all_video_widgets,
            title=self.tr("Signed Message"),
            display_result=False,
        )
        self._qr_scanner.signal_raw_content.connect(self.on_raw_content)

    def _open_qr_scanner_from_popup_follow_up(self) -> None:
        export_widget = self.sign_qr_button.export_qr_widget
        export_widget.close()
        delayed_execution(self.dialog_open_qr_scanner, self, delay=0)

    def get_signing_info(self) -> MessageSigningInfo:
        return MessageSigningInfo(self.get_bip32_path(), self.network, ())

    def show_signing_result(self, signature: str, message: str, signing_info: MessageSigningInfo) -> None:
        self.result_dialog = MessageSignatureDialog(
            message, signing_info, signature, self.close_all_video_widgets, self
        )
        self.result_dialog.show()
        self.signal_signed_message.emit(signature)

    def on_raw_content(self, o: object):
        """Handle the response to the captured QR request."""
        message = self.qr_message if self.qr_message is not None else self.get_message()
        signing_info = self.qr_signing_info or self.get_signing_info().snapshot()
        self.show_signing_result(str(o), message, signing_info)

    def on_show_export_widget(self):
        """Capture the request and signers before exporting the QR code."""
        self.qr_message = self.get_message()
        self.qr_signing_info = self.get_signing_info().snapshot()
        self.sign_qr_button.set_data(
            Data(
                SignMessageRequest(msg=self.qr_message, subpath=self.qr_signing_info.bip32_path, addr_fmt=""),
                data_type=DataType.SignMessageRequest,
                network=self.qr_signing_info.network,
            )
        )

    def on_sign_usb_message_button(self):
        """On sign usb message button."""
        msg = self.get_message()
        signing_info = self.get_signing_info().snapshot()
        bip32_path = signing_info.bip32_path
        if len(msg) < 2:
            Message(self.tr("Message too short."), parent=self)
            self.usb_gui.signal_end_hwi_blocker.emit()
            return

        if not bip32_path:
            Message(
                self.tr("Could not determine the derivation path for the provided address."),
                parent=self,
            )
            self.usb_gui.signal_end_hwi_blocker.emit()
            return

        signed_message = self.usb_gui.sign_message(message=msg, bip32_path=bip32_path)

        if signed_message:
            self.show_signing_result(signed_message, msg, signing_info)

    def set_seed_sign_options(self, options: list[SeedSignOption]) -> None:
        """Rebuild the seed menu with one entry per option. The button is shown only if there are options."""
        self.seed_menu.clear()
        for option in options:
            action = self.seed_menu.addAction(option.label)
            assert action
            action.triggered.connect(partial(self.sign_with_option, option))
        self.sign_seed_button.setVisible(bool(options))

    def sign_with_option(self, option: SeedSignOption) -> None:
        """Sign the message in software with the seed keystore of the chosen option."""
        msg = self.get_message()
        if len(msg) < 2:
            Message(self.tr("Message too short."), parent=self)
            return

        signing_info = self.get_signing_info().snapshot(option.bip32_path)
        try:
            signed_message = option.signer.sign_message(message=msg, bip32_path=option.bip32_path)
        except Exception as e:
            caught_exception_message(e, parent=self)
            return

        self.show_signing_result(signed_message, msg, signing_info)

    def updateUI(self) -> None:
        """Update translatable strings."""

        self.sign_usb_button.setText(self.tr("Sign"))
        self.sign_seed_button.setText(self.tr("Sign"))
        self.sign_seed_button.setToolTip(
            self.tr("The signature proves control of one key only, not of a multisig address.")
        )
        self.sign_qr_button.setText(self.tr("Sign"))


class SignMessage(SignMessageBase):
    def __init__(
        self,
        signing_info: MessageSigningInfo,
        signals_min: SignalsMin,
        close_all_video_widgets: SignalProtocol[[]],
        loop_in_thread: LoopInThread,
        parent: QWidget | None,
        grid_layout: QGridLayout | None = None,
        seed_sign_options: list[SeedSignOption] | None = None,
    ) -> None:
        """Initialize instance."""

        self.signing_info = signing_info
        self.sign_edit = QLineEdit()
        self.sign_label = QLabel()

        self.sign_edit.setPlaceholderText("")
        super().__init__(
            network=signing_info.network,
            signals_min=signals_min,
            close_all_video_widgets=close_all_video_widgets,
            loop_in_thread=loop_in_thread,
            parent=parent,
            grid_layout=grid_layout,
            seed_sign_options=seed_sign_options,
        )
        self.grid_layout.addWidget(self.sign_label, 1, 0)
        self.grid_layout.addWidget(self.sign_edit, 1, 2)
        self.grid_layout.addWidget(self.sign_usb_button, 1, 3)
        self.grid_layout.addWidget(self.sign_seed_button, 1, 4)
        self.grid_layout.addWidget(self.sign_qr_button, 1, 5)

        self.updateUI()

    def get_signing_info(self) -> MessageSigningInfo:
        return self.signing_info

    def get_bip32_path(self) -> str:
        """Return the fixed BIP32 path for this widget."""

        return self.signing_info.bip32_path

    def get_message(self) -> str:
        """Return the message from the input field."""

        return self.sign_edit.text()

    def updateUI(self) -> None:
        """Update translatable strings."""

        super().updateUI()
        self.sign_label.setText(self.tr("Sign message"))
        self.sign_edit.setPlaceholderText(
            self.tr("Enter message to be signed at {bip32_path}").format(
                bip32_path=self.signing_info.bip32_path
            )
        )


class _SignTab(SignMessageBase):
    def __init__(
        self,
        network: bdk.Network,
        signals_min: SignalsMin,
        close_all_video_widgets: SignalProtocol[[]],
        loop_in_thread: LoopInThread,
        wallet_functions: WalletFunctions,
        parent: QWidget | None = None,
    ) -> None:
        """Tab handling signing controls and QR/USB actions."""
        self.signals_min = signals_min
        self.sign_message_edit = QPlainTextEdit()
        self.message_label = QLabel()
        self.sign_button_box = QDialogButtonBox(Qt.Orientation.Horizontal)
        self.sign_address_edit = AddressEdit(
            network=network, wallet_functions=wallet_functions, ask_to_replace_if_was_used=False
        )
        self.wallet_functions = wallet_functions

        super().__init__(
            network=network,
            signals_min=signals_min,
            close_all_video_widgets=close_all_video_widgets,
            loop_in_thread=loop_in_thread,
            parent=parent,
        )
        self.sign_message_edit.setPlaceholderText("")

        self.grid_layout.addWidget(self.message_label, 0, 0)
        self.sign_message_edit.setPlaceholderText(self.tr("Enter message"))
        self.sign_address_edit.setPlaceholderText(self.tr("Address used to sign the message"))

        self.grid_layout.addWidget(QLabel(self.tr("Message")), 0, 0)
        self.grid_layout.addWidget(self.sign_message_edit, 0, 2, 1, 3)

        self.grid_layout.addWidget(QLabel(self.tr("Address")), 1, 0)
        self.grid_layout.addWidget(self.sign_address_edit, 1, 2, 1, 3)
        self.sign_button_box.addButton(self.sign_usb_button, QDialogButtonBox.ButtonRole.ActionRole)
        self.sign_button_box.addButton(self.sign_seed_button, QDialogButtonBox.ButtonRole.ActionRole)
        self.sign_button_box.addButton(self.sign_qr_button, QDialogButtonBox.ButtonRole.ActionRole)
        self.grid_layout.addWidget(self.sign_button_box, 2, 2, 1, 3)

        self.sign_address_edit.signal_text_change.connect(self._refresh_seed_signer)
        self.wallet_functions.signals.any_wallet_updated.connect(self._on_any_wallet_updated)
        self.signals_min.language_switch.connect(self.updateUI)
        self.updateUI()
        # addButton() may re-show the seed button, so hide it again until an address is entered
        self.set_seed_sign_options([])

    def _on_any_wallet_updated(self, update_filter: UpdateFilter) -> None:
        """Rebuild the seed menu when a wallet closes, so its seed options are dropped."""
        if update_filter.reason == UpdateFilterReason.WalletClosed:
            self._refresh_seed_signer(self.sign_address_edit.text())

    def _address_info_of_wallet(self) -> tuple[Wallet, AddressInfoMin] | None:
        """Return the wallet and address info for the entered address, if it belongs to an open wallet."""
        address = self.sign_address_edit.text().strip()
        if not address:
            return None
        for qt_wallet in self.wallet_functions.get_qt_wallets.emit().values():
            if address_info := qt_wallet.wallet.get_address_info_min(address):
                return qt_wallet.wallet, address_info
        return None

    def get_signing_info(self) -> MessageSigningInfo:
        owner = self._address_info_of_wallet()
        if not owner:
            return MessageSigningInfo("", self.network, ())
        wallet, address_info = owner
        path = get_address_bip32_path(
            str(wallet.multipath_descriptor), address_info.keychain, address_info.index
        )
        return MessageSigningInfo(path, self.network, tuple(wallet.keystores))

    def _refresh_seed_signer(self, _address: str) -> None:
        """Rebuild the seed menu for the entered address; hidden if no seed key belongs to it."""
        owner = self._address_info_of_wallet()
        self.set_seed_sign_options(seed_sign_options(*owner) if owner else [])

    def get_bip32_path(self) -> str:
        return self.get_signing_info().bip32_path

    def get_message(self) -> str:
        """Return the user-entered message."""

        return self.sign_message_edit.toPlainText()

    def updateUI(self) -> None:
        """Update translatable strings."""

        super().updateUI()
        self.message_label.setText(self.tr("Message"))
        self.sign_message_edit.setPlaceholderText(self.tr("Enter message"))


class VerifyGpgMessageTab(QWidget):
    signal_verify_gpg_message = cast(SignalProtocol[[str]], pyqtSignal(str))

    def __init__(self, signals_min: SignalsMin, parent: QWidget | None = None) -> None:
        """Tab handling verification of ASCII-armored PGP signed messages."""
        super().__init__(parent)
        self.signals_min = signals_min
        self.signed_message_edit = QPlainTextEdit()
        self.verify_button = QPushButton()
        self.disclaimer_label = QLabel()
        self.disclaimer_label.setWordWrap(True)
        self.disclaimer_label.setTextFormat(Qt.TextFormat.RichText)
        self.disclaimer_label.setOpenExternalLinks(True)

        layout = QGridLayout(self)
        layout.setColumnMinimumWidth(1, FORM_LABEL_FIELD_SPACING)
        layout.setColumnStretch(2, 1)
        layout.addWidget(QLabel(self.tr("Signed message")), 0, 0)
        layout.addWidget(self.signed_message_edit, 0, 2, 1, 3)
        button_box = QDialogButtonBox(Qt.Orientation.Horizontal)
        button_box.addButton(self.verify_button, QDialogButtonBox.ButtonRole.ActionRole)
        layout.addWidget(button_box, 1, 2, 1, 3)
        layout.addWidget(self.disclaimer_label, 2, 2, 1, 3)

        self.verify_button.clicked.connect(self._emit_verify_request)
        self.signals_min.language_switch.connect(self.updateUI)
        self.updateUI()

    def _emit_verify_request(self) -> None:
        """Emit the verify request to the parent widget."""
        self.signal_verify_gpg_message.emit(self.signed_message_edit.toPlainText())

    def updateUI(self) -> None:
        """Update translatable strings."""
        self.verify_button.setText(self.tr("Verify"))
        self.signed_message_edit.setPlaceholderText(
            """-----BEGIN PGP SIGNED MESSAGE-----
Hash: SHA256

Example message
-----BEGIN PGP SIGNATURE-----
...
-----END PGP SIGNATURE-----"""
        )
        self.disclaimer_label.setText(get_disclaimer_text())


class SignAndVerifyMessage(QWidget):
    def __init__(
        self,
        network: bdk.Network,
        signals_min: SignalsMin,
        close_all_video_widgets: SignalProtocol[[]],
        loop_in_thread: LoopInThread,
        wallet_functions: WalletFunctions,
        parent: QWidget | None = None,
    ) -> None:
        """Widget that combines message signing and verification."""
        super().__init__(parent)
        self.signals_min = signals_min
        self.setWindowIcon(svg_tools.get_QIcon("material-symbols--signature-padded.svg"))

        self.verify_message_edit = QPlainTextEdit()
        self.verify_address_edit = AddressEdit(
            network=network, wallet_functions=wallet_functions, ask_to_replace_if_was_used=False
        )
        self.verify_signature_edit = QLineEdit()
        self.armored_message_edit = QPlainTextEdit()
        self.result_label = QLabel()
        self.result_label.setTextFormat(Qt.TextFormat.RichText)
        self.result_label.setOpenExternalLinks(True)
        self.verify_button = QPushButton()
        self.verify_armored_button = QPushButton()
        self.verify_message_label = QLabel()
        self.verify_address_label = QLabel()
        self.verify_signature_label = QLabel()
        self.verify_button_box = QDialogButtonBox(Qt.Orientation.Horizontal)

        self.sign_tab = _SignTab(
            network=network,
            signals_min=signals_min,
            close_all_video_widgets=close_all_video_widgets,
            loop_in_thread=loop_in_thread,
            wallet_functions=wallet_functions,
            parent=self,
        )
        self.verify_gpg_tab = VerifyGpgMessageTab(signals_min=signals_min, parent=self)

        self.result_label.setWordWrap(True)
        self.verify_button.clicked.connect(self.on_verify_clicked)
        self.verify_armored_button.clicked.connect(self.on_verify_armored_clicked)
        self.verify_gpg_tab.signal_verify_gpg_message.connect(self.on_verify_gpg_clicked)

        self.verify_tab = QWidget()
        verify_layout = QGridLayout(self.verify_tab)
        verify_layout.setColumnMinimumWidth(1, FORM_LABEL_FIELD_SPACING)
        verify_layout.setColumnStretch(2, 1)
        verify_layout.addWidget(self.verify_message_label, 0, 0)
        verify_layout.addWidget(self.verify_message_edit, 0, 2, 1, 3)
        verify_layout.addWidget(self.verify_address_label, 1, 0)
        verify_layout.addWidget(self.verify_address_edit, 1, 2, 1, 3)
        verify_layout.addWidget(self.verify_signature_label, 2, 0)
        verify_layout.addWidget(self.verify_signature_edit, 2, 2, 1, 3)
        self.verify_button_box.addButton(self.verify_button, QDialogButtonBox.ButtonRole.ActionRole)
        verify_layout.addWidget(self.verify_button_box, 3, 2, 1, 3)

        self.verify_armored_tab = QWidget()
        verify_armored_layout = QVBoxLayout(self.verify_armored_tab)
        verify_armored_layout.addWidget(self.armored_message_edit)
        verify_armored_button_box = QDialogButtonBox(Qt.Orientation.Horizontal)
        verify_armored_button_box.addButton(
            self.verify_armored_button, QDialogButtonBox.ButtonRole.ActionRole
        )
        verify_armored_layout.addWidget(verify_armored_button_box)

        self.tabs = QTabWidget(self)
        self.tabs.addTab(self.sign_tab, "")
        self.tabs.addTab(self.verify_tab, "")
        self.tabs.addTab(self.verify_armored_tab, "")
        self.tabs.addTab(self.verify_gpg_tab, "")

        main_layout = QVBoxLayout(self)
        main_layout.addWidget(self.tabs)
        main_layout.addWidget(self.result_label)

        self.signals_min.language_switch.connect(self.updateUI)
        self.updateUI()

    def on_verify_clicked(self) -> None:
        """Verify the provided signature for the given address and message."""

        address = self.verify_address_edit.text().strip()
        signature = self.verify_signature_edit.text().strip()
        message = self.verify_message_edit.toPlainText()

        if not address or not signature or not message:
            self._set_result(
                self.tr("Address, message and signature are required for verification."),
                success=False,
            )
            return

        verifyer = MessageSignatureVerifyer()
        result = verifyer.verify_message(address, message, signature)

        if result.match:
            warning_text = "\n".join(result.warnings)
            body = self.tr("Signature matches the provided address.")
            if warning_text:
                body += f"\n{warning_text}"
            self._set_result(body, success=True)
            return

        error_message = result.error or self.tr("Verification failed.")
        warnings = "\n".join(result.warnings)
        if warnings:
            error_message += f"\n{warnings}"
        self._set_result(error_message, success=False)

    def on_verify_armored_clicked(self) -> None:
        """Verify a BIP-0137 ASCII-armored message block."""

        armored_text = self.armored_message_edit.toPlainText()
        if not armored_text.strip():
            self._set_result(self.tr("ASCII armored message is required."), success=False)
            return

        verifyer = MessageSignatureVerifyer()
        result = verifyer.verify_message_asciguarded(armored_text)

        if result.match:
            warning_text = "\n".join(result.warnings)
            body = self.tr("Armored message is valid.")
            if warning_text:
                body += f"\n{warning_text}"
            self._set_result(body, success=True)
            return

        error_message = result.error or self.tr("Verification failed.")
        warnings = "\n".join(result.warnings)
        if warnings:
            error_message += f"\n{warnings}"
        self._set_result(error_message, success=False)

    def on_verify_gpg_clicked(self, signed_message: str) -> None:
        """Verify an ASCII-armored PGP signed message."""

        result = verify_gpg_signed_message(
            signed_message,
            parent=self,
        )
        self._set_result(result.message, success=result.success)

    def _set_result(self, message: str, *, success: bool) -> None:
        """Display the verification outcome."""

        self.result_label.setText(message)
        color = "green" if success else "red"
        self.result_label.setStyleSheet(f"color: {color};")

    def updateUI(self) -> None:
        """Update translatable strings."""

        self.verify_message_label.setText(self.tr("Message"))
        self.verify_address_label.setText(self.tr("Address"))
        self.verify_signature_label.setText(self.tr("Signature"))
        self.verify_message_edit.setPlaceholderText(self.tr("Enter message"))
        self.verify_address_edit.setPlaceholderText(self.tr("Address used to sign the message"))
        self.verify_signature_edit.setPlaceholderText(self.tr("Base64 signature"))
        self.armored_message_edit.setPlaceholderText(
            """-----BEGIN BITCOIN SIGNED MESSAGE-----
test
-----BEGIN BITCOIN SIGNATURE-----
bcrt1qznp9gqwteevnnyf8gsq5x7vjkd67ccmx0f9j55
KHtJPcAxgXox0oi6N9u+E3Bt1aWPo9DriQoCcnd/9c/0BxWozkTte2FQ+R20+ZTKQWUW17rGjNBww9qq8XX5usI=
-----END BITCOIN SIGNATURE-----
"""
        )
        self.verify_button.setText(self.tr("Verify"))
        self.verify_armored_button.setText(self.tr("Verify"))
        self.tabs.setTabText(0, self.tr("Sign"))
        self.tabs.setTabText(1, self.tr("Verify"))
        self.tabs.setTabText(2, self.tr("Verify ASCII Armour"))
        self.tabs.setTabText(3, self.tr("Verify PGP"))
        self.sign_tab.updateUI()
        self.verify_gpg_tab.updateUI()
