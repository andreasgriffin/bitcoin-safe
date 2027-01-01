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

import inspect
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from bitcoin_safe_lib.gui.qt.satoshis import format_number
from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QImage, QPalette
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QWidget
from pytestqt.qtbot import QtBot

from bitcoin_safe.gui.qt.language_chooser import FLAGS, LanguageComboBox
from bitcoin_safe.gui.qt.ui_tx.columns import SourceToggleButton
from bitcoin_safe.pythonbdk_types import Balance
from bitcoin_safe.signals import UpdateFilter, UpdateFilterReason
from bitcoin_safe.theme import ThemeMode, apply_theme_mode, create_dark_palette, create_light_palette
from bitcoin_safe.wallet import Wallet

from ...helpers import TestConfig
from .helpers import Shutter, main_window_context


def _images_differ(left: QImage, right: QImage) -> bool:
    if left.size() != right.size():
        return True

    for y in range(left.height()):
        for x in range(left.width()):
            if left.pixel(x, y) != right.pixel(x, y):
                return True
    return False


def _stub_wallet_balance_queries(monkeypatch) -> None:
    """Keep palette-switch tests focused on UI refresh instead of backend balance calls."""
    monkeypatch.setattr(Wallet, "get_balance", lambda self: Balance())


def test_amount_reformatted_during_native_theme_switch(qapp: QApplication) -> None:
    original = qapp.palette()
    hints = qapp.styleHints()
    assert hints is not None

    def amount() -> str:
        return format_number(1516185, color_formatting="rich")

    try:
        apply_theme_mode(qapp, ThemeMode.LIGHT)
        light = amount()
        # Native controls can redraw before the new application palette is installed.
        with (
            patch("bitcoin_safe.theme.sys", platform="win32"),
            patch.object(hints, "setColorScheme", side_effect=lambda scheme: amount()) as switch,
        ):
            apply_theme_mode(qapp, ThemeMode.DARK)
            switch.assert_called_once_with(Qt.ColorScheme.Dark)
        assert amount() != light
    finally:
        apply_theme_mode(qapp, ThemeMode.SYSTEM)
        qapp.setPalette(original)


def test_language_flag_text_follows_palette(
    qapp: QApplication, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Simulate a system that displays country letters instead of a color emoji.
    monkeypatch.setitem(FLAGS, "en_US", "US")
    original = qapp.palette()
    combo = LanguageComboBox({"en_US": "American English"})
    qtbot.addWidget(combo)
    combo.show()
    try:
        for palette in (create_dark_palette(original), create_light_palette(original)):
            qapp.setPalette(palette)
            expected = palette.color(QPalette.ColorRole.WindowText).rgba()
            qapp.processEvents()
            image = combo.itemIcon(0).pixmap(32, 32).toImage()
            assert any(
                image.pixel(x, y) == expected for x in range(image.width()) for y in range(image.height())
            )
    finally:
        qapp.setPalette(original)


@pytest.mark.parametrize("expanded", [False, True])
def test_send_source_button_rethemes(qapp: QApplication, qtbot: QtBot, expanded: bool) -> None:
    button = SourceToggleButton()
    qtbot.addWidget(button)
    button.setChecked(expanded)
    button.show()

    def check_palette(palette: QPalette) -> None:
        qapp.setPalette(palette)
        expected = palette.color(QPalette.ColorRole.WindowText).rgba()

        def icon_has_expected_color() -> bool:
            image = button.icon().pixmap(24, 24).toImage()
            return any(
                image.pixel(x, y) == expected for y in range(image.height()) for x in range(image.width())
            )

        qtbot.waitUntil(icon_has_expected_color)

    original_palette = qapp.palette()
    try:
        # Exercise icon refresh independently of native color scheme transitions.
        check_palette(create_light_palette(original_palette))
        check_palette(create_dark_palette(original_palette))
    finally:
        qapp.setPalette(original_palette)


@pytest.mark.parametrize("theme_mode", [ThemeMode.LIGHT, ThemeMode.DARK], ids=["light", "dark"])
def test_full_window_theme_screenshots(
    qapp: QApplication,
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    mytest_start_time: datetime,
    test_config_main_chain: TestConfig,
    tmp_path: Path,
    theme_mode: ThemeMode,
) -> None:
    """Capture the normal application appearance, not an in-place palette change."""
    # Config paths are class attributes; instance attributes are serialized by UserConfig.dump().
    monkeypatch.setattr(TestConfig, "config_dir", tmp_path)
    monkeypatch.setattr(TestConfig, "config_file", tmp_path / "config.conf")
    monkeypatch.setattr(TestConfig, "window_properties_config_file", tmp_path / "window.conf")
    test_config_main_chain.theme_mode = theme_mode
    is_dark = theme_mode == ThemeMode.DARK
    mode_name = theme_mode.name.lower()
    directory = Shutter.directory(
        f"{mytest_start_time.timestamp()}_test_full_window_theme_screenshots_{mode_name}"
    )
    style_name = qapp.style().objectName()

    def capture(widget: QWidget, filename: str) -> None:
        QTest.qWaitForWindowExposed(widget, timeout=10000)  # type: ignore[arg-type]
        qtbot.wait(200)
        assert widget.isVisible()
        for role in (QPalette.ColorRole.Window, QPalette.ColorRole.Base):
            color = widget.palette().color(role)
            assert (color.lightness() < 128) == is_dark, (filename, mode_name, role, color.name())
        screenshot = widget.grab()
        assert not screenshot.isNull()
        assert screenshot.save(str(directory / filename))

    try:
        # The application entry point applies the saved mode before constructing MainWindow.
        apply_theme_mode(qapp, theme_mode)
        with main_window_context(test_config=test_config_main_chain) as main_window:
            main_window.resize(1200, 800)
            wallet_path = tmp_path / "bacon.wallet"
            shutil.copy(Path("tests") / "data" / wallet_path.name, wallet_path)
            qt_wallet = main_window.open_wallet(str(wallet_path))
            assert qt_wallet is not None
            qt_wallet.hist_node.select()

            assert qapp.style().objectName() == style_name
            if sys.platform in ("win32", "darwin"):
                expected_scheme = Qt.ColorScheme.Dark if is_dark else Qt.ColorScheme.Light
                qtbot.waitUntil(lambda: qapp.styleHints().colorScheme() == expected_scheme, timeout=5000)

            capture(main_window, "MainWindow.png")

            main_window.open_settings_ui()
            try:
                theme_combo = main_window.settings.langauge_ui.theme_combo
                assert theme_combo is not None
                assert theme_combo.currentData() == theme_mode
                capture(main_window.settings, "Settings-General.png")

                main_window.open_network_settings()
                capture(main_window.settings, "Settings-Network.png")
            finally:
                main_window.settings.close()
        assert test_config_main_chain.config_file.is_file()
    finally:
        apply_theme_mode(qapp, ThemeMode.SYSTEM)
        qtbot.wait(10)


def test_wallet_details_screen_rethemes_keystore_card_on_palette_change(
    qapp: QApplication,
    qtbot: QtBot,
    monkeypatch,
    mytest_start_time: datetime,
    test_config_main_chain: TestConfig,
    wallet_file: str = "bacon.wallet",
) -> None:
    frame = inspect.currentframe()
    assert frame
    shutter = Shutter(qtbot, name=f"{mytest_start_time.timestamp()}_{inspect.getframeinfo(frame).function}")

    shutter.create_symlink(test_config=test_config_main_chain)
    original_palette = QPalette(qapp.palette())
    _stub_wallet_balance_queries(monkeypatch)

    with main_window_context(test_config=test_config_main_chain) as main_window:
        QTest.qWaitForWindowExposed(main_window, timeout=10000)  # type: ignore[arg-type]

        temp_wallet = Path(tempfile.mkdtemp()) / wallet_file
        shutil.copy(str(Path("tests") / "data" / wallet_file), str(temp_wallet))

        qt_wallet = main_window.open_wallet(str(temp_wallet))
        assert qt_wallet is not None
        qt_wallet.settings_node.select()
        qtbot.wait(50)

        views = (
            qt_wallet.address_list,
            qt_wallet.address_list_with_toolbar,
            qt_wallet.history_list,
            qt_wallet.history_list_with_toolbar,
        )

        key_store_ui = next(iter(qt_wallet.wallet_descriptor_ui.keystore_uis.getAllTabData().values()))

        try:
            apply_theme_mode(qapp, ThemeMode.LIGHT)
            qtbot.wait(50)
            light_path = shutter.save_screenshot(main_window, qtbot, shutter.name)
            light_image = QImage(str(light_path))
            light_background = key_store_ui.background_color.name()

            apply_theme_mode(qapp, ThemeMode.DARK)
            qtbot.waitUntil(
                lambda: key_store_ui.background_color.name() != light_background,
                timeout=5000,
            )
            dark_background = key_store_ui.background_color.name()
            dark_path = shutter.save_screenshot(main_window, qtbot, shutter.name)
            dark_image = QImage(str(dark_path))
        finally:
            apply_theme_mode(qapp, ThemeMode.SYSTEM)
            qtbot.wait(10)

        assert _images_differ(light_image, dark_image)
        assert dark_background != light_background

    # The retained views must no longer depend on a retired wallet, even if
    # Qt delivers another palette-change event before they are collected.
    assert not qt_wallet.address_list.wallets
    assert not qt_wallet.history_list.wallets

    balance_query = Mock(return_value=Balance())
    monkeypatch.setattr(qt_wallet.wallet, "get_balance", balance_query)
    for view in views:
        view.setPalette(create_dark_palette(original_palette))
        QApplication.sendEvent(view, QEvent(QEvent.Type.PaletteChange))
    # Exercise the exact refresh that previously called BDK, regardless of
    # whether Qt coalesced or suppressed a palette event on a hidden widget.
    qt_wallet.address_list_with_toolbar.updateUi()
    balance_query.assert_not_called()


def test_wallet_tabs_retheme_on_palette_change(
    qapp: QApplication,
    qtbot: QtBot,
    monkeypatch,
    mytest_start_time: datetime,
    test_config_main_chain: TestConfig,
    wallet_file: str = "bacon.wallet",
) -> None:
    frame = inspect.currentframe()
    assert frame
    shutter = Shutter(qtbot, name=f"{mytest_start_time.timestamp()}_{inspect.getframeinfo(frame).function}")

    shutter.create_symlink(test_config=test_config_main_chain)
    _stub_wallet_balance_queries(monkeypatch)

    with main_window_context(test_config=test_config_main_chain) as main_window:
        QTest.qWaitForWindowExposed(main_window, timeout=10000)  # type: ignore[arg-type]

        temp_wallet = Path(tempfile.mkdtemp()) / wallet_file
        shutil.copy(str(Path("tests") / "data" / wallet_file), str(temp_wallet))

        qt_wallet = main_window.open_wallet(str(temp_wallet))
        assert qt_wallet is not None
        qtbot.wait(50)

        def current_recipient_widget():
            return qt_wallet.uitx_creator.column_recipients.recipients.get_recipient_group_boxes()[
                0
            ].recipient_widget

        sync_button = qt_wallet.history_list_with_toolbar.sync_button
        descriptor = qt_wallet.wallet_descriptor_ui.edit_descriptor
        descriptor_edit = descriptor.edit.input_field

        def toolbar_icons() -> dict[str, QImage]:
            return {
                name: button.icon().pixmap(24, 24).toImage()
                for name, button in (
                    ("History sync", sync_button),
                    ("Create new address", qt_wallet.address_list_with_toolbar.button_create_address),
                    ("Close update notification", main_window.update_notification_bar.closeButton),
                    ("Import", descriptor.import_button),
                    ("Export", descriptor.export_button),
                    ("Recovery Sheet", descriptor.pdf_button),
                    ("Register", descriptor.register_button),
                )
            }

        tab_nodes = {
            "history": qt_wallet.hist_node,
            "addresses": qt_wallet.address_node,
            "send": qt_wallet.send_node,
            "details": qt_wallet.settings_node,
        }
        if plugins_node := qt_wallet.get_plugins_node():
            tab_nodes["plugins"] = plugins_node

        try:
            apply_theme_mode(qapp, ThemeMode.LIGHT)
            qtbot.wait(50)

            light_images: dict[str, QImage] = {}
            sync_button.enable_button()
            light_icons = toolbar_icons()
            light_total = qt_wallet.balance_label.text()
            light_categories = {
                group.category: group.balance.text() for group in qt_wallet.quick_receive.group_boxes
            }
            light_descriptor_base = descriptor_edit.palette().color(QPalette.ColorRole.Base).name()
            qt_wallet.send_node.select()
            qtbot.wait(50)
            light_recipient_widget = current_recipient_widget()
            light_label_base = (
                light_recipient_widget.label_line_edit.label_edit.palette()
                .color(QPalette.ColorRole.Base)
                .name()
            )
            light_category_base = (
                light_recipient_widget.label_line_edit.category_edit.palette()
                .color(QPalette.ColorRole.Base)
                .name()
            )
            light_fiat_base = (
                light_recipient_widget.fiat_spin_box.palette().color(QPalette.ColorRole.Base).name()
            )

            for name, node in tab_nodes.items():
                node.select()
                qtbot.wait(50)
                light_path = shutter.save_screenshot(main_window, qtbot, shutter.name)
                light_images[name] = QImage(str(light_path))

            main_window.open_network_settings()
            QTest.qWaitForWindowExposed(main_window.settings, timeout=10000)  # type: ignore[arg-type]
            qtbot.wait(50)
            light_settings_path = shutter.save_screenshot(main_window.settings, qtbot, shutter.name)
            light_settings_image = QImage(str(light_settings_path))
            sync_button.start_spin()

            apply_theme_mode(qapp, ThemeMode.DARK)
            qtbot.waitUntil(
                lambda: (
                    descriptor_edit.palette().color(QPalette.ColorRole.Base).name() != light_descriptor_base
                ),
                timeout=5000,
            )
            qt_wallet.send_node.select()
            qtbot.wait(50)
            qtbot.waitUntil(
                lambda: (
                    current_recipient_widget()
                    .label_line_edit.label_edit.palette()
                    .color(QPalette.ColorRole.Base)
                    .name()
                    != light_label_base
                ),
                timeout=5000,
            )

            dark_images: dict[str, QImage] = {}
            for name, node in tab_nodes.items():
                node.select()
                qtbot.wait(50)
                dark_path = shutter.save_screenshot(main_window, qtbot, shutter.name)
                dark_images[name] = QImage(str(dark_path))

            main_window.open_network_settings()
            qtbot.wait(50)
            dark_settings_path = shutter.save_screenshot(main_window.settings, qtbot, shutter.name)
            dark_settings_image = QImage(str(dark_settings_path))

            sync_button.start_spin()
            sync_button.rotate_svg()
            spinner = sync_button.icon().pixmap(24, 24).toImage()
            assert any(
                spinner.pixelColor(x, y).lightness() > 200
                for x in range(spinner.width())
                for y in range(spinner.height())
            )
            sync_button.enable_button()
            dark_icons = toolbar_icons()
            assert qt_wallet.balance_label.text() != light_total
            for group in qt_wallet.quick_receive.group_boxes:
                assert group.balance.text() != light_categories[group.category]
            dark_descriptor_base = descriptor_edit.palette().color(QPalette.ColorRole.Base).name()
            dark_recipient_widget = current_recipient_widget()
            dark_label_base = (
                dark_recipient_widget.label_line_edit.label_edit.palette()
                .color(QPalette.ColorRole.Base)
                .name()
            )
            dark_category_base = (
                dark_recipient_widget.label_line_edit.category_edit.palette()
                .color(QPalette.ColorRole.Base)
                .name()
            )
            dark_fiat_base = (
                dark_recipient_widget.fiat_spin_box.palette().color(QPalette.ColorRole.Base).name()
            )
        finally:
            main_window.settings.close()
            apply_theme_mode(qapp, ThemeMode.SYSTEM)
            qtbot.wait(10)

        for name in tab_nodes:
            assert _images_differ(light_images[name], dark_images[name]), name

        assert _images_differ(light_settings_image, dark_settings_image)
        for name, icon in light_icons.items():
            assert _images_differ(icon, dark_icons[name]), name
        assert dark_descriptor_base != light_descriptor_base
        assert dark_label_base != light_label_base
        assert dark_category_base != light_category_base
        assert dark_fiat_base != light_fiat_base


def test_welcome_and_wizard_retheme_on_palette_change(
    qapp: QApplication,
    qtbot: QtBot,
    monkeypatch,
    mytest_start_time: datetime,
    test_config: TestConfig,
) -> None:
    frame = inspect.currentframe()
    assert frame
    shutter = Shutter(qtbot, name=f"{mytest_start_time.timestamp()}_{inspect.getframeinfo(frame).function}")

    shutter.create_symlink(test_config=test_config)
    _stub_wallet_balance_queries(monkeypatch)

    with main_window_context(test_config=test_config) as main_window:
        QTest.qWaitForWindowExposed(main_window, timeout=10000)  # type: ignore[arg-type]

        qtbot.waitUntil(
            lambda: bool(main_window.tab_wallets.root.findNodeByWidget(main_window.welcome_screen)),
            timeout=10000,
        )  # type: ignore[arg-type]
        welcome_node = main_window.tab_wallets.root.findNodeByWidget(main_window.welcome_screen)
        assert welcome_node is not None

        try:
            apply_theme_mode(qapp, ThemeMode.LIGHT)
            welcome_node.select()
            qtbot.wait(50)
            welcome_light_path = shutter.save_screenshot(main_window, qtbot, shutter.name)
            welcome_light_image = QImage(str(welcome_light_path))
            welcome_light_background = main_window.welcome_screen.card_connect_devices.background_color.name()

            qt_protowallet = main_window.open_qtprotowallet_setup(
                m_of_n=(2, 3),
                wallet_id="wizard_probe",
                show_tutorial=True,
            )
            assert qt_protowallet is not None
            assert qt_protowallet.wizard is not None
            wizard = qt_protowallet.wizard
            wizard.node.select()
            qtbot.wait(50)
            wizard_light_path = shutter.save_screenshot(main_window, qtbot, shutter.name)
            wizard_light_image = QImage(str(wizard_light_path))

            apply_theme_mode(qapp, ThemeMode.DARK)
            qtbot.waitUntil(
                lambda: (
                    main_window.welcome_screen.card_connect_devices.background_color.name()
                    != welcome_light_background
                ),
                timeout=5000,
            )

            welcome_node.select()
            qtbot.wait(50)
            welcome_dark_path = shutter.save_screenshot(main_window, qtbot, shutter.name)
            welcome_dark_image = QImage(str(welcome_dark_path))

            wizard.node.select()
            qtbot.wait(50)
            wizard_dark_path = shutter.save_screenshot(main_window, qtbot, shutter.name)
            wizard_dark_image = QImage(str(wizard_dark_path))
        finally:
            apply_theme_mode(qapp, ThemeMode.SYSTEM)
            qtbot.wait(10)

        assert _images_differ(welcome_light_image, welcome_dark_image)
        assert _images_differ(wizard_light_image, wizard_dark_image)


def test_hist_list_category_colors_retheme_on_palette_change(
    qapp: QApplication,
    qtbot: QtBot,
    monkeypatch,
    mytest_start_time: datetime,
    test_config_main_chain: TestConfig,
    wallet_file: str = "bacon.wallet",
) -> None:
    frame = inspect.currentframe()
    assert frame
    shutter = Shutter(qtbot, name=f"{mytest_start_time.timestamp()}_{inspect.getframeinfo(frame).function}")

    shutter.create_symlink(test_config=test_config_main_chain)
    _stub_wallet_balance_queries(monkeypatch)

    with main_window_context(test_config=test_config_main_chain) as main_window:
        QTest.qWaitForWindowExposed(main_window, timeout=10000)  # type: ignore[arg-type]

        temp_wallet = Path(tempfile.mkdtemp()) / wallet_file
        shutil.copy(str(Path("tests") / "data" / wallet_file), str(temp_wallet))

        qt_wallet = main_window.open_wallet(str(temp_wallet))
        assert qt_wallet is not None
        qt_wallet.hist_node.select()
        qtbot.wait(50)

        hist_list = qt_wallet.history_list_with_toolbar.hist_list
        target_row: int | None = None

        try:
            apply_theme_mode(qapp, ThemeMode.LIGHT)
            qtbot.wait(50)

            for row in range(hist_list._source_model.rowCount()):
                txid_item = hist_list._source_model.item(row, hist_list.Columns.TXID)
                assert txid_item is not None
                wallet = hist_list.get_wallet(txid=txid_item.text())
                if not wallet:
                    continue
                fulltxdetail = wallet.get_dict_fulltxdetail().get(txid_item.text())
                if not fulltxdetail:
                    continue
                involved_addresses = list(fulltxdetail.involved_addresses())
                if not involved_addresses:
                    continue

                category = "ThemeProbe"
                wallet.labels.set_addr_category(involved_addresses[0], category, timestamp="now")
                hist_list.update_with_filter(
                    UpdateFilter(
                        addresses=[involved_addresses[0]],
                        categories=[category],
                        reason=UpdateFilterReason.CategoryChange,
                    )
                )
                target_row = row
                break

            assert target_row is not None

            def current_category_color() -> str:
                item = hist_list._source_model.item(target_row, hist_list.Columns.CATEGORIES)
                assert item is not None
                assert item.background().style() == Qt.BrushStyle.NoBrush
                assert not item.icon().isNull()
                image = item.icon().pixmap(24, 24).toImage()
                return image.pixelColor(image.width() // 2, image.height() // 2).name()

            light_category_color = current_category_color()

            apply_theme_mode(qapp, ThemeMode.DARK)
            qtbot.waitUntil(
                lambda: current_category_color() != light_category_color,
                timeout=5000,
            )
            dark_category_color = current_category_color()
        finally:
            apply_theme_mode(qapp, ThemeMode.SYSTEM)
            qtbot.wait(10)

        assert dark_category_color != light_category_color
