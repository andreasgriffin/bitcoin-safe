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

from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QApplication, QComboBox

from bitcoin_safe.gui.qt.util import create_category_circle, create_color_circle


def test_category_circle_matches_combobox_icon_size(qapp: QApplication) -> None:
    combo = QComboBox()
    circle = create_category_circle(QColor("red"))

    assert circle.pixmap(24, 24).size() == combo.iconSize()


def test_color_circle_cache(qapp: QApplication) -> None:
    color = QColor(120, 150, 180)
    circle = create_color_circle(color)

    assert circle.cacheKey() == create_color_circle(QColor(color)).cacheKey()
    assert circle.cacheKey() != create_color_circle(QColor(120, 150, 180, 201)).cacheKey()
    assert circle.cacheKey() != create_color_circle(color, size=18).cacheKey()
    assert circle.cacheKey() != create_color_circle(color, margin=2).cacheKey()
    assert circle.pixmap(24, 24).toImage().pixelColor(12, 12) == color
