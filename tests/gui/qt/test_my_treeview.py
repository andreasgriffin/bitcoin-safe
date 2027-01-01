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

import enum
from pathlib import Path

import pytest
from PyQt6.QtCore import QEvent, QModelIndex, Qt
from PyQt6.QtGui import QBrush, QColor, QPalette, QStandardItem
from PyQt6.QtWidgets import QApplication, QStyle, QStyleOptionViewItem
from pytestqt.qtbot import QtBot

from bitcoin_safe.config import UserConfig
from bitcoin_safe.gui.qt.my_treeview import MyItemDataRole, MyTreeView, TreeViewWithToolbar
from bitcoin_safe.signals import Signals


class DummyTreeView(MyTreeView[str]):
    class Columns(MyTreeView.Columns):
        LABEL = enum.auto()

    filter_columns = [Columns.LABEL]
    key_column = Columns.LABEL

    def __init__(self, config: UserConfig) -> None:
        super().__init__(config=config, signals=Signals())
        self.setModel(self.proxy)

    def append_row(self, text: str, key: str, clipboard_data: object | None = None) -> None:
        item = QStandardItem(text)
        item.setData(key, MyItemDataRole.ROLE_KEY)
        if clipboard_data is not None:
            item.setData(clipboard_data, MyItemDataRole.ROLE_CLIPBOARD_DATA)
        self._source_model.appendRow([item])


def _is_hidden(tree_view: DummyTreeView, row: int) -> bool:
    source_index = tree_view._source_model.index(row, tree_view.Columns.LABEL)
    proxy_index = tree_view.proxy.mapFromSource(source_index)
    assert proxy_index.isValid()
    return tree_view.isRowHidden(proxy_index.row(), QModelIndex())


def test_mytreeview_filter_matches_clipboard_content(qtbot: QtBot, test_config: UserConfig) -> None:
    tree_view = DummyTreeView(config=test_config)
    qtbot.addWidget(tree_view)

    tree_view.append_row(text="visible label", key="text")
    tree_view.append_row(text="shown value", key="clipboard", clipboard_data="secret xpub")
    tree_view.append_row(text="amount display", key="numeric", clipboard_data=12345)
    tree_view.append_row(text="plain row", key="plain")

    assert tree_view.filter("visible") == [False, True, True, True]
    assert not _is_hidden(tree_view, 0)

    assert tree_view.filter("secret") == [True, False, True, True]
    assert not _is_hidden(tree_view, 1)

    assert tree_view.filter("12345") == [True, True, False, True]
    assert not _is_hidden(tree_view, 2)

    assert tree_view.filter("plain") == [True, True, True, False]
    assert not _is_hidden(tree_view, 3)


def test_selection_restoration_keeps_the_model_update_guard(qtbot: QtBot, test_config: UserConfig) -> None:
    tree_view = DummyTreeView(config=test_config)
    qtbot.addWidget(tree_view)
    tree_view.append_row(text="row", key="key", clipboard_data="key")

    tree_view._currently_updating = True
    with qtbot.assertNotEmitted(tree_view.signal_selection_changed):
        tree_view.select_rows(["key"], tree_view.key_column, role=MyItemDataRole.ROLE_CLIPBOARD_DATA)
    assert tree_view._currently_updating
    tree_view._currently_updating = False
    with qtbot.waitSignal(tree_view.signal_selection_changed, timeout=1_000):
        tree_view.select_rows(["key"], tree_view.key_column, role=MyItemDataRole.ROLE_CLIPBOARD_DATA)


@pytest.mark.parametrize("text,highlighted_text", [("#000000", "#ffffff"), ("#ffffff", "#000000")])
def test_selected_text_uses_palette_without_overriding_custom_colors(
    qtbot: QtBot, test_config: UserConfig, text: str, highlighted_text: str
) -> None:
    tree_view = DummyTreeView(config=test_config)
    qtbot.addWidget(tree_view)
    tree_view.append_row("Text", "key")
    index = tree_view.proxy.index(0, 0)
    item = tree_view._source_model.item(0, 0)
    assert item is not None

    def text_color(selected: bool) -> QColor:
        option = QStyleOptionViewItem()
        option.palette.setColor(QPalette.ColorRole.Text, QColor(text))
        option.palette.setColor(QPalette.ColorRole.HighlightedText, QColor(highlighted_text))
        option.state = QStyle.StateFlag.State_Enabled | QStyle.StateFlag.State_MouseOver
        if selected:
            option.state |= QStyle.StateFlag.State_Selected
        tree_view.itemDelegate().initStyleOption(option, index)
        return option.palette.color(QPalette.ColorRole.Text)

    assert text_color(False) == QColor(text)
    assert text_color(True) == QColor(highlighted_text)
    for foreground in (QColor("red"), QBrush(QColor("red"))):
        item.setData(foreground, Qt.ItemDataRole.ForegroundRole)
        assert text_color(False) == QColor("red")
        assert text_color(True) == QColor("red")


def test_treeview_with_toolbar_re_renders_theme_icon_on_palette_change(
    qtbot: QtBot, test_config: UserConfig
) -> None:
    app = QApplication.instance()
    assert app is not None
    original_palette = QPalette(app.palette())

    tree_view = DummyTreeView(config=test_config)
    widget = TreeViewWithToolbar(searchable_list=tree_view, config=test_config)
    widget.create_layout()
    qtbot.addWidget(widget)
    widget.show()
    qtbot.waitExposed(widget)

    def render_with_palette(window: str, text: str):
        palette = QPalette(original_palette)
        palette.setColor(QPalette.ColorRole.Window, QColor(window))
        palette.setColor(QPalette.ColorRole.WindowText, QColor(text))
        palette.setColor(QPalette.ColorRole.Text, QColor(text))
        palette.setColor(QPalette.ColorRole.ButtonText, QColor(text))
        palette.setColor(QPalette.ColorRole.Dark, QColor(text))
        app.setPalette(palette)
        QApplication.sendEvent(widget, QEvent(QEvent.Type.ApplicationPaletteChange))
        qtbot.wait(10)
        pixmap = widget.toolbar_button.icon().pixmap(widget.toolbar_button.iconSize())
        assert not pixmap.isNull()
        return pixmap.toImage()

    try:
        light_image = render_with_palette("#ffffff", "#101010")
        dark_image = render_with_palette("#101010", "#f5f5f5")
    finally:
        app.setPalette(original_palette)
        QApplication.sendEvent(widget, QEvent(QEvent.Type.ApplicationPaletteChange))

    assert light_image != dark_image


def test_mytreeview_csv_export_writes_utf8(tmp_path: Path, test_config: UserConfig) -> None:
    tree_view = DummyTreeView(config=test_config)
    tree_view.append_row(text="Sync\u2011label", key="sync")

    file_path = tree_view.proxy.csv_drag_keys_to_file_path(file_path=str(tmp_path / "export.csv"))
    exported_csv = Path(file_path).read_text(encoding="utf-8")

    with pytest.raises(UnicodeEncodeError):
        exported_csv.encode("cp1252")

    assert "Sync\u2011label" in exported_csv
