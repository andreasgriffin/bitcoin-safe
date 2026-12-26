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

from functools import partial
from typing import cast

from bitcoin_qr_tools.gui.qr_widgets import QRCodeWidgetSVG
from bitcoin_safe_lib.gui.qt.signal_tracker import SignalProtocol, SignalTools, SignalTracker
from PyQt6.QtCore import QEvent, QPoint, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QResizeEvent
from PyQt6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from bitcoin_safe.gui.qt.analyzer_indicator import ElidedLabel
from bitcoin_safe.gui.qt.invisible_scroll_area import InvisibleScrollArea
from bitcoin_safe.gui.qt.qr_components.square_buttons import FlatSquareButton
from bitcoin_safe.gui.qt.util import (
    category_color,
    create_category_circle,
    do_copy,
    set_pixmap_if_changed,
    should_process_theme_change,
    svg_tools,
)
from bitcoin_safe.i18n import translate
from bitcoin_safe.pythonbdk_types import AddressInfoMin

CATEGORY_ICON_SIZE = 24
CATEGORY_TEXT_SPACING = 6


class ReceiveGroup(QWidget):
    signal_set_address_as_used = cast(SignalProtocol[[AddressInfoMin]], pyqtSignal(AddressInfoMin))
    signal_category_menu_requested = cast(SignalProtocol[[QPoint]], pyqtSignal(QPoint))
    signal_address_details_requested = cast(SignalProtocol[[str]], pyqtSignal(str))

    def __init__(
        self,
        category: str,
        address_info: AddressInfoMin,
        qr_uri: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.address_info = address_info
        self.row_layout = QGridLayout(self)
        self.row_layout.setContentsMargins(0, 8, 0, 8)
        self.row_layout.setSpacing(6)
        self.row_layout.setColumnStretch(0, 1)
        identity = QWidget(self)
        identity_layout = QHBoxLayout(identity)
        identity_layout.setContentsMargins(0, 0, 0, 0)
        identity_layout.setSpacing(CATEGORY_TEXT_SPACING)
        self.row_layout.addWidget(identity, 0, 0)

        self.category_icon = QLabel(self)
        self.category_icon.setFixedSize(CATEGORY_ICON_SIZE, CATEGORY_ICON_SIZE)
        identity_layout.addWidget(self.category_icon)

        text_layout = QVBoxLayout()
        text_layout.setSpacing(2)
        self.title = ElidedLabel()
        self.title.setText(category)
        self.title.setToolTip(category)
        font = self.title.font()
        font.setBold(True)
        self.title.setFont(font)
        text_layout.addWidget(self.title)

        self.label = ElidedLabel(elide_mode=Qt.TextElideMode.ElideMiddle)
        self.label.setText(address_info.address)
        self.label.setToolTip(address_info.address)
        text_layout.addWidget(self.label)
        identity_layout.addLayout(text_layout, 1)

        for target in (self.category_icon, self.title):
            target.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            target.customContextMenuRequested.connect(
                lambda pos, widget=target: self.signal_category_menu_requested.emit(widget.mapToGlobal(pos))
            )

        # Keep the renderer ready for the enlarged QR dialog without occupying row space.
        self.qr_code = QRCodeWidgetSVG(parent=self)
        self.qr_code.set_data_list([qr_uri])
        self.qr_code.hide()

        self.actions_widget = QWidget(self)
        actions_layout = QHBoxLayout(self.actions_widget)
        actions_layout.setContentsMargins(0, 0, 0, 0)
        actions_layout.setSpacing(6)
        self.row_layout.addWidget(self.actions_widget, 0, 1)
        self._stacked_actions = False
        button_size = QSize(28, 28)
        self.force_new_button = FlatSquareButton(svg_tools.get_QIcon("reset-update.svg"), button_size, self)
        self.force_new_button.clicked.connect(partial(self.signal_set_address_as_used.emit, address_info))
        actions_layout.addWidget(self.force_new_button)

        self.copy_button = FlatSquareButton(svg_tools.get_QIcon("bi--copy.svg"), button_size, self)
        self.copy_button.clicked.connect(
            partial(do_copy, text=address_info.address, title=self.tr("Address"))
        )
        actions_layout.addWidget(self.copy_button)

        self.qr_button = FlatSquareButton(svg_tools.get_QIcon("bi--qr-code.svg"), button_size, self)
        self.qr_button.clicked.connect(self.qr_code.enlarge_image)
        actions_layout.addWidget(self.qr_button)
        self.details_button = FlatSquareButton(svg_tools.get_QIcon("bi--info-circle.svg"), button_size, self)
        self.details_button.clicked.connect(partial(self.signal_address_details_requested.emit, self.address))
        actions_layout.addWidget(self.details_button)
        for button in (self.force_new_button, self.copy_button, self.qr_button):
            button.setIconSize(QSize(20, 20))
        self.details_button.setIconSize(QSize(16, 16))
        self.updateUi()

    def resizeEvent(self, a0: QResizeEvent | None) -> None:
        super().resizeEvent(a0)
        # Preserve a useful address preview when the wizard makes the panel narrow.
        preview = self.address[:8] + "…" + self.address[-4:]
        required_width = (
            self.category_icon.width()
            + self.label.fontMetrics().horizontalAdvance(preview)
            + self.actions_widget.sizeHint().width()
            + 12
        )
        stacked = self.width() < required_width
        if stacked != self._stacked_actions:
            self._stacked_actions = stacked
            self.row_layout.removeWidget(self.actions_widget)
            if stacked:
                self.row_layout.addWidget(self.actions_widget, 1, 0, alignment=Qt.AlignmentFlag.AlignRight)
            else:
                self.row_layout.addWidget(self.actions_widget, 0, 1)

    @property
    def address(self) -> str:
        return self.address_info.address

    @property
    def category(self) -> str:
        return self.title.text()

    def updateUi(self) -> None:
        set_pixmap_if_changed(
            self.category_icon,
            create_category_circle(category_color(self.category)).pixmap(
                QSize(CATEGORY_ICON_SIZE, CATEGORY_ICON_SIZE), self.devicePixelRatioF()
            ),
        )
        self.force_new_button.setIcon(svg_tools.get_QIcon("reset-update.svg"))
        self.copy_button.setIcon(svg_tools.get_QIcon("bi--copy.svg"))
        self.qr_button.setIcon(svg_tools.get_QIcon("bi--qr-code.svg"))
        self.details_button.setIcon(svg_tools.get_QIcon("bi--info-circle.svg"))
        self.force_new_button.setToolTip(self.tr("Get next address"))
        self.copy_button.setToolTip(self.tr("Copy address to clipboard"))
        self.qr_button.setToolTip(self.tr("Magnify QR code"))
        self.details_button.setToolTip(translate("utxo_list", "Open Address Details"))


class QuickReceive(QWidget):
    signal_manage_categories_requested = cast(SignalProtocol[[]], pyqtSignal())
    signal_add_category_requested = cast(SignalProtocol[[]], pyqtSignal())
    signal_funded_addresses_requested = cast(SignalProtocol[[bool]], pyqtSignal(bool))

    def __init__(self, title: str = "Quick Receive", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.signal_tracker = SignalTracker()
        self._categories_enabled = True
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.MinimumExpanding)

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(12, 10, 12, 10)
        main_layout.setSpacing(4)
        header_layout = QHBoxLayout()
        header_layout.setContentsMargins(0, 12, 0, 12)
        header_layout.setSpacing(8)
        self.header_icon = QLabel(self)
        self.header_icon.setFixedSize(20, 20)
        header_layout.addWidget(self.header_icon)
        self.label_title = QLabel(title, self)
        font = self.label_title.font()
        font.setBold(True)
        self.label_title.setFont(font)
        header_layout.addWidget(self.label_title, 1)

        self.category_menu = QMenu(self)
        self.add_category_action = QAction(self.category_menu)
        self.category_menu.addAction(self.add_category_action)
        self.add_category_action.triggered.connect(self.signal_add_category_requested.emit)
        self.manage_categories_action = QAction(self.category_menu)
        self.category_menu.addAction(self.manage_categories_action)
        self.manage_categories_action.triggered.connect(self.signal_manage_categories_requested.emit)
        self.manage_categories_button = FlatSquareButton(
            svg_tools.get_QIcon("bi--gear.svg"), QSize(28, 28), self
        )
        self.manage_categories_button.setIconSize(QSize(20, 20))
        self.manage_categories_button.clicked.connect(self.show_category_menu_below_button)
        header_layout.addWidget(self.manage_categories_button)
        main_layout.addLayout(header_layout)

        self.scroll_area = InvisibleScrollArea(self)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.content_widget = self.scroll_area.content_widget
        self.content_widget_layout = QVBoxLayout(self.content_widget)
        self.content_widget_layout.setContentsMargins(0, 0, 0, 0)
        self.content_widget_layout.setSpacing(0)
        self.funded_summary = QWidget(self.content_widget)
        summary_layout = QVBoxLayout(self.funded_summary)
        summary_layout.setContentsMargins(0, 8, 0, 0)
        summary_layout.setSpacing(2)
        self.funded_receive_button, self.funded_receive_title, self.funded_receive_count = (
            self._add_funded_row(summary_layout, False)
        )
        self.funded_change_button, self.funded_change_title, self.funded_change_count = self._add_funded_row(
            summary_layout, True
        )
        self.funded_summary.hide()
        self.content_widget_layout.addWidget(self.funded_summary)
        self.content_widget_layout.addStretch(1)
        main_layout.addWidget(self.scroll_area, 1)
        self.group_boxes: list[ReceiveGroup] = []
        self.updateUi()

    def _add_funded_row(self, layout: QVBoxLayout, is_change: bool) -> tuple[QPushButton, QLabel, QLabel]:
        button = QPushButton(self.funded_summary)
        button.setFlat(True)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(partial(self.signal_funded_addresses_requested.emit, is_change))
        row = QHBoxLayout(button)
        row.setContentsMargins(CATEGORY_ICON_SIZE + CATEGORY_TEXT_SPACING, 4, 4, 4)
        title = ElidedLabel()
        count = QLabel("0", button)
        for label in (title, count):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.addWidget(title, 1)
        row.addWidget(count)
        layout.addWidget(button)
        return button, title, count

    def set_funded_address_counts(self, receive: int, change: int, visible: bool) -> None:
        self.funded_receive_count.setText(str(receive))
        self.funded_change_count.setText(str(change))
        self.funded_receive_button.setVisible(receive > 0)
        self.funded_change_button.setVisible(change > 0)
        self.funded_summary.setVisible(visible and (receive > 0 or change > 0))

    def show_category_menu_below_button(self) -> None:
        self.show_category_menu(
            self.manage_categories_button.mapToGlobal(self.manage_categories_button.rect().bottomLeft())
        )

    def show_category_menu(self, position: QPoint) -> None:
        if self._categories_enabled:
            self.category_menu.popup(position)

    def add_box(self, receive_group: ReceiveGroup) -> None:
        self.group_boxes.append(receive_group)
        receive_group.signal_category_menu_requested.connect(self.show_category_menu)
        self.content_widget_layout.insertWidget(
            self.content_widget_layout.indexOf(self.funded_summary), receive_group
        )

    def remove_box(self, group_box: ReceiveGroup) -> None:
        self.content_widget_layout.removeWidget(group_box)
        group_box.hide()
        group_box.close()
        group_box.setParent(None)  # type: ignore[call-overload]

    def remove_last_box(self) -> None:
        if self.group_boxes:
            self.remove_box(self.group_boxes.pop())

    def clear_boxes(self) -> None:
        while self.group_boxes:
            self.remove_last_box()

    def set_manage_categories_visible(self, enabled: bool) -> None:
        self._categories_enabled = enabled
        self.manage_categories_button.setVisible(enabled)

    def close(self) -> bool:
        self.signal_tracker.disconnect_all()
        SignalTools.disconnect_all_signals_from(self)
        self.clear_boxes()
        self.setParent(None)
        return super().close()

    def updateUi(self) -> None:
        set_pixmap_if_changed(
            self.header_icon,
            svg_tools.get_QIcon("ic--baseline-call-received.svg").pixmap(
                QSize(20, 20), self.devicePixelRatioF()
            ),
        )
        self.label_title.setText(translate("QuickReceive", "Quick Receive"))
        self.manage_categories_button.setIcon(svg_tools.get_QIcon("bi--gear.svg"))
        self.manage_categories_button.setToolTip(translate("QuickReceive", "Manage Categories"))
        self.add_category_action.setText(translate("category", "Add Category"))
        self.add_category_action.setIcon(svg_tools.get_QIcon("bi--plus-lg.svg"))
        self.manage_categories_action.setText(translate("QuickReceive", "Manage Categories"))
        self.manage_categories_action.setIcon(svg_tools.get_QIcon("bi--gear.svg", size=(12, 12)))
        for button, label, text in (
            (self.funded_receive_button, self.funded_receive_title, self.tr("Funded receive addresses")),
            (self.funded_change_button, self.funded_change_title, self.tr("Funded change addresses")),
        ):
            label.setText(text)
            button.setAccessibleName(text)
            button.setToolTip(text)
        for group_box in self.group_boxes:
            group_box.updateUi()

    def changeEvent(self, a0: QEvent | None) -> None:
        super().changeEvent(a0)
        if should_process_theme_change(self, a0):
            self.updateUi()
