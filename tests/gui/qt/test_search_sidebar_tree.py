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

from pytestqt.qtbot import QtBot

from bitcoin_safe.gui.qt.sidebar.search_sidebar_tree import SearchSidebarTree
from bitcoin_safe.gui.qt.sidebar.search_tree_view import ResultItem, SearchTreeView
from bitcoin_safe.gui.qt.sidebar.sidebar_tree import SidebarTree


def test_search_sidebar_tree_hides_empty_search_shell(qtbot: QtBot) -> None:
    sidebar = SidebarTree[str](show_stack=True)
    qtbot.addWidget(sidebar)

    search_view = SearchTreeView(
        do_search=lambda _text: ResultItem(""), parent=sidebar, search_box_on_bottom=True
    )
    wrapper = SearchSidebarTree(sidebar_tree=sidebar, search_view=search_view)
    qtbot.addWidget(wrapper)
    wrapper.resize(400, 400)
    wrapper.show()

    assert not search_view.isVisible()
    assert search_view.parentWidget() is sidebar
    assert search_view.lineEdit().parentWidget() is wrapper.bottom_controls_container
    assert search_view.resultsView().parentWidget() is sidebar.left_panel
