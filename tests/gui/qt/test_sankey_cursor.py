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

import pytest
from PyQt6.QtCore import QEvent, QPointF, Qt
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import QApplication

from bitcoin_safe.gui.qt.sankey_widget import FlowIndex, FlowType, SankeyWidget


@pytest.mark.parametrize("show_tooltips", [False, True])
def test_cursor_marks_linked_sankey_labels(qapp: QApplication, show_tooltips: bool) -> None:
    diagram = SankeyWidget(show_tooltips=show_tooltips)
    diagram.resize(600, 300)
    linked_input = FlowIndex(FlowType.InFlow, 0)
    linked_output = FlowIndex(FlowType.OutFlow, 0)
    plain_output = FlowIndex(FlowType.OutFlow, 1)
    diagram.set(
        [100],
        [60, 40],
        labels={linked_input: "← Input\n100", linked_output: "60 →", plain_output: "40"},
        tooltips={linked_input: "Input"},
        clickable_labels={linked_input, linked_output},
    )
    diagram.show()
    qapp.processEvents()

    def move_to(position: QPointF) -> None:
        event = QMouseEvent(
            QEvent.Type.MouseMove,
            position,
            QPointF(diagram.mapToGlobal(position.toPoint())),
            Qt.MouseButton.NoButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(diagram, event)

    assert len(diagram.text_rects) == 3
    for rect, flow_index in diagram.text_rects:
        move_to(rect.center())
        expected = (
            Qt.CursorShape.PointingHandCursor
            if flow_index in {linked_input, linked_output}
            else Qt.CursorShape.ArrowCursor
        )
        assert diagram.cursor().shape() == expected

    move_to(QPointF(300, 150))
    assert diagram.cursor().shape() == Qt.CursorShape.ArrowCursor
    diagram.close()
