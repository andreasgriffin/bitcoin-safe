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
from PyQt6.QtCore import QSize
from PyQt6.QtGui import QColor, QIcon, QPixmap
from PyQt6.QtWidgets import QApplication, QComboBox, QStyleOption

from bitcoin_safe.gui.qt.util import create_category_circle, create_color_circle


def test_category_circle_matches_combobox_icon_size(qapp: QApplication) -> None:
    combo = QComboBox()
    circle = create_category_circle(QColor("red"))

    assert circle.actualSize(combo.iconSize()) == combo.iconSize()


@pytest.mark.parametrize("mode", [QIcon.Mode.Disabled, QIcon.Mode.Active, QIcon.Mode.Selected])
@pytest.mark.parametrize("state", [QIcon.State.Off, QIcon.State.On])
def test_color_circle_uses_style_for_icon_modes(
    qapp: QApplication, mode: QIcon.Mode, state: QIcon.State
) -> None:
    circle = create_category_circle(QColor("red"))
    size = QComboBox().iconSize()
    normal = circle.pixmap(size, 2.0)
    option = QStyleOption()
    option.palette = qapp.palette()
    style = qapp.style()
    if style is None:
        pytest.skip("No application style available")
    expected = style.generatedIconPixmap(mode, normal, option)
    actual = circle.pixmap(size, 2.0, mode, state)

    assert actual.devicePixelRatio() == 2.0
    assert actual.toImage() == expected.toImage()


@pytest.mark.parametrize("scale", [1.0, 1.25, 2.0, 3.0])
def test_category_circle_respects_display_scale(qapp: QApplication, scale: float) -> None:
    size = QComboBox().iconSize()
    circle = create_category_circle(QColor("red"))
    pixmap = circle.pixmap(size, scale)

    assert pixmap.width() == pytest.approx(size.width() * scale, abs=1)
    assert pixmap.height() == pytest.approx(size.height() * scale, abs=1)
    assert pixmap.devicePixelRatio() == pytest.approx(scale, abs=1 / size.width())

    image = pixmap.toImage()
    center = image.pixelColor(
        image.width() // 2,
        image.height() // 2,
    )

    assert center.getRgb() == (255, 0, 0, 255)
    assert image.pixelColor(0, 0).alpha() == 0

    larger_pixmap = circle.pixmap(size + QSize(6, 6), scale)

    def circle_ratio(circle_pixmap: QPixmap) -> float:
        image = circle_pixmap.toImage()
        width = sum(image.pixelColor(x, image.height() // 2).alpha() > 127 for x in range(image.width()))
        return width / image.width()

    assert 0.5 < circle_ratio(pixmap) < 0.8
    assert circle_ratio(pixmap) == pytest.approx(circle_ratio(larger_pixmap), abs=0.1)


def test_color_circle_cache(qapp: QApplication) -> None:
    color = QColor(120, 150, 180)
    circle = create_color_circle(color)

    assert circle.cacheKey() == create_color_circle(QColor(color)).cacheKey()
    assert circle.cacheKey() != create_color_circle(QColor(120, 150, 180, 201)).cacheKey()
    assert circle.cacheKey() != create_color_circle(color, size=18).cacheKey()
    assert circle.cacheKey() != create_color_circle(color, margin=2).cacheKey()
    assert circle.pixmap(24, 24).toImage().pixelColor(12, 12) == color

    circle.setIsMask(True)
    assert not create_color_circle(color).isMask()
