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

from __future__ import annotations

import datetime
import json
import os
import platform
from collections.abc import Generator
from unittest.mock import patch

import pytest
from bitcoin_safe_lib.storage import Storage

from bitcoin_safe.constants import MIN_RELAY_FEE
from bitcoin_safe.gui.qt.main import MainWindow
from bitcoin_safe.gui.qt.qt_wallet import QTWallet
from bitcoin_safe.pythonbdk_types import Balance
from bitcoin_safe.signature_manager import Asset, GitHubAssetDownloader, GitHubRelease
from bitcoin_safe.wallet import Wallet


@pytest.fixture(autouse=True)
def verify_wallet_saved_on_close() -> Generator[None, None, None]:
    """Verify each wallet removal persists its current state, including on window close."""
    remove_wallet = MainWindow._remove_qt_wallet

    def remove_and_verify(window: MainWindow, qt_wallet: QTWallet | None) -> None:
        if qt_wallet is None:
            remove_wallet(window, qt_wallet)
            return

        expected = json.loads(qt_wallet.dumps())
        # Plugin serialization includes a fresh sync timestamp on each call.
        expected.pop("plugin_manager")
        save_storage = Storage.save
        saved_path: str | None = None
        saved_password: str | None = None
        saved_contents: str | None = None

        def save_and_record(
            storage: Storage, message: str, filename: str, password: str | None = None
        ) -> None:
            nonlocal saved_path, saved_password, saved_contents
            save_storage(storage, message, filename, password)
            if filename == qt_wallet.file_path:
                saved_path, saved_password, saved_contents = filename, password, message

        with patch.object(Storage, "save", save_and_record):
            remove_wallet(window, qt_wallet)

        assert saved_path and saved_contents, f"Wallet {qt_wallet.wallet.id} was closed without being saved"
        assert Storage().load(saved_path, saved_password) == saved_contents, (
            f"Saved wallet file does not match the data written: {saved_path}"
        )
        saved = json.loads(saved_contents)
        saved.pop("plugin_manager")
        # Sync can update the persisted chain and transaction graph while the wallet closes.
        expected["wallet"]["serialize_persistence"].pop("change_set")
        saved["wallet"]["serialize_persistence"].pop("change_set")
        assert saved == expected

    with patch.object(MainWindow, "_remove_qt_wallet", remove_and_verify):
        yield


def _disable_fx_update(self) -> None:
    self.rates = {
        "BTC": {"name": "Bitcoin", "unit": "BTC", "value": 1.0, "type": "crypto"},
        "SATS": {"name": "Satoshis", "unit": "Sats", "value": 100_000_000.0, "type": "crypto"},
        "USD": {"name": "US Dollar", "unit": "$", "value": 100_000.0, "type": "fiat"},
        "EUR": {"name": "Euro", "unit": "EUR", "value": 92_000.0, "type": "fiat"},
    }
    self.config.rates = self.rates.copy()
    self._task_set_data = None
    self.signal_data_updated.emit()


def _disable_mempool_fetch(self, force=False) -> None:
    del force
    self.data.recommended = {
        "fastestFee": 12.0,
        "halfHourFee": 4.0,
        "hourFee": float(MIN_RELAY_FEE),
        "economyFee": float(MIN_RELAY_FEE),
        "minimumFee": float(MIN_RELAY_FEE),
    }
    self.data.mempool_blocks = [
        {
            "blockSize": 975_000,
            "blockVSize": 975_000,
            "nTx": 1_800,
            "totalFees": 1_200_000,
            "medianFee": 12.0,
            "feeRange": [12.0, 20.0],
        },
        {
            "blockSize": 940_000,
            "blockVSize": 940_000,
            "nTx": 1_500,
            "totalFees": 800_000,
            "medianFee": 4.0,
            "feeRange": [4.0, 12.0],
        },
        {
            "blockSize": 910_000,
            "blockVSize": 910_000,
            "nTx": 1_200,
            "totalFees": 500_000,
            "medianFee": float(MIN_RELAY_FEE),
            "feeRange": [float(MIN_RELAY_FEE), 4.0],
        },
    ]
    self.data.mempool_dict = {
        "count": 4_500,
        "vsize": 2_825_000,
        "total_fee": 2_500_000,
        "fee_histogram": [],
    }
    self.time_of_data = datetime.datetime.now()
    self._task_set_data = None
    self.signal_data_updated.emit()


def _fake_github_releases(self: GitHubAssetDownloader, raise_errors: bool = False) -> list[GitHubRelease]:
    del self, raise_errors
    tag = "99.0.0"
    asset_extension_by_system = {
        "Darwin": "dmg",
        "Linux": "AppImage",
        "Windows": "exe",
    }
    asset_architecture = (
        "arm64" if platform.system() == "Darwin" and "arm" in platform.machine().lower() else "x86_64"
    )
    asset_extension = asset_extension_by_system.get(platform.system(), "AppImage")
    asset_name = f"bitcoin-safe-{tag}-{asset_architecture}.{asset_extension}"
    return [
        GitHubRelease(
            tag=tag,
            prerelease=False,
            assets=[
                Asset(
                    tag=tag,
                    url=f"https://example.com/{asset_name}",
                    name=asset_name,
                )
            ],
        )
    ]


def _fake_latest_github_release(self: GitHubAssetDownloader, raise_errors: bool = False) -> GitHubRelease:
    return _fake_github_releases(self, raise_errors)[0]


@pytest.fixture(autouse=True)
def disable_startup_network_fetches(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep GUI tests deterministic by disabling live startup HTTP fetches."""

    monkeypatch.setattr("bitcoin_safe.fx.FX.update", _disable_fx_update)
    monkeypatch.setattr(
        "bitcoin_safe.mempool_manager.MempoolManager.set_data_from_mempoolspace",
        _disable_mempool_fetch,
    )
    current_test = os.environ.get("PYTEST_CURRENT_TEST", "")
    if "tests/gui/qt/test_update_notification_bar.py" not in current_test:
        monkeypatch.setattr(
            "bitcoin_safe.signature_manager.GitHubAssetDownloader.get_releases",
            _fake_github_releases,
        )
        monkeypatch.setattr(
            "bitcoin_safe.signature_manager.GitHubAssetDownloader.get_latest_release",
            _fake_latest_github_release,
        )


@pytest.fixture(autouse=True)
def mock__ask_if_full_scan(monkeypatch):
    """
    GUI tests that create new wallets ask whether the wallet was used before.
    Force the dialog to return False so tests consistently choose the "quick scan"/new wallet path.
    """

    # Patch the bound method on MainWindow so calls bypass the UI prompt
    monkeypatch.setattr("bitcoin_safe.gui.qt.main.MainWindow._ask_if_full_scan", lambda self: True)
    yield


@pytest.fixture(autouse=True)
def disable_camera_permission_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    """Avoid invoking macOS TCC camera permission subprocesses in headless GUI tests."""
    from bitcoin_qr_tools.gui.camera_permission import (
        CameraPermissionProbeResult,
        CameraPermissionStatus,
    )

    authorized = CameraPermissionProbeResult(
        status_before=CameraPermissionStatus.AUTHORIZED,
        status_after=CameraPermissionStatus.AUTHORIZED,
    )
    monkeypatch.setattr(
        "bitcoin_qr_tools.gui.camera_permission.probe_camera_permission",
        lambda request_access=False: authorized,
    )


_GLOBAL_PALETTE_GUI_TEST_MODULES = {
    "test_button_edit.py",
    "test_card_base.py",
    "test_icon_label.py",
    "test_network_map_widget.py",
    "test_keystore_ui.py",
    "test_my_treeview.py",
    "test_notification_bar.py",
    "test_theme_change_guard.py",
    "test_theme_switching.py",
    "test_tx_signing_steps_theme.py",
}


@pytest.fixture(autouse=True)
def suspend_wallet_balance_queries_for_global_palette_tests(request, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep global palette GUI tests from triggering backend balance queries in stale widgets."""
    if request.node.fspath.basename not in _GLOBAL_PALETTE_GUI_TEST_MODULES:
        return
    monkeypatch.setattr(Wallet, "get_balance", lambda self: Balance())
