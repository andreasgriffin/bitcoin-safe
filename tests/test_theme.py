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

import sys

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QApplication, QComboBox, QLineEdit, QMenuBar, QPushButton, QStyle

import bitcoin_safe.theme as theme
from bitcoin_safe.gui.qt.util import configure_combobox_popup


def test_apply_theme_mode_system_clears_app_palette_override(qtbot) -> None:
    del qtbot
    app = QApplication.instance()
    assert isinstance(app, QApplication)
    original_palette = QPalette(app.palette())

    try:
        theme.apply_theme_mode(app, theme.ThemeMode.SYSTEM)
        system_palette = QPalette(app.palette())
        custom_palette = QPalette(system_palette)
        custom_palette.setColor(QPalette.ColorRole.Window, QColor("#123456"))
        app.setPalette(custom_palette)

        theme.apply_theme_mode(app, theme.ThemeMode.SYSTEM)
        assert app.palette().color(QPalette.ColorRole.Window) == system_palette.color(
            QPalette.ColorRole.Window
        )
        assert app.palette().color(QPalette.ColorRole.Window) != QColor("#123456")
    finally:
        app.setPalette(original_palette)


def test_apply_theme_mode_light_overrides_dark_app_palette(qtbot) -> None:
    del qtbot
    app = QApplication.instance()
    assert isinstance(app, QApplication)
    original_palette = QPalette(app.palette())
    dark_palette = QPalette(original_palette)
    dark_palette.setColor(QPalette.ColorRole.Window, QColor("#111111"))
    dark_palette.setColor(QPalette.ColorRole.WindowText, QColor("#f5f5f5"))
    dark_palette.setColor(QPalette.ColorRole.Base, QColor("#181818"))
    dark_palette.setColor(QPalette.ColorRole.Text, QColor("#f5f5f5"))
    app.setPalette(dark_palette)

    try:
        theme.apply_theme_mode(app, theme.ThemeMode.LIGHT)
        assert app.palette().color(QPalette.ColorRole.Window).name() == "#efefef"
        assert app.palette().color(QPalette.ColorRole.WindowText).name() == "#000000"
        assert app.palette().color(QPalette.ColorRole.Base).name() == "#ffffff"
        assert app.palette().color(QPalette.ColorRole.Text).name() == "#000000"
    finally:
        theme.apply_theme_mode(app, theme.ThemeMode.SYSTEM)
        app.setPalette(original_palette)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows native style regression")
def test_windows_native_widgets_follow_theme_changes(qtbot) -> None:
    app = QApplication.instance()
    assert isinstance(app, QApplication)
    if app.style().objectName().lower() != "windows11":
        pytest.skip("Windows 11 style is required")

    original_palette = QPalette(app.palette())
    original_scheme = app.styleHints().colorScheme()
    style_name = app.style().objectName()
    button = QPushButton("Button")
    edit = QLineEdit()
    menu = QMenuBar()
    action = menu.addMenu("File").menuAction()
    for widget in (button, edit, menu):
        qtbot.addWidget(widget)
        widget.resize(160, 32)
        widget.show()

    try:
        theme.apply_theme_mode(app, theme.ThemeMode.DARK)
        app.processEvents()
        assert app.style().objectName() == style_name
        assert app.styleHints().colorScheme() == Qt.ColorScheme.Dark
        assert app.palette().color(QPalette.ColorRole.PlaceholderText).lightness() > 200
        for widget in (button, edit):
            assert widget.grab().toImage().pixelColor(8, 16).lightness() < 128

        image = menu.grab().toImage()
        rect = menu.actionGeometry(action)
        assert any(
            image.pixelColor(x, y).lightness() > 180
            for x in range(rect.left(), rect.right() + 1)
            for y in range(rect.top(), rect.bottom() + 1)
        )

        theme.apply_theme_mode(app, theme.ThemeMode.LIGHT)
        app.processEvents()
        assert app.style().objectName() == style_name
        assert app.styleHints().colorScheme() == Qt.ColorScheme.Light
        assert app.palette().color(QPalette.ColorRole.PlaceholderText).lightness() < 50
        for widget in (button, edit):
            assert widget.grab().toImage().pixelColor(8, 16).lightness() > 128

        theme.apply_theme_mode(app, theme.ThemeMode.SYSTEM)
        assert app.style().objectName() == style_name
        assert app.styleHints().colorScheme() == original_scheme
    finally:
        app.styleHints().setColorScheme(Qt.ColorScheme.Unknown)
        app.setPalette(original_palette)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows native style regression")
def test_windows_combobox_popup_style_follows_color_scheme(qtbot) -> None:
    app = QApplication.instance()
    assert isinstance(app, QApplication)
    if app.style().objectName().lower() != "windows11":
        pytest.skip("Windows 11 style is required")

    original_palette = QPalette(app.palette())
    native_combo = QComboBox()
    popup_combo = QComboBox()
    configure_combobox_popup(popup_combo)
    for combo in (native_combo, popup_combo):
        qtbot.addWidget(combo)
        combo.addItem("Test")
        combo.resize(160, 32)
        combo.show()

    try:
        for mode in (
            theme.ThemeMode.DARK,
            theme.ThemeMode.SYSTEM,
            theme.ThemeMode.DARK,
            theme.ThemeMode.LIGHT,
        ):
            theme.apply_theme_mode(app, mode)
            app.processEvents()
            native_color = native_combo.grab().toImage().pixelColor(120, 16)
            popup_color = popup_combo.grab().toImage().pixelColor(120, 16)
            assert abs(native_color.lightness() - popup_color.lightness()) < 20
            if mode == theme.ThemeMode.DARK:
                assert popup_color.lightness() < 128
            assert popup_combo.style().styleHint(QStyle.StyleHint.SH_ComboBox_Popup) == 0
    finally:
        theme.apply_theme_mode(app, theme.ThemeMode.SYSTEM)
        app.setPalette(original_palette)
