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

import bdkpython as bdk
import pytest
from PyQt6.QtCore import QEvent, QLocale, QSize, Qt
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QApplication, QLabel
from pytestqt.qtbot import QtBot

from bitcoin_safe.app_metadata import APP_METADATA
from bitcoin_safe.gui.qt.notification_bar import NotificationBar
from bitcoin_safe.gui.qt.notification_bar_regtest import NotificationBarRegtest
from bitcoin_safe.gui.qt.sync_tab import BackupNsecNotificationBar
from bitcoin_safe.gui.qt.util import adjust_brightness
from bitcoin_safe.gui.qt.warning_bars import ColdcardSeedWarningBar
from bitcoin_safe.signals import SignalsMin


@pytest.mark.parametrize("os_platform", ["darwin", "linux", "win32"])
def test_background_button_style(qtbot: QtBot, monkeypatch, os_platform: str) -> None:
    monkeypatch.setattr("bitcoin_safe.gui.qt.notification_bar.os_platform", os_platform)
    clicked: list[bool] = []
    bar = NotificationBar("Status", "Action", lambda: clicked.append(True))
    qtbot.addWidget(bar)
    bar.set_background_color(QColor("lightblue"))
    bar.show()
    qtbot.waitExposed(bar)

    assert "background-color: #add8e6;" in bar.styleSheet()
    if os_platform == "darwin":
        assert not bar.optionalButton.styleSheet()
        assert not bar.optionalButton.testAttribute(Qt.WidgetAttribute.WA_StyledBackground)
    else:
        assert "background-color: #add8e6;" in bar.optionalButton.styleSheet()
        assert bar.optionalButton.testAttribute(Qt.WidgetAttribute.WA_StyledBackground)
    qtbot.mouseClick(bar.optionalButton, Qt.MouseButton.LeftButton)
    assert clicked == [True]


@pytest.mark.parametrize("os_platform", ["darwin", "linux", "win32"])
def test_additional_notification_button_styles(qtbot: QtBot, monkeypatch, os_platform: str) -> None:
    monkeypatch.setattr("bitcoin_safe.gui.qt.notification_bar.os_platform", os_platform)
    network_bar = NotificationBarRegtest(lambda: None, bdk.Network.SIGNET, SignalsMin())
    sync_bar = BackupNsecNotificationBar()
    qtbot.addWidget(network_bar)
    qtbot.addWidget(sync_bar)

    for bar, button in ((network_bar, network_bar.faucet_button), (sync_bar, sync_bar.import_button)):
        bar.set_background_base_color(QColor("lightblue"))
        QApplication.sendEvent(bar, QEvent(QEvent.Type.ApplicationPaletteChange))
        if os_platform == "darwin":
            assert not button.styleSheet()
            assert not button.testAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        else:
            assert bar.color is not None
            assert f"background-color: {bar.color.name()};" in button.styleSheet()
            assert button.testAttribute(Qt.WidgetAttribute.WA_StyledBackground)

    assert network_bar.faucet_button.text() == "Get signet coins"
    assert not network_bar.faucet_button.isHidden()


def test_notification_bar_reapplies_base_background_on_palette_change(qtbot: QtBot) -> None:
    app = QApplication.instance()
    assert app is not None
    original_palette = QPalette(app.palette())

    bar = NotificationBar("Status")
    extra_label = QLabel("extra")
    bar.add_styled_widget(extra_label)
    qtbot.addWidget(bar)
    bar.show()
    qtbot.waitExposed(bar)

    base_color = QColor("#FFDF00")

    def apply_palette(window: str, text: str) -> str:
        palette = QPalette(original_palette)
        palette.setColor(QPalette.ColorRole.Window, QColor(window))
        palette.setColor(QPalette.ColorRole.WindowText, QColor(text))
        app.setPalette(palette)
        bar.set_background_base_color(base_color)
        QApplication.sendEvent(bar, QEvent(QEvent.Type.ApplicationPaletteChange))
        qtbot.wait(10)
        assert bar.color is not None
        assert f"background-color: {bar.color.name()};" in extra_label.styleSheet()
        return bar.color.name()

    try:
        light_name = apply_palette("#ffffff", "#101010")
        dark_name = apply_palette("#101010", "#f5f5f5")
    finally:
        app.setPalette(original_palette)
        QApplication.sendEvent(bar, QEvent(QEvent.Type.ApplicationPaletteChange))

    assert light_name == base_color.name()
    assert dark_name == adjust_brightness(base_color, -0.4).name()


@pytest.mark.parametrize("close_button", [False, True], ids=["optional", "close"])
def test_button_icon_follows_theme_when_hidden_and_visible(qtbot: QtBot, close_button: bool) -> None:
    app = QApplication.instance()
    assert app is not None
    original_palette = QPalette(app.palette())
    bar = NotificationBar("Plugin updates are available.", "Show Plugin updates")
    bar.set_background_base_color(QColor("lightblue"))
    bar.set_optional_button_icon("bi--arrow-clockwise-padded.svg")
    qtbot.addWidget(bar)

    def icon_brightness(window: str, text: str) -> float:
        palette = QPalette(original_palette)
        palette.setColor(QPalette.ColorRole.Window, QColor(window))
        for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
            palette.setColor(role, QColor(text))
        app.setPalette(palette)
        qtbot.wait(10)
        button = bar.closeButton if close_button else bar.optionalButton
        image = button.icon().pixmap(QSize(24, 24)).toImage()
        colors = [
            image.pixelColor(x, y)
            for x in range(image.width())
            for y in range(image.height())
            if image.pixelColor(x, y).alpha() > 128
        ]
        assert colors
        return sum(color.lightness() for color in colors) / len(colors)

    try:
        assert icon_brightness("#101010", "#f5f5f5") > 200
        bar.show()
        qtbot.waitExposed(bar)
        assert icon_brightness("#ffffff", "#101010") < 50
        assert icon_brightness("#101010", "#f5f5f5") > 200
    finally:
        app.setPalette(original_palette)


def test_regtest_notification_bar_reacts_to_application_palette_change(qtbot: QtBot) -> None:
    app = QApplication.instance()
    assert app is not None
    original_palette = QPalette(app.palette())

    bar = NotificationBarRegtest(
        callback_open_network_setting=lambda: None,
        network=bdk.Network.REGTEST,
        signals_min=SignalsMin(),
    )
    qtbot.addWidget(bar)
    bar.show()
    qtbot.waitExposed(bar)

    def apply_palette(window: str, text: str) -> str:
        palette = QPalette(original_palette)
        palette.setColor(QPalette.ColorRole.Window, QColor(window))
        palette.setColor(QPalette.ColorRole.WindowText, QColor(text))
        app.setPalette(palette)
        qtbot.wait(10)
        assert bar.color is not None
        return bar.color.name()

    try:
        light_name = apply_palette("#ffffff", "#101010")
        dark_name = apply_palette("#101010", "#f5f5f5")
    finally:
        app.setPalette(original_palette)

    assert light_name == QColor("lightblue").name()
    assert dark_name == adjust_brightness(QColor("lightblue"), -0.4).name()


def test_notification_bar_ignores_style_change_event(qtbot: QtBot, monkeypatch) -> None:
    bar = NotificationBar("Status")
    qtbot.addWidget(bar)

    calls = 0

    def track_refresh() -> None:
        nonlocal calls
        calls += 1

    monkeypatch.setattr(bar, "_refresh_theme_background", track_refresh)

    bar.changeEvent(QEvent(QEvent.Type.StyleChange))

    assert calls == 0


def test_coldcard_seed_warning_opens_learn_more_page(qtbot: QtBot, monkeypatch) -> None:
    opened_urls: list[str] = []
    monkeypatch.setattr("bitcoin_safe.gui.qt.warning_bars.webopen", opened_urls.append)

    bar = ColdcardSeedWarningBar(signals_min=SignalsMin())
    qtbot.addWidget(bar)

    previous_locale = QLocale()
    try:
        QLocale.setDefault(QLocale("en_US"))
        bar.optionalButton.click()
        QLocale.setDefault(QLocale("de_DE"))
        bar.optionalButton.click()
    finally:
        QLocale.setDefault(previous_locale)

    assert opened_urls == [
        f"{APP_METADATA.homepage}/en/news/coldcard-insecure-seed/",
        f"{APP_METADATA.homepage}/de/news/coldcard-insecure-seed/",
    ]
    assert "Urgent security warning" in bar.icon_label.textLabel.text()
    assert "All Coldcard device models" in bar.icon_label.textLabel.text()
