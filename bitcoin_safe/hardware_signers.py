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

import enum
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from bitcoin_qr_tools.unified_encoder import QrExportType, QrExportTypes
from bitcoin_usb.signer_models import SignerModels

from bitcoin_safe.app_metadata import APP_METADATA

logger = logging.getLogger(__name__)

SUPPORTED_HARDWARE_SIGNERS_URL = f"{APP_METADATA.homepage}/en/knowledge/supported-hardware-signers/"
METROVAULT_REPOSITORY_URL = "https://github.com/gorunjinian/MetroVault"


def _signer_info_url(path: str | None = None) -> str:
    """Build the application knowledge URL for a supported hardware signer."""
    if not path:
        return SUPPORTED_HARDWARE_SIGNERS_URL
    return f"{SUPPORTED_HARDWARE_SIGNERS_URL}{path.strip('/')}/"


@dataclass
class DescriptorExportType:
    name: str
    display_name: str


class DescriptorExportTypes:
    coldcard = DescriptorExportType("coldcard", "Coldcard")
    default = DescriptorExportType("passport_descriptor_export", "Default")
    specterdiy = DescriptorExportType("specterdiy_descriptor_export", "Specter")
    text = DescriptorExportType("text", "Text")

    @classmethod
    def as_list(cls) -> list[DescriptorExportType]:
        """As list."""
        return [
            export_type
            for _name, export_type in cls.__dict__.items()
            if isinstance(export_type, DescriptorExportType)
        ]


class DescriptorQrExportTypes:
    coldcard_legacy = QrExportType("coldcard_legacy", "Coldcard")
    default = QrExportType("passport_descriptor_export", "Default")
    specterdiy = QrExportType("specterdiy_descriptor_export", "Specter")
    text = QrExportTypes.text

    @classmethod
    def as_list(cls) -> list[QrExportType]:
        """As list."""
        return [
            export_type
            for _name, export_type in cls.__dict__.items()
            if isinstance(export_type, type(cls.text))
        ]


class SignMessageRequestQrExportTypes:
    text = QrExportType("text_sign_message_request", "Text")
    bbqr = QrExportType("bbqr_sign_message_request", "BBQr")

    @classmethod
    def as_list(cls) -> list[QrExportType]:
        """As list."""
        return [
            export_type
            for _name, export_type in cls.__dict__.items()
            if isinstance(export_type, type(cls.text))
        ]


class FeatureLevel(enum.Enum):
    not_capable = enum.auto()
    capable = enum.auto()
    supported = enum.auto()


@dataclass
class HardwareSigner:
    id: str
    brand_name: str
    display_name: str
    qr_types: list[QrExportType]
    descriptor_export_types: list[DescriptorExportType]
    usb: FeatureLevel = FeatureLevel.not_capable
    bluetooth: FeatureLevel = FeatureLevel.not_capable
    icon_filename: str = ""
    info_url: str | None = None
    screenshot_name: str = ""
    # The first day represents a release known only to the month. Generic has no release date.
    release_date: date | None = None

    @property
    def supports_qr(self) -> bool:
        """Return whether the signer supports any QR-based workflow."""
        return bool(self.qr_types)

    @property
    def asset_name(self) -> str:
        """Return the base name used for bundled screenshots."""
        return self.screenshot_name if self.screenshot_name else self.id

    @property
    def generate_seed_png(self) -> str:
        """Generate seed png."""
        return f"{self.asset_name}-generate-seed.png"

    @property
    def wallet_export_png(self) -> str:
        """Wallet export png."""
        return f"{self.asset_name}-wallet-export.png"

    @property
    def view_seed_png(self) -> str:
        """View seed png."""
        return f"{self.asset_name}-view-seed.png"

    @property
    def register_multisig_decriptor_png(self) -> str:
        """Register multisig decriptor png."""
        return f"{self.asset_name}-register-multisig-decriptor.png"

    @property
    def icon_name(self) -> str:
        """Icon name."""
        return self.icon_filename if self.icon_filename else f"{self.id}-icon.svg"


class HardwareSigners:
    generic = HardwareSigner(
        id="generic",
        brand_name="Generic",
        display_name="Generic Signer",
        qr_types=[DescriptorQrExportTypes.default, *QrExportTypes.as_list()],
        descriptor_export_types=DescriptorExportTypes.as_list(),
        usb=FeatureLevel.capable,
        icon_filename="generic-hardware-wallet-icon.svg",
        info_url=SUPPORTED_HARDWARE_SIGNERS_URL,
        bluetooth=FeatureLevel.supported,
    )
    coldcard = HardwareSigner(
        id=SignerModels.coldcard.id,
        brand_name=SignerModels.coldcard.brand_name,
        display_name=SignerModels.coldcard.display_name,
        qr_types=[],
        descriptor_export_types=[DescriptorExportTypes.coldcard],
        usb=FeatureLevel.supported,
        info_url=None,
        icon_filename="coldcard-icon.svg",
        screenshot_name="coldcard",
        release_date=date(2022, 4, 1),
    )
    coldcard_mk5 = HardwareSigner(
        id=SignerModels.coldcard_mk5.id,
        brand_name=SignerModels.coldcard_mk5.brand_name,
        display_name=SignerModels.coldcard_mk5.display_name,
        qr_types=[],
        descriptor_export_types=[DescriptorExportTypes.coldcard],
        usb=FeatureLevel.supported,
        info_url=None,
        icon_filename="coldcard-icon.svg",
        screenshot_name="coldcard",
        release_date=date(2026, 3, 10),
    )
    q = HardwareSigner(
        id=SignerModels.q.id,
        brand_name=SignerModels.q.brand_name,
        display_name=SignerModels.q.display_name,
        qr_types=[
            QrExportTypes.bbqr,
            DescriptorQrExportTypes.coldcard_legacy,
            SignMessageRequestQrExportTypes.bbqr,
            SignMessageRequestQrExportTypes.text,
        ],
        descriptor_export_types=[DescriptorExportTypes.coldcard],
        usb=FeatureLevel.supported,
        info_url=_signer_info_url("coldcard-q"),
        icon_filename="q-icon.svg",
        screenshot_name="q",
        release_date=date(2024, 3, 1),
    )
    bitbox02 = HardwareSigner(
        id=SignerModels.bitbox02.id,
        brand_name=SignerModels.bitbox02.brand_name,
        display_name=SignerModels.bitbox02.display_name,
        qr_types=[],
        descriptor_export_types=[],
        usb=FeatureLevel.supported,
        info_url=_signer_info_url("bitbox02"),
        icon_filename="bitbox02-icon.svg",
        screenshot_name="bitbox02",
        release_date=date(2019, 9, 25),
    )
    bitbox02_nova = HardwareSigner(
        id=SignerModels.bitbox02_nova.id,
        brand_name=SignerModels.bitbox02_nova.brand_name,
        display_name=SignerModels.bitbox02_nova.display_name,
        qr_types=[],
        descriptor_export_types=[],
        usb=FeatureLevel.supported,
        info_url=_signer_info_url("bitbox02"),
        icon_filename="bitbox02-icon.svg",
        screenshot_name="bitbox02",
        release_date=date(2025, 6, 20),
    )
    jade = HardwareSigner(
        id=SignerModels.jade.id,
        brand_name=SignerModels.jade.brand_name,
        display_name=SignerModels.jade.display_name,
        qr_types=[QrExportTypes.ur, DescriptorQrExportTypes.default, SignMessageRequestQrExportTypes.text],
        descriptor_export_types=[],
        usb=FeatureLevel.supported,
        bluetooth=FeatureLevel.supported,
        info_url=_signer_info_url("jade"),
        icon_filename="jade-icon.svg",
        screenshot_name="jade",
        release_date=date(2021, 1, 3),
    )
    jade_plus = HardwareSigner(
        id=SignerModels.jade_plus.id,
        brand_name=SignerModels.jade_plus.brand_name,
        display_name=SignerModels.jade_plus.display_name,
        qr_types=[QrExportTypes.ur, DescriptorQrExportTypes.default, SignMessageRequestQrExportTypes.text],
        descriptor_export_types=[],
        usb=FeatureLevel.supported,
        bluetooth=FeatureLevel.supported,
        info_url=_signer_info_url("jade-plus"),
        icon_filename="jade-plus-icon.svg",
        screenshot_name="jade",
        release_date=date(2025, 1, 3),
    )
    jade_core = HardwareSigner(
        id=SignerModels.jade_core.id,
        brand_name=SignerModels.jade_core.brand_name,
        display_name=SignerModels.jade_core.display_name,
        qr_types=[],
        descriptor_export_types=[],
        usb=FeatureLevel.supported,
        bluetooth=FeatureLevel.supported,
        info_url=_signer_info_url("jade-core"),
        icon_filename="jade-plus-icon.svg",
        release_date=date(2026, 4, 28),
    )
    metrovault = HardwareSigner(
        id=SignerModels.metrovault.id,
        brand_name=SignerModels.metrovault.brand_name,
        display_name=SignerModels.metrovault.display_name,
        qr_types=[
            QrExportTypes.bbqr,
            QrExportTypes.ur,
            DescriptorQrExportTypes.default,
            DescriptorQrExportTypes.text,
            SignMessageRequestQrExportTypes.text,
        ],
        descriptor_export_types=[DescriptorExportTypes.default, DescriptorExportTypes.text],
        usb=FeatureLevel.not_capable,
        info_url=METROVAULT_REPOSITORY_URL,
        icon_filename="metrovault-icon.svg",
        release_date=date(2025, 12, 7),
    )
    passport = HardwareSigner(
        id=SignerModels.passport.id,
        brand_name=SignerModels.passport.brand_name,
        display_name=SignerModels.passport.display_name,
        qr_types=[QrExportTypes.ur, DescriptorQrExportTypes.default, SignMessageRequestQrExportTypes.text],
        descriptor_export_types=[DescriptorExportTypes.default],
        usb=FeatureLevel.not_capable,
        info_url=_signer_info_url("passport"),
        icon_filename="passport-icon.svg",
        screenshot_name="passport-core",
        release_date=date(2022, 4, 1),
    )
    passport_prime = HardwareSigner(
        id=SignerModels.passport_prime.id,
        brand_name=SignerModels.passport_prime.brand_name,
        display_name=SignerModels.passport_prime.display_name,
        qr_types=[QrExportTypes.ur, DescriptorQrExportTypes.default, SignMessageRequestQrExportTypes.text],
        descriptor_export_types=[DescriptorExportTypes.default],
        usb=FeatureLevel.not_capable,
        info_url=_signer_info_url("passport-prime"),
        icon_filename="passport-prime-icon.svg",
        screenshot_name="passport-prime",
        release_date=date(2026, 3, 1),
    )
    keystone = HardwareSigner(
        id=SignerModels.keystone.id,
        brand_name=SignerModels.keystone.brand_name,
        display_name=SignerModels.keystone.display_name,
        qr_types=[QrExportTypes.ur, DescriptorQrExportTypes.default, SignMessageRequestQrExportTypes.text],
        descriptor_export_types=[DescriptorExportTypes.default],
        usb=FeatureLevel.not_capable,
        info_url=_signer_info_url("keystone"),
        icon_filename="keystone-icon.svg",
        screenshot_name="keystone",
        release_date=date(2021, 6, 1),
    )
    trezor5 = HardwareSigner(
        id=SignerModels.trezor5.id,
        brand_name=SignerModels.trezor5.brand_name,
        display_name=SignerModels.trezor5.display_name,
        qr_types=[],
        descriptor_export_types=[],
        usb=FeatureLevel.supported,
        info_url=_signer_info_url("trezor"),
        icon_filename="trezor-icon.svg",
        screenshot_name="trezor",
        release_date=date(2024, 6, 14),
    )
    trezor3 = HardwareSigner(
        id=SignerModels.trezor3.id,
        brand_name=SignerModels.trezor3.brand_name,
        display_name=SignerModels.trezor3.display_name,
        qr_types=[],
        descriptor_export_types=[],
        usb=FeatureLevel.supported,
        info_url=_signer_info_url("trezor"),
        icon_filename="trezor-icon.svg",
        screenshot_name="trezor",
        release_date=date(2023, 10, 12),
    )
    trezor7 = HardwareSigner(
        id=SignerModels.trezor7.id,
        brand_name=SignerModels.trezor7.brand_name,
        display_name=SignerModels.trezor7.display_name,
        qr_types=[],
        descriptor_export_types=[],
        usb=FeatureLevel.supported,
        info_url=_signer_info_url("trezor"),
        icon_filename="trezor-icon.svg",
        screenshot_name="trezor",
        release_date=date(2025, 10, 21),
    )
    ledger = HardwareSigner(
        id=SignerModels.ledger.id,
        brand_name=SignerModels.ledger.brand_name,
        display_name=SignerModels.ledger.display_name,
        qr_types=[],
        descriptor_export_types=[],
        usb=FeatureLevel.supported,
        info_url=_signer_info_url("ledger"),
        icon_filename="ledgernano-icon.svg",
        screenshot_name="ledger",
        release_date=date(2016, 6, 1),
    )
    ledger_nano_s_plus = HardwareSigner(
        id=SignerModels.ledger_nano_s_plus.id,
        brand_name=SignerModels.ledger_nano_s_plus.brand_name,
        display_name=SignerModels.ledger_nano_s_plus.display_name,
        qr_types=[],
        descriptor_export_types=[],
        usb=FeatureLevel.supported,
        info_url=_signer_info_url("ledger"),
        icon_filename="ledgernano-icon.svg",
        screenshot_name="ledger",
        release_date=date(2022, 4, 1),
    )
    ledger_flex = HardwareSigner(
        id=SignerModels.ledger_flex.id,
        brand_name=SignerModels.ledger_flex.brand_name,
        display_name=SignerModels.ledger_flex.display_name,
        qr_types=[],
        descriptor_export_types=[],
        usb=FeatureLevel.supported,
        info_url=_signer_info_url("ledger"),
        icon_filename="ledgernano-icon.svg",
        screenshot_name="ledger",
        release_date=date(2024, 7, 26),
    )
    ledger_x = HardwareSigner(
        id=SignerModels.ledger_x.id,
        brand_name=SignerModels.ledger_x.brand_name,
        display_name=SignerModels.ledger_x.display_name,
        qr_types=[],
        descriptor_export_types=[],
        usb=FeatureLevel.supported,
        info_url=_signer_info_url("ledger"),
        icon_filename="ledgernano-icon.svg",
        screenshot_name="ledger",
        release_date=date(2019, 5, 15),
    )
    specterdiy = HardwareSigner(
        id=SignerModels.specterdiy.id,
        brand_name=SignerModels.specterdiy.brand_name,
        display_name=SignerModels.specterdiy.display_name,
        qr_types=[QrExportTypes.ur, DescriptorQrExportTypes.specterdiy, SignMessageRequestQrExportTypes.text],
        descriptor_export_types=[DescriptorExportTypes.specterdiy],
        usb=FeatureLevel.not_capable,
        info_url=_signer_info_url("specter"),
        icon_filename="specterdiy-icon.svg",
        screenshot_name="specterdiy",
        release_date=date(2020, 2, 27),
    )
    seedsigner = HardwareSigner(
        id=SignerModels.seedsigner.id,
        brand_name=SignerModels.seedsigner.brand_name,
        display_name=SignerModels.seedsigner.display_name,
        qr_types=[
            QrExportTypes.ur,
        ],
        descriptor_export_types=[],
        usb=FeatureLevel.not_capable,
        info_url=_signer_info_url("seedsigner"),
        icon_filename="seedsigner-icon.svg",
        screenshot_name="seedsigner",
        release_date=date(2020, 12, 20),
    )
    goldfish = HardwareSigner(
        id=SignerModels.goldfish.id,
        brand_name=SignerModels.goldfish.brand_name,
        display_name=SignerModels.goldfish.display_name,
        qr_types=[QrExportTypes.ur, DescriptorQrExportTypes.default],
        descriptor_export_types=[],
        info_url=_signer_info_url("goldfish"),
    )
    krux_diy = HardwareSigner(
        id=SignerModels.krux_diy.id,
        brand_name=SignerModels.krux_diy.brand_name,
        display_name=SignerModels.krux_diy.display_name,
        qr_types=[
            QrExportTypes.ur,
            QrExportTypes.bbqr,
            QrExportTypes.text,
            QrExportTypes.ur,
            DescriptorQrExportTypes.coldcard_legacy,
            DescriptorQrExportTypes.default,
            DescriptorQrExportTypes.text,
        ],
        descriptor_export_types=[],
        usb=FeatureLevel.not_capable,
        info_url=_signer_info_url("krux"),
        icon_filename="krux-icon.svg",
        screenshot_name="krux",
        release_date=date(2022, 3, 31),
    )
    keycard_shell = HardwareSigner(
        id=SignerModels.keycard_shell.id,
        brand_name=SignerModels.keycard_shell.brand_name,
        display_name=SignerModels.keycard_shell.display_name,
        qr_types=[QrExportTypes.ur, DescriptorQrExportTypes.default],
        descriptor_export_types=[DescriptorExportTypes.default],
        usb=FeatureLevel.supported,
        info_url=_signer_info_url("keycard-shell"),
        icon_filename="keycard-icon.svg",
        release_date=date(2025, 10, 1),
    )

    @classmethod
    def as_list(cls, include_generic: bool = True) -> list[HardwareSigner]:
        """Return the configured hardware signers in declaration order."""
        return [
            hardware_signer
            for _name, hardware_signer in cls.__dict__.items()
            if isinstance(hardware_signer, HardwareSigner)
            and (include_generic or hardware_signer.id != cls.generic.id)
        ]

    @classmethod
    def filtered_by(
        cls, allowed_types: Sequence[QrExportType | DescriptorExportType]
    ) -> list[HardwareSigner]:
        """Filtered by."""
        if not allowed_types:
            return []
        allowed_names = {export_type.name for export_type in allowed_types}
        first_entry = allowed_types[0]

        if isinstance(first_entry, DescriptorExportType):
            return [
                hardware_signer
                for hardware_signer in cls.as_list(include_generic=False)
                if allowed_names.intersection(
                    {qrtype.name for qrtype in hardware_signer.descriptor_export_types}
                )
            ]
        return [
            hardware_signer
            for hardware_signer in cls.as_list(include_generic=False)
            if allowed_names.intersection({qrtype.name for qrtype in hardware_signer.qr_types})
        ]

    @classmethod
    def from_id(cls, signer_id: str | None) -> HardwareSigner | None:
        """Resolve a signer by its persisted id."""
        if not signer_id:
            return None
        for hardware_signer in cls.as_list():
            if hardware_signer.id == signer_id:
                return hardware_signer
        return None

    @classmethod
    def list_brands(cls, include_generic: bool = True) -> list[str]:
        """Return the available brand names without duplicates."""
        brands: list[str] = []
        for hardware_signer in cls.as_list(include_generic=include_generic):
            if hardware_signer.brand_name not in brands:
                brands.append(hardware_signer.brand_name)
        return brands

    @classmethod
    def models_for_brand(cls, brand_name: str, include_generic: bool = True) -> list[HardwareSigner]:
        """Return the models belonging to a brand."""
        return [
            hardware_signer
            for hardware_signer in cls.as_list(include_generic=include_generic)
            if hardware_signer.brand_name == brand_name
        ]

    @classmethod
    def latest_for_brand(cls, brand_name: str) -> HardwareSigner | None:
        """Return the newest dated model, or the first model if dates are unknown."""
        return max(
            cls.models_for_brand(brand_name),
            key=lambda signer: signer.release_date or date.min,
            default=None,
        )

    @classmethod
    def infer_from_text(cls, text: str | None) -> HardwareSigner:
        """Infer a signer from free-form text, falling back to the generic signer."""
        if not text:
            return cls.generic

        lowered = text.casefold()
        signers = cls.as_list(include_generic=False)
        candidates = cls._match_by_token(
            lowered, [signer.id for signer in signers] + [signer.display_name for signer in signers]
        )
        if not candidates:
            candidates = cls._match_by_brand(lowered)
        return candidates[0] if len(candidates) == 1 else cls.generic

    @classmethod
    def _match_by_token(cls, lowered_text: str, values: list[str]) -> list[HardwareSigner]:
        matches: list[tuple[HardwareSigner, int, int]] = []
        for value in values:
            signer = cls.from_id(value) or cls._find_by_display_name(value)
            if not signer:
                continue
            pattern = r"(?<!\w)" + re.escape(value.casefold()) + r"(?!\w)"
            matches.extend(
                (signer, match.start(), match.end()) for match in re.finditer(pattern, lowered_text)
            )

        # "Jade" within "Jade Core" identifies the model, not a second signer.
        signers: list[HardwareSigner] = []
        for signer, start, end in matches:
            if any(
                other_start <= start and end <= other_end and (other_start, other_end) != (start, end)
                for _, other_start, other_end in matches
            ):
                continue
            if signer not in signers:
                signers.append(signer)
        return signers

    @classmethod
    def _match_by_brand(cls, lowered_text: str) -> list[HardwareSigner]:
        matches: list[HardwareSigner] = []
        for brand_name in cls.list_brands(include_generic=False):
            if not cls._contains_token(lowered_text, brand_name):
                continue
            brand_models = cls.models_for_brand(brand_name, include_generic=False)
            if len(brand_models) == 1:
                matches.extend(brand_models)
        return matches

    @classmethod
    def _find_by_display_name(cls, display_name: str) -> HardwareSigner | None:
        for hardware_signer in cls.as_list(include_generic=False):
            if hardware_signer.display_name == display_name:
                return hardware_signer
        return None

    @staticmethod
    def _contains_token(lowered_text: str, value: str) -> bool:
        pattern = r"(?<!\w)" + re.escape(value.casefold()) + r"(?!\w)"
        return bool(re.search(pattern, lowered_text))
