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

from dataclasses import dataclass, field
from threading import Event, get_ident
from types import SimpleNamespace
from unittest.mock import Mock, patch

import bdkpython as bdk
import pytest
from bip32_descriptors.bip32.key_origin import BIP32KeyOrigin
from bitcoin_qr_tools.qr_generator import QRGenerator
from bitcoin_qr_tools.unified_encoder import QrExportType, QrExportTypes, UnifiedEncoder
from bitcoin_safe_lib.bitcoin_data.data import Data, DataType
from btclib.tx import TxOut as BtclibTxOut
from btclib_wallet.psbt import PsbtIn
from PyQt6.QtWidgets import QPushButton
from pytestqt.qtbot import QtBot

from bitcoin_safe.gui.qt import export_data
from bitcoin_safe.gui.qt.export_data import ExportDataSimple
from bitcoin_safe.gui.qt.signer_ui import SignedUI
from bitcoin_safe.gui.qt.tx_signing_steps import (
    ExportImportUI,
    SignerUI,
    SigningDevice,
    TxSigningDeviceCard,
    TxSigningDeviceGuidance,
    TxSigningDeviceList,
    TxSigningHeaderState,
    TxSigningSteps,
    allows_psbt_qr_type_choice,
    preferred_psbt_qr_type,
)
from bitcoin_safe.gui.qt.ui_tx.ui_tx_viewer import UITx_Viewer
from bitcoin_safe.hardware_signers import HardwareSigners
from bitcoin_safe.keystore import KeyStore
from bitcoin_safe.psbt_util import (
    PartialSig,
    PubKeyInfo,
    SigningGroup,
    SigningInput,
    analyze_signing_inputs,
    previous_txout,
    read_psbt,
)
from bitcoin_safe.signals import Signals, WalletFunctions
from bitcoin_safe.signer import (
    SignatureImporterFile,
    SignatureImporterQR,
    SignatureImporterWallet,
    SignerIdentity,
)

from ...non_gui.test_psbt_util import (
    _TAP_PUBKEY,
    _TAP_PUBKEY_2,
    _psbt_with_taproot_entries,
    has_signature,
    mixed_input_no_signatures,
    mixed_input_no_signatures_partially_signed,
    mixed_inputs_finalized_and_nothing_signed_psbt,
    tr_psbt_singlesig,
)
from ...non_gui.utils import create_test_seed_keystores


def test_partially_signed_device_remains_available_for_pending_step() -> None:
    fingerprint = "AABBCCDD"
    signature = PartialSig("signature", "ALL")
    identity = SignerIdentity(id=fingerprint, fingerprint=fingerprint)
    completed = SimpleNamespace(signatures={0: signature}, signer_identities=[identity])
    pending = SimpleNamespace(signatures={}, signer_identities=[identity])
    widget = SimpleNamespace(
        signature_importer_dict={"wallet.0": [completed], "wallet.1": [pending]},
        _normalize_fingerprint=TxSigningSteps._normalize_fingerprint,
    )
    devices = {fingerprint: SigningDevice(fingerprint, fingerprint, HardwareSigners.generic)}
    TxSigningSteps._apply_signature_importer_details(widget, devices)  # type: ignore[arg-type]
    assert devices[fingerprint].signatures == {0: signature}
    assert devices[fingerprint].needs_signature
    assert not devices[fingerprint].signature_available


def test_wallet_sign_shows_message_for_nonstandard_sighash(qtbot: QtBot) -> None:
    importer = SignatureImporterWallet.__new__(SignatureImporterWallet)
    importer.software_signers = {
        "12345678": Mock(sign_psbt=Mock(side_effect=bdk.SignerError.NonStandardSighash()))
    }
    importer._message_parent = Mock(return_value=None)
    importer.tr = lambda text: text

    with (
        patch("bitcoin_safe.signer.tx_of_psbt_to_hex", return_value="tx"),
        patch("bitcoin_safe.signer.caught_exception_message") as caught_message,
    ):
        importer.sign(tr_psbt_singlesig, None)

    caught_message.assert_called_once()
    assert "non-standard sighash" in caught_message.call_args.kwargs["title"]


def test_krux_psbt_qr_prefers_bbqr() -> None:
    assert preferred_psbt_qr_type(HardwareSigners.krux_diy) == QrExportTypes.bbqr


def test_goldfish_psbt_qr_uses_ur() -> None:
    assert preferred_psbt_qr_type(HardwareSigners.goldfish) == QrExportTypes.ur
    assert not allows_psbt_qr_type_choice(HardwareSigners.goldfish)


def test_generic_signer_allows_psbt_qr_type_choice() -> None:
    assert preferred_psbt_qr_type(HardwareSigners.generic) == QrExportTypes.ur
    assert allows_psbt_qr_type_choice(HardwareSigners.generic)
    assert not allows_psbt_qr_type_choice(HardwareSigners.krux_diy)


@dataclass
class DummyWallet:
    id: str
    keystores: list
    owned_scripts: set[str] = field(default_factory=set)
    threshold: int = 1

    def signer_fallback_name(self, i: int) -> str:
        return f"Signer {i + 1}"

    def owns_psbt_input(self, inp: PsbtIn) -> bool:
        previous = previous_txout(inp)
        return bool(previous and previous.spk_hex in self.owned_scripts)

    def get_mn_tuple(self) -> tuple[int, int]:
        return self.threshold, len(self.keystores)


class DummyDescriptor:
    def to_string_with_secret(self) -> str:
        return "descriptor"


class DummyMultipathDescriptor:
    def to_single_descriptors(self) -> tuple[DummyDescriptor, DummyDescriptor]:
        return DummyDescriptor(), DummyDescriptor()


@pytest.mark.parametrize("script_path", [False, True])
def test_taproot_origin_without_fingerprint_is_enriched_from_wallet(script_path: bool) -> None:
    xpub = "xpub6BgBgsespWvERF3LHQu6CnqdvfEvtMcQjYrcRzx53QJjSxarj2afYWcLteoGVky7D3UKDP9QyrLprQ3VCECoY49yfdDEHGCtMMj92pReUsQ"
    pubkey = "cc8a4bc64d897bddc5fbc2f670f7a8ba0b386779106cf1223c6fc5d7cd6fc115"
    keystore = KeyStore(
        xpub=xpub, fingerprint="73C5DA0A", key_origin="m/86h/0h/0h", network=bdk.Network.BITCOIN
    )
    descriptor = bdk.Descriptor(f"tr({xpub}/0/*)", bdk.NetworkKind.MAIN)
    script = bytes(descriptor.derive_address(0, bdk.Network.BITCOIN).script_pubkey().to_bytes()).hex()
    leaf = "33" * 32
    path = "m/86'/0'/0'/0/0"
    key = bytes.fromhex(pubkey)
    signature = bytes.fromhex("11" * 64)
    source = PsbtIn(
        witness_utxo=BtclibTxOut(100000, bytes.fromhex(script)),
        taproot_internal_key=key,
        taproot_key_spend_signature=b"" if script_path else signature,
        taproot_script_spend_signatures={key + bytes.fromhex(leaf): signature} if script_path else {},
        taproot_hd_key_paths={
            key: (
                [bytes.fromhex(leaf)] if script_path else [],
                BIP32KeyOrigin(b"", path, check_validity=False),
            ),
            bytes.fromhex(_TAP_PUBKEY): (
                [bytes.fromhex(leaf)],
                BIP32KeyOrigin(b"", path, check_validity=False),
            ),
            bytes.fromhex(_TAP_PUBKEY_2): ([], BIP32KeyOrigin(bytes.fromhex("11223344"), path)),
        },
        check_validity=False,
    )
    simple_input = SigningInput.from_btclib(source)
    original = dict(source.taproot_hd_key_paths)
    assert simple_input.signature_for_pubkey(PubKeyInfo(keystore.fingerprint, pubkey, path)) is None
    wallet = DummyWallet(id="bip86", keystores=[keystore], owned_scripts={script})
    wallet.network = bdk.Network.BITCOIN
    wallet.bdkwallet = Mock(
        derivation_of_spk=Mock(return_value=bdk.KeychainAndIndex(keychain=bdk.KeychainKind.EXTERNAL, index=0))
    )
    wallet_functions = WalletFunctions(Signals())
    wallet_functions.get_wallets.connect(lambda: wallet, slot_name=wallet.id)
    viewer = SimpleNamespace(wallet_functions=wallet_functions)
    simple_psbt = [simple_input]

    UITx_Viewer.enrich_signing_inputs(viewer, simple_psbt)

    info = next(info for info in simple_input.pubkeys if info.pubkey == pubkey)
    assert info.fingerprint == keystore.fingerprint
    assert simple_input.verified_fingerprints == {key: keystore.fingerprint}
    assert source.taproot_hd_key_paths == original
    assert simple_input.signature_for_pubkey(info) == PartialSig("11" * 64, "DEFAULT")
    assert has_signature(simple_input, keystore.fingerprint)
    assert not has_signature(simple_input, "11223344")
    assert simple_input.wallet_id == wallet.id


def test_foreign_first_input_keeps_wallet_seed_option(qtbot: QtBot, loop_in_thread, monkeypatch) -> None:
    signals = Signals()
    wallet_functions = WalletFunctions(signals)
    psbt = mixed_input_no_signatures
    owned_input = analyze_signing_inputs(psbt)[2]
    previous_txout = owned_input.previous_txout()
    assert previous_txout
    keystore = create_test_seed_keystores(
        signers=1, key_origins=["m/84h/1h/0h"], network=bdk.Network.REGTEST
    )[0]
    keystore.fingerprint = owned_input.pubkeys[0].fingerprint
    other_keystore = create_test_seed_keystores(
        signers=1, key_origins=["m/84h/1h/1h"], network=bdk.Network.REGTEST, test_seed_offset=1
    )[0]
    other_keystore.mnemonic = None
    wallet = DummyWallet(
        id="seed-wallet", keystores=[keystore, other_keystore], owned_scripts={previous_txout.spk_hex}
    )
    wallet.multipath_descriptor = DummyMultipathDescriptor()
    second_input = analyze_signing_inputs(psbt)[3]
    second_txout = second_input.previous_txout()
    assert second_txout
    second_keystore = create_test_seed_keystores(
        signers=1, key_origins=["m/84h/1h/2h"], network=bdk.Network.REGTEST, test_seed_offset=2
    )[0]
    second_keystore.fingerprint = second_input.pubkeys[0].fingerprint
    second_wallet = DummyWallet(
        id="second-wallet", keystores=[second_keystore], owned_scripts={second_txout.spk_hex}
    )
    second_wallet.multipath_descriptor = DummyMultipathDescriptor()
    wallet_functions.get_wallets.connect(lambda: wallet, slot_name=wallet.id)
    wallet_functions.get_wallets.connect(lambda: second_wallet, slot_name=second_wallet.id)
    monkeypatch.setattr("bitcoin_safe.signer.SoftwareSigner", lambda **kwargs: object())

    viewer = SimpleNamespace(
        network=bdk.Network.REGTEST,
        wallet_functions=wallet_functions,
        signals=signals,
        loop_in_thread=loop_in_thread,
        tr=lambda text: text,
        import_trusted_psbt=lambda psbt: None,
        tx_received=lambda tx: None,
    )
    viewer._normalize_fingerprint = UITx_Viewer._normalize_fingerprint
    viewer._normalize_fingerprints = UITx_Viewer._normalize_fingerprints.__get__(viewer, SimpleNamespace)
    viewer._wallet_signing_fingerprints = UITx_Viewer._wallet_signing_fingerprints.__get__(
        viewer, SimpleNamespace
    )
    viewer.enrich_signing_inputs = UITx_Viewer.enrich_signing_inputs.__get__(viewer, SimpleNamespace)
    importers = UITx_Viewer.get_combined_signature_importers(viewer, psbt)
    assert not any(
        isinstance(importer, SignatureImporterWallet) for importer in next(iter(importers.values()))
    )
    wallet_importers = {
        importer.wallet_id: importer
        for group in importers.values()
        for importer in group
        if isinstance(importer, SignatureImporterWallet)
    }
    assert set(wallet_importers) == {wallet.id, second_wallet.id}
    for importer in wallet_importers.values():
        importer.sign = Mock()

    widget = TxSigningSteps(importers, psbt, bdk.Network.REGTEST, wallet_functions, loop_in_thread)
    qtbot.addWidget(widget)
    widget.show()
    step = widget.stacked_widget.widget(widget.current_index())
    assert isinstance(step, TxSigningDeviceList)
    non_seed_card = next(card for card in step.cards if card.device.fingerprint == other_keystore.fingerprint)
    assert not any(button.text() == "Sign now" for button in non_seed_card.body.findChildren(QPushButton))
    for seed_keystore, seed_wallet in [(keystore, wallet), (second_keystore, second_wallet)]:
        card = next(card for card in step.cards if card.device.fingerprint == seed_keystore.fingerprint)
        card.expand()
        seed_button = next(
            button for button in card.body.findChildren(QPushButton) if button.text() == "Sign now"
        )
        seed_button.click()
        wallet_importers[seed_wallet.id].sign.assert_called_once_with(
            psbt, fingerprint=seed_keystore.fingerprint
        )


def test_signed_ui_is_shown_on_matching_device_card(qtbot: QtBot, loop_in_thread, monkeypatch) -> None:
    signals = Signals()
    keystores = create_test_seed_keystores(
        signers=2,
        key_origins=["m/48h/1h/0h/2h", "m/48h/1h/1h/2h"],
        network=bdk.Network.REGTEST,
    )
    keystores[0].hardware_signer_id = HardwareSigners.jade.id
    keystores[1].hardware_signer_id = HardwareSigners.passport.id

    wallet = DummyWallet(id="multisig", keystores=keystores)
    signed_importer = SignatureImporterFile(
        network=bdk.Network.REGTEST,
        close_all_video_widgets=signals.close_all_video_widgets,
        loop_in_thread=loop_in_thread,
        display_label=keystores[0].fingerprint,
        signer_identities=[SignerIdentity(id=keystores[0].fingerprint, fingerprint=keystores[0].fingerprint)],
        signatures={0: PartialSig(signature="3044deadbeef", sighash_type="ALL")},
    )
    unsigned_importer = SignatureImporterQR(
        network=bdk.Network.REGTEST,
        close_all_video_widgets=signals.close_all_video_widgets,
        loop_in_thread=loop_in_thread,
        display_label=keystores[1].fingerprint,
        signer_identities=[SignerIdentity(id=keystores[1].fingerprint, fingerprint=keystores[1].fingerprint)],
    )
    monkeypatch.setattr(TxSigningSteps, "_involved_wallets", lambda self: [wallet])

    widget = TxSigningSteps(
        signature_importer_dict={"wallet.0": [signed_importer, unsigned_importer]},
        psbt=tr_psbt_singlesig,
        network=bdk.Network.REGTEST,
        wallet_functions=WalletFunctions(signals),
        loop_in_thread=loop_in_thread,
    )
    qtbot.addWidget(widget)
    widget.show()

    step_widget = widget.stacked_widget.widget(0)
    assert isinstance(step_widget, TxSigningDeviceList)
    assert len(step_widget.cards) == 2
    assert all(not card.is_expanded for card in step_widget.cards)

    signed_card = next(
        card for card in step_widget.cards if card.device.fingerprint == keystores[0].fingerprint
    )
    unsigned_card = next(
        card for card in step_widget.cards if card.device.fingerprint == keystores[1].fingerprint
    )

    signed_card.expand()
    signed_ui = signed_card.body.findChild(SignedUI)
    assert signed_ui
    assert keystores[0].fingerprint in signed_ui.edit_signature.toPlainText()
    assert unsigned_card.body.findChild(SignedUI) is None
    assert signed_card.header_status.textLabel.text() == "Signed"


def test_taproot_signature_populates_signed_and_unsigned_signing_steps(
    qtbot: QtBot, loop_in_thread, monkeypatch
) -> None:
    signals = Signals()
    wallet_functions = WalletFunctions(signals)
    keystores = create_test_seed_keystores(
        signers=2,
        key_origins=["m/48h/1h/0h/2h", "m/48h/1h/1h/2h"],
        network=bdk.Network.REGTEST,
    )
    first_key, second_key = bytes.fromhex(_TAP_PUBKEY), bytes.fromhex(_TAP_PUBKEY_2)
    psbt = _psbt_with_taproot_entries(
        [(b"\x14" + first_key + bytes.fromhex(leaf * 32), bytes.fromhex("44" * 64)) for leaf in ("33", "55")]
        + [
            (
                b"\x16" + first_key,
                b"\x02" + bytes.fromhex("33" * 32 + "55" * 32) + bytes.fromhex(keystores[0].fingerprint),
            ),
            (b"\x16" + second_key, b"\x00" + bytes.fromhex(keystores[1].fingerprint)),
        ]
    )
    source = read_psbt(psbt).inputs[0]
    source.hd_key_paths.clear()
    simple_input = SigningInput.from_btclib(source)
    simple_input.m_of_n = (2, 2)
    simple_psbt = [simple_input]
    monkeypatch.setattr(
        "bitcoin_safe.gui.qt.ui_tx.ui_tx_viewer.analyze_signing_inputs", lambda psbt: simple_psbt
    )
    wallet = DummyWallet(id="multisig", keystores=keystores)
    monkeypatch.setattr(TxSigningSteps, "_involved_wallets", lambda self: [wallet])
    viewer = SimpleNamespace(
        network=bdk.Network.REGTEST,
        wallet_functions=wallet_functions,
        signals=signals,
        loop_in_thread=loop_in_thread,
        tr=lambda text: text,
        import_trusted_psbt=lambda psbt: None,
        tx_received=lambda tx: None,
        enrich_signing_inputs=lambda psbt: psbt,
    )
    viewer._normalize_fingerprint = UITx_Viewer._normalize_fingerprint
    viewer._normalize_fingerprints = UITx_Viewer._normalize_fingerprints.__get__(viewer, SimpleNamespace)
    viewer._wallet_signing_fingerprints = UITx_Viewer._wallet_signing_fingerprints.__get__(
        viewer, SimpleNamespace
    )

    importers = UITx_Viewer.get_combined_signature_importers(viewer, tr_psbt_singlesig)
    steps = list(importers.values())
    assert len(steps) == 2
    assert steps[0][0].signatures == {0: PartialSig("44" * 64, "DEFAULT")}
    assert steps[0][0].signer_identities[0].fingerprint == keystores[0].fingerprint
    assert all(importer.signer_identities[0].fingerprint == keystores[1].fingerprint for importer in steps[1])
    assert not simple_input.is_fully_signed()

    widget = TxSigningSteps(
        importers,
        tr_psbt_singlesig,
        bdk.Network.REGTEST,
        wallet_functions,
        loop_in_thread,
        signing_inputs=simple_psbt,
    )
    qtbot.addWidget(widget)
    widget.show()
    widget.set_current_index(0)
    signed_step = widget.stacked_widget.widget(0)
    assert isinstance(signed_step, TxSigningDeviceList)
    signed_card = next(
        card for card in signed_step.cards if card.device.fingerprint == keystores[0].fingerprint
    )
    signed_card.expand()
    assert signed_card.body.findChild(SignedUI)
    assert signed_card.header_status.textLabel.text() == "Signed"

    widget.set_current_index(1)
    unsigned_step = widget.stacked_widget.widget(1)
    assert isinstance(unsigned_step, TxSigningDeviceList)
    unsigned_card = next(
        card for card in unsigned_step.cards if card.device.fingerprint == keystores[1].fingerprint
    )
    assert unsigned_card.body.findChild(SignedUI) is None
    assert unsigned_card.button_sign.text() == "Sign with this device"


def test_mixed_steps_keep_device_cards_instead_of_step_summary(
    qtbot: QtBot, loop_in_thread, monkeypatch
) -> None:
    signals = Signals()
    keystores = create_test_seed_keystores(
        signers=2,
        key_origins=["m/48h/1h/0h/2h", "m/48h/1h/1h/2h"],
        network=bdk.Network.REGTEST,
    )
    wallet = DummyWallet(id="multisig", keystores=keystores)
    signed_importer = SignatureImporterFile(
        network=bdk.Network.REGTEST,
        close_all_video_widgets=signals.close_all_video_widgets,
        loop_in_thread=loop_in_thread,
        display_label=keystores[0].fingerprint,
        signer_identities=[SignerIdentity(id=keystores[0].fingerprint, fingerprint=keystores[0].fingerprint)],
        signatures={0: PartialSig(signature="3044deadbeef", sighash_type="ALL")},
    )
    unsigned_importer = SignatureImporterQR(
        network=bdk.Network.REGTEST,
        close_all_video_widgets=signals.close_all_video_widgets,
        loop_in_thread=loop_in_thread,
        display_label=keystores[1].fingerprint,
        signer_identities=[SignerIdentity(id=keystores[1].fingerprint, fingerprint=keystores[1].fingerprint)],
    )
    monkeypatch.setattr(TxSigningSteps, "_involved_wallets", lambda self: [wallet])

    widget = TxSigningSteps(
        signature_importer_dict={
            "wallet.0": [signed_importer],
            "wallet.1": [unsigned_importer],
        },
        psbt=tr_psbt_singlesig,
        network=bdk.Network.REGTEST,
        wallet_functions=WalletFunctions(signals),
        loop_in_thread=loop_in_thread,
    )
    qtbot.addWidget(widget)
    widget.show()

    signed_step_widget = widget.stacked_widget.widget(0)
    unsigned_step_widget = widget.stacked_widget.widget(1)

    assert isinstance(unsigned_step_widget, TxSigningDeviceList)
    assert not isinstance(signed_step_widget, TxSigningDeviceList)

    unsigned_card = next(
        card for card in unsigned_step_widget.cards if card.device.fingerprint == keystores[1].fingerprint
    )
    unsigned_card.expand()

    assert unsigned_card.body.findChild(SignedUI) is None
    assert unsigned_card.button_sign.text() == "Sign with this device"
    assert {button.text() for button in unsigned_card.body.findChildren(QPushButton)} == {"Show QR Code"}

    widget.set_current_index(0)
    signed_step_widget = widget.stacked_widget.widget(0)
    assert isinstance(signed_step_widget, TxSigningDeviceList)


def test_non_seed_wallet_importer_keeps_hardware_signer_device_identity(qtbot: QtBot, loop_in_thread) -> None:
    signals = Signals()
    wallet_functions = WalletFunctions(signals)
    keystores = create_test_seed_keystores(
        signers=1,
        key_origins=["m/48h/1h/0h/2h"],
        network=bdk.Network.REGTEST,
    )
    keystore = keystores[0]
    keystore.hardware_signer_id = HardwareSigners.jade.id
    keystore.mnemonic = None
    previous_txout = analyze_signing_inputs(tr_psbt_singlesig)[0].previous_txout()
    assert previous_txout
    wallet = DummyWallet(id="multisig", keystores=[keystore], owned_scripts={previous_txout.spk_hex})
    wallet_functions.get_wallets.connect(lambda: wallet)

    qr_importer = SignatureImporterQR(
        network=bdk.Network.REGTEST,
        close_all_video_widgets=signals.close_all_video_widgets,
        loop_in_thread=loop_in_thread,
        display_label=keystore.fingerprint,
        signer_identities=[SignerIdentity(id=keystore.fingerprint, fingerprint=keystore.fingerprint)],
    )

    widget = TxSigningSteps(
        signature_importer_dict={"wallet.0": [qr_importer]},
        psbt=tr_psbt_singlesig,
        network=bdk.Network.REGTEST,
        wallet_functions=wallet_functions,
        loop_in_thread=loop_in_thread,
    )
    qtbot.addWidget(widget)
    widget.show()

    assert len(widget.signing_devices) == 1
    device = widget.signing_devices[0]
    assert device.fingerprint == keystore.fingerprint
    assert device.hardware_signer == HardwareSigners.jade
    assert not device.has_seed

    step_widget = widget.stacked_widget.widget(0)
    assert isinstance(step_widget, TxSigningDeviceList)
    assert len(step_widget.cards) == 1

    card = step_widget.cards[0]
    assert card.header_title.text() == HardwareSigners.jade.display_name
    assert card.device.hardware_signer == HardwareSigners.jade
    assert card.is_expanded
    assert {button.text() for button in card.body.findChildren(QPushButton)} == {"Show QR Code"}
    card.button_close.click()
    assert not card.is_expanded


def test_shared_signer_does_not_add_devices_from_uninvolved_wallet(qtbot: QtBot, loop_in_thread) -> None:
    signals = Signals()
    wallet_functions = WalletFunctions(signals)
    keystores = create_test_seed_keystores(
        signers=3,
        key_origins=["m/48h/1h/0h/2h", "m/48h/1h/1h/2h", "m/48h/1h/2h/2h"],
        network=bdk.Network.REGTEST,
    )
    for keystore in keystores:
        keystore.mnemonic = None

    previous_txout = analyze_signing_inputs(tr_psbt_singlesig)[0].previous_txout()
    assert previous_txout
    involved_wallet = DummyWallet(
        id="involved",
        keystores=keystores[:2],
        owned_scripts={previous_txout.spk_hex},
    )
    uninvolved_wallet = DummyWallet(
        id="uninvolved",
        keystores=[keystores[0], keystores[2]],
    )
    wallet_functions.get_wallets.connect(lambda: involved_wallet, slot_name=involved_wallet.id)
    wallet_functions.get_wallets.connect(lambda: uninvolved_wallet, slot_name=uninvolved_wallet.id)

    qr_importer = SignatureImporterQR(
        network=bdk.Network.REGTEST,
        close_all_video_widgets=signals.close_all_video_widgets,
        loop_in_thread=loop_in_thread,
        display_label=involved_wallet.id,
        signer_identities=[
            SignerIdentity(id=keystore.fingerprint, fingerprint=keystore.fingerprint)
            for keystore in involved_wallet.keystores
        ],
    )

    widget = TxSigningSteps(
        signature_importer_dict={"involved.0": [qr_importer]},
        psbt=tr_psbt_singlesig,
        network=bdk.Network.REGTEST,
        wallet_functions=wallet_functions,
        loop_in_thread=loop_in_thread,
    )
    qtbot.addWidget(widget)

    assert {device.fingerprint for device in widget.signing_devices} == {
        keystores[0].fingerprint,
        keystores[1].fingerprint,
    }
    assert all(device.wallet_ids == [involved_wallet.id] for device in widget.signing_devices)


def test_inputs_from_two_wallets_include_all_wallet_signers(qtbot: QtBot, loop_in_thread) -> None:
    signals = Signals()
    wallet_functions = WalletFunctions(signals)
    first_keystores = create_test_seed_keystores(
        signers=2,
        key_origins=["m/48h/1h/0h/2h", "m/48h/1h/1h/2h"],
        network=bdk.Network.REGTEST,
    )
    second_keystores = create_test_seed_keystores(
        signers=2,
        key_origins=["m/48h/1h/2h/2h", "m/48h/1h/3h/2h"],
        network=bdk.Network.REGTEST,
        test_seed_offset=2,
    )
    simple_inputs = analyze_signing_inputs(mixed_inputs_finalized_and_nothing_signed_psbt)
    first_txout = simple_inputs[0].previous_txout()
    second_txout = simple_inputs[1].previous_txout()
    assert first_txout
    assert second_txout

    first_wallet = DummyWallet(
        id="first",
        keystores=first_keystores,
        owned_scripts={first_txout.spk_hex},
    )
    second_wallet = DummyWallet(
        id="second",
        keystores=second_keystores,
        owned_scripts={second_txout.spk_hex},
    )
    wallet_functions.get_wallets.connect(lambda: first_wallet, slot_name=first_wallet.id)
    wallet_functions.get_wallets.connect(lambda: second_wallet, slot_name=second_wallet.id)

    widget = TxSigningSteps(
        signature_importer_dict={"mixed.0": []},
        psbt=mixed_inputs_finalized_and_nothing_signed_psbt,
        network=bdk.Network.REGTEST,
        wallet_functions=wallet_functions,
        loop_in_thread=loop_in_thread,
    )
    qtbot.addWidget(widget)

    expected_wallet_by_fingerprint = {
        **{keystore.fingerprint: first_wallet.id for keystore in first_keystores},
        **{keystore.fingerprint: second_wallet.id for keystore in second_keystores},
    }
    assert {device.fingerprint: device.wallet_ids for device in widget.signing_devices} == {
        fingerprint: [wallet_id] for fingerprint, wallet_id in expected_wallet_by_fingerprint.items()
    }


def _make_qr_device_card(
    qtbot: QtBot,
    loop_in_thread,
    hardware_signer=HardwareSigners.jade,
) -> TxSigningDeviceCard:
    signals = Signals()
    qr_importer = SignatureImporterQR(
        network=bdk.Network.REGTEST,
        close_all_video_widgets=signals.close_all_video_widgets,
        loop_in_thread=loop_in_thread,
        display_label="836DA7F8",
        signer_identities=[SignerIdentity(id="836DA7F8", fingerprint="836DA7F8")],
    )
    card = TxSigningDeviceCard(
        device=SigningDevice(
            fingerprint="836DA7F8",
            label=hardware_signer.display_name,
            hardware_signer=hardware_signer,
            wallet_ids=["multisig with jade"],
        ),
        signature_importers=[qr_importer],
        psbt=tr_psbt_singlesig,
        network=bdk.Network.REGTEST,
        wallet_functions=WalletFunctions(signals),
        loop_in_thread=loop_in_thread,
    )
    qtbot.addWidget(card)
    card.show()
    card.expand()
    return card


def _make_file_device_card(qtbot: QtBot, loop_in_thread) -> TxSigningDeviceCard:
    signals = Signals()
    file_importer = SignatureImporterFile(
        network=bdk.Network.REGTEST,
        close_all_video_widgets=signals.close_all_video_widgets,
        loop_in_thread=loop_in_thread,
        display_label="836DA7F8",
        signer_identities=[SignerIdentity(id="836DA7F8", fingerprint="836DA7F8")],
    )
    card = TxSigningDeviceCard(
        device=SigningDevice(
            fingerprint="836DA7F8",
            label=HardwareSigners.jade.display_name,
            hardware_signer=HardwareSigners.jade,
            wallet_ids=["multisig with jade"],
        ),
        signature_importers=[file_importer],
        psbt=tr_psbt_singlesig,
        network=bdk.Network.REGTEST,
        wallet_functions=WalletFunctions(signals),
        loop_in_thread=loop_in_thread,
    )
    qtbot.addWidget(card)
    card.show()
    card.expand()
    return card


def _make_guided_steps_widget(
    qtbot: QtBot,
    loop_in_thread,
    monkeypatch,
    wizard_send_test_index: int,
    group_indexes: list[list[int]],
    signed_indexes: tuple[int, ...] = (),
    signer_count: int = 3,
) -> tuple[TxSigningSteps, list]:
    signals = Signals()
    keystores = create_test_seed_keystores(
        signers=signer_count,
        key_origins=[f"m/48h/1h/{i}h/2h" for i in range(signer_count)],
        network=bdk.Network.REGTEST,
    )
    wallet = DummyWallet(id="multisig", keystores=keystores)
    signer_groups = [[keystores[index].fingerprint for index in group] for group in group_indexes]
    qr_importer = SignatureImporterQR(
        network=bdk.Network.REGTEST,
        close_all_video_widgets=signals.close_all_video_widgets,
        loop_in_thread=loop_in_thread,
        display_label=keystores[0].fingerprint,
        signer_identities=[SignerIdentity(id=keystores[0].fingerprint, fingerprint=keystores[0].fingerprint)],
    )
    signature_importers: list = [qr_importer]
    for index in signed_indexes:
        fingerprint = keystores[index].fingerprint
        signature_importers.append(
            SignatureImporterFile(
                network=bdk.Network.REGTEST,
                close_all_video_widgets=signals.close_all_video_widgets,
                loop_in_thread=loop_in_thread,
                display_label=fingerprint,
                signer_identities=[SignerIdentity(id=fingerprint, fingerprint=fingerprint)],
                signatures={0: PartialSig(signature="3044deadbeef", sighash_type="ALL")},
            )
        )

    monkeypatch.setattr(TxSigningSteps, "_involved_wallets", lambda self: [wallet])
    widget = TxSigningSteps(
        signature_importer_dict={"wallet.0": signature_importers},
        psbt=tr_psbt_singlesig,
        network=bdk.Network.REGTEST,
        wallet_functions=WalletFunctions(signals),
        loop_in_thread=loop_in_thread,
        wizard_send_test_signer_groups=signer_groups,
        wizard_send_test_index=wizard_send_test_index,
    )
    qtbot.addWidget(widget)
    widget.show()
    step_widget = widget.stacked_widget.widget(0)
    assert isinstance(step_widget, TxSigningDeviceList)
    return widget, keystores


def test_show_qr_code_opens_popup_with_follow_up_scan_group(qtbot: QtBot, loop_in_thread) -> None:
    card = _make_qr_device_card(qtbot, loop_in_thread)

    button_show_qr = next(
        button for button in card.body.findChildren(QPushButton) if button.text() == "Show QR Code"
    )
    button_show_qr.click()

    export_widget = card.qr_export_widget
    assert export_widget
    qtbot.waitUntil(export_widget.isVisible)

    assert card.body.findChild(ExportImportUI) is None
    signer_ui = card.body.findChild(SignerUI)
    assert signer_ui
    assert signer_ui.button.text() == "Scan QR code"
    assert signer_ui.button.isDefault()

    assert {button.text() for button in card.body.findChildren(QPushButton)} == {"Scan QR code"}

    follow_up_group = next(
        group
        for group in export_widget.findChildren(type(export_widget.group_qr))
        if group.title() == "2. Scan signed PSBT"
    )
    assert follow_up_group
    scan_button = next(
        button for button in follow_up_group.findChildren(QPushButton) if button.text() == "Scan QR code"
    )
    assert scan_button
    export_widget.close()


def test_current_send_test_target_keeps_sign_button(qtbot: QtBot, loop_in_thread, monkeypatch) -> None:
    widget, keystores = _make_guided_steps_widget(
        qtbot=qtbot,
        loop_in_thread=loop_in_thread,
        monkeypatch=monkeypatch,
        wizard_send_test_index=0,
        group_indexes=[[0, 1], [1, 2]],
    )
    step_widget = widget.stacked_widget.widget(0)
    assert isinstance(step_widget, TxSigningDeviceList)

    current_card = next(
        card for card in step_widget.cards if card.device.fingerprint == keystores[0].fingerprint
    )
    future_card = next(
        card for card in step_widget.cards if card.device.fingerprint == keystores[2].fingerprint
    )

    assert current_card.button_sign.isVisible()
    assert current_card.button_sign.text() == "Sign with this device"
    assert not current_card.header_status.isVisible()
    assert future_card.header_status.isVisible()
    assert future_card.header_status.textLabel.text() == "Keep ready for test 2"
    assert (
        future_card.header_status.toolTip()
        == "This signer is needed in send test 2. Do not sign with it yet."
    )
    assert future_card.header_status.click_url is None


def test_fallback_verified_candidates_remain_expandable_while_overlap_slot_is_open(
    qtbot: QtBot, loop_in_thread, monkeypatch
) -> None:
    widget, keystores = _make_guided_steps_widget(
        qtbot=qtbot,
        loop_in_thread=loop_in_thread,
        monkeypatch=monkeypatch,
        wizard_send_test_index=1,
        group_indexes=[[0, 1], [1, 2]],
    )
    step_widget = widget.stacked_widget.widget(0)
    assert isinstance(step_widget, TxSigningDeviceList)

    previous_card = next(
        card for card in step_widget.cards if card.device.fingerprint == keystores[0].fingerprint
    )
    overlap_card = next(
        card for card in step_widget.cards if card.device.fingerprint == keystores[1].fingerprint
    )
    current_new_card = next(
        card for card in step_widget.cards if card.device.fingerprint == keystores[2].fingerprint
    )

    assert previous_card.header_status.isVisible()
    assert previous_card.header_status.textLabel.text() == "Test verified"
    assert previous_card.button_sign.isHidden()
    assert previous_card.guidance.expandable
    assert overlap_card.button_sign.isVisible()
    assert overlap_card.button_sign.text() == "Sign with this device"
    assert not overlap_card.header_status.isVisible()
    assert current_new_card.button_sign.isVisible()
    assert current_new_card.button_sign.text() == "Sign with this device"


def test_verified_candidate_locks_after_another_verified_signer_signed(
    qtbot: QtBot, loop_in_thread, monkeypatch
) -> None:
    widget, keystores = _make_guided_steps_widget(
        qtbot=qtbot,
        loop_in_thread=loop_in_thread,
        monkeypatch=monkeypatch,
        wizard_send_test_index=1,
        group_indexes=[[0, 1], [1, 2]],
        signed_indexes=(0,),
    )
    step_widget = widget.stacked_widget.widget(0)
    assert isinstance(step_widget, TxSigningDeviceList)

    remaining_verified_card = next(
        card for card in step_widget.cards if card.device.fingerprint == keystores[1].fingerprint
    )
    current_new_card = next(
        card for card in step_widget.cards if card.device.fingerprint == keystores[2].fingerprint
    )

    assert remaining_verified_card.header_status.isVisible()
    assert remaining_verified_card.header_status.textLabel.text() == "Test verified"
    assert not remaining_verified_card.guidance.expandable
    assert remaining_verified_card.button_sign.isHidden()
    assert current_new_card.button_sign.isVisible()


def test_preferred_verified_current_group_signers_show_sign_button_in_4_of_6(
    qtbot: QtBot, loop_in_thread, monkeypatch
) -> None:
    widget, keystores = _make_guided_steps_widget(
        qtbot=qtbot,
        loop_in_thread=loop_in_thread,
        monkeypatch=monkeypatch,
        wizard_send_test_index=1,
        group_indexes=[[0, 1, 2, 3], [2, 3, 4, 5]],
        signer_count=6,
    )
    step_widget = widget.stacked_widget.widget(0)
    assert isinstance(step_widget, TxSigningDeviceList)

    fallback_card = next(
        card for card in step_widget.cards if card.device.fingerprint == keystores[0].fingerprint
    )
    preferred_card = next(
        card for card in step_widget.cards if card.device.fingerprint == keystores[2].fingerprint
    )
    current_new_card = next(
        card for card in step_widget.cards if card.device.fingerprint == keystores[4].fingerprint
    )

    assert fallback_card.header_status.isVisible()
    assert fallback_card.header_status.textLabel.text() == "Test verified"
    assert fallback_card.guidance.expandable
    assert preferred_card.button_sign.isVisible()
    assert preferred_card.button_sign.text() == "Sign with this device"
    assert current_new_card.button_sign.isVisible()


def test_verified_signers_without_overlap_slots_stay_locked(
    qtbot: QtBot, loop_in_thread, monkeypatch
) -> None:
    widget, keystores = _make_guided_steps_widget(
        qtbot=qtbot,
        loop_in_thread=loop_in_thread,
        monkeypatch=monkeypatch,
        wizard_send_test_index=1,
        group_indexes=[[0], [1], [2], [3], [4]],
        signer_count=5,
    )
    step_widget = widget.stacked_widget.widget(0)
    assert isinstance(step_widget, TxSigningDeviceList)

    verified_card = next(
        card for card in step_widget.cards if card.device.fingerprint == keystores[0].fingerprint
    )
    current_card = next(
        card for card in step_widget.cards if card.device.fingerprint == keystores[1].fingerprint
    )

    assert verified_card.header_status.isVisible()
    assert verified_card.header_status.textLabel.text() == "Test verified"
    assert not verified_card.guidance.expandable
    assert current_card.button_sign.isVisible()


def test_signed_device_guidance_overrides_send_now(qtbot: QtBot, loop_in_thread, monkeypatch) -> None:
    widget, keystores = _make_guided_steps_widget(
        qtbot=qtbot,
        loop_in_thread=loop_in_thread,
        monkeypatch=monkeypatch,
        wizard_send_test_index=1,
        group_indexes=[[0, 1], [1, 2]],
        signed_indexes=(1,),
    )
    step_widget = widget.stacked_widget.widget(0)
    assert isinstance(step_widget, TxSigningDeviceList)

    signed_card = next(
        card for card in step_widget.cards if card.device.fingerprint == keystores[1].fingerprint
    )

    assert signed_card.header_status.isVisible()
    assert signed_card.header_status.textLabel.text() == "Signed"
    assert signed_card.button_sign.isHidden()


def test_read_only_guidance_card_does_not_expand(qtbot: QtBot, loop_in_thread) -> None:
    signals = Signals()
    qr_importer = SignatureImporterQR(
        network=bdk.Network.REGTEST,
        close_all_video_widgets=signals.close_all_video_widgets,
        loop_in_thread=loop_in_thread,
        display_label="836DA7F8",
        signer_identities=[SignerIdentity(id="836DA7F8", fingerprint="836DA7F8")],
    )
    card = TxSigningDeviceCard(
        device=SigningDevice(
            fingerprint="836DA7F8",
            label=HardwareSigners.jade.display_name,
            hardware_signer=HardwareSigners.jade,
        ),
        signature_importers=[qr_importer],
        psbt=tr_psbt_singlesig,
        network=bdk.Network.REGTEST,
        wallet_functions=WalletFunctions(signals),
        loop_in_thread=loop_in_thread,
        guidance=TxSigningDeviceGuidance(
            state=TxSigningHeaderState.keep_ready,
            next_test_number=2,
            expandable=False,
        ),
    )
    qtbot.addWidget(card)
    card.show()

    card.expand()

    assert not card.is_expanded
    assert card.header_status.textLabel.text() == "Keep ready for test 2"
    assert card.header_status.toolTip() == "This signer is needed in send test 2. Do not sign with it yet."


def test_generic_signer_qr_popup_keeps_qr_type_choice_visible(qtbot: QtBot, loop_in_thread) -> None:
    card = _make_qr_device_card(qtbot, loop_in_thread, hardware_signer=HardwareSigners.generic)

    button_show_qr = next(
        button for button in card.body.findChildren(QPushButton) if button.text() == "Show QR Code"
    )
    button_show_qr.click()

    export_widget = card.qr_export_widget
    assert export_widget
    qtbot.waitUntil(export_widget.isVisible)
    assert export_widget.combo_qr_type.isVisible()
    assert export_widget.combo_qr_type.getCurrentExportType() == QrExportTypes.ur
    export_widget.combo_qr_type.select_export_type(QrExportTypes.bbqr)
    assert export_widget.combo_qr_type.getCurrentExportType() == QrExportTypes.bbqr
    export_widget.close()


def test_qr_popup_scan_button_closes_popup_before_opening_scanner(
    qtbot: QtBot, loop_in_thread, monkeypatch
) -> None:
    card = _make_qr_device_card(qtbot, loop_in_thread)

    button_show_qr = next(
        button for button in card.body.findChildren(QPushButton) if button.text() == "Show QR Code"
    )
    button_show_qr.click()

    export_widget = card.qr_export_widget
    assert export_widget
    qtbot.waitUntil(export_widget.isVisible)

    follow_up_group = next(
        group
        for group in export_widget.findChildren(type(export_widget.group_qr))
        if group.title() == "2. Scan signed PSBT"
    )
    scan_button = next(
        button for button in follow_up_group.findChildren(QPushButton) if button.text() == "Scan QR code"
    )

    qr_importer = card._qr_importer()
    assert qr_importer
    sign_calls: list[bool] = []

    def fake_sign(psbt: bdk.Psbt, sign_options=None) -> None:
        sign_calls.append(export_widget.isVisible())

    monkeypatch.setattr(qr_importer, "sign", fake_sign)
    scan_button.click()
    qtbot.waitUntil(lambda: bool(sign_calls))

    assert sign_calls == [False]


def test_manual_qr_popup_close_does_not_open_scanner(qtbot: QtBot, loop_in_thread, monkeypatch) -> None:
    card = _make_qr_device_card(qtbot, loop_in_thread)

    button_show_qr = next(
        button for button in card.body.findChildren(QPushButton) if button.text() == "Show QR Code"
    )
    button_show_qr.click()

    export_widget = card.qr_export_widget
    assert export_widget
    qtbot.waitUntil(export_widget.isVisible)

    qr_importer = card._qr_importer()
    assert qr_importer
    sign_calls: list[bool] = []
    monkeypatch.setattr(qr_importer, "sign", lambda psbt, sign_options=None: sign_calls.append(True))
    export_widget.close()
    qtbot.wait(50)

    assert not sign_calls


def test_export_data_simple_without_qr_companion_keeps_single_qr_group(qtbot: QtBot, loop_in_thread) -> None:
    widget = ExportDataSimple(
        data=Data.from_psbt(tr_psbt_singlesig, network=bdk.Network.REGTEST),
        signals_min=Signals(),
        network=bdk.Network.REGTEST,
        loop_in_thread=loop_in_thread,
        enable_clipboard=False,
        enable_usb=False,
        enable_file=False,
        enable_qr=True,
    )
    qtbot.addWidget(widget)

    qr_groups = [group for group in widget.findChildren(type(widget.group_qr)) if group.title() == "QR Code"]
    assert len(qr_groups) == 1
    assert widget.qr_companion_widget is None


def test_qr_export_generates_fragments_on_worker_thread(qtbot: QtBot, loop_in_thread, monkeypatch) -> None:
    gui_thread = get_ident()
    fragment_threads: list[int] = []
    image_threads: list[int] = []
    generate_fragments = export_data.generate_qr_fragments
    create_image = QRGenerator.create_qr_svg
    snapshots: list[str] = []
    started = Event()
    release = Event()

    def record_fragments(
        serialized: str,
        data_type: DataType,
        network: bdk.Network,
        qr_export_type: QrExportType,
        wallet_id: str,
    ) -> list[str]:
        fragment_threads.append(get_ident())
        snapshots.append(serialized)
        if len(snapshots) == 1:
            started.set()
            release.wait(timeout=10)
        return generate_fragments(serialized, data_type, network, qr_export_type, wallet_id)

    def record_image(fragment: str) -> str | None:
        image_threads.append(get_ident())
        return create_image(fragment)

    monkeypatch.setattr(export_data, "generate_qr_fragments", record_fragments)
    monkeypatch.setattr(QRGenerator, "create_qr_svg", record_image)
    widget = ExportDataSimple(
        data=Data.from_psbt(tr_psbt_singlesig, network=bdk.Network.REGTEST),
        signals_min=Signals(),
        network=bdk.Network.REGTEST,
        loop_in_thread=loop_in_thread,
    )
    qtbot.addWidget(widget)
    # Hidden export popups must defer QR generation until shown.
    qtbot.wait(50)
    assert not snapshots
    widget.show()
    try:
        qtbot.waitUntil(started.is_set, timeout=5_000)
        # Updating the export must remain responsive while the previous QR is encoding.
        widget.set_data(Data.from_psbt(mixed_input_no_signatures, network=bdk.Network.REGTEST))
    finally:
        release.set()
    qtbot.waitUntil(lambda: bool(widget.qr_label.svg_renderers), timeout=10_000)

    assert snapshots == [tr_psbt_singlesig.serialize(), mixed_input_no_signatures.serialize()]
    assert fragment_threads and all(thread != gui_thread for thread in fragment_threads)
    assert image_threads and all(thread != gui_thread for thread in image_threads)


@pytest.mark.parametrize("qr_type", QrExportTypes.as_list(), ids=lambda qr_type: qr_type.name)
def test_qr_export_psbt_snapshot_preserves_formats(qr_type: QrExportType) -> None:
    data = Data.from_psbt(tr_psbt_singlesig, network=bdk.Network.REGTEST)
    fragments = export_data.generate_qr_fragments(
        data.data_as_string(), data.data_type, data.network, qr_type, "wallet"
    )
    assert fragments == UnifiedEncoder.generate_fragments_for_qr(data, qr_type)


def test_detail_widget_is_vertically_centered(qtbot: QtBot, loop_in_thread) -> None:
    card = _make_file_device_card(qtbot, loop_in_thread)
    card._show_file_detail()

    assert card.body_layout.count() == 3
    assert card.body_layout.itemAt(0).spacerItem() is not None
    assert card.body_layout.itemAt(1).widget() is not None
    assert card.body_layout.itemAt(2).spacerItem() is not None


def test_grouped_display_label_does_not_create_synthetic_device(
    qtbot: QtBot, loop_in_thread, monkeypatch
) -> None:
    signals = Signals()
    keystores = create_test_seed_keystores(
        signers=1,
        key_origins=["m/48h/1h/0h/2h"],
        network=bdk.Network.REGTEST,
    )
    wallet = DummyWallet(id="multisig", keystores=keystores)
    grouped_importer = SignatureImporterFile(
        network=bdk.Network.REGTEST,
        close_all_video_widgets=signals.close_all_video_widgets,
        loop_in_thread=loop_in_thread,
        display_label="43666, 42645, 45757",
        signer_identities=[SignerIdentity(id=keystores[0].fingerprint, fingerprint=keystores[0].fingerprint)],
        signatures={0: PartialSig(signature="3044deadbeef", sighash_type="ALL")},
    )
    monkeypatch.setattr(TxSigningSteps, "_involved_wallets", lambda self: [wallet])

    widget = TxSigningSteps(
        signature_importer_dict={"wallet.0": [grouped_importer]},
        psbt=tr_psbt_singlesig,
        network=bdk.Network.REGTEST,
        wallet_functions=WalletFunctions(signals),
        loop_in_thread=loop_in_thread,
    )
    qtbot.addWidget(widget)
    widget.show()

    assert [device.fingerprint for device in widget.signing_devices] == [keystores[0].fingerprint]
    assert all(device.fingerprint != "43666, 42645, 45757" for device in widget.signing_devices)
    assert widget.signing_devices[0].signatures == {
        0: PartialSig(signature="3044deadbeef", sighash_type="ALL")
    }


def test_grouped_wallet_importer_only_uses_wallet_signable_unsigned_fingerprints(
    monkeypatch, loop_in_thread
) -> None:
    signals = Signals()
    wallet_functions = WalletFunctions(signals)
    keystores = create_test_seed_keystores(
        signers=3,
        key_origins=["m/48h/1h/0h/2h", "m/48h/1h/1h/2h", "m/48h/1h/2h/2h"],
        network=bdk.Network.REGTEST,
    )
    keystores[1].mnemonic = None
    wallet = DummyWallet(id="seed-wallet", keystores=keystores[:2])
    wallet.multipath_descriptor = DummyMultipathDescriptor()
    wallet_functions.get_wallets.connect(lambda: wallet)
    monkeypatch.setattr("bitcoin_safe.signer.SoftwareSigner", lambda **kwargs: object())

    fake_viewer = SimpleNamespace(
        network=bdk.Network.REGTEST,
        wallet_functions=wallet_functions,
        signals=signals,
        loop_in_thread=loop_in_thread,
        tr=lambda text: text,
        import_trusted_psbt=lambda psbt: None,
        tx_received=lambda tx: None,
    )
    fake_viewer._normalize_fingerprint = UITx_Viewer._normalize_fingerprint
    fake_viewer._normalize_fingerprints = UITx_Viewer._normalize_fingerprints.__get__(
        fake_viewer, SimpleNamespace
    )
    fake_viewer._wallet_signing_fingerprints = UITx_Viewer._wallet_signing_fingerprints.__get__(
        fake_viewer, SimpleNamespace
    )
    fake_viewer.enrich_signing_inputs = lambda simple_psbt: simple_psbt
    simple_psbt = [
        SigningInput(
            source=read_psbt(tr_psbt_singlesig).inputs[0],
            pubkeys=[
                PubKeyInfo(pubkey="pubkey-1", fingerprint=keystores[0].fingerprint),
                PubKeyInfo(pubkey="pubkey-2", fingerprint=keystores[1].fingerprint),
                PubKeyInfo(pubkey="pubkey-3", fingerprint=keystores[2].fingerprint),
            ],
            wallet_id=wallet.id,
            m_of_n=(1, 3),
        )
    ]
    monkeypatch.setattr(
        "bitcoin_safe.gui.qt.ui_tx.ui_tx_viewer.analyze_signing_inputs", lambda psbt: simple_psbt
    )
    monkeypatch.setattr(
        "bitcoin_safe.gui.qt.ui_tx.ui_tx_viewer.group_signing_inputs",
        lambda inputs: [
            SigningGroup(
                group_id="43666, 42645, 45757",
                signatures={},
                completed_signers={},
                input_indices=[0],
                wallet_id=wallet.id,
                m_of_n=(1, 3),
                signer_identifiers={
                    keystores[0].fingerprint: inputs[0].pubkeys[0],
                    keystores[1].fingerprint: inputs[0].pubkeys[1],
                    keystores[2].fingerprint: inputs[0].pubkeys[2],
                },
            )
        ],
    )

    importers = UITx_Viewer.get_combined_signature_importers(fake_viewer, tr_psbt_singlesig)
    signer_list = importers["43666, 42645, 45757.0"]

    wallet_importer = next(
        importer for importer in signer_list if isinstance(importer, SignatureImporterWallet)
    )

    assert wallet_importer.display_label == "43666, 42645, 45757"
    assert wallet_importer.signing_fingerprints == [keystores[0].fingerprint]


def test_grouped_wallet_importer_uses_input_script_when_wallets_share_seed(
    monkeypatch, loop_in_thread
) -> None:
    signals = Signals()
    wallet_functions = WalletFunctions(signals)
    keystores = create_test_seed_keystores(
        signers=3,
        key_origins=["m/48h/1h/0h/2h", "m/48h/1h/1h/2h", "m/48h/1h/2h/2h"],
        network=bdk.Network.REGTEST,
    )
    source_input = analyze_signing_inputs(tr_psbt_singlesig)[0]
    previous_txout = source_input.previous_txout()
    assert previous_txout
    involved_wallet = DummyWallet(
        id="involved",
        keystores=keystores[:2],
        owned_scripts={previous_txout.spk_hex},
    )
    involved_wallet.multipath_descriptor = DummyMultipathDescriptor()
    uninvolved_wallet = DummyWallet(id="uninvolved", keystores=[keystores[0], keystores[2]])
    uninvolved_wallet.multipath_descriptor = DummyMultipathDescriptor()
    wallet_functions.get_wallets.connect(lambda: uninvolved_wallet, slot_name=uninvolved_wallet.id)
    wallet_functions.get_wallets.connect(lambda: involved_wallet, slot_name=involved_wallet.id)
    monkeypatch.setattr("bitcoin_safe.signer.SoftwareSigner", lambda **kwargs: object())

    simple_psbt = [
        SigningInput(
            source=source_input.source,
            pubkeys=[
                PubKeyInfo(pubkey="pubkey-1", fingerprint=keystores[0].fingerprint),
                PubKeyInfo(pubkey="pubkey-2", fingerprint=keystores[1].fingerprint),
            ],
        )
    ]
    monkeypatch.setattr(
        "bitcoin_safe.gui.qt.ui_tx.ui_tx_viewer.analyze_signing_inputs", lambda psbt: simple_psbt
    )

    fake_viewer = SimpleNamespace(
        network=bdk.Network.REGTEST,
        wallet_functions=wallet_functions,
        signals=signals,
        loop_in_thread=loop_in_thread,
        tr=lambda text: text,
        import_trusted_psbt=lambda psbt: None,
        tx_received=lambda tx: None,
    )
    fake_viewer._normalize_fingerprint = UITx_Viewer._normalize_fingerprint
    fake_viewer._normalize_fingerprints = UITx_Viewer._normalize_fingerprints.__get__(
        fake_viewer, SimpleNamespace
    )
    fake_viewer._wallet_signing_fingerprints = UITx_Viewer._wallet_signing_fingerprints.__get__(
        fake_viewer, SimpleNamespace
    )
    fake_viewer.enrich_signing_inputs = UITx_Viewer.enrich_signing_inputs.__get__(
        fake_viewer, SimpleNamespace
    )

    importers = UITx_Viewer.get_combined_signature_importers(fake_viewer, tr_psbt_singlesig)
    wallet_importer = next(
        importer
        for importer in importers[f"{involved_wallet.id}.0"]
        if isinstance(importer, SignatureImporterWallet)
    )

    assert wallet_importer.wallet is involved_wallet
    assert wallet_importer.signing_fingerprints == [
        keystores[0].fingerprint,
        keystores[1].fingerprint,
    ]

    simple_input = simple_psbt[0]
    simple_input.source.witness_utxo = None
    simple_input.source.non_witness_utxo = None
    simple_input.wallet_id = None
    simple_input.m_of_n = (1, 2)

    importers_without_utxo = UITx_Viewer.get_combined_signature_importers(fake_viewer, tr_psbt_singlesig)

    assert not any(
        isinstance(importer, SignatureImporterWallet)
        for signer_list in importers_without_utxo.values()
        for importer in signer_list
    )


def test_partially_signed_psbt_keeps_stable_steps_and_signed_cards(qtbot: QtBot, loop_in_thread) -> None:
    signals = Signals()
    wallet_functions = WalletFunctions(signals)

    fake_viewer = SimpleNamespace(
        network=bdk.Network.REGTEST,
        wallet_functions=wallet_functions,
        signals=signals,
        loop_in_thread=loop_in_thread,
        tr=lambda text: text,
        import_trusted_psbt=lambda psbt: None,
        tx_received=lambda tx: None,
    )
    fake_viewer._normalize_fingerprint = UITx_Viewer._normalize_fingerprint
    fake_viewer._normalize_fingerprints = UITx_Viewer._normalize_fingerprints.__get__(
        fake_viewer, SimpleNamespace
    )
    fake_viewer._wallet_signing_fingerprints = UITx_Viewer._wallet_signing_fingerprints.__get__(
        fake_viewer, SimpleNamespace
    )
    fake_viewer.enrich_signing_inputs = lambda simple_psbt: simple_psbt

    importers = UITx_Viewer.get_combined_signature_importers(
        fake_viewer, mixed_input_no_signatures_partially_signed
    )

    assert len(importers) == 4

    widget = TxSigningSteps(
        signature_importer_dict=importers,
        psbt=mixed_input_no_signatures_partially_signed,
        network=bdk.Network.REGTEST,
        wallet_functions=wallet_functions,
        loop_in_thread=loop_in_thread,
    )
    qtbot.addWidget(widget)
    widget.show()

    assert len(widget.signing_devices) == 5
    assert len([device for device in widget.signing_devices if device.signature_available]) == 2
    assert widget.current_index() == 2

    assert not isinstance(widget.stacked_widget.widget(0), TxSigningDeviceList)

    widget.set_current_index(0)
    signed_step_widget = widget.stacked_widget.widget(0)
    assert isinstance(signed_step_widget, TxSigningDeviceList)

    signed_card = next(card for card in signed_step_widget.cards if card.device.signature_available)
    signed_card.expand()

    signed_ui = signed_card.body.findChild(SignedUI)
    assert signed_ui
    assert "30440220044718089b2bd3f84d52370b9c7f0bf5" in signed_ui.edit_signature.toPlainText()
