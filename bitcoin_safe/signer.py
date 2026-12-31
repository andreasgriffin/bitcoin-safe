#
# Bitcoin-Safe
# Copyright (C) 2023-2026 Andreas Griffin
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

import bdkpython as bdk
from bitcoin_qr_tools.gui.bitcoin_video_widget import (
    BitcoinVideoWidget,
    DecodingException,
)
from bitcoin_safe_lib.async_tools.loop_in_thread import LoopInThread
from bitcoin_safe_lib.bitcoin_data.data import Data, DataType
from bitcoin_safe_lib.gui.qt.signal_tracker import SignalProtocol
from bitcoin_safe_lib.gui.qt.util import question_dialog
from bitcoin_safe_lib.tx_util import tx_of_psbt_to_hex, tx_to_hex
from bitcoin_usb.dialogs import AutoScanMode
from bitcoin_usb.software_signer import SoftwareSigner
from bitcoin_usb.usb_gui import USBGui
from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtWidgets import QWidget

from bitcoin_safe.constants import LOGO_NAME
from bitcoin_safe.descriptors import get_simple_pubkey_providers
from bitcoin_safe.gui.qt.util import Message, MessageType, caught_exception_message, svg_tools
from bitcoin_safe.i18n import translate
from bitcoin_safe.input_signature_verifier import InputVerdict, Prevout, verify_transaction
from bitcoin_safe.psbt_util import (
    PartialSig,
    PsbtInputVerification,
    previous_txout,
    read_psbt,
    unsigned_tx_bytes,
)

from .gui.qt.dialog_import import ImportDialog
from .keystore import KeyStoreImporterTypes
from .pythonbdk_types import AddressInfoMin
from .wallet import Wallet

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SeedSignOption:
    signer_label: str
    signer: SoftwareSigner
    bip32_path: str

    @property
    def label(self) -> str:
        return f"{self.signer_label} - {self.signer.get_fingerprint().upper()}"


def seed_sign_options(wallet: Wallet, address_info: AddressInfoMin) -> list[SeedSignOption]:
    """One option per seed keystore whose fingerprint is a pubkey of the wallet descriptor.

    Each option signs with the key at the address's BIP32 path for that keystore's pubkey.
    A seed imported into several keystores is listed once, using the first keystore.
    """
    receive_descriptor, change_descriptor = wallet.multipath_descriptor.to_single_descriptors()
    options: list[SeedSignOption] = []
    seen_fingerprints: set[str] = set()
    for provider in get_simple_pubkey_providers(str(wallet.multipath_descriptor)):
        fingerprint = provider.fingerprint.lower()
        if fingerprint in seen_fingerprints:
            continue
        keystore = next(
            (
                keystore
                for keystore in wallet.keystores
                if keystore and keystore.mnemonic and keystore.fingerprint.lower() == fingerprint
            ),
            None,
        )
        if not keystore or not keystore.mnemonic:
            continue
        seen_fingerprints.add(fingerprint)
        options.append(
            SeedSignOption(
                signer_label=keystore.hardware_signer_label(),
                signer=SoftwareSigner(
                    mnemonic=keystore.mnemonic,
                    network=wallet.network,
                    receive_descriptor=receive_descriptor.to_string_with_secret(),
                    change_descriptor=change_descriptor.to_string_with_secret(),
                ),
                bip32_path=provider.get_address_bip32_path(
                    kind=address_info.keychain, index=address_info.index
                ),
            )
        )
    return options


@dataclass(frozen=True)
class SignerIdentity:
    id: str
    fingerprint: str = ""
    label: str = ""

    @property
    def display_name(self) -> str:
        return self.label or self.fingerprint or self.id


class AbstractSignatureImporter(QObject):
    signal_signature_added = cast(SignalProtocol[[bdk.Psbt]], pyqtSignal(bdk.Psbt))
    signal_final_tx_received = cast(SignalProtocol[[bdk.Transaction]], pyqtSignal(bdk.Transaction))
    keystore_type = KeyStoreImporterTypes.clipboard

    def __init__(
        self,
        network: bdk.Network,
        loop_in_thread: LoopInThread,
        close_all_video_widgets: SignalProtocol[[]],
        display_label: str,
        signer_identities: list[SignerIdentity],
        signatures: dict[int, PartialSig] | None = None,
    ) -> None:
        """Initialize instance."""
        super().__init__()
        self.network = network
        self.signatures = dict(signatures) if signatures else {}
        self.display_label = display_label
        self.signer_identities = signer_identities
        self.close_all_video_widgets = close_all_video_widgets
        self.loop_in_thread = loop_in_thread

    def _message_parent(self) -> QWidget | None:
        """Get the QWidget parent for message dialogs."""
        parent = self.parent()
        return parent if isinstance(parent, QWidget) else None

    def sign(self, psbt: bdk.Psbt, sign_options: bdk.SignOptions | None = None):
        """Sign."""
        pass

    @property
    def label(self) -> str:
        """Label."""
        return ""

    @property
    def signing_fingerprints(self) -> list[str]:
        return [identity.fingerprint for identity in self.signer_identities if identity.fingerprint]

    @property
    def signature_available(self) -> bool:
        return bool(self.signatures)

    def get_singing_options(self):
        """Get singing options."""
        pass

    def can_sign(self) -> bool:
        """Can sign."""
        return False

    def handle_string_input(self, original_psbt: bdk.Psbt, s: str):
        """Handle string input."""
        self.handle_data_input(original_psbt, Data.from_str(s, network=self.network))

    def handle_data_input(self, original_psbt: bdk.Psbt, data: Data):
        """Handle data input."""
        logger.debug(f"handle_data_input {data.data_type=}")
        try:
            if data.data_type == DataType.PSBT:
                scanned_psbt: bdk.Psbt = data.data

                logger.debug(f"{str(scanned_psbt.serialize())[:4]=}")
                # 'combine' will throw an error if the new PSBT doesnt match original_psbt
                # (different inputs or outputs) will not be allowed
                # https://docs.rs/bitcoin/0.32.6/src/bitcoin/psbt/mod.rs.html#222
                scanned_psbt = PsbtInputVerification(scanned_psbt, prev_tx_supplier=original_psbt).finish()
                psbt2 = PsbtInputVerification(original_psbt.combine(scanned_psbt)).finish()

                if psbt2.serialize() == original_psbt.serialize():
                    Message(
                        self.tr("No additional signatures were added"),
                        type=MessageType.Error,
                        parent=self._message_parent(),
                    )
                    return

                # check if the tx can be finalized:
                finalize_result = psbt2.finalize()
                if finalize_result.could_finalize:
                    finalized_tx = finalize_result.psbt.extract_tx()
                    assert unsigned_tx_bytes(finalized_tx) == unsigned_tx_bytes(original_psbt.extract_tx()), (
                        self.tr("The transaction changed during finalization.")
                    )
                    self.signal_final_tx_received.emit(finalized_tx)
                    return

                logger.debug(f"psbt updated {str(psbt2.extract_tx().compute_txid())[:4]=}")
                self.signal_signature_added.emit(psbt2)

            elif data.data_type == DataType.Tx:
                scanned_tx: bdk.Transaction = data.data
                if unsigned_tx_bytes(scanned_tx) != unsigned_tx_bytes(original_psbt.extract_tx()):
                    Message(
                        self.tr("The signed transaction does not match the original transaction."),
                        type=MessageType.Error,
                        parent=self._message_parent(),
                    )
                    return
                if tx_to_hex(scanned_tx) == tx_to_hex(original_psbt.extract_tx()):
                    Message(
                        self.tr("No additional signatures were added"),
                        type=MessageType.Error,
                        parent=self._message_parent(),
                    )
                    return

                psbt_inputs = read_psbt(original_psbt).inputs
                if len(scanned_tx.input()) != len(psbt_inputs):
                    Message(
                        self.tr("The signed transaction does not match the original PSBT inputs."),
                        type=MessageType.Error,
                        parent=self._message_parent(),
                    )
                    return
                prevouts: list[Prevout | None] = []
                for psbt_input in psbt_inputs:
                    previous = previous_txout(psbt_input)
                    prevouts.append(
                        Prevout(bytes(previous.script_pubkey.to_bytes()), previous.value.to_sat())
                        if previous is not None
                        else None
                    )
                verification = verify_transaction(scanned_tx, prevouts)
                if verification.is_invalid or any(
                    verdict is not InputVerdict.valid for verdict in verification.verdicts
                ):
                    Message(
                        self.tr("The transaction is not fully signed or contains invalid signatures."),
                        type=MessageType.Error,
                        parent=self._message_parent(),
                    )
                    return

                self.signal_final_tx_received.emit(scanned_tx)
            else:
                logger.warning(f"Datatype {data.data_type} is not valid for importing signatures")

        except bdk.PsbtError.UnexpectedUnsignedTx as e:
            Message(
                self.tr("The input is incompatible with the PSBT to be signed.")
                + f"\n{type(e).__name__}\n{e}",
                type=MessageType.Error,
                parent=self._message_parent(),
            )
            return
        except Exception as e:
            logger.exception("Could not verify imported signing data")
            Message(
                self.tr("Could not verify PSBT inputs") + f"\n{e}",
                type=MessageType.Error,
                parent=self._message_parent(),
            )
            return


class SignatureImporterWallet(AbstractSignatureImporter):
    keystore_type = KeyStoreImporterTypes.seed

    def __init__(
        self,
        wallet: Wallet,
        network: bdk.Network,
        loop_in_thread: LoopInThread,
        close_all_video_widgets: SignalProtocol[[]],
        display_label: str,
        signer_identities: list[SignerIdentity],
        signatures: dict[int, PartialSig] | None = None,
    ) -> None:
        """Initialize instance."""
        super().__init__(
            network=network,
            display_label=display_label,
            signer_identities=signer_identities,
            signatures=signatures,
            loop_in_thread=loop_in_thread,
            close_all_video_widgets=close_all_video_widgets,
        )
        self.wallet = wallet
        self.wallet_id = wallet.id

        receive_descriptor, change_descriptor = wallet.multipath_descriptor.to_single_descriptors()
        # Start with public descriptors so, for example, selecting seed B cannot also sign with seed A.
        self.software_signers = {
            keystore.fingerprint.upper(): SoftwareSigner(
                mnemonic=keystore.mnemonic,
                network=self.network,
                receive_descriptor=str(receive_descriptor),
                change_descriptor=str(change_descriptor),
            )
            for keystore in wallet.keystores
            if keystore.mnemonic
        }

    def can_sign(self) -> bool:
        """Can sign."""
        return bool(self.software_signers)

    def sign(
        self, psbt: bdk.Psbt, sign_options: bdk.SignOptions | None = None, fingerprint: str | None = None
    ) -> None:
        """Sign."""
        original_unsigned_tx = unsigned_tx_bytes(psbt.extract_tx())
        original_serialized_tx = tx_of_psbt_to_hex(psbt)
        try:
            for signer_fingerprint, software_signer in self.software_signers.items():
                if fingerprint is not None and signer_fingerprint != fingerprint.upper():
                    continue
                new_psbt = software_signer.sign_psbt(psbt)
                if new_psbt:
                    psbt = new_psbt
        except bdk.SignerError.NonStandardSighash as e:
            caught_exception_message(
                e,
                title=self.tr(
                    "The PSBT requests a non-standard sighash. Refusing to sign this malformed PSBT."
                ),
                parent=self._message_parent(),
            )
            return
        except bdk.SignerError.MiniscriptPsbt as e:
            caught_exception_message(
                e,
                title=self.tr(
                    "The PSBT contains inconsistent UTXO data. Refusing to sign this malformed PSBT."
                ),
                parent=self._message_parent(),
            )
            return
        except Exception as e:
            caught_exception_message(e, parent=self._message_parent())
            return

        if original_unsigned_tx != unsigned_tx_bytes(psbt.extract_tx()):
            Message(
                self.tr("The signed transaction does not match the original transaction. Aborting."),
                parent=self._message_parent(),
            )
            return

        logger.debug(f"psbt before signing: {tx_of_psbt_to_hex(psbt)[:4]=}")

        signing_was_successful: bool = original_serialized_tx != tx_of_psbt_to_hex(psbt)

        if signing_was_successful:
            logger.debug(f"psbt after signing: {tx_of_psbt_to_hex(psbt)[:4]=}")

        else:
            logger.debug("signing not completed")
        self.signal_signature_added.emit(psbt)

    @property
    def label(self) -> str:
        """Label."""
        return self.wallet_id


class SignatureImporterQR(AbstractSignatureImporter):
    keystore_type = KeyStoreImporterTypes.qr

    def __init__(
        self,
        network: bdk.Network,
        loop_in_thread: LoopInThread,
        close_all_video_widgets: SignalProtocol[[]],
        display_label: str,
        signer_identities: list[SignerIdentity],
        signatures: dict[int, PartialSig] | None = None,
        label: str | None = None,
    ) -> None:
        """Initialize instance."""
        super().__init__(
            network=network,
            display_label=display_label,
            signer_identities=signer_identities,
            signatures=signatures,
            loop_in_thread=loop_in_thread,
            close_all_video_widgets=close_all_video_widgets,
        )
        self._label = label if label else self.tr("Scan QR code")
        self._temp_bitcoin_video_widget: BitcoinVideoWidget | None = None

        self.close_all_video_widgets.connect(self.close_video_widget)

    def close_video_widget(self):
        """Close video widget."""
        if self._temp_bitcoin_video_widget:
            self._temp_bitcoin_video_widget.close()

    def sign(self, psbt: bdk.Psbt, sign_options: bdk.SignOptions | None = None):
        """Sign."""

        def _exception_callback(e: Exception) -> None:
            """Exception callback."""
            if isinstance(e, DecodingException):
                if question_dialog(self.tr("Could not recognize the input. Do you want to scan again?")):
                    self.sign(psbt=psbt, sign_options=sign_options)
                else:
                    return
            else:
                Message(f"{type(e).__name__}\n{e}", type=MessageType.Error, parent=self._message_parent())

        self.close_all_video_widgets.emit()
        self._temp_bitcoin_video_widget = BitcoinVideoWidget(network=self.network)
        self._temp_bitcoin_video_widget.signal_data.connect(partial(self.handle_data_input, psbt))
        self._temp_bitcoin_video_widget.signal_recognize_exception.connect(_exception_callback)
        self._temp_bitcoin_video_widget.show()

    @property
    def label(self) -> str:
        """Label."""
        return f"{self._label}"


class SignatureImporterFile(SignatureImporterQR):
    keystore_type = KeyStoreImporterTypes.file

    def __init__(
        self,
        network: bdk.Network,
        close_all_video_widgets: SignalProtocol[[]],
        loop_in_thread: LoopInThread,
        display_label: str,
        signer_identities: list[SignerIdentity],
        signatures: dict[int, PartialSig] | None = None,
        label: str = translate("importer", "Import file"),
    ) -> None:
        """Initialize instance."""
        super().__init__(
            network=network,
            display_label=display_label,
            signer_identities=signer_identities,
            signatures=signatures,
            label=label,
            close_all_video_widgets=close_all_video_widgets,
            loop_in_thread=loop_in_thread,
        )

    def sign(self, psbt: bdk.Psbt, sign_options: bdk.SignOptions | None = None):
        """Sign."""
        self.tx_dialog = ImportDialog(
            network=self.network,
            window_title=self.tr("Import signed PSBT"),
            on_open=partial(self.handle_string_input, psbt),
            text_button_ok=self.tr("OK"),
            text_instruction_label=self.tr("Please paste your PSBT in here, or drop a file"),
            text_placeholder=self.tr("Paste your PSBT in here or drop a file"),
            close_all_video_widgets=self.close_all_video_widgets,
        )
        self.tx_dialog.show()
        # tx_dialog.text_edit.button_open_file.click()

    @property
    def label(self) -> str:
        """Label."""
        return f"{self._label}"


class SignatureImporterClipboard(SignatureImporterFile):
    keystore_type = KeyStoreImporterTypes.clipboard

    def __init__(
        self,
        network: bdk.Network,
        close_all_video_widgets: SignalProtocol[[]],
        loop_in_thread: LoopInThread,
        display_label: str,
        signer_identities: list[SignerIdentity],
        signatures: dict[int, PartialSig] | None = None,
        label: str = translate("importer", "Import Signature"),
    ) -> None:
        """Initialize instance."""
        super().__init__(
            network=network,
            display_label=display_label,
            signer_identities=signer_identities,
            signatures=signatures,
            label=label,
            close_all_video_widgets=close_all_video_widgets,
            loop_in_thread=loop_in_thread,
        )

    def sign(self, psbt: bdk.Psbt, sign_options: bdk.SignOptions | None = None):
        """Sign."""
        self.tx_dialog = ImportDialog(
            network=self.network,
            window_title=self.tr("Import signed PSBT"),
            on_open=partial(self.handle_string_input, psbt),
            text_button_ok=self.tr("OK"),
            text_instruction_label=self.tr("Please paste your PSBT in here, or drop a file"),
            text_placeholder=self.tr("Paste your PSBT in here or drop a file"),
            close_all_video_widgets=self.close_all_video_widgets,
        )
        self.tx_dialog.show()

    @property
    def label(self) -> str:
        """Label."""
        return f"{self._label}"


class SignatureImporterUSB(SignatureImporterQR):
    keystore_type = KeyStoreImporterTypes.hwi

    def __init__(
        self,
        network: bdk.Network,
        close_all_video_widgets: SignalProtocol[[]],
        loop_in_thread: LoopInThread,
        display_label: str,
        signer_identities: list[SignerIdentity],
        signatures: dict[int, PartialSig] | None = None,
        label: str | None = None,
    ) -> None:
        """Initialize instance."""
        label = label if label else self.tr("USB and Bluetooth")
        super().__init__(
            network=network,
            display_label=display_label,
            signer_identities=signer_identities,
            signatures=signatures,
            label=label,
            close_all_video_widgets=close_all_video_widgets,
            loop_in_thread=loop_in_thread,
        )
        self.usb_gui = USBGui(
            self.network, loop_in_thread=loop_in_thread, window_icon=svg_tools.get_QIcon(LOGO_NAME)
        )

    def sign(
        self,
        psbt: bdk.Psbt,
        sign_options: bdk.SignOptions | None = None,
        autoscan_mode: AutoScanMode = AutoScanMode.USB,
    ):
        self.usb_gui.set_autoscan_mode(autoscan_mode)
        try:
            signed_psbt = self.usb_gui.sign(psbt)
            if signed_psbt:
                self.handle_data_input(psbt, Data.from_psbt(signed_psbt, network=self.network))
        except Exception as e:
            logger.debug(f"{self.__class__.__name__}: {e}")
            if "multisig" in str(e).lower():
                question_dialog(
                    self.tr(
                        "Please do 'Wallet --> Export --> Export for ...' and "
                        "register the multisignature wallet on the hardware signer."
                    )
                )
            else:
                caught_exception_message(e, parent=self._message_parent())

    @property
    def label(self) -> str:
        """Label."""
        return f"{self._label}"
