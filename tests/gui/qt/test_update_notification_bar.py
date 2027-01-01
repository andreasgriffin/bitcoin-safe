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

import logging
from pathlib import Path

import pytest

from bitcoin_safe.constants import APP_NAME
from bitcoin_safe.gui.qt.update_notification_bar import UpdateNotificationBar
from bitcoin_safe.signature_manager import Asset, GitHubAssetDownloader, GitHubRelease


class _MockResponse:
    def __init__(self, json_payload: list[dict], status_code: int = 200) -> None:
        self.status_code = status_code
        self._json_payload = json_payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP error: {self.status_code}")

    def json(self) -> list[dict]:
        return self._json_payload


def _release(tag: str, prerelease: bool) -> GitHubRelease:
    return GitHubRelease(
        tag=tag,
        prerelease=prerelease,
        assets=[
            Asset(
                tag=tag,
                url=f"https://example.com/{tag}",
                name=f"bitcoin-safe-{tag}-x86_64.AppImage",
            )
        ],
    )


def test_select_newest_eligible_release_ignores_prerelease_for_stable_versions() -> None:
    release = UpdateNotificationBar.select_newest_eligible_release(
        releases=[_release("1.1.0rc1", prerelease=True), _release("1.0.1", prerelease=False)],
        current_version="1.0.0",
        show_prerelease_updates=False,
    )

    assert release
    assert release.tag == "1.0.1"


def test_select_newest_eligible_release_can_include_prerelease_for_stable_versions() -> None:
    release = UpdateNotificationBar.select_newest_eligible_release(
        releases=[_release("1.1.0rc1", prerelease=True), _release("1.0.1", prerelease=False)],
        current_version="1.0.0",
        show_prerelease_updates=True,
    )

    assert release
    assert release.tag == "1.1.0rc1"


def test_select_newest_eligible_release_includes_prerelease_for_dev_versions() -> None:
    release = UpdateNotificationBar.select_newest_eligible_release(
        releases=[_release("1.0.0rc1", prerelease=True)],
        current_version="1.0.0.dev1",
        show_prerelease_updates=False,
    )

    assert release
    assert release.tag == "1.0.0rc1"


def test_select_newest_eligible_release_treats_final_release_as_newer_than_rc() -> None:
    release = UpdateNotificationBar.select_newest_eligible_release(
        releases=[_release("1.0.0", prerelease=False), _release("1.0.0rc2", prerelease=True)],
        current_version="1.0.0rc1",
        show_prerelease_updates=False,
    )

    assert release
    assert release.tag == "1.0.0"


def test_select_newest_eligible_release_returns_none_without_eligible_update() -> None:
    release = UpdateNotificationBar.select_newest_eligible_release(
        releases=[_release("1.1.0rc1", prerelease=True), _release("1.0.0", prerelease=False)],
        current_version="1.0.0",
        show_prerelease_updates=False,
    )

    assert release is None


def test_get_releases_ignores_drafts(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_get(url: str, timeout: int, proxies: dict | None, **kwargs: object) -> _MockResponse:
        del url, timeout, proxies
        return _MockResponse(
            [
                {
                    "tag_name": "1.0.1",
                    "prerelease": False,
                    "draft": False,
                    "assets": [{"name": "bitcoin-safe-1.0.1-x86_64.AppImage", "browser_download_url": "ok"}],
                },
                {
                    "tag_name": "1.1.0rc1",
                    "prerelease": True,
                    "draft": True,
                    "assets": [
                        {"name": "bitcoin-safe-1.1.0rc1-x86_64.AppImage", "browser_download_url": "skip"}
                    ],
                },
            ]
        )

    monkeypatch.setattr("bitcoin_safe.signature_manager.requests.get", fake_get)

    releases = GitHubAssetDownloader("andreasgriffin/bitcoin-safe", proxies=None).get_releases()

    assert [release.tag for release in releases] == ["1.0.1"]


def test_managed_check_uses_release_even_without_assets(
    qtbot, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from bitcoin_safe.gui.qt.update_notification_bar import CheckState
    from bitcoin_safe.install_method import HOMEBREW_STABLE, Installation, InstallMethod
    from bitcoin_safe.signals import SignalsMin
    from bitcoin_safe.update_applier import UpdateApplier

    class FakeLoop:
        def run_task(self, coroutine, on_success, on_error, **kwargs):
            coroutine.close()
            on_success([GitHubRelease(tag="99.0.0", prerelease=False, assets=[])])

    applier = UpdateApplier(system="Darwin", env={"BITCOIN_SAFE_INSTALL_METHOD": "homebrew"})
    monkeypatch.setattr("bitcoin_safe.gui.qt.update_notification_bar.UpdateApplier", lambda: applier)
    with caplog.at_level(logging.DEBUG):
        bar = UpdateNotificationBar(SignalsMin(), FakeLoop(), proxies=None)
    qtbot.addWidget(bar)
    bar.check()
    assert "Installation method: homebrew" in caplog.text
    assert bar.installation == Installation(InstallMethod.homebrew, "launcher marker", HOMEBREW_STABLE)
    assert bar.check_state == CheckState.checked
    assert bar.upstream_version == "99.0.0"
    assert not bar.assets
    assert bar.download_container_layout.count() == 0
    assert "release is available" in bar.icon_label.textLabel.text()
    assert bar.optionalButton.text() == "Update instructions"
    assert bar.other_button.isHidden()


def test_managed_failed_check_still_offers_instructions(qtbot, monkeypatch: pytest.MonkeyPatch) -> None:
    from bitcoin_safe.gui.qt.update_notification_bar import CheckState
    from bitcoin_safe.signals import SignalsMin
    from bitcoin_safe.update_applier import UpdateApplier

    class FakeLoop:
        def run_task(self, coroutine, on_success, on_error, **kwargs):
            coroutine.close()
            on_error(None)

    applier = UpdateApplier(system="Darwin", env={"BITCOIN_SAFE_INSTALL_METHOD": "homebrew"})
    monkeypatch.setattr("bitcoin_safe.gui.qt.update_notification_bar.UpdateApplier", lambda: applier)
    bar = UpdateNotificationBar(SignalsMin(), FakeLoop(), proxies=None)
    qtbot.addWidget(bar)
    bar.check_and_make_visible()
    assert bar.check_state == CheckState.error
    assert not bar.optionalButton.isHidden()
    assert "update check failed" in bar.icon_label.textLabel.text().lower()
    assert "package manager" in bar.icon_label.textLabel.text().lower()


@pytest.mark.parametrize("method", ["flatpak", "deb"])
@pytest.mark.parametrize("dispatched", [True, False])
def test_software_center_buttons(
    qtbot, monkeypatch: pytest.MonkeyPatch, method: str, dispatched: bool
) -> None:
    from bitcoin_safe.install_method import Installation, InstallMethod
    from bitcoin_safe.signals import SignalsMin
    from bitcoin_safe.update_applier import UpdateApplier

    called = []
    applier = UpdateApplier(system="Linux", env={})
    applier.installation = Installation(InstallMethod(method), "test")
    monkeypatch.setattr("bitcoin_safe.gui.qt.update_notification_bar.UpdateApplier", lambda: applier)
    monkeypatch.setattr(
        "bitcoin_safe.gui.qt.update_notification_bar.open_software_center",
        lambda: called.append("dispatch") or dispatched,
    )

    class FakeDialog:
        def __init__(self, *args):
            pass

        def exec(self):
            called.append("instructions")

    monkeypatch.setattr("bitcoin_safe.gui.qt.update_notification_bar.PackageUpdateDialog", FakeDialog)
    bar = UpdateNotificationBar(SignalsMin(), None, proxies=None)
    qtbot.addWidget(bar)
    bar.upstream_version = "99.0.0"
    bar.refresh()
    bar.show()
    assert bar.icon_label.textLabel.text() == f"A new {APP_NAME} release is available (99.0.0)."
    assert bar.optionalButton.text() == "Open software center"
    assert bar.other_button.text() == "Update instructions"
    assert not bar.other_button.isHidden()
    bar.optionalButton.click()
    assert called == (["dispatch"] if dispatched else ["dispatch", "instructions"])
    called.clear()
    bar.other_button.click()
    assert called == ["instructions"]


@pytest.mark.parametrize("method", ["homebrew", "winget", "scoop", "chocolatey"])
def test_managers_without_software_center_open_instructions(
    qtbot, monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    from bitcoin_safe.install_method import Installation, InstallMethod
    from bitcoin_safe.signals import SignalsMin
    from bitcoin_safe.update_applier import UpdateApplier

    called = []
    applier = UpdateApplier(system="Linux", env={})
    applier.installation = Installation(InstallMethod(method), "test")
    monkeypatch.setattr("bitcoin_safe.gui.qt.update_notification_bar.UpdateApplier", lambda: applier)
    monkeypatch.setattr(
        "bitcoin_safe.gui.qt.update_notification_bar.open_software_center", lambda: called.append("dispatch")
    )

    class FakeDialog:
        def __init__(self, *args):
            pass

        def exec(self):
            called.append("instructions")

    monkeypatch.setattr("bitcoin_safe.gui.qt.update_notification_bar.PackageUpdateDialog", FakeDialog)
    bar = UpdateNotificationBar(SignalsMin(), None, proxies=None)
    qtbot.addWidget(bar)
    assert bar.optionalButton.text() == "Update instructions"
    assert bar.other_button.isHidden()
    bar.optionalButton.click()
    assert called == ["instructions"]


@pytest.mark.parametrize(
    ("method", "expected_command"),
    [
        ("homebrew", "brew upgrade andreasgriffin/bitcoin-safe/bitcoin-safe"),
        ("flatpak", "flatpak update org.bitcoin_safe.BitcoinSafe"),
        ("deb", "sudo apt install --only-upgrade bitcoin-safe"),
        ("winget", "winget upgrade --id org.bitcoin_safe.BitcoinSafe"),
        ("scoop", "scoop update bitcoin-safe"),
        ("chocolatey", "choco upgrade bitcoin-safe"),
    ],
)
def test_managed_instruction_button_shows_command(
    qtbot, monkeypatch: pytest.MonkeyPatch, method: str, expected_command: str
) -> None:
    from PyQt6.QtCore import Qt, QTimer
    from PyQt6.QtWidgets import QApplication, QLabel

    from bitcoin_safe.gui.qt.package_update_dialog import PackageUpdateDialog
    from bitcoin_safe.install_method import Installation, InstallMethod
    from bitcoin_safe.signals import SignalsMin
    from bitcoin_safe.update_applier import UpdateApplier

    applier = UpdateApplier(system="Linux", env={})
    applier.installation = Installation(InstallMethod(method), "test")
    monkeypatch.setattr("bitcoin_safe.gui.qt.update_notification_bar.UpdateApplier", lambda: applier)
    monkeypatch.setattr(
        "bitcoin_safe.gui.qt.package_update_dialog.has_bitcoin_safe_apt_repository", lambda: True
    )
    bar = UpdateNotificationBar(SignalsMin(), None, proxies=None)
    qtbot.addWidget(bar)
    bar.show()
    labels: list[str] = []

    def inspect_dialog() -> None:
        dialog = QApplication.activeModalWidget()
        if isinstance(dialog, PackageUpdateDialog):
            labels.extend(label.text() for label in dialog.findChildren(QLabel))
            dialog.reject()

    QTimer.singleShot(0, inspect_dialog)
    button = bar.other_button if not bar.other_button.isHidden() else bar.optionalButton
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert any(expected_command in label for label in labels)


@pytest.mark.parametrize("method", ["appimage", "mac_dmg", "unknown", "homebrew"])
def test_upstream_release_without_assets_in_about(
    qtbot, monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    from types import SimpleNamespace

    from PyQt6.QtWidgets import QDialog

    from bitcoin_safe.gui.qt.about_tab import AboutTab
    from bitcoin_safe.gui.qt.main import MainWindow
    from bitcoin_safe.install_method import Installation, InstallMethod
    from bitcoin_safe.signals import SignalsMin
    from bitcoin_safe.update_applier import UpdateApplier

    class FakeLoop:
        def run_task(self, coroutine, on_success, on_error, **kwargs):
            coroutine.close()
            on_success([GitHubRelease(tag="99.0.0", prerelease=False, assets=[])])

    applier = UpdateApplier(system="Linux", env={})
    applier.installation = Installation(InstallMethod(method), "test")
    monkeypatch.setattr("bitcoin_safe.gui.qt.update_notification_bar.UpdateApplier", lambda: applier)
    bar = UpdateNotificationBar(SignalsMin(), FakeLoop(), proxies=None)
    qtbot.addWidget(bar)
    bar.check()
    assert bar.is_new_version_available()
    status = MainWindow._get_update_status(SimpleNamespace(update_notification_bar=bar))
    tab = AboutTab(QDialog())
    qtbot.addWidget(tab)
    tab.set_update_status(status)
    if method == "homebrew":
        assert status.has_update
        assert status.manage_updates
        assert tab._update_button.text() == "New release available"
    else:
        assert not status.has_update
        assert status.no_compatible_update
        assert tab._update_button.isHidden()
        assert tab._version_status_label.text() == "(no compatible update)"
        assert bar.icon_label.textLabel.text() == "No compatible update found."


@pytest.mark.parametrize("method", ["appimage", "homebrew", "unknown"])
def test_failed_check_clears_stale_release_and_reports_error(
    qtbot, monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    from bitcoin_safe.gui.qt.update_notification_bar import CheckState
    from bitcoin_safe.install_method import Installation, InstallMethod
    from bitcoin_safe.signals import SignalsMin
    from bitcoin_safe.update_applier import UpdateApplier

    class FakeLoop:
        def run_task(self, coroutine, on_success, on_error, **kwargs):
            coroutine.close()
            on_error(None)

    applier = UpdateApplier(system="Linux", env={})
    applier.installation = Installation(InstallMethod(method), "test")
    monkeypatch.setattr("bitcoin_safe.gui.qt.update_notification_bar.UpdateApplier", lambda: applier)
    bar = UpdateNotificationBar(SignalsMin(), FakeLoop(), proxies=None)
    qtbot.addWidget(bar)
    bar.upstream_version = "99.0.0"
    bar.assets = _release("99.0.0", False).assets
    bar.check_state = CheckState.checked
    bar.refresh()
    with qtbot.waitSignal(bar.signal_check_finished, timeout=1000):
        bar.check()
    assert bar.check_state == CheckState.error
    assert bar.upstream_version is None
    assert not bar.assets
    assert bar.download_container_layout.count() == 0
    assert "Update check failed" in bar.icon_label.textLabel.text()
    assert not bar.optionalButton.isHidden()


@pytest.mark.parametrize(("payload", "latest"), [({}, True), ([], True), ({}, False)])
def test_invalid_release_response_is_error(
    monkeypatch: pytest.MonkeyPatch, payload: object, latest: bool
) -> None:
    class Response:
        def raise_for_status(self) -> None:
            pass

        def json(self) -> object:
            return payload

    monkeypatch.setattr("bitcoin_safe.signature_manager.cached_get", lambda *args, **kwargs: Response())
    downloader = GitHubAssetDownloader("example/repository", proxies=None)
    with pytest.raises(ValueError):
        if latest:
            downloader.get_latest_release(raise_errors=True)
        else:
            downloader.get_releases(raise_errors=True)


@pytest.mark.parametrize(
    ("system", "method", "machine", "filename"),
    [
        ("Darwin", "mac_dmg", "arm64", "bitcoin-safe-99.0.0-x86_64.dmg"),
        ("Linux", "unknown", "aarch64", "bitcoin-safe-99.0.0-x86_64.AppImage"),
    ],
)
def test_incompatible_asset_is_not_offered_as_update(
    qtbot, monkeypatch: pytest.MonkeyPatch, system: str, method: str, machine: str, filename: str
) -> None:
    from types import SimpleNamespace

    from bitcoin_safe.gui.qt.main import MainWindow
    from bitcoin_safe.install_method import Installation, InstallMethod
    from bitcoin_safe.signals import SignalsMin
    from bitcoin_safe.update_applier import UpdateApplier

    class FakeLoop:
        def run_task(self, coroutine, on_success, on_error, **kwargs):
            coroutine.close()
            asset = Asset(tag="99.0.0", name=filename, url="https://example.com/update")
            on_success([GitHubRelease(tag="99.0.0", prerelease=False, assets=[asset])])

    applier = UpdateApplier(system="Linux", env={})
    applier.installation = Installation(InstallMethod(method), "test")
    monkeypatch.setattr("bitcoin_safe.gui.qt.update_notification_bar.UpdateApplier", lambda: applier)
    monkeypatch.setattr("bitcoin_safe.gui.qt.update_notification_bar.platform.system", lambda: system)
    monkeypatch.setattr("bitcoin_safe.gui.qt.update_notification_bar.platform.machine", lambda: machine)
    bar = UpdateNotificationBar(SignalsMin(), FakeLoop(), proxies=None)
    qtbot.addWidget(bar)
    bar.check()
    status = MainWindow._get_update_status(SimpleNamespace(update_notification_bar=bar))
    assert not bar.assets
    assert not status.has_update
    assert status.no_compatible_update


@pytest.mark.parametrize(
    "system,suffix", [("Linux", ".AppImage"), ("Windows", "-setup.exe"), ("Darwin", ".dmg")]
)
@pytest.mark.parametrize(
    ("machine", "asset_arch", "compatible"),
    [
        ("arm64", "aarch64", True),
        ("aarch64", "arm64", True),
        ("aarch64", "x86_64", False),
        ("arm64", "amd64", False),
        ("x86_64", "amd64", True),
        ("AMD64", "x86_64", True),
        ("x86_64", "aarch64", False),
        ("s390x", "x86_64", False),
        ("aarch64", "", True),
    ],
)
def test_update_asset_architecture_filter(
    qtbot,
    monkeypatch: pytest.MonkeyPatch,
    system: str,
    suffix: str,
    machine: str,
    asset_arch: str,
    compatible: bool,
) -> None:
    from bitcoin_safe.install_method import Installation, InstallMethod
    from bitcoin_safe.signals import SignalsMin
    from bitcoin_safe.update_applier import UpdateApplier

    applier = UpdateApplier(system=system, env={})
    applier.installation = Installation(InstallMethod.unknown, "test")
    monkeypatch.setattr("bitcoin_safe.gui.qt.update_notification_bar.UpdateApplier", lambda: applier)
    monkeypatch.setattr("bitcoin_safe.gui.qt.update_notification_bar.platform.system", lambda: system)
    monkeypatch.setattr("bitcoin_safe.gui.qt.update_notification_bar.platform.machine", lambda: machine)
    bar = UpdateNotificationBar(SignalsMin(), None, proxies=None)
    qtbot.addWidget(bar)
    arch_part = f"-{asset_arch}" if asset_arch else ""
    asset = Asset(tag="99.0.0", name=f"bitcoin-safe-99.0.0{arch_part}{suffix}", url="https://example.com")

    assert bool(bar.get_filtered_assets([asset])) == compatible


@pytest.mark.parametrize(
    ("system", "asset_names"),
    [
        ("Linux", ["bitcoin-safe-99.0.0-x86_64.AppImage"]),
        ("Windows", ["bitcoin-safe-99.0.0-x86_64-setup.exe", "bitcoin-safe-99.0.0-x86_64-portable.exe"]),
        ("Darwin", ["bitcoin-safe-99.0.0-x86_64.dmg"]),
    ],
)
def test_unknown_install_offers_compatible_downloads(
    qtbot, monkeypatch: pytest.MonkeyPatch, system, asset_names
):
    from bitcoin_safe.install_method import Installation, InstallMethod
    from bitcoin_safe.signals import SignalsMin
    from bitcoin_safe.update_applier import UpdateApplier

    class FakeLoop:
        def run_task(self, coroutine, on_success, on_error, **kwargs):
            coroutine.close()
            assets = [
                Asset(tag="99.0.0", name=name, url="https://example.com/update") for name in asset_names
            ]
            on_success([GitHubRelease(tag="99.0.0", prerelease=False, assets=assets)])

    applier = UpdateApplier(system=system, env={})
    applier.installation = Installation(InstallMethod.unknown, "test")
    monkeypatch.setattr("bitcoin_safe.gui.qt.update_notification_bar.UpdateApplier", lambda: applier)
    monkeypatch.setattr("bitcoin_safe.gui.qt.update_notification_bar.platform.system", lambda: system)
    monkeypatch.setattr("bitcoin_safe.gui.qt.update_notification_bar.platform.machine", lambda: "x86_64")
    bar = UpdateNotificationBar(SignalsMin(), FakeLoop(), proxies=None)
    qtbot.addWidget(bar)
    bar.check()

    assert [asset.name for asset in bar.assets] == asset_names
    assert bar.is_update_available()
    assert bar.download_container_layout.count() == len(asset_names)


def test_unknown_install_rejects_invalid_signature(qtbot, monkeypatch: pytest.MonkeyPatch, tmp_path):
    from types import SimpleNamespace

    from bitcoin_safe.install_method import Installation, InstallMethod
    from bitcoin_safe.signals import SignalsMin
    from bitcoin_safe.update_applier import UpdateApplier

    applier = UpdateApplier(system="Windows", env={})
    applier.installation = Installation(InstallMethod.unknown, "test")
    monkeypatch.setattr("bitcoin_safe.gui.qt.update_notification_bar.UpdateApplier", lambda: applier)
    monkeypatch.setattr("bitcoin_safe.gui.qt.update_notification_bar.Message", lambda *args, **kwargs: None)
    bar = UpdateNotificationBar(SignalsMin(), None, proxies=None)
    qtbot.addWidget(bar)
    artifact = tmp_path / "update-portable.exe"
    artifact.write_text("download")
    signature = tmp_path / "update-portable.exe.asc"
    signature.touch()
    monkeypatch.setattr(bar.verifyer, "get_signature_from_web", lambda path: signature)
    monkeypatch.setattr(bar.verifyer, "verify_signature", lambda *args, **kwargs: False)
    monkeypatch.setattr(bar, "_ask_and_apply_verified_update", lambda path: pytest.fail("update applied"))

    bar._verify_and_apply_update(SimpleNamespace(filename=artifact))

    assert artifact.read_text() == "download"
    assert signature.exists()


def test_apply_rechecks_installation_after_confirmation(
    qtbot, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from types import SimpleNamespace

    from bitcoin_safe.install_method import Installation, InstallMethod
    from bitcoin_safe.signals import SignalsMin
    from bitcoin_safe.update_applier import UpdateApplier

    current = tmp_path / "current.AppImage"
    current.write_text("current")
    current.chmod(0o755)
    artifact = tmp_path / "update.AppImage"
    artifact.write_text("update")
    signature = tmp_path / "update.AppImage.asc"
    signature.touch()
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    applier = UpdateApplier(system="Linux", current_binary=current, env={"APPIMAGE": str(current)})
    monkeypatch.setattr("bitcoin_safe.gui.qt.update_notification_bar.UpdateApplier", lambda: applier)
    warnings: list[str] = []
    monkeypatch.setattr(
        "bitcoin_safe.gui.qt.update_notification_bar.Message",
        lambda message, **kwargs: warnings.append(message),
    )
    bar = UpdateNotificationBar(SignalsMin(), None, proxies=None)
    qtbot.addWidget(bar)
    monkeypatch.setattr(bar.verifyer, "get_signature_from_web", lambda path: signature)
    monkeypatch.setattr(bar.verifyer, "verify_signature", lambda *args, **kwargs: True)
    monkeypatch.setattr(bar, "get_download_folder", lambda: downloads)

    def confirm(**kwargs: object) -> bool:
        applier.installation = Installation(InstallMethod.deb, "changed during confirmation")
        return True

    monkeypatch.setattr("bitcoin_safe.gui.qt.update_notification_bar.question_dialog", confirm)
    bar._verify_and_apply_update(SimpleNamespace(filename=artifact))

    assert current.read_text() == "current"
    assert (downloads / artifact.name).read_text() == "update"
    assert len(warnings) == 1
    assert "Could not install" in warnings[0]
