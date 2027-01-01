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

import datetime

import bdkpython as bdk
from PyQt6.QtCore import QPointF
from pytestqt.qtbot import QtBot

from bitcoin_safe.gui.qt.wallet_balance_chart import BalanceChart, ChartPoint


def test_balance_chart_keeps_value_axis_non_negative(qtbot: QtBot) -> None:
    chart = BalanceChart(network=bdk.Network.REGTEST, btc_symbol="tBTC")
    qtbot.addWidget(chart)

    chart.value_axis.setRange(-1, 2)

    assert chart.value_axis.min() == 0
    assert chart.value_axis.max() == 3


def test_balance_chart_handles_pre_epoch_dates(qtbot: QtBot) -> None:
    chart = BalanceChart(network=bdk.Network.REGTEST, btc_symbol="tBTC")
    qtbot.addWidget(chart)

    chart.update_chart([ChartPoint(x=0.0, y=1.0, id="genesis")])
    start = datetime.datetime(1969, 12, 31, 12, 0, 0)
    end = datetime.datetime(1970, 1, 2, 12, 0, 0)
    chart.set_time_range(start, end)
    chart._on_time_axis_range_changed(chart.datetime_axis.min(), chart.datetime_axis.max())
    assert chart._qdatetime_to_datetime(chart.datetime_axis.min()) == start
    assert chart._qdatetime_to_datetime(chart.datetime_axis.max()) == end

    chart.reset_zoom()
    full_range = chart.get_full_range()
    assert full_range is not None
    full_start, full_end = full_range
    assert chart._datetime_to_qdatetime(full_start).toSecsSinceEpoch() <= 0
    assert chart._datetime_to_qdatetime(full_end).toSecsSinceEpoch() >= 0


def test_balance_chart_fill_follows_steps_and_clears(qtbot: QtBot) -> None:
    chart = BalanceChart(network=bdk.Network.REGTEST, btc_symbol="tBTC")
    qtbot.addWidget(chart)
    chart.resize(640, 300)
    chart.show()
    now = datetime.datetime.now().timestamp()
    points = [ChartPoint(now - 7200, 1.0, "first"), ChartPoint(now - 3600, 0.4, "second")]
    chart.update_chart(points)
    chart.value_axis.setRange(0.25, 1.1)
    qtbot.wait(50)

    def pixel(y: float):
        position = chart.chart.mapToPosition(QPointF((now - 2700) * 1000, y), chart.line_series)
        return chart.chart_view.mapFromScene(chart.chart.mapToScene(position))

    inside = pixel(0.3)
    above = pixel(0.8)
    filled = chart.chart_view.viewport().grab().toImage()
    chart.update_chart([])
    qtbot.wait(50)
    cleared = chart.chart_view.viewport().grab().toImage()
    assert filled.pixelColor(inside) != cleared.pixelColor(inside)
    assert filled.pixelColor(above) == cleared.pixelColor(above)
