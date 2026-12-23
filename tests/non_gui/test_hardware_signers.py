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

from bitcoin_qr_tools.unified_encoder import QrExportTypes

from bitcoin_safe.hardware_signers import DescriptorQrExportTypes, FeatureLevel, HardwareSigners


def test_models_for_brand_returns_expected_signers() -> None:
    """Test brand filtering returns the expected models."""
    assert [signer.id for signer in HardwareSigners.models_for_brand("Coinkite")] == [
        HardwareSigners.coldcard.id,
        HardwareSigners.coldcard_mk5.id,
        HardwareSigners.q.id,
    ]


def test_latest_for_brand_uses_release_date() -> None:
    assert HardwareSigners.latest_for_brand("Coinkite") == HardwareSigners.coldcard_mk5
    assert HardwareSigners.latest_for_brand("Blockstream") == HardwareSigners.jade_core
    assert HardwareSigners.latest_for_brand("Ledger") == HardwareSigners.ledger_flex
    assert HardwareSigners.latest_for_brand("Trezor") == HardwareSigners.trezor7
    assert HardwareSigners.latest_for_brand("Generic") == HardwareSigners.generic
    assert HardwareSigners.latest_for_brand("Unknown") is None
    assert all(
        signer.release_date is not None
        for signer in HardwareSigners.as_list(include_generic=False)
        if signer != HardwareSigners.goldfish
    )


def test_generic_signer_is_available() -> None:
    """Test the generic signer can be resolved and exposes broad capabilities."""
    generic = HardwareSigners.from_id(HardwareSigners.generic.id)
    assert generic == HardwareSigners.generic
    assert generic
    assert generic.usb == FeatureLevel.capable
    assert generic.supports_qr


def test_q_supports_usb() -> None:
    """Test Coinkite Q is exposed as a USB-capable signer."""
    assert HardwareSigners.q.usb == FeatureLevel.supported


def test_metrovault_brand_exposes_single_matching_model() -> None:
    """Test MetroVault appears as a single-model mobile signer brand."""
    assert [signer.id for signer in HardwareSigners.models_for_brand("MetroVault")] == [
        HardwareSigners.metrovault.id
    ]
    assert HardwareSigners.metrovault.display_name == "MetroVault"
    assert HardwareSigners.metrovault.icon_name == "metrovault-icon.svg"


def test_infer_from_text_matches_display_name() -> None:
    """Test free-form text inference resolves a known display name."""
    assert HardwareSigners.infer_from_text("Krux App backup") == HardwareSigners.krux_diy


def test_infer_from_text_matches_metrovault() -> None:
    """Test free-form text inference resolves MetroVault by name."""
    assert HardwareSigners.infer_from_text("MetroVault signer backup") == HardwareSigners.metrovault


def test_goldfish_signer_qr_capabilities() -> None:
    goldfish = HardwareSigners.goldfish
    assert HardwareSigners.from_id("goldfish") == goldfish
    assert HardwareSigners.infer_from_text("Goldfish signer") == goldfish
    assert HardwareSigners.latest_for_brand("Goldfish") == goldfish
    assert goldfish.qr_types == [QrExportTypes.ur, DescriptorQrExportTypes.default]
    assert goldfish.usb == FeatureLevel.not_capable
    assert goldfish.bluetooth == FeatureLevel.not_capable


def test_signer_ids_are_unique() -> None:
    """Test each configured signer has a unique persisted identifier."""
    signer_ids = [signer.id for signer in HardwareSigners.as_list()]
    assert len(signer_ids) == len(set(signer_ids))


def test_trezor_models_resolve_by_unique_id() -> None:
    """Test Trezor models are individually addressable by their persisted identifier."""
    assert HardwareSigners.from_id(HardwareSigners.trezor5.id) == HardwareSigners.trezor5
    assert HardwareSigners.from_id(HardwareSigners.trezor3.id) == HardwareSigners.trezor3
    assert HardwareSigners.from_id(HardwareSigners.trezor7.id) == HardwareSigners.trezor7


def test_trezor_models_keep_shared_screenshot_assets() -> None:
    """Test distinct Trezor models still point at the bundled shared tutorial screenshots."""
    assert HardwareSigners.trezor5.generate_seed_png == "trezor-generate-seed.png"
    assert HardwareSigners.trezor3.wallet_export_png == "trezor-wallet-export.png"
    assert HardwareSigners.trezor7.register_multisig_decriptor_png == (
        "trezor-register-multisig-decriptor.png"
    )


def test_persisted_signer_ids_remain_stable() -> None:
    """Keystores store these IDs, so sharing their definitions must not rename them."""
    assert {signer.id for signer in HardwareSigners.as_list()} == {
        "generic",
        "coldcard",
        "coldcard_mk5",
        "q",
        "bitbox02",
        "bitbox02_nova",
        "jade",
        "jade_plus",
        "jade_core",
        "metrovault",
        "passport",
        "passport_prime",
        "keystone",
        "trezor_safe_5",
        "trezor_safe_3",
        "trezor_safe_7",
        "ledger",
        "ledger_nano_s_plus",
        "ledger_flex",
        "ledger_x",
        "specterdiy",
        "seedsigner",
        "goldfish",
        "krux",
        "keycard_shell",
    }


def test_jade_core_capabilities_and_identity() -> None:
    core = HardwareSigners.jade_core
    assert HardwareSigners.from_id("jade_core") == core
    assert HardwareSigners.infer_from_text("Jade Core backup") == core
    assert HardwareSigners.infer_from_text("Jade Plus backup") == HardwareSigners.jade_plus
    assert HardwareSigners.infer_from_text("Jade Core and Jade Plus") == HardwareSigners.generic
    assert HardwareSigners.infer_from_text("Jade Core and Jade") == HardwareSigners.generic
    assert core.usb == FeatureLevel.supported
    assert core.bluetooth == FeatureLevel.supported
    assert not core.supports_qr
    assert core.descriptor_export_types == []
    assert core.info_url and core.info_url.endswith("/jade-core/")
