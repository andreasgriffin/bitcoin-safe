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

import bdkpython as bdk
import pytest
from bip32_descriptors.bip32.key_origin import BIP32KeyOrigin
from bitcoin_safe_lib.async_tools.loop_in_thread import LoopInThread
from btclib.tx import TxOut as BtclibTxOut
from btclib_wallet.psbt import PsbtIn

from bitcoin_safe.persister.serialize_persistence import SerializePersistence
from bitcoin_safe.signals import Signals, WalletFunctions
from bitcoin_safe.wallet import Wallet, WalletInputsInconsistentError, get_wallet_for_psbt_input

from ..helpers import TestConfig
from .utils import (
    create_multisig_protowallet,
    create_test_seed_keystores,
)

logger = logging.getLogger(__name__)


def test_owns_psbt_input_uses_descriptor_path_beyond_lookahead(
    test_config: TestConfig, loop_in_thread
) -> None:
    protowallet = create_multisig_protowallet(
        threshold=2,
        signers=2,
        key_origins=["m/48h/1h/0h/2h", "m/48h/1h/1h/2h"],
        network=test_config.network,
    )
    wallet = Wallet.from_protowallet(
        protowallet=protowallet,
        config=test_config,
        loop_in_thread=loop_in_thread,
    )
    receive_descriptor, _change_descriptor = wallet.multipath_descriptor.to_single_descriptors()
    address_index = wallet.calc_best_lookahead() + 10
    script_pubkey = receive_descriptor.derive_address(address_index, test_config.network).script_pubkey()
    simple_input = PsbtIn(
        witness_utxo=BtclibTxOut(100_000, bytes(script_pubkey.to_bytes())),
        hd_key_paths={
            bytes.fromhex(
                "0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798"
            ): BIP32KeyOrigin(bytes(4), [0, address_index]),
        },
        check_validity=False,
    )

    assert not wallet.bdkwallet.is_mine(script_pubkey)
    assert wallet.owns_psbt_input(simple_input)


def test_get_wallet_for_psbt_input_returns_first_match(test_config: TestConfig, loop_in_thread) -> None:
    protowallet = create_multisig_protowallet(
        threshold=2,
        signers=2,
        key_origins=["m/48h/1h/0h/2h", "m/48h/1h/1h/2h"],
        network=test_config.network,
    )
    first_wallet = Wallet.from_protowallet(
        protowallet=protowallet,
        config=test_config,
        loop_in_thread=loop_in_thread,
    )
    second_wallet = Wallet.from_protowallet(
        protowallet=protowallet,
        config=test_config,
        loop_in_thread=loop_in_thread,
    )
    receive_descriptor, _change_descriptor = first_wallet.multipath_descriptor.to_single_descriptors()
    script_pubkey = receive_descriptor.derive_address(0, test_config.network).script_pubkey()
    simple_input = PsbtIn(
        witness_utxo=BtclibTxOut(100_000, bytes(script_pubkey.to_bytes())), check_validity=False
    )
    wallet_functions = WalletFunctions(Signals())
    wallet_functions.get_wallets.connect(lambda: first_wallet, slot_name="first")
    wallet_functions.get_wallets.connect(lambda: second_wallet, slot_name="second")

    assert get_wallet_for_psbt_input(simple_input, wallet_functions) is first_wallet


def test_protowallet_import_export_keystores(test_config: TestConfig) -> None:
    """Tests if keystores are correctly handled in Wallet.from_protowallet and wallet.as_protowallet()."""
    protowallet = create_multisig_protowallet(
        threshold=2,
        signers=5,
        key_origins=[f"m/{i + 41}h/1h/0h/2h" for i in range(5)],
        wallet_id="some id",
        network=test_config.network,
    )

    expected_keystores = [
        {
            "xpub": "tpubDDxYDzeDqFbdktXDTMAQpZPgRj3uMk784q8kHyGsC6zUNn2YUbNgZdK3GuXsPjMk8Gt7AEsAGwccd6dbcxaCWJwpRC1rKy1xPLicuNyjLaA",
            "fingerprint": "5AA39A43",
            "key_origin": "m/41h/1h/0h/2h",
            "derivation_path": "/<0;1>/*",
            "network": test_config.network,
            "mnemonic": "peanut all ghost appear daring exotic choose disease bird ready love salad",
            "description": "0",
            "hardware_signer_id": "generic",
        },
        {
            "xpub": "tpubDE2ECxCKZhscAKFA2NG2VGzeQow9ZnSrYz8VxmRKPvNCwNv8rg6wXE2hNuB4vdLKfBf6enmrn2zmkLTt1h1fiLEXxTt9tPSXJCTogzYmnfX",
            "fingerprint": "5459F23B",
            "key_origin": "m/42h/1h/0h/2h",
            "derivation_path": "/<0;1>/*",
            "network": test_config.network,
            "mnemonic": "chair useful hammer word edge hat title drastic priority chalk city gentle",
            "description": "1",
            "hardware_signer_id": "generic",
        },
        {
            "xpub": "tpubDEbicbTmJ1g9sY7KynzsrodCDp5CoFcPPnxNHpDAbJsufTLTJKrtCo4GvUdgby5NXA8xppgXzawmHYgQqDSB3R6i1YjtS1Ko774FSVqmpA1",
            "fingerprint": "A302D279",
            "key_origin": "m/43h/1h/0h/2h",
            "derivation_path": "/<0;1>/*",
            "network": test_config.network,
            "mnemonic": "expand text improve perfect sponsor gesture flush wolf poem blouse kangaroo lesson",
            "description": "2",
            "hardware_signer_id": "generic",
        },
        {
            "xpub": "tpubDEtp92LMMkxJx7cBdUJ68LE2oLApiNYKAyrgHCewGNbWBfumnPXUYamFbGUHM7dfYkJQtSVuj3scqQhPcgy9yv9xr53JVubYQpMby137qQv",
            "fingerprint": "BAC81685",
            "key_origin": "m/44h/1h/0h/2h",
            "derivation_path": "/<0;1>/*",
            "network": test_config.network,
            "mnemonic": "base episode pyramid share teach degree ocean copper merit auto source noble",
            "description": "3",
            "hardware_signer_id": "generic",
        },
        {
            "xpub": "tpubDEk3xNvJFZN72ikNADMXKyHzX6EEeaANeurUoyBvzxZvxufRqXH1ECSUyDK7hw6YvSYdxmnGXKfpHAxKwYyZpWdjRnDtgoXicwGWY6nujAy",
            "fingerprint": "6627F20A",
            "key_origin": "m/45h/1h/0h/2h",
            "derivation_path": "/<0;1>/*",
            "network": test_config.network,
            "mnemonic": "scout clarify assist brain moon canvas rack memory coast gauge short child",
            "description": "4",
            "hardware_signer_id": "generic",
        },
    ]

    # Verify the multipath descriptor matches the expected reference.
    multipath_descriptor = protowallet.to_multipath_descriptor()
    assert multipath_descriptor
    # descriptor was compared to sparrow and is (up to ordering) identical
    assert (
        str(multipath_descriptor)
        == "wsh(sortedmulti(2,[5aa39a43/41'/1'/0'/2']tpubDDxYDzeDqFbdktXDTMAQpZPgRj3uMk784q8kHyGsC6zUNn2YUbNgZdK3GuXsPjMk8Gt7AEsAGwccd6dbcxaCWJwpRC1rKy1xPLicuNyjLaA/<0;1>/*,[5459f23b/42'/1'/0'/2']tpubDE2ECxCKZhscAKFA2NG2VGzeQow9ZnSrYz8VxmRKPvNCwNv8rg6wXE2hNuB4vdLKfBf6enmrn2zmkLTt1h1fiLEXxTt9tPSXJCTogzYmnfX/<0;1>/*,[a302d279/43'/1'/0'/2']tpubDEbicbTmJ1g9sY7KynzsrodCDp5CoFcPPnxNHpDAbJsufTLTJKrtCo4GvUdgby5NXA8xppgXzawmHYgQqDSB3R6i1YjtS1Ko774FSVqmpA1/<0;1>/*,[bac81685/44'/1'/0'/2']tpubDEtp92LMMkxJx7cBdUJ68LE2oLApiNYKAyrgHCewGNbWBfumnPXUYamFbGUHM7dfYkJQtSVuj3scqQhPcgy9yv9xr53JVubYQpMby137qQv/<0;1>/*,[6627f20a/45'/1'/0'/2']tpubDEk3xNvJFZN72ikNADMXKyHzX6EEeaANeurUoyBvzxZvxufRqXH1ECSUyDK7hw6YvSYdxmnGXKfpHAxKwYyZpWdjRnDtgoXicwGWY6nujAy/<0;1>/*))#lmxzqgmr"
    )

    # Round-trip protowallet to wallet and back; keystores should be identical.
    wallet = Wallet.from_protowallet(protowallet=protowallet, config=test_config, loop_in_thread=None)

    assert [keystore.__dict__ for keystore in protowallet.keystores] == expected_keystores
    assert [keystore.__dict__ for keystore in wallet.keystores] == expected_keystores
    assert [keystore.__dict__ for keystore in wallet.as_protowallet().keystores] == expected_keystores


def test_protowallet_import_export_descriptor(test_config: TestConfig) -> None:
    """Tests if descriptors are correctly handled in Wallet.from_protowallet()."""
    protowallet = create_multisig_protowallet(
        threshold=2,
        signers=5,
        key_origins=[f"m/{i + 41}h/1h/0h/2h" for i in range(5)],
        wallet_id="some id",
        network=test_config.network,
    )

    # Descriptor from protowallet should match the expected string.
    multipath_descriptor = protowallet.to_multipath_descriptor()
    assert multipath_descriptor
    # descriptor was compared to sparrow and is (up to ordering) identical
    expected_descriptor = "wsh(sortedmulti(2,[5aa39a43/41'/1'/0'/2']tpubDDxYDzeDqFbdktXDTMAQpZPgRj3uMk784q8kHyGsC6zUNn2YUbNgZdK3GuXsPjMk8Gt7AEsAGwccd6dbcxaCWJwpRC1rKy1xPLicuNyjLaA/<0;1>/*,[5459f23b/42'/1'/0'/2']tpubDE2ECxCKZhscAKFA2NG2VGzeQow9ZnSrYz8VxmRKPvNCwNv8rg6wXE2hNuB4vdLKfBf6enmrn2zmkLTt1h1fiLEXxTt9tPSXJCTogzYmnfX/<0;1>/*,[a302d279/43'/1'/0'/2']tpubDEbicbTmJ1g9sY7KynzsrodCDp5CoFcPPnxNHpDAbJsufTLTJKrtCo4GvUdgby5NXA8xppgXzawmHYgQqDSB3R6i1YjtS1Ko774FSVqmpA1/<0;1>/*,[bac81685/44'/1'/0'/2']tpubDEtp92LMMkxJx7cBdUJ68LE2oLApiNYKAyrgHCewGNbWBfumnPXUYamFbGUHM7dfYkJQtSVuj3scqQhPcgy9yv9xr53JVubYQpMby137qQv/<0;1>/*,[6627f20a/45'/1'/0'/2']tpubDEk3xNvJFZN72ikNADMXKyHzX6EEeaANeurUoyBvzxZvxufRqXH1ECSUyDK7hw6YvSYdxmnGXKfpHAxKwYyZpWdjRnDtgoXicwGWY6nujAy/<0;1>/*))#lmxzqgmr"
    assert str(multipath_descriptor) == expected_descriptor

    # Wallet descriptor should match the expected descriptor string.
    wallet = Wallet.from_protowallet(protowallet=protowallet, config=test_config, loop_in_thread=None)

    assert str(wallet.multipath_descriptor) == expected_descriptor


def test_create_from_protowallet_and_from_descriptor_string(test_config: TestConfig) -> None:
    """Tests if wallets created from protowallet and descriptor string match."""
    wallet_id = "some id"
    expected_descriptor = "wsh(sortedmulti(2,[5aa39a43/41'/1'/0'/2']tpubDDxYDzeDqFbdktXDTMAQpZPgRj3uMk784q8kHyGsC6zUNn2YUbNgZdK3GuXsPjMk8Gt7AEsAGwccd6dbcxaCWJwpRC1rKy1xPLicuNyjLaA/<0;1>/*,[5459f23b/42'/1'/0'/2']tpubDE2ECxCKZhscAKFA2NG2VGzeQow9ZnSrYz8VxmRKPvNCwNv8rg6wXE2hNuB4vdLKfBf6enmrn2zmkLTt1h1fiLEXxTt9tPSXJCTogzYmnfX/<0;1>/*,[a302d279/43'/1'/0'/2']tpubDEbicbTmJ1g9sY7KynzsrodCDp5CoFcPPnxNHpDAbJsufTLTJKrtCo4GvUdgby5NXA8xppgXzawmHYgQqDSB3R6i1YjtS1Ko774FSVqmpA1/<0;1>/*,[bac81685/44'/1'/0'/2']tpubDEtp92LMMkxJx7cBdUJ68LE2oLApiNYKAyrgHCewGNbWBfumnPXUYamFbGUHM7dfYkJQtSVuj3scqQhPcgy9yv9xr53JVubYQpMby137qQv/<0;1>/*,[6627f20a/45'/1'/0'/2']tpubDEk3xNvJFZN72ikNADMXKyHzX6EEeaANeurUoyBvzxZvxufRqXH1ECSUyDK7hw6YvSYdxmnGXKfpHAxKwYyZpWdjRnDtgoXicwGWY6nujAy/<0;1>/*))#lmxzqgmr"
    network = test_config.network

    keystores = create_test_seed_keystores(
        signers=5,
        key_origins=[f"m/{i + 41}h/1h/0h/2h" for i in range(5)],
        network=test_config.network,
    )

    # Create wallet from descriptor string and explicit keystores.
    wallet = Wallet(
        id=wallet_id,
        descriptor_str=expected_descriptor,
        keystores=keystores,
        network=network,
        config=test_config,
        loop_in_thread=None,
    )

    # And now via protowallet.

    protowallet = create_multisig_protowallet(
        threshold=2,
        signers=5,
        key_origins=[f"m/{i + 41}h/1h/0h/2h" for i in range(5)],
        wallet_id=wallet_id,
        network=test_config.network,
    )
    wallet2 = Wallet.from_protowallet(protowallet=protowallet, config=test_config, loop_in_thread=None)

    # Compare descriptors and derived addresses.
    assert (
        wallet.multipath_descriptor.to_string_with_secret()
        == wallet2.multipath_descriptor.to_string_with_secret()
    )
    assert [keystore.__dict__ for keystore in wallet.keystores] == [
        keystore.__dict__ for keystore in wallet2.keystores
    ]
    assert wallet.derives_identical_addresses(wallet2)
    assert wallet2.derives_identical_addresses(wallet)


def test_is_multisig(test_config: TestConfig) -> None:
    """Test is multisig."""
    wallet_id = "some id"
    descriptor = "wpkh([5aa39a43/84'/1'/0']tpubDD2ww8jti4Xc8vkaJH2yC1r7C9TVb9bG3kTi6BFm5w3aAZmtFHktK6Mv2wfyBvSPqV9QeH1QXrmHzabuNh1sgRtAsUoG7dzVjc9WvGm78PD/<0;1>/*)#xaf9qzlf"
    network = test_config.network

    keystores = create_test_seed_keystores(
        signers=1,
        key_origins=["m/84h/1h/0h" for i in range(5)],
        network=test_config.network,
    )
    # roll keystores
    keystores = keystores[3:] + keystores[:3]

    # No exception should be raised for valid single-sig inputs.
    wallet = Wallet(
        id=wallet_id,
        descriptor_str=descriptor,
        keystores=keystores,
        network=network,
        config=test_config,
        loop_in_thread=None,
    )
    assert isinstance(wallet, Wallet)


def test_is_multisig2(test_config: TestConfig) -> None:
    """Test is multisig2."""
    wallet_id = "some id"
    expected_descriptor = "wsh(sortedmulti(2,[5aa39a43/41'/1'/0'/2']tpubDDxYDzeDqFbdktXDTMAQpZPgRj3uMk784q8kHyGsC6zUNn2YUbNgZdK3GuXsPjMk8Gt7AEsAGwccd6dbcxaCWJwpRC1rKy1xPLicuNyjLaA/<0;1>/*,[5459f23b/42'/1'/0'/2']tpubDE2ECxCKZhscAKFA2NG2VGzeQow9ZnSrYz8VxmRKPvNCwNv8rg6wXE2hNuB4vdLKfBf6enmrn2zmkLTt1h1fiLEXxTt9tPSXJCTogzYmnfX/<0;1>/*,[a302d279/43'/1'/0'/2']tpubDEbicbTmJ1g9sY7KynzsrodCDp5CoFcPPnxNHpDAbJsufTLTJKrtCo4GvUdgby5NXA8xppgXzawmHYgQqDSB3R6i1YjtS1Ko774FSVqmpA1/<0;1>/*,[bac81685/44'/1'/0'/2']tpubDEtp92LMMkxJx7cBdUJ68LE2oLApiNYKAyrgHCewGNbWBfumnPXUYamFbGUHM7dfYkJQtSVuj3scqQhPcgy9yv9xr53JVubYQpMby137qQv/<0;1>/*,[6627f20a/45'/1'/0'/2']tpubDEk3xNvJFZN72ikNADMXKyHzX6EEeaANeurUoyBvzxZvxufRqXH1ECSUyDK7hw6YvSYdxmnGXKfpHAxKwYyZpWdjRnDtgoXicwGWY6nujAy/<0;1>/*))#lmxzqgmr"
    network = test_config.network

    keystores = create_test_seed_keystores(
        signers=5,
        key_origins=[f"m/{i + 41}h/1h/0h/2h" for i in range(5)],
        network=test_config.network,
    )

    wallet = Wallet(
        id=wallet_id,
        descriptor_str=expected_descriptor,
        keystores=keystores,
        network=network,
        config=test_config,
        loop_in_thread=None,
    )

    # Wallet should detect multisig from the descriptor.
    assert wallet.is_multisig()


def test_dump(test_config: TestConfig) -> None:
    """Tests if dump works correctly."""
    wallet_id = "some id"
    expected_descriptor = "wsh(sortedmulti(2,[5aa39a43/41'/1'/0'/2']tpubDDxYDzeDqFbdktXDTMAQpZPgRj3uMk784q8kHyGsC6zUNn2YUbNgZdK3GuXsPjMk8Gt7AEsAGwccd6dbcxaCWJwpRC1rKy1xPLicuNyjLaA/<0;1>/*,[5459f23b/42'/1'/0'/2']tpubDE2ECxCKZhscAKFA2NG2VGzeQow9ZnSrYz8VxmRKPvNCwNv8rg6wXE2hNuB4vdLKfBf6enmrn2zmkLTt1h1fiLEXxTt9tPSXJCTogzYmnfX/<0;1>/*,[a302d279/43'/1'/0'/2']tpubDEbicbTmJ1g9sY7KynzsrodCDp5CoFcPPnxNHpDAbJsufTLTJKrtCo4GvUdgby5NXA8xppgXzawmHYgQqDSB3R6i1YjtS1Ko774FSVqmpA1/<0;1>/*,[bac81685/44'/1'/0'/2']tpubDEtp92LMMkxJx7cBdUJ68LE2oLApiNYKAyrgHCewGNbWBfumnPXUYamFbGUHM7dfYkJQtSVuj3scqQhPcgy9yv9xr53JVubYQpMby137qQv/<0;1>/*,[6627f20a/45'/1'/0'/2']tpubDEk3xNvJFZN72ikNADMXKyHzX6EEeaANeurUoyBvzxZvxufRqXH1ECSUyDK7hw6YvSYdxmnGXKfpHAxKwYyZpWdjRnDtgoXicwGWY6nujAy/<0;1>/*))#lmxzqgmr"
    network = test_config.network

    keystores = create_test_seed_keystores(
        signers=5,
        key_origins=[f"m/{i + 41}h/1h/0h/2h" for i in range(5)],
        network=test_config.network,
    )

    wallet = Wallet(
        id=wallet_id,
        descriptor_str=expected_descriptor,
        keystores=keystores,
        network=network,
        config=test_config,
        loop_in_thread=None,
    )

    # Dump and restore should preserve address derivation.
    dct = wallet.dump()
    walllet_restored = Wallet.from_dump(
        dct=dct,
        class_kwargs={"Wallet": {"config": test_config, "loop_in_thread": wallet.loop_in_thread}},
    )

    assert walllet_restored.derives_identical_addresses(wallet)


def test_correct_addresses(test_config: TestConfig) -> None:
    """Test correct addresses."""
    wallet_id = "some id"
    expected_descriptor = "wpkh([5aa39a43/84h/1h/0h]tpubDD2ww8jti4Xc8vkaJH2yC1r7C9TVb9bG3kTi6BFm5w3aAZmtFHktK6Mv2wfyBvSPqV9QeH1QXrmHzabuNh1sgRtAsUoG7dzVjc9WvGm78PD/<0;1>/*)#345tvr45"
    network = test_config.network

    keystores = create_test_seed_keystores(
        signers=1,
        key_origins=["m/84h/1h/0h" for i in range(5)],
        network=test_config.network,
    )

    wallet = Wallet(
        id=wallet_id,
        descriptor_str=expected_descriptor,
        keystores=keystores,
        network=network,
        config=test_config,
        loop_in_thread=None,
    )

    # Receiving and change addresses should match known test vectors.
    assert wallet.get_receiving_addresses()[0] == "bcrt1q3qt0n3z69sds3u6zxalds3fl67rez4u2wm4hes"
    wallet.get_address(force_new=True, is_change=False)
    wallet.clear_cache()
    assert wallet.get_receiving_addresses()[1] == "bcrt1qmx7ke6j0amadeca65xqxpwh0utju5g3uka2sj5"

    assert wallet.get_change_addresses()[0] == "bcrt1qagm6afe7xh47cvruwav37gu3ajng8pptpsag37"
    wallet.get_address(force_new=True, is_change=True)
    wallet.clear_cache()
    assert wallet.get_change_addresses()[1] == "bcrt1qgdv8n5mnwtat2ffku0m4swmcy7jmpgv4afz7rd"


def test_peek_address_cache_follows_bdk_wallet(test_config: TestConfig, loop_in_thread: LoopInThread) -> None:
    first_proto = create_multisig_protowallet(
        threshold=1, signers=1, key_origins=["m/84h/1h/0h"], network=test_config.network
    )
    second_proto = create_multisig_protowallet(
        threshold=1, signers=1, key_origins=["m/84h/1h/1h"], network=test_config.network
    )
    wallet = Wallet.from_protowallet(first_proto, config=test_config, loop_in_thread=loop_in_thread)
    other = Wallet.from_protowallet(second_proto, config=test_config, loop_in_thread=loop_in_thread)

    keychain = bdk.KeychainKind.EXTERNAL
    info = wallet.bdkwallet.peek_address_info_min(keychain=keychain, index=2)
    bdk_info = wallet.bdkwallet.peek_address(keychain=keychain, index=2)
    assert isinstance(bdk_info, bdk.AddressInfo)
    assert (info.address, info.index, info.keychain) == (str(bdk_info.address), 2, keychain)
    assert wallet.get_address_dict_with_peek(2, 2)[info.address] is info
    change = wallet.bdkwallet.peek_address_info_min(keychain=bdk.KeychainKind.INTERNAL, index=2)
    assert change.address != info.address
    assert wallet.get_address_dict_with_peek(2, 2)[change.address] is change

    wallet.clear_cache()
    assert wallet.get_address_dict_with_peek(2, 2)[info.address] is info
    wallet.clear_cache(clear_always_keep=True)
    refreshed = wallet.bdkwallet.peek_address_info_min(keychain=keychain, index=2)
    assert refreshed is not info
    assert refreshed.address == info.address

    restored = Wallet.from_dump(
        wallet.dump(), class_kwargs={"Wallet": {"config": test_config, "loop_in_thread": loop_in_thread}}
    )
    restored_info = restored.bdkwallet.peek_address_info_min(keychain=keychain, index=2)
    assert restored_info.address == info.address
    assert restored_info is not refreshed
    assert restored.bdkwallet.peek_address_info_min(keychain=keychain, index=2) is restored_info

    wallet.serialize_persistence = SerializePersistence()
    wallet.create_bdkwallet(other.multipath_descriptor)
    wallet.clear_cache()
    replacement = wallet.bdkwallet.peek_address_info_min(keychain=keychain, index=2)
    assert replacement.address != info.address
    assert wallet.get_address_dict_with_peek(2, 2)[replacement.address] is replacement


def test_inconsistent_key_origins(test_config: TestConfig) -> None:
    """Test inconsistent key origins."""
    wallet_id = "some id"
    expected_descriptor = "wpkh([5aa39a43/84h/1h/0h]tpubDD2ww8jti4Xc8vkaJH2yC1r7C9TVb9bG3kTi6BFm5w3aAZmtFHktK6Mv2wfyBvSPqV9QeH1QXrmHzabuNh1sgRtAsUoG7dzVjc9WvGm78PD/<0;1>/*)#345tvr45"
    network = test_config.network

    # wrong derivation path
    keystores = create_test_seed_keystores(
        signers=1,
        key_origins=["m/24h/1h/0h" for i in range(5)],
        network=test_config.network,
    )

    # Mismatched key origins should raise consistency errors.
    with pytest.raises(WalletInputsInconsistentError) as exc_info:
        Wallet(
            id=wallet_id,
            descriptor_str=expected_descriptor,
            keystores=keystores,
            network=network,
            config=test_config,
            loop_in_thread=None,
        )
    assert exc_info.value


def test_inconsistent_seed_with_descriptor(test_config: TestConfig) -> None:
    """Test inconsistent seed with descriptor."""
    wallet_id = "some id"
    expected_descriptor = "wpkh([5aa39a43/84h/1h/0h]tpubDD2ww8jti4Xc8vkaJH2yC1r7C9TVb9bG3kTi6BFm5w3aAZmtFHktK6Mv2wfyBvSPqV9QeH1QXrmHzabuNh1sgRtAsUoG7dzVjc9WvGm78PD/<0;1>/*)#345tvr45"
    network = test_config.network

    # wrong derivation path
    keystores = create_test_seed_keystores(
        signers=2,
        key_origins=["m/84h/1h/0h" for i in range(5)],
        network=test_config.network,
    )[1:]
    mnemonic = keystores[0].mnemonic

    # Mismatched mnemonic should raise consistency errors.
    with pytest.raises(WalletInputsInconsistentError) as exc_info:
        Wallet(
            id=wallet_id,
            descriptor_str=expected_descriptor,
            keystores=keystores,
            network=network,
            config=test_config,
            loop_in_thread=None,
        )
    assert exc_info.value
    assert mnemonic not in str(exc_info.value)


def test_mixed_keystores_is_consistent(test_config: TestConfig) -> None:
    """Test mixed keystores is consistent."""
    wallet_id = "some id"
    expected_descriptor = "wsh(sortedmulti(2,[5aa39a43/41'/1'/0'/2']tpubDDxYDzeDqFbdktXDTMAQpZPgRj3uMk784q8kHyGsC6zUNn2YUbNgZdK3GuXsPjMk8Gt7AEsAGwccd6dbcxaCWJwpRC1rKy1xPLicuNyjLaA/<0;1>/*,[5459f23b/42'/1'/0'/2']tpubDE2ECxCKZhscAKFA2NG2VGzeQow9ZnSrYz8VxmRKPvNCwNv8rg6wXE2hNuB4vdLKfBf6enmrn2zmkLTt1h1fiLEXxTt9tPSXJCTogzYmnfX/<0;1>/*,[a302d279/43'/1'/0'/2']tpubDEbicbTmJ1g9sY7KynzsrodCDp5CoFcPPnxNHpDAbJsufTLTJKrtCo4GvUdgby5NXA8xppgXzawmHYgQqDSB3R6i1YjtS1Ko774FSVqmpA1/<0;1>/*,[bac81685/44'/1'/0'/2']tpubDEtp92LMMkxJx7cBdUJ68LE2oLApiNYKAyrgHCewGNbWBfumnPXUYamFbGUHM7dfYkJQtSVuj3scqQhPcgy9yv9xr53JVubYQpMby137qQv/<0;1>/*,[6627f20a/45'/1'/0'/2']tpubDEk3xNvJFZN72ikNADMXKyHzX6EEeaANeurUoyBvzxZvxufRqXH1ECSUyDK7hw6YvSYdxmnGXKfpHAxKwYyZpWdjRnDtgoXicwGWY6nujAy/<0;1>/*))#lmxzqgmr"
    network = test_config.network

    keystores = create_test_seed_keystores(
        signers=5,
        key_origins=[f"m/{i + 41}h/1h/0h/2h" for i in range(5)],
        network=test_config.network,
    )

    wallet = Wallet(
        id=wallet_id,
        descriptor_str=expected_descriptor,
        keystores=keystores,
        network=network,
        config=test_config,
        loop_in_thread=None,
    )

    # Mixed keystore ordering should still be consistent for multisig.
    assert wallet.is_multisig()


def test_wallet_dump_and_restore(test_config: TestConfig) -> None:
    """Tests if dump works correctly."""
    network = test_config.network

    protowallet = create_multisig_protowallet(
        threshold=2,
        signers=5,
        key_origins=[f"m/{i}h/1h/0h/2h" for i in range(5)],
        wallet_id="some id",
        network=network,
    )
    wallet = Wallet.from_protowallet(protowallet=protowallet, config=test_config, loop_in_thread=None)
    dump = wallet.dump()

    # Restored wallet should derive identical addresses.
    restored_wallet = Wallet.from_dump(
        dct=dump, class_kwargs={"Wallet": {"config": test_config, "loop_in_thread": wallet.loop_in_thread}}
    )

    assert wallet.derives_identical_addresses(restored_wallet)

    assert len(wallet.keystores) == len(restored_wallet.keystores)
    for org_keystore, restored_keystore in zip(wallet.keystores, restored_wallet.keystores, strict=False):
        assert org_keystore.is_equal(restored_keystore)
