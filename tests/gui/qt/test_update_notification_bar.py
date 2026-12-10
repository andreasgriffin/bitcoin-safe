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

import logging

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
    from bitcoin_safe.install_method import Installation, InstallMethod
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
    assert bar.installation == Installation(InstallMethod.homebrew, "launcher marker")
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
    assert bar.optionalButton.text() == "Update via package manager"
    assert bar.other_button.text() == "Other method"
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
