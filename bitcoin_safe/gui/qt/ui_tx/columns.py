#
# Bitcoin-Safe
# Copyright (C) 2025-2026 Andreas Griffin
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
from math import ceil

from bitcoin_safe_lib.async_tools.loop_in_thread import LoopInThread
from PyQt6.QtCore import QEvent, QRect, QSignalBlocker, QSize, Qt
from PyQt6.QtGui import QAction, QFontMetricsF, QPainter, QPaintEvent, QPalette
from PyQt6.QtWidgets import (
    QCheckBox,
    QGroupBox,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from bitcoin_safe.config import UserConfig
from bitcoin_safe.fx import FX
from bitcoin_safe.gui.qt.category_manager.category_list import CategoryList
from bitcoin_safe.gui.qt.nlocktime_group_box import NLocktimeGroupBox
from bitcoin_safe.gui.qt.sankey_bitcoin import SankeyBitcoin
from bitcoin_safe.gui.qt.ui_tx.fee_group import FeeGroup
from bitcoin_safe.gui.qt.util import (
    category_color,
    create_category_circle,
    set_margins,
    set_no_margins,
    should_process_theme_change,
    sort_id_to_icon,
    svg_tools,
)
from bitcoin_safe.gui.qt.utxo_list import UtxoListWithToolbar
from bitcoin_safe.gui.qt.wrappers import Menu
from bitcoin_safe.psbt_util import FeeInfo
from bitcoin_safe.pythonbdk_types import OutPoint
from bitcoin_safe.wallet import TxConfirmationStatus, TxStatus

from ....mempool_manager import MempoolManager
from ....signals import WalletFunctions
from .base_column import BaseColumn
from .recipients import Recipients

logger = logging.getLogger(__name__)


class SourceToggleButton(QPushButton):
    ICON_SIZE = 20
    SPACING = 8

    def __init__(
        self,
        category_list: CategoryList,
        manual_coin_select: QCheckBox,
        selected_outpoints: set[OutPoint],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setAutoDefault(False)
        self.category_list = category_list
        self.manual_coin_select = manual_coin_select
        self.selected_outpoints = selected_outpoints
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.toggled.connect(self.update_description)
        self.category_list.signal_selection_changed.connect(self.update_description)
        self.manual_coin_select.toggled.connect(self.update_description)
        self.update_description()

    def categories(self) -> list[str]:
        return [info.category for info in self.category_list.get_selected_category_infos()]

    def title_parts(self, categories: list[str]) -> tuple[str, str, str]:
        if not categories:
            return "", "", self.tr("Inputs")
        prefix = self.tr("Inputs:") + " "
        if len(categories) == 1:
            return prefix, "", categories[0]
        return prefix, f"{len(categories)} ", self.tr("Categories")

    def selection_text(self) -> str:
        count = len(self.selected_outpoints) if self.manual_coin_select.isChecked() else 0
        if not count:
            return ""
        text = self.tr("({count} UTXO selected)") if count == 1 else self.tr("({count} UTXOs selected)")
        return text.format(count=count)

    def update_description(self) -> None:
        categories = self.categories()
        description = self.tr("Hide sending source") if self.isChecked() else self.tr("Show sending source")
        if categories:
            description += ": " + ", ".join(categories)
        if selection := self.selection_text():
            description += " " + selection
        self.setToolTip(description)
        self.setAccessibleName(description)
        self.updateGeometry()
        self.update()

    def _selection_width(self, selection: str) -> int:
        return (
            ceil(QFontMetricsF(self.font()).horizontalAdvance(selection)) + self.SPACING if selection else 0
        )

    def sizeHint(self) -> QSize:
        categories = self.categories()
        prefix, count, label = self.title_parts(categories)
        bold = self.font()
        bold.setBold(True)
        bold_metrics = QFontMetricsF(bold)
        title_width = (
            ceil(bold_metrics.horizontalAdvance(prefix))
            + max(1, len(categories)) * self.ICON_SIZE
            + self.fontMetrics().horizontalAdvance(count)
            + ceil(bold_metrics.horizontalAdvance(label))
        )
        return QSize(
            2 * self.SPACING + title_width + self._selection_width(self.selection_text()),
            max(super().sizeHint().height(), self.ICON_SIZE, ceil(bold_metrics.height())),
        )

    def minimumSizeHint(self) -> QSize:
        return QSize(self.ICON_SIZE + 2 * self.SPACING, super().sizeHint().height())

    def paintEvent(self, a0: QPaintEvent | None) -> None:
        super().paintEvent(a0)
        painter = QPainter(self)
        painter.setPen(self.palette().color(QPalette.ColorRole.ButtonText))
        categories = self.categories()
        prefix, count, label = self.title_parts(categories)
        selection = self.selection_text()
        icon_size = self.ICON_SIZE
        metrics = painter.fontMetrics()
        selection_width = self._selection_width(selection)
        x = self.SPACING
        end = self.width() - self.SPACING
        bold = self.font()
        bold.setBold(True)
        painter.setFont(bold)
        bold_metrics = painter.fontMetrics()
        painter.drawText(QRect(x, 0, end - x, self.height()), Qt.AlignmentFlag.AlignVCenter, prefix)
        x += bold_metrics.horizontalAdvance(prefix)
        # Reserve room for the count before drawing a long row of category circles.
        icon_space = max(
            icon_size,
            end
            - x
            - selection_width
            - ceil(QFontMetricsF(bold).horizontalAdvance(label))
            - metrics.horizontalAdvance(count),
        )
        icons = [
            create_category_circle(category_color(category))
            for category in categories[: icon_space // icon_size]
        ]
        for icon in icons or [svg_tools.get_QIcon("bi--inputs.svg")]:
            painter.drawPixmap(x, (self.height() - icon_size) // 2, icon.pixmap(icon_size, icon_size))
            x += icon_size
        width = max(0, end - x - selection_width)
        if count:
            painter.setFont(self.font())
            painter.drawText(QRect(x, 0, width, self.height()), Qt.AlignmentFlag.AlignVCenter, count)
            x += metrics.horizontalAdvance(count)
            width = max(0, end - x - selection_width)
            painter.setFont(bold)
        text = bold_metrics.elidedText(label, Qt.TextElideMode.ElideRight, width)
        painter.drawText(QRect(x, 0, width, self.height()), Qt.AlignmentFlag.AlignVCenter, text)
        x += bold_metrics.horizontalAdvance(text) + self.SPACING
        painter.setFont(self.font())
        if selection:
            width = max(0, end - x)
            text = metrics.elidedText(selection, Qt.TextElideMode.ElideRight, width)
            painter.drawText(QRect(x, 0, width, self.height()), Qt.AlignmentFlag.AlignVCenter, text)


class ColumnInputs(BaseColumn):
    def __init__(
        self,
        category_list: CategoryList | None,
        widget_utxo_with_toolbar: UtxoListWithToolbar,
        fx: FX,
        parent: QWidget | None = None,
        allow_add_utxos: bool = False,
    ) -> None:
        """Initialize instance."""
        super().__init__(parent=parent, fx=fx)

        self.setMinimumWidth(200)

        set_margins(
            self._layout,
            {
                Qt.Edge.LeftEdge: 0,
                Qt.Edge.TopEdge: 0,
                Qt.Edge.BottomEdge: 0,
            },
        )

        self.header_widget.set_icon("bi--inputs.svg")

        self.groupbox = QGroupBox(self)
        groupbox_layout = QVBoxLayout(self.groupbox)
        self.insert_middle_widget(self.groupbox)

        self.v_splitter = QSplitter(Qt.Orientation.Vertical)
        groupbox_layout.addWidget(self.v_splitter)

        self.checkBox_manual_coin_select = QCheckBox()
        self.checkBox_auto_opportunistic_coin_select = QCheckBox()

        self.upper_widget_category_selection = QWidget(self)
        if category_list:
            upper_widget_layout = QVBoxLayout(self.upper_widget_category_selection)
            set_margins(
                upper_widget_layout,
                {
                    Qt.Edge.TopEdge: 0,
                    Qt.Edge.LeftEdge: 0,
                    Qt.Edge.RightEdge: 0,
                },
            )
            set_no_margins(upper_widget_layout)

            upper_widget_layout.addWidget(category_list)
            upper_widget_layout.addWidget(self.checkBox_auto_opportunistic_coin_select)
            upper_widget_layout.addWidget(self.checkBox_manual_coin_select)

            self.v_splitter.addWidget(self.upper_widget_category_selection)
        else:
            self.upper_widget_category_selection.setHidden(True)
            self.checkBox_manual_coin_select.setHidden(True)

        self.lower_widget_utxo_selection = QWidget(self)
        lower_widget_layout = QVBoxLayout(self.lower_widget_utxo_selection)
        set_margins(
            lower_widget_layout,
            {
                Qt.Edge.BottomEdge: 0,
                Qt.Edge.LeftEdge: 0,
                Qt.Edge.RightEdge: 0,
            },
        )
        lower_widget_layout.addWidget(widget_utxo_with_toolbar)
        self.v_splitter.addWidget(self.lower_widget_utxo_selection)

        self.button_add_source = QToolButton()
        self.button_add_source.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.button_add_source.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.button_add_source.setVisible(allow_add_utxos)
        self.header_widget.h_laylout.addWidget(self.button_add_source)

    def set_inputs_enabled(self, enabled: bool) -> None:
        self.groupbox.setEnabled(enabled)
        self.button_add_source.setEnabled(enabled)

    def inputs_enabled(self) -> bool:
        return self.groupbox.isEnabled()

    def updateUi(self) -> None:
        """UpdateUi."""
        self.button_add_source.setText(self.tr("Add"))
        self.button_add_source.setIcon(svg_tools.get_QIcon("bi--plus-lg.svg"))
        if self.checkBox_manual_coin_select:
            self.checkBox_manual_coin_select.setText(self.tr("Select specific UTXOs"))
        self.header_widget.label_title.setText(self.tr("Sending source"))
        self.totals.c0.l2.setText(self.tr("Input total:"))

    def changeEvent(self, a0: QEvent | None) -> None:
        super().changeEvent(a0)
        if should_process_theme_change(self, a0, include_style_change=True):
            self.updateUi()


class ColumnRecipients(BaseColumn):
    def __init__(
        self,
        wallet_functions: WalletFunctions,
        fx: FX,
        config: UserConfig,
        loop_in_thread: LoopInThread,
        allow_edit=True,
        parent: QWidget | None = None,
    ) -> None:
        """Initialize instance."""
        super().__init__(parent=parent, fx=fx)

        set_margins(
            self._layout,
            {
                Qt.Edge.LeftEdge: 0,
                Qt.Edge.TopEdge: 0,
                Qt.Edge.BottomEdge: 0,
            },
        )

        self.recipients = Recipients(
            wallet_functions=wallet_functions,
            network=fx.config.network,
            allow_edit=allow_edit,
            fx=fx,
            header_widget=self.header_widget,
        )
        self.insert_middle_widget(self.recipients)
        self.setMinimumWidth(250)

    def updateUi(self) -> None:
        """UpdateUi."""
        self.recipients.updateUi()
        self.totals.c0.l2.setText(self.tr("Sending total:"))

    def close(self) -> bool:
        self.recipients.close()
        return super().close()


class ColumnSankey(BaseColumn):
    def __init__(
        self,
        wallet_functions: WalletFunctions,
        fx: FX,
        parent: QWidget | None = None,
    ) -> None:
        """Initialize instance."""
        super().__init__(parent=parent, fx=fx)

        set_margins(
            self._layout,
            {
                Qt.Edge.TopEdge: 0,
                Qt.Edge.BottomEdge: 0,
            },
        )

        self.header_widget.set_icon("flows.svg")

        self.sankey_bitcoin = SankeyBitcoin(network=fx.config.network, wallet_functions=wallet_functions)
        self.sankey_bitcoin.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self.insert_middle_widget(self.sankey_bitcoin)

    def updateUi(self) -> None:
        """UpdateUi."""
        self.header_widget.label_title.setText(self.tr("Diagram"))

    def is_available(self) -> bool:
        """Is available."""
        return self.sankey_bitcoin.has_data

    def close(self):
        """Close."""
        self.sankey_bitcoin.close()
        return super().close()


class ColumnFee(BaseColumn):
    def __init__(
        self,
        mempool_manager: MempoolManager,
        fx: FX,
        wallet_functions: WalletFunctions,
        tx_status: TxStatus,
        enable_approximate_fee_label: bool = True,
        fee_info: FeeInfo | None = None,
        allow_edit=True,
        is_viewer=False,
        parent: QWidget | None = None,
    ) -> None:
        """Initialize instance."""
        super().__init__(parent=parent, fx=fx)

        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)

        set_margins(
            self._layout,
            {
                Qt.Edge.RightEdge: 0,
                Qt.Edge.TopEdge: 0,
                Qt.Edge.BottomEdge: 0,
            },
        )

        self.fee_group = FeeGroup(
            wallet_functions=wallet_functions,
            mempool_manager=mempool_manager,
            fx=fx,
            config=fx.config,
            enable_approximate_fee_label=enable_approximate_fee_label,
            fee_info=fee_info,
            allow_edit=allow_edit,
            is_viewer=is_viewer,
            totals_box=self.totals,
            tx_status=tx_status,
        )
        self.insert_middle_widget(self.fee_group.groupBox_Fee, alignment=Qt.AlignmentFlag.AlignHCenter)

        self.nlocktime_group = NLocktimeGroupBox(self)
        self.nlocktime_group.set_allow_edit(allow_edit)
        self.nlocktime_group.setHidden(True)
        self._layout.insertWidget(2, self.nlocktime_group)

        self.toolbutton_advanced = QToolButton()
        self.toolbutton_advanced.setAutoRaise(True)
        self.toolbutton_advanced.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)

        self.menu_advanced = Menu(self)
        self.action_set_nlocktime = QAction(self)
        self.action_set_nlocktime.setCheckable(True)
        self.action_set_nlocktime.toggled.connect(self._on_nlocktime_toggled)
        self.menu_advanced.addAction(self.action_set_nlocktime)
        self.toolbutton_advanced.setMenu(self.menu_advanced)
        self.toolbutton_advanced.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.header_widget.h_laylout.addWidget(self.toolbutton_advanced)
        self.updateUi()

    def _on_nlocktime_toggled(self, checked: bool) -> None:
        """On nlocktime toggled."""
        self.nlocktime_group.setVisible(checked)

    def set_nlocktime(self, nlocktime: int | None, current_height: int) -> None:
        """Set nlocktime."""
        self.set_nlocktime_visibility(
            visible=nlocktime is not None,
            current_height=current_height,
            reset_on_hide=False,
        )
        self.nlocktime_group.set_locktime(nlocktime, current_height=current_height)

    def set_nlocktime_visibility(
        self, visible: bool, current_height: int, reset_on_hide: bool = True
    ) -> None:
        """Set nlocktime visibility without triggering menu handlers."""
        with QSignalBlocker(self.action_set_nlocktime):
            self.action_set_nlocktime.setChecked(visible)
        if not visible and reset_on_hide:
            self.nlocktime_group.set_locktime(None, current_height=current_height)
        self.nlocktime_group.setVisible(visible)

    def nlocktime(self) -> int | None:
        """Get nlocktime."""
        if not self.action_set_nlocktime.isChecked():
            return None
        return self.nlocktime_group.locktime()

    def updateUi(self) -> None:
        """UpdateUi."""
        title = self.tr("Mempool Fees")
        tx_status = self.fee_group.mempool_buttons.tx_status
        icon_text = sort_id_to_icon(tx_status.sort_id())
        if tx_status.confirmation_status in [TxConfirmationStatus.DRAFT, TxConfirmationStatus.PSBT]:
            icon_text = "lucide--external-link.svg"
            title = self.tr("Priority")
        elif tx_status.confirmation_status in [TxConfirmationStatus.LOCAL, TxConfirmationStatus.UNCONFIRMED]:
            title = self.tr("Mempool position")
        elif tx_status.confirmation_status == TxConfirmationStatus.CONFIRMED:
            if tx_status.confirmations() < 6:
                title = self.tr("Confirming...")
            else:
                title = self.tr("Confirmed")
        self.header_widget.set_icon(icon_text)
        self.header_widget.label_title.setText(title)
        self.toolbutton_advanced.setIcon(svg_tools.get_QIcon("bi--gear.svg"))
        self.action_set_nlocktime.setText(self.tr("Show nLocktime"))
        self.nlocktime_group.updateUi()
        self.fee_group.updateUi()

    def changeEvent(self, a0: QEvent | None) -> None:
        """Refresh toolbar SVGs when the app theme changes."""
        super().changeEvent(a0)
        if should_process_theme_change(self, a0, include_style_change=True):
            self.updateUi()
