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

import copy
import logging
from typing import Any, Literal

import bdkpython as bdk
from bitcoin_safe_lib.bitcoin_data.signer_info import SignerInfo
from bitcoin_safe_lib.storage import BaseSaveableClass, SaveAllClass, filtered_for_init
from bitcoin_safe_lib.util import fast_version, network_kind
from bitcoin_usb.address_types import (
    AddressTypes,
    ConstDerivationPaths,
    SimplePubKeyProvider,
)

from bitcoin_safe.hardware_signers import HardwareSigners
from bitcoin_safe.wallet_util import (
    WalletDifference,
    WalletDifferences,
    WalletDifferenceType,
)
from bitcoin_safe.xpub_utils import check_xpub_origin_depth_and_child_number

logger = logging.getLogger(__name__)


class KeyStoreImporterType(SaveAllClass):
    def __init__(
        self,
        id: str,
        name: str,
        description: str,
        icon_filename: str,
        networks: list[bdk.Network] | Literal["all"] = "all",
    ) -> None:
        """Initialize instance."""
        self.id = id
        self.name = name
        self.description = description
        self.icon_filename = icon_filename
        self.networks = (
            [
                bdk.Network.BITCOIN,
                bdk.Network.REGTEST,
                bdk.Network.TESTNET,
                bdk.Network.TESTNET4,
                bdk.Network.SIGNET,
            ]
            if networks == "all"
            else networks
        )

    @classmethod
    def from_dump_migration(cls, dct: dict[str, Any]) -> dict[str, Any]:
        """From dump migration."""
        if fast_version(str(dct["VERSION"])) <= fast_version("0.0.0"):
            pass

        return super().from_dump_migration(dct=dct)


class KeyStoreImporterTypes:
    hwi = KeyStoreImporterType(
        "hwi", "USB hardware signer", "Connect \nUSB \nhardware signer", "bi--usb-symbol-padded.svg"
    )
    bluetooth = KeyStoreImporterType(
        "bluetooth",
        "Bluetooth hardware signer",
        "Connect \nBluetooth \nhardware signer",
        "bi--bluetooth-padded.svg",
    )
    file = KeyStoreImporterType(
        "file",
        "SD card",
        "Import signer details\nvia SD card",
        "bi--sd-card-padded.svg",
    )
    clipboard = KeyStoreImporterType(
        "clipboard",
        "Clipboard",
        "Import signer details\nfrom text",
        "clip-padded.svg",
    )
    qr = KeyStoreImporterType(
        "qr",
        "QR Code",
        "Import signer details\nvia QR code",
        "bi--qr-code-scan-padded.svg",
    )
    seed = KeyStoreImporterType(
        "seed",
        "Seed",
        "Mnemonic Seed\n(Testnet only)",
        "signed-padded.svg",
        networks=[bdk.Network.REGTEST, bdk.Network.TESTNET, bdk.Network.TESTNET4, bdk.Network.SIGNET],
    )  # add networks here to make the seed option visible

    @classmethod
    def list_types(cls, network: bdk.Network) -> list[KeyStoreImporterType]:
        """List types."""
        return [v for v in [cls.hwi, cls.file, cls.qr, cls.seed] if network in v.networks]

    @classmethod
    def list_names(cls, network: bdk.Network) -> list[str]:
        """List names."""
        return [v.name for v in cls.list_types(network)]


class KeyStore(SimplePubKeyProvider, BaseSaveableClass):
    VERSION = "0.0.5"
    known_classes = {
        **BaseSaveableClass.known_classes,
    }
    xpub: str
    fingerprint: str
    key_origin: str
    derivation_path: str

    def __init__(
        self,
        xpub: str,
        fingerprint: str,
        key_origin: str,
        network: bdk.Network,
        mnemonic: str | None = None,
        description: str = "",
        hardware_signer_id: str = HardwareSigners.generic.id,
        derivation_path: str = ConstDerivationPaths.multipath,
    ) -> None:
        """Initialize instance."""
        super().__init__(
            xpub=xpub,
            fingerprint=fingerprint,
            key_origin=key_origin,
            derivation_path=derivation_path,
        )

        self.network = network
        if not self.is_xpub_valid(xpub=self.xpub, network=self.network, key_origin=self.key_origin):
            raise ValueError("Invalid xpub or origin metadata (BIP32 depth/final child number mismatch)")

        self.mnemonic = mnemonic
        self.description = description
        self.hardware_signer_id = hardware_signer_id

    def hardware_signer_label(self, fallback_name: str | None = None) -> str:
        """Return the signer label derived from the configured hardware signer."""
        hardware_signer = HardwareSigners.from_id(self.hardware_signer_id)
        if hardware_signer and hardware_signer != HardwareSigners.generic:
            return hardware_signer.display_name
        if fallback_name:
            return fallback_name
        return HardwareSigners.generic.display_name

    def technical_hardware_signer_label(self, fallback_name: str | None = None) -> str:
        """Return a detailed signer label including the fingerprint when available."""
        label = self.hardware_signer_label(fallback_name=fallback_name)
        fingerprint = self.fingerprint.strip()
        return f"{label} - {fingerprint}" if fingerprint else label

    def get_differences(self, other_keystore: KeyStore, prefix="") -> WalletDifferences:
        "Compares the relevant entries like keystores"
        differences = WalletDifferences()
        this = self.dump()
        other = other_keystore.dump()

        keys = [
            "xpub",
            "fingerprint",
            "key_origin",
            "network",
            "mnemonic",
            "derivation_path",
        ]
        for k in keys:
            if this[k] != other[k]:
                differences.append(
                    WalletDifference(
                        type=WalletDifferenceType.ImpactOnAddresses,
                        key=f"{prefix}{k}",
                        this_value=this[k],
                        other_value=other[k],
                    )
                )

        keys = [
            "description",
            "hardware_signer_id",
        ]
        for k in keys:
            if this[k] != other[k]:
                differences.append(
                    WalletDifference(
                        type=WalletDifferenceType.NoRescan,
                        key=f"{prefix}{k}",
                        this_value=this[k],
                        other_value=other[k],
                    )
                )

        return differences

    def is_equal(self, other: KeyStore) -> bool:
        """Is equal."""
        return self.__dict__ == other.__dict__

    @classmethod
    def is_seed_valid(cls, mnemonic: str) -> bool:
        """Is seed valid."""
        try:
            bdk.Mnemonic.from_string(mnemonic)
            return True
        except Exception as e:
            logger.debug(f"{cls.__name__}: {e}")
            return False

    @staticmethod
    def network_consistent(pub: bdk.DescriptorPublicKey, network: bdk.Network) -> bool:
        """Network consistent."""
        if network == bdk.Network.BITCOIN:
            return "network: Main" in pub.__repr__()
        else:
            return "network: Test" in pub.__repr__()

    @classmethod
    def is_xpub_valid(cls, xpub: str, network: bdk.Network, key_origin: str | None = None) -> bool:
        """Validate an xpub and, when given, its encoded origin depth/last child."""
        if not AddressTypes.p2pkh.bdk_descriptor:
            return False
        try:
            descriptor_public_key = bdk.DescriptorPublicKey.from_string(xpub)
            assert cls.network_consistent(descriptor_public_key, network), "Wrong network"

            AddressTypes.p2pkh.bdk_descriptor(
                descriptor_public_key,
                "0" * 8,
                bdk.KeychainKind.EXTERNAL,
                network_kind(network),
            )
            if key_origin:
                check_xpub_origin_depth_and_child_number(xpub, key_origin)

            return True
        except Exception as e:
            logger.debug(f"{cls.__name__}: {e}")
            return False

    def clone(self, class_kwargs: dict | None = None) -> KeyStore:
        """Clone."""
        return KeyStore(**self.__dict__)

    def __repr__(self) -> str:
        """Return representation."""
        fields = self.__dict__.copy()
        if fields.get("mnemonic"):
            fields["mnemonic"] = "<redacted>"
        return f"{self.__class__.__name__}({fields})"

    def dump(self) -> dict[str, Any]:
        """Dump."""
        d = super().dump()

        # you must copy it, so you not't change any calues
        full_dict = self.__dict__.copy()
        # the deepcopy must be done AFTER there is no bdk type in there any more
        d.update(copy.deepcopy(full_dict))
        return d

    @classmethod
    def from_dump(cls, dct: dict, class_kwargs: dict | None = None) -> KeyStore:
        """From dump."""
        super()._from_dump(dct, class_kwargs=class_kwargs)

        return cls(**filtered_for_init(dct, cls))

    @classmethod
    def from_dump_migration(cls, dct: dict[str, Any]) -> dict[str, Any]:
        """From dump migration."""
        if fast_version(str(dct["VERSION"])) <= fast_version("0.0.0"):
            if "derivation_path" in dct:
                dct["key_origin"] = dct["derivation_path"]
                del dct["derivation_path"]

        if fast_version(str(dct["VERSION"])) <= fast_version("0.0.1"):
            if "derivation_path" in dct:
                dct["network"] = bdk.Network.REGTEST

        if fast_version(str(dct["VERSION"])) <= fast_version("0.0.2"):
            dct["hardware_signer_id"] = HardwareSigners.infer_from_text(str(dct.get("description", ""))).id

        return super().from_dump_migration(dct=dct)

    def from_other_keystore(self, other_keystore: KeyStore) -> None:
        """From other keystore."""
        self.xpub = other_keystore.xpub
        self.fingerprint = other_keystore.fingerprint
        self.key_origin = other_keystore.key_origin
        self.derivation_path = other_keystore.derivation_path
        self.network = other_keystore.network
        self.mnemonic = other_keystore.mnemonic
        self.description = other_keystore.description
        self.hardware_signer_id = other_keystore.hardware_signer_id

    def is_identical_to(self, spk_provider: SimplePubKeyProvider) -> bool:
        # fill in missing info in keystores

        """Is identical to."""
        return (
            self.fingerprint == spk_provider.fingerprint
            and self.xpub == spk_provider.xpub
            and self.key_origin == spk_provider.key_origin
        )

    @classmethod
    def from_signer_info(
        cls, signer_info: SignerInfo, network: bdk.Network, default_derivation_path: str
    ) -> KeyStore:
        """From signer info."""
        hardware_signer_id = HardwareSigners.generic.id
        if signer_info.name:
            hardware_signer_id = HardwareSigners.infer_from_text(signer_info.name).id
        return KeyStore(
            xpub=signer_info.xpub,
            fingerprint=signer_info.fingerprint,
            key_origin=signer_info.key_origin,
            network=network,
            hardware_signer_id=hardware_signer_id,
            derivation_path=(
                signer_info.derivation_path if signer_info.derivation_path else default_derivation_path
            ),
        )


def sorted_keystores(keystores: list[KeyStore]) -> list[KeyStore]:
    """Sorted keystores."""

    def key(v: KeyStore) -> str:
        """Key."""
        return v.xpub

    return sorted(keystores, key=key)
