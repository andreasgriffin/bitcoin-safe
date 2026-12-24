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
from typing import cast

from bitcoin_safe_lib.gui.qt.signal_tracker import SignalProtocol, SignalTracker
from PyQt6.QtCore import QSignalBlocker, pyqtSignal
from PyQt6.QtGui import QShowEvent
from PyQt6.QtWidgets import QComboBox

from bitcoin_safe.category_info import CategoryInfo
from bitcoin_safe.gui.qt.category_manager.category_core import (
    CategoryCore,
    prompt_new_category,
)
from bitcoin_safe.gui.qt.util import (
    category_color,
    configure_combobox_popup,
    create_category_circle,
    svg_tools,
)
from bitcoin_safe.signals import UpdateFilter, UpdateFilterReason

logger = logging.getLogger(__name__)


class CategoryComboBox(QComboBox):
    ADD_CATEGORY_DATA = object()
    MANAGE_CATEGORIES_DATA = object()
    manage_categories_requested = cast(SignalProtocol[[]], pyqtSignal())

    def __init__(
        self,
        category_core: CategoryCore | None = None,
        parent=None,
        defer_when_hidden: bool = False,
    ):
        """Initialize instance."""
        super().__init__(parent=parent)
        configure_combobox_popup(self)
        self._last_valid_index = -1
        self._defer_when_hidden = defer_when_hidden
        self._pending_update = False
        self.signnal_tracker = SignalTracker()
        self.set_category_core(category_core=category_core)

        # catch only user‐driven changes
        self.activated[int].connect(self._on_activated)

        # signals

    def showEvent(self, e: QShowEvent | None) -> None:
        """Populate deferred categories when first shown."""
        super().showEvent(e)
        if self._pending_update:
            self.update_content()

    def set_category_core(self, category_core: CategoryCore | None):
        """Set category core."""
        self.signnal_tracker.disconnect_all()
        self.category_core = category_core

        if self.category_core:
            self.signnal_tracker.connect(self.category_core.wallet_signals.updated, self.on_wallet_updated)
        self.update_content()

    def _get_category_infos(self) -> list[CategoryInfo]:
        """Get category infos."""
        d: list[CategoryInfo] = []
        for i in range(self.count()):
            data = self.itemData(i)
            if isinstance(data, CategoryInfo):
                d.append(data)
        return d

    def on_wallet_updated(self, update_filter: UpdateFilter):
        """On wallet updated."""
        if not self.category_core or self._pending_update:
            return
        my_categories = [info.category for info in self._get_category_infos()]

        wallet_categories = self.category_core.wallet.labels.categories
        if len(my_categories) != len(wallet_categories) or any(
            [
                my_category != wallet_category
                for my_category, wallet_category in zip(my_categories, wallet_categories, strict=False)
            ]
        ):
            self.update_content()

    def update_content(self):
        """Rebuild the list and reset to first real category."""
        if not self.category_core:
            return
        if self._defer_when_hidden and not self.isVisible():
            self._pending_update = True
            return
        self._pending_update = False
        with QSignalBlocker(self):
            self.clear()

            self.addItem("All", None)

            infos = self.category_core.wallet_signals.get_category_infos.emit() or []
            for info in infos:
                icon = create_category_circle(category_color(info.category))
                self.addItem(icon, info.category, info)

            self.addItem(
                svg_tools.get_QIcon("bi--plus-lg.svg"),
                self.tr("Add category"),
                self.ADD_CATEGORY_DATA,
            )
            self.addItem(
                svg_tools.get_QIcon("bi--gear-padded.svg"),
                self.tr("Manage Categories"),
                self.MANAGE_CATEGORIES_DATA,
            )

            if len(infos) == 1:
                first_category_index = 1  # "All" is at index 0
                super().setCurrentIndex(first_category_index)
            self._last_valid_index = self.currentIndex()

    def updateUi(self) -> None:
        """Refresh translated action labels."""
        for index in range(self.count()):
            data = self.itemData(index)
            if data is self.ADD_CATEGORY_DATA:
                self.setItemText(index, self.tr("Add category"))
            elif data is self.MANAGE_CATEGORIES_DATA:
                self.setItemText(index, self.tr("Manage Categories"))

    def _on_activated(self, index: int):
        """On activated."""
        data = self.itemData(index)
        if data is self.ADD_CATEGORY_DATA:
            # user clicked “Add category”
            self._on_add_category()
            # revert to last real category
            super().setCurrentIndex(self._last_valid_index)
        elif data is self.MANAGE_CATEGORIES_DATA:
            super().setCurrentIndex(self._last_valid_index)
            self.manage_categories_requested.emit()
        else:
            # valid category chosen → remember it
            self._last_valid_index = index
            # (optionally emit your own signal here)

    def _on_add_category(self):
        """On add category."""
        if not self.category_core:
            return
        category = prompt_new_category(self)
        if not category:
            return

        # assume add_category returns the new CategoryInfo
        self.category_core.add(category)
        self.update_content()

        self.select_item(category)

        self.category_core.wallet_signals.updated.emit(
            UpdateFilter(categories=[category], reason=UpdateFilterReason.CategoryChange)
        )

    def select_item(self, category: str):
        # find and select the newly created one
        """Select item."""
        for i in range(self.count()):
            if self.itemText(i) == category:
                super().setCurrentIndex(i)
                self._last_valid_index = i
                break
