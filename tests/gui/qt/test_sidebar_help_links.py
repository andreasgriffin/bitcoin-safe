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

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QPalette
from PyQt6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from bitcoin_safe.gui.qt.sidebar.help_links import SidebarHelpLinks
from bitcoin_safe.gui.qt.sidebar.search_sidebar_tree import SearchSidebarTree
from bitcoin_safe.gui.qt.sidebar.search_tree_view import ResultItem, SearchTreeView
from bitcoin_safe.gui.qt.sidebar.sidebar_tree import SidebarTree
from bitcoin_safe.theme import create_dark_palette, create_light_palette


def test_sidebar_help_links_above_search_and_remain_available(qtbot: QtBot) -> None:
    sidebar = SidebarTree[str](show_stack=True)
    search = SearchTreeView(do_search=lambda _text: ResultItem(""), parent=sidebar)
    wrapper = SearchSidebarTree(sidebar_tree=sidebar, search_view=search)
    qtbot.addWidget(wrapper)
    links = SidebarHelpLinks(wrapper.bottom_controls_container)
    wrapper.bottom_controls_layout.insertWidget(0, links)
    wrapper.resize(500, 400)
    wrapper.show()

    assert links.isVisible()
    assert links.geometry().bottom() < search.lineEdit().geometry().top()
    assert links.consulting_button.x() == links.community_button.x() == links.donate_button.x()
    assert links.consulting_button.geometry().bottom() < links.community_button.y()
    assert links.community_button.geometry().bottom() < links.donate_button.y()
    search.lineEdit().setText("wallet")
    assert links.isVisible()

    for button, signal in (
        (links.consulting_button, links.consulting_clicked),
        (links.community_button, links.community_clicked),
        (links.donate_button, links.donate_clicked),
    ):
        with qtbot.waitSignal(signal, timeout=1000):
            qtbot.mouseClick(button, Qt.MouseButton.LeftButton)


def test_sidebar_help_icons_follow_app_theme(qtbot: QtBot, qapp: QApplication) -> None:
    links = SidebarHelpLinks()
    qtbot.addWidget(links)
    links.show()
    original_palette = qapp.palette()
    try:
        for palette, expected in ((create_light_palette(), 0), (create_dark_palette(), 255)):
            qapp.setPalette(palette)
            qapp.processEvents()
            for button in (links.consulting_button, links.community_button, links.donate_button):
                assert button.palette().color(QPalette.ColorRole.ButtonText).red() == expected
            for button in (
                links.consulting_button,
                links.community_button,
                links.donate_button,
            ):
                image = button.icon().pixmap(QSize(16, 16)).toImage()
                colors = [
                    image.pixelColor(x, y)
                    for x in range(image.width())
                    for y in range(image.height())
                    if image.pixelColor(x, y).alpha() > 128
                ]
                assert colors
                assert all(color.red() == expected for color in colors)
    finally:
        qapp.setPalette(original_palette)
