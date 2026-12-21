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

from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
from dataclasses import dataclass
from enum import Enum
from functools import lru_cache
from pathlib import Path
from typing import cast

from bitcoin_safe_lib.async_tools.loop_in_thread import LoopInThread, MultipleStrategy
from bitcoin_safe_lib.gui.qt.signal_tracker import SignalProtocol, SignalTracker
from bitcoin_safe_lib.proxy_info import ProxyInfo
from bitcoin_safe_lib.time_util import AgeStyle, age
from PyQt6.QtCore import QEvent, QLocale, QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QFont,
    QHideEvent,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QRadialGradient,
)
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from bitcoin_safe.client import ProgressInfo
from bitcoin_safe.config import UserConfig
from bitcoin_safe.constants import APP_NAME
from bitcoin_safe.geoip_rough import RoughGeoIpDatabase
from bitcoin_safe.gui.qt.website import website_url
from bitcoin_safe.network_config import Peer
from bitcoin_safe.network_utils import (
    get_host_and_port,
    is_ip_address,
    resolve_host_addresses_async,
)
from bitcoin_safe.pythonbdk_types import BlockchainType
from bitcoin_safe.util import resource_path

from .cbf_progress_bar import CBFProgressBar
from .icon_label import IconLabel
from .styled_card_frame import BaseBorderCardFrame
from .util import get_neutral_surface_colors, should_process_theme_change

logger = logging.getLogger(__name__)


class PeerSource(Enum):
    p2p_listener = "p2p_listener"
    cbf = "cbf"
    node = "node"
    server = "server"


@dataclass(frozen=True)
class PeerMapPoint:
    latitude: float
    longitude: float
    host: str
    source: PeerSource
    country_code: str | None = None
    label: str | None = None
    tx_rate: float | None = None


class WorldPeerMapWidget(QWidget):
    """Map card that renders land polygons and peer points."""

    _LAND_POLYGONS_CACHE: list[list[tuple[float, float]]] | None = None
    _LAND_FILE = Path(resource_path("data", "world_land_110m_simplified_v1.json"))
    _LONGITUDE_SPAN = 360.0
    _ANTARCTICA_MAX_LATITUDE = -60.0
    _MAP_MAX_LATITUDE = 85.0
    _MAP_MIN_LATITUDE = -58.0

    _OCEAN_TOP = QColor(18, 27, 46, 0)
    _OCEAN_BOTTOM = QColor(13, 19, 34, 0)
    _OCEAN_GLOW = QColor(82, 120, 182, 0)
    _LAND_FILL = QColor(150, 150, 150, 220)
    _LAND_OUTLINE = QColor(209, 220, 236, 0)
    _LAND_SHADOW = QColor(8, 14, 24, 0)
    _GRID_LINE = QColor(157, 182, 220, 0)
    _P2P_COLOR = QColor("#50C2FF")
    _CBF_COLOR = QColor("#F4A259")
    _NODE_COLOR = QColor("#458500")
    _TRANSPARENT = QColor(0, 0, 0, 0)
    _LAND_SHADOW_FILL = QColor(0, 0, 0, 50)
    _POINT_RING_COLOR = QColor(255, 255, 255, 220)

    _MAP_BORDER = QColor(92, 115, 155, 0)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent=parent)
        self._points: list[PeerMapPoint] = []
        self._hovered_point_index: int | None = None
        self.setMinimumHeight(220)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setMouseTracking(True)

    @staticmethod
    def _is_visible(color: QColor) -> bool:
        return color.alpha() > 0

    @classmethod
    def _is_antarctica_polygon(cls, points: list[tuple[float, float]]) -> bool:
        return max(latitude for _, latitude in points) <= cls._ANTARCTICA_MAX_LATITUDE

    @classmethod
    def _latitude_span(cls) -> float:
        return max(1e-9, cls._MAP_MAX_LATITUDE - cls._MAP_MIN_LATITUDE)

    @classmethod
    def _map_aspect_ratio(cls) -> float:
        # Preserve equirectangular scale when map latitude bounds are clipped.
        return cls._LONGITUDE_SPAN / cls._latitude_span()

    @classmethod
    def _load_land_polygons(cls) -> list[list[tuple[float, float]]]:
        if cls._LAND_POLYGONS_CACHE is not None:
            return cls._LAND_POLYGONS_CACHE

        try:
            payload = json.loads(cls._LAND_FILE.read_text(encoding="utf-8"))
            polygons_payload = payload.get("polygons", [])
            polygons: list[list[tuple[float, float]]] = []
            for polygon in polygons_payload:
                if not isinstance(polygon, list) or len(polygon) < 4:
                    continue

                points: list[tuple[float, float]] = []
                for point in polygon:
                    if not isinstance(point, list) or len(point) < 2:
                        continue
                    try:
                        lon = float(point[0])
                        lat = float(point[1])
                    except Exception:
                        continue
                    points.append((lon, lat))

                if len(points) >= 4 and not cls._is_antarctica_polygon(points):
                    polygons.append(points)

            cls._LAND_POLYGONS_CACHE = polygons
        except Exception:
            logger.exception("Could not load world land polygons from %s", cls._LAND_FILE)
            cls._LAND_POLYGONS_CACHE = []

        return cls._LAND_POLYGONS_CACHE

    def set_points(self, points: list[PeerMapPoint]) -> None:
        self._points = points
        self.update()

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, a0: int) -> int:
        return max(180, int(a0 / self._map_aspect_ratio()))

    def _to_widget(self, longitude: float, latitude: float, rect: QRectF) -> QPointF:
        x = rect.left() + ((longitude + 180.0) / self._LONGITUDE_SPAN) * rect.width()
        clamped_latitude = max(self._MAP_MIN_LATITUDE, min(self._MAP_MAX_LATITUDE, latitude))
        y = rect.top() + ((self._MAP_MAX_LATITUDE - clamped_latitude) / self._latitude_span()) * rect.height()
        return QPointF(x, y)

    def _land_path(self, map_rect: QRectF) -> QPainterPath:
        path = QPainterPath()
        for polygon in self._load_land_polygons():
            if not polygon:
                continue

            start = self._to_widget(polygon[0][0], polygon[0][1], map_rect)
            path.moveTo(start)
            for longitude, latitude in polygon[1:]:
                path.lineTo(self._to_widget(longitude, latitude, map_rect))
            path.closeSubpath()
        return path

    def _draw_background(self, painter: QPainter, map_rect: QRectF) -> None:
        if not (
            self._is_visible(self._OCEAN_TOP)
            or self._is_visible(self._OCEAN_BOTTOM)
            or self._is_visible(self._OCEAN_GLOW)
        ):
            return

        ocean_gradient = QLinearGradient(map_rect.left(), map_rect.top(), map_rect.left(), map_rect.bottom())
        ocean_gradient.setColorAt(0.0, self._OCEAN_TOP)
        ocean_gradient.setColorAt(1.0, self._OCEAN_BOTTOM)
        painter.fillRect(map_rect, ocean_gradient)

        glow_gradient = QRadialGradient(
            QPointF(map_rect.center().x(), map_rect.top() + map_rect.height() * 0.28),
            map_rect.width() * 0.52,
        )
        glow_gradient.setColorAt(0.0, self._OCEAN_GLOW)
        glow_gradient.setColorAt(1.0, self._TRANSPARENT)
        painter.fillRect(map_rect, glow_gradient)

    def _draw_grid(self, painter: QPainter, map_rect: QRectF) -> None:
        if not self._is_visible(self._GRID_LINE):
            return
        grid_pen = QPen(self._GRID_LINE, 1)
        painter.setPen(grid_pen)
        for lat in (-60, -30, 0, 30, 60):
            y = self._to_widget(0, lat, map_rect).y()
            painter.drawLine(QPointF(map_rect.left(), y), QPointF(map_rect.right(), y))
        for lon in (-120, -60, 0, 60, 120):
            x = self._to_widget(lon, 0, map_rect).x()
            painter.drawLine(QPointF(x, map_rect.top()), QPointF(x, map_rect.bottom()))

    def _draw_land(self, painter: QPainter, map_rect: QRectF) -> None:
        if not (
            self._is_visible(self._LAND_FILL)
            or self._is_visible(self._LAND_OUTLINE)
            or self._is_visible(self._LAND_SHADOW)
        ):
            return

        land = self._land_path(map_rect)

        if self._is_visible(self._LAND_SHADOW):
            shadow_pen = QPen(self._LAND_SHADOW, 1.6)
            painter.setPen(shadow_pen)
            painter.setBrush(self._LAND_SHADOW_FILL)
            painter.save()
            painter.translate(0.0, 1.4)
            painter.drawPath(land)
            painter.restore()

        if self._is_visible(self._LAND_OUTLINE):
            painter.setPen(QPen(self._LAND_OUTLINE, 1.0))
        else:
            painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._LAND_FILL)
        painter.drawPath(land)

    def _point_color(self, source: PeerSource) -> QColor:
        if source == PeerSource.p2p_listener:
            return self._P2P_COLOR
        if source == PeerSource.cbf:
            return self._CBF_COLOR
        if source == PeerSource.server:
            return self._CBF_COLOR
        return self._NODE_COLOR

    def _point_radius(self, point: PeerMapPoint) -> float:
        return 8.0

    def _hover_radius(self, point: PeerMapPoint) -> float:
        return self._point_radius(point) + 4.0

    def _point_center(self, point: PeerMapPoint, map_rect: QRectF) -> QPointF:
        return self._to_widget(point.longitude, point.latitude, map_rect)

    def _tooltip_for_point(self, point: PeerMapPoint) -> str:
        source_label = point.label or ""
        if point.source == PeerSource.p2p_listener:
            source_label = self.tr("P2P listener peer")
        if point.source == PeerSource.node:
            source_label = self.tr("Bitcoin node")
        if point.source == PeerSource.cbf:
            source_label = self.tr("CBF peer")
        if point.source == PeerSource.server:
            source_label = point.label or self.tr("Server")

        country = self._country_name(point.country_code)
        endpoint_label = self.tr("IP") if is_ip_address(point.host) else self.tr("Host")
        tx_rate = ""
        if point.source == PeerSource.p2p_listener and point.tx_rate is not None:
            tx_rate = self.tr("\nReceived: {rate:.2f} txs/s").format(rate=point.tx_rate)
        return self.tr("{source}\n{endpoint_label}: {ip}\nCountry: {country}{tx_rate}").format(
            source=source_label,
            endpoint_label=endpoint_label,
            ip=point.host,
            country=country,
            tx_rate=tx_rate,
        )

    def _country_name(self, country_code: str | None) -> str:
        if not country_code:
            return self.tr("Unknown")

        normalized = country_code.strip().upper()
        country = QLocale.codeToCountry(normalized)
        if country == QLocale.Country.AnyCountry:
            return normalized

        country_name = QLocale.territoryToString(country)
        return country_name if country_name else normalized

    def _point_index_at_position(self, position: QPointF, map_rect: QRectF) -> int | None:
        for index in reversed(self._paint_order_indices()):
            point = self._points[index]
            center = self._point_center(point, map_rect)
            hover_radius = self._hover_radius(point)
            dx = position.x() - center.x()
            dy = position.y() - center.y()
            if dx * dx + dy * dy <= hover_radius * hover_radius:
                return index
        return None

    def _paint_order_indices(self) -> list[int]:
        """Paint nodes first so peer markers remain visible above them."""
        return sorted(
            range(len(self._points)), key=lambda index: self._points[index].source != PeerSource.node
        )

    def _draw_points(self, painter: QPainter, map_rect: QRectF) -> None:
        for index in self._paint_order_indices():
            point = self._points[index]
            center = self._point_center(point, map_rect)
            color = self._point_color(point.source)

            if point.source == PeerSource.node:
                painter.setPen(QPen(self._POINT_RING_COLOR, 0.8))
                painter.setBrush(color)
                painter.drawEllipse(center, 3.2, 3.2)
            else:
                # Other points: glow + outer ring
                glow = QColor(color)
                glow.setAlpha(88)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(glow)
                radius = self._point_radius(point)
                painter.drawEllipse(center, radius, radius)

                painter.setPen(QPen(self._POINT_RING_COLOR, 1.2))
                painter.setBrush(color)
                painter.drawEllipse(center, 3.8, 3.8)

    def _fit_map_rect(self, frame_rect: QRectF) -> QRectF:
        aspect_ratio = self._map_aspect_ratio()
        available_ratio = frame_rect.width() / frame_rect.height()
        if available_ratio >= aspect_ratio:
            map_height = frame_rect.height()
            map_width = map_height * aspect_ratio
        else:
            map_width = frame_rect.width()
            map_height = map_width / aspect_ratio

        left = frame_rect.center().x() - map_width / 2.0
        top = frame_rect.center().y() - map_height / 2.0
        return QRectF(left, top, map_width, map_height)

    def paintEvent(self, a0: QPaintEvent | None) -> None:
        super().paintEvent(a0)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        frame_rect = QRectF(self.rect().adjusted(1, 1, -1, -1))
        map_rect = self._fit_map_rect(frame_rect)
        rounded = QPainterPath()
        rounded.addRoundedRect(map_rect, 14.0, 14.0)

        painter.save()
        painter.setClipPath(rounded)
        self._draw_background(painter, map_rect)
        self._draw_grid(painter, map_rect)
        self._draw_land(painter, map_rect)
        self._draw_points(painter, map_rect)
        painter.restore()

        if self._is_visible(self._MAP_BORDER):
            painter.setPen(QPen(self._MAP_BORDER, 1.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(map_rect, 14.0, 14.0)

    def mouseMoveEvent(self, a0: QMouseEvent | None) -> None:
        if a0 is None:
            super().mouseMoveEvent(a0)
            return

        frame_rect = QRectF(self.rect().adjusted(1, 1, -1, -1))
        map_rect = self._fit_map_rect(frame_rect)
        position = a0.position()
        if not map_rect.contains(position):
            self._hovered_point_index = None
            self.setToolTip("")
            QToolTip.hideText()
            super().mouseMoveEvent(a0)
            return

        point_index = self._point_index_at_position(position, map_rect)
        if point_index is None:
            self._hovered_point_index = None
            self.setToolTip("")
            QToolTip.hideText()
            super().mouseMoveEvent(a0)
            return

        if point_index != self._hovered_point_index:
            self._hovered_point_index = point_index
            tooltip_text = self._tooltip_for_point(self._points[point_index])
            self.setToolTip(tooltip_text)
            QToolTip.showText(a0.globalPosition().toPoint(), tooltip_text, self)

        super().mouseMoveEvent(a0)

    def hideEvent(self, a0: QHideEvent | None) -> None:
        self._hovered_point_index = None
        QToolTip.hideText()
        super().hideEvent(a0)


class NetworkMapWidgetMode(Enum):
    cbf_initial_sync = "cbf_initial_sync"
    tools_tab = "tools_tab"


class WalletSyncProgressCard(BaseBorderCardFrame):
    def __init__(
        self,
        config: UserConfig,
        parent: QWidget | None = None,
        wallet_title: str | None = None,
    ) -> None:
        super().__init__(parent=parent)
        self.refresh_style()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        self.wallet_title_label = QLabel(self)
        title_font = QFont(self.wallet_title_label.font())
        title_font.setBold(True)
        self.wallet_title_label.setFont(title_font)
        self.wallet_title_label.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.wallet_title_label.setVisible(bool(wallet_title))
        layout.addWidget(self.wallet_title_label)

        self.progress_label = QLabel(self)
        progress_font = QFont(self.progress_label.font())
        progress_font.setPointSize(max(12, progress_font.pointSize() + 1))
        progress_font.setBold(True)
        self.progress_label.setFont(progress_font)
        self.progress_label.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self.progress_label)

        self.progress_bar = CBFProgressBar(config=config, show_rich_infos=False, parent=self)
        layout.addWidget(self.progress_bar)

        self.timings_label = QLabel(self)
        self.timings_label.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self.timings_label)

        self.set_wallet_title(wallet_title)
        self.set_progress_info(None)

    def set_wallet_title(self, wallet_title: str | None) -> None:
        text = (wallet_title or "").strip()
        self.wallet_title_label.setVisible(bool(text))
        self.wallet_title_label.setText(text)

    def set_progress_info(self, progress_info: ProgressInfo | None) -> None:
        if not progress_info:
            self.progress_label.setText(self.tr("Preparing private sync…"))
            self.progress_bar.setValue(0)
            self.timings_label.setText("")
            return

        percent = int(progress_info.progress * 100)
        if progress_info.status_msg:
            progress_message = progress_info.status_msg
        else:
            progress_message = self.tr("Sync progress: {percent}%").format(percent=percent)
        self.progress_label.setText(progress_message)
        self.progress_bar._set_progress_info(progress_info)
        self.timings_label.setText(
            self.tr("Elapsed: {elapsed} | Remaining: {remaining}").format(
                elapsed=age(progress_info.passed_time, style=AgeStyle.PLAIN),
                remaining=age(progress_info.remaining_time, style=AgeStyle.PLAIN),
            )
        )


class NetworkMapWidget(QWidget):
    """Reusable network map widget for both wallet-local and global tool views."""

    _PRIVACY_INFO_URL = "https://bitcoin-safe.org/knowledge/compact-block-filters/"
    signal_request_open_network_settings = cast(SignalProtocol[[]], pyqtSignal())

    def __init__(
        self,
        config: UserConfig,
        mode: NetworkMapWidgetMode = NetworkMapWidgetMode.cbf_initial_sync,
        loop_in_thread: LoopInThread | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent=parent)
        self.config = config
        self.mode = mode
        self.signal_tracker = SignalTracker()
        self.loop_in_thread = loop_in_thread or LoopInThread()
        self._owns_loop_in_thread = loop_in_thread is None

        self.geoip = RoughGeoIpDatabase()
        self._p2p_connections: list[Peer] = []
        self._p2p_tx_rates: dict[Peer, float] = {}
        self._p2p_total_tx_rate = 0.0
        self._nodes: set[Peer] = set()
        self._cbf_peer_hosts: list[str] = []
        self._cbf_peer_count: int = 0
        self._last_progress_info: ProgressInfo | None = None
        self._wallet_progress_cards: dict[str, WalletSyncProgressCard] = {}
        self._resolved_server_host: str | None = None
        self._server_resolution_pending = False
        self._server_resolution_request: tuple[str, str | None] | None = None
        self._server_config_key: tuple[BlockchainType, str | None, str | None] | None = None

        self._build_ui()
        self.set_network_config()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 12)
        layout.setSpacing(12)

        self.title_label = QLabel(self)
        title_font = QFont(self.title_label.font())
        title_font.setPointSize(max(15, title_font.pointSize() + 3))
        title_font.setBold(True)
        self.title_label.setFont(title_font)
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        self.subtitle_label = QLabel(self)
        self.subtitle_label.setWordWrap(True)
        self.subtitle_label.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        self.privacy_help_label = IconLabel(parent=self)
        self.privacy_help_label.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        self.privacy_help_label.textLabel.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.privacy_help_label.textLabel.setWordWrap(False)

        self.server_info_label = QLabel(self)
        self.server_info_label.setWordWrap(True)
        self.server_info_label.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        self.network_settings_hint_label = QLabel(self)
        self.network_settings_hint_label.setWordWrap(True)
        self.network_settings_hint_label.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        self.network_settings_button = QPushButton(self)
        self.network_settings_button.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.network_settings_button.clicked.connect(self._open_network_settings)

        self.network_settings_row = QVBoxLayout()
        self.network_settings_row.setContentsMargins(0, 0, 0, 0)
        self.network_settings_row.setSpacing(6)
        self.network_settings_row.addWidget(self.network_settings_hint_label)
        self.network_settings_row.addWidget(
            self.network_settings_button, alignment=Qt.AlignmentFlag.AlignHCenter
        )

        self.map_widget = WorldPeerMapWidget(parent=self)

        self.local_progress_card = WalletSyncProgressCard(config=self.config, parent=self)
        self.progress_label = self.local_progress_card.progress_label
        self.progress_bar = self.local_progress_card.progress_bar
        self.timings_label = self.local_progress_card.timings_label

        self.wallet_progress_section = QWidget(self)
        wallet_progress_section_layout = QVBoxLayout(self.wallet_progress_section)
        wallet_progress_section_layout.setContentsMargins(0, 0, 0, 0)
        wallet_progress_section_layout.setSpacing(8)
        self.wallet_progress_title_label = QLabel(self.wallet_progress_section)
        self.wallet_progress_title_label.setVisible(False)
        wallet_progress_section_layout.addWidget(self.wallet_progress_title_label)
        self.wallet_progress_cards_container = QWidget(self.wallet_progress_section)
        self.wallet_progress_cards_layout = QVBoxLayout(self.wallet_progress_cards_container)
        self.wallet_progress_cards_layout.setContentsMargins(0, 0, 0, 0)
        self.wallet_progress_cards_layout.setSpacing(8)
        wallet_progress_section_layout.addWidget(self.wallet_progress_cards_container)

        self.progress_empty_label = QLabel(self.wallet_progress_section)
        self.progress_empty_label.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.progress_empty_label.setVisible(False)
        wallet_progress_section_layout.addWidget(self.progress_empty_label)

        legend_layout = QHBoxLayout()
        self.peer_legend_label = IconLabel(parent=self)
        self.cbf_legend_label = IconLabel(parent=self)
        self.server_legend_label = IconLabel(parent=self)
        self.node_legend_label = IconLabel(parent=self)
        legend_layout.addStretch()
        legend_layout.addWidget(self.peer_legend_label)
        legend_layout.addWidget(self.cbf_legend_label)
        legend_layout.addWidget(self.server_legend_label)
        legend_layout.addWidget(self.node_legend_label)
        legend_layout.addStretch()

        self.legend_divider = QFrame(self)
        self.legend_divider.setFrameShape(QFrame.Shape.HLine)

        layout.addStretch(1)
        layout.addWidget(self.title_label)
        layout.addWidget(self.subtitle_label)
        layout.addWidget(self.privacy_help_label, alignment=Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self.server_info_label)
        layout.addLayout(self.network_settings_row)
        layout.addWidget(self.map_widget)
        layout.addWidget(self.local_progress_card)
        layout.addWidget(self.wallet_progress_section)
        layout.addWidget(self.legend_divider)
        layout.addLayout(legend_layout)
        layout.addStretch(1)

        self.updateUi()

    def set_network_config(self) -> None:
        server_name = self._configured_server_name()
        config_key = (
            self.config.network_config.server_type,
            server_name,
            self.config.network_config.proxy_url,
        )
        if config_key == self._server_config_key:
            return

        self._server_config_key = config_key
        self._resolved_server_host = None
        self._server_resolution_pending = False
        self._server_resolution_request = None

        host = None
        if server_name:
            host, _port = get_host_and_port(server_name)

        if host:
            if self.geoip.lookup_host(host):
                self._resolved_server_host = host
            elif not is_ip_address(host):
                self._server_resolution_pending = True
                self._server_resolution_request = (host, self.config.network_config.proxy_url)
                self.loop_in_thread.run_task(
                    self._resolve_server_host_async(host),
                    on_success=self._on_server_host_resolved,
                    key=f"{id(self)}-network-map-resolve",
                    multiple_strategy=MultipleStrategy.CANCEL_OLD_TASK,
                )

        self.updateUi()

    def set_progress_info(self, progress_info: ProgressInfo) -> None:
        self._last_progress_info = progress_info
        self.local_progress_card.set_progress_info(progress_info)

    def set_p2p_listener_peers(
        self, connections: list[Peer], tx_rates: dict[Peer, float] | None = None
    ) -> None:
        self.set_peer_data(p2p_connections=connections, tx_rates=tx_rates)

    def set_nodes(self, nodes: set[Peer]) -> None:
        self.set_peer_data(nodes=nodes)

    def set_cbf_peer_hosts(self, peer_hosts: list[str]) -> None:
        self.set_peer_data(cbf_peer_hosts=peer_hosts)

    def set_cbf_peer_count(self, count: int) -> None:
        self.set_peer_data(cbf_peer_count=count)

    def set_peer_data(
        self,
        p2p_connections: list[Peer] | None = None,
        nodes: set[Peer] | None = None,
        cbf_peer_hosts: list[str] | None = None,
        cbf_peer_count: int | None = None,
        tx_rates: dict[Peer, float] | None = None,
    ) -> None:
        if p2p_connections is not None:
            self._p2p_connections = list(p2p_connections)
            self._p2p_tx_rates = dict(tx_rates or {})
            self._p2p_total_tx_rate = sum(self._p2p_tx_rates.values())
        if nodes is not None:
            self._nodes = set(nodes)
        if cbf_peer_hosts is not None:
            self._cbf_peer_hosts = list(cbf_peer_hosts)
        if cbf_peer_count is not None:
            self._cbf_peer_count = max(0, cbf_peer_count)
        self._refresh_points_and_legend()

    def set_wallet_progress(
        self,
        wallet_id: str,
        wallet_title: str,
        progress_info: ProgressInfo,
    ) -> None:
        self._update_wallet_progress_card(wallet_id, wallet_title, progress_info)
        self._update_copy()
        self._sync_wallet_progress_visibility()

    def set_wallet_progresses(self, progresses: dict[str, tuple[str, ProgressInfo]]) -> None:
        """Update wallet cards in place and remove cards for closed/inactive wallets."""
        for wallet_id in self._wallet_progress_cards.keys() - progresses.keys():
            card = self._wallet_progress_cards.pop(wallet_id)
            card.hide()
            card.setParent(None)
            card.hide()

        for wallet_id, (wallet_title, progress_info) in progresses.items():
            self._update_wallet_progress_card(wallet_id, wallet_title, progress_info)

        self._update_copy()
        self._sync_wallet_progress_visibility()

    def _update_wallet_progress_card(
        self, wallet_id: str, wallet_title: str, progress_info: ProgressInfo
    ) -> None:
        card = self._wallet_progress_cards.get(wallet_id)
        if card is None:
            card = WalletSyncProgressCard(config=self.config, parent=self.wallet_progress_cards_container)
            self._wallet_progress_cards[wallet_id] = card
            self.wallet_progress_cards_layout.addWidget(card)
        card.set_wallet_title(wallet_title)
        card.set_progress_info(progress_info)

    def remove_wallet_progress(self, wallet_id: str) -> None:
        card = self._wallet_progress_cards.pop(wallet_id, None)
        if not card:
            return

        card.hide()
        card.setParent(None)
        self._update_copy()
        self._sync_wallet_progress_visibility()

    def clear_wallet_progress(self) -> None:
        for wallet_id in list(self._wallet_progress_cards):
            self.remove_wallet_progress(wallet_id)
        self._update_copy()
        self._sync_wallet_progress_visibility()

    def updateUi(self) -> None:
        """Update translated labels."""
        self._update_copy()
        self.local_progress_card.setVisible(
            self.mode is NetworkMapWidgetMode.cbf_initial_sync
            and self.config.network_config.server_type == BlockchainType.CompactBlockFilter
        )
        if self._last_progress_info:
            self.local_progress_card.set_progress_info(self._last_progress_info)
        else:
            self.local_progress_card.set_progress_info(None)

        self.wallet_progress_section.setVisible(
            self.mode is NetworkMapWidgetMode.tools_tab
            and self.config.network_config.server_type == BlockchainType.CompactBlockFilter
        )
        self.legend_divider.setVisible(True)
        self._sync_wallet_progress_visibility()
        self._refresh_points_and_legend()

    def changeEvent(self, a0: QEvent | None) -> None:
        super().changeEvent(a0)
        if should_process_theme_change(self, a0):
            self._refresh_progress_card_styles()

    def _has_active_wallet_scan(self) -> bool:
        if self.config.network_config.server_type != BlockchainType.CompactBlockFilter:
            return False
        if self.mode is NetworkMapWidgetMode.cbf_initial_sync:
            return True
        return bool(self._wallet_progress_cards)

    def _update_copy(self) -> None:
        server_type = self.config.network_config.server_type
        is_tools_tab = self.mode is NetworkMapWidgetMode.tools_tab
        is_cbf = server_type == BlockchainType.CompactBlockFilter
        is_server_map = server_type in [BlockchainType.Electrum, BlockchainType.Esplora]
        has_active_wallet_scan = self._has_active_wallet_scan()

        self.network_settings_button.setText(self.tr("Network settings"))
        self.privacy_help_label.setVisible(is_cbf and has_active_wallet_scan)

        if is_cbf and has_active_wallet_scan:
            self.title_label.setText(self.tr("Scanning Bitcoin blockchain"))
            self.subtitle_label.setText(
                self.tr(
                    "{app_name} downloads block summaries from multiple nodes for privacy. "
                    "After this initial sync, updates will be fast."
                ).format(app_name=APP_NAME)
            )
            self.privacy_help_label.set_icon_as_help(
                tooltip=self.tr(
                    "Compact Block Filters (BIP157/BIP158) let wallets discover relevant transactions "
                    "while keeping your addresses private."
                ),
                click_url=website_url(self._PRIVACY_INFO_URL),
            )
            self.privacy_help_label.setText(self.tr("Why this protects privacy (learn more)"))
            self.network_settings_hint_label.setText(
                self.tr(
                    "If you have your own Electrum server or do not want to wait, connect to a public "
                    "Electrum server in network settings."
                )
            )
            self.server_info_label.setVisible(False)
        else:
            server_name = self._configured_server_name()
            self.title_label.setText(self.tr("Network Map"))
            if is_tools_tab and is_cbf:
                self.subtitle_label.setText(self.tr("View current network connections and servers."))
            elif server_type == BlockchainType.Electrum:
                self.subtitle_label.setText(
                    self.tr("Your wallet syncs through the configured Electrum server.")
                )
            elif server_type == BlockchainType.Esplora:
                self.subtitle_label.setText(
                    self.tr("Your wallet syncs through the configured Esplora server.")
                )
            else:
                self.subtitle_label.setText(self.tr("View current network connections and servers."))
            self.privacy_help_label.setVisible(False)
            self.network_settings_hint_label.setText(
                self.tr("Update the active server or proxy configuration in network settings.")
            )
            self.server_info_label.setVisible(is_tools_tab and is_server_map)
            if not server_name:
                self.server_info_label.setText(self.tr("No server is configured."))
            elif self._resolved_server_host or self._server_resolution_pending:
                self.server_info_label.setText(
                    self.tr("Configured server: {server}").format(server=server_name)
                )
            else:
                self.server_info_label.setText(
                    self.tr("Configured server: {server}\nLocation unavailable.").format(server=server_name)
                )

    def _server_source_label(self) -> str | None:
        server_type = self.config.network_config.server_type
        if server_type == BlockchainType.Electrum:
            return self.tr("Electrum server")
        if server_type == BlockchainType.Esplora:
            return self.tr("Esplora server")
        return None

    def _configured_server_name(self) -> str | None:
        server_type = self.config.network_config.server_type
        if server_type == BlockchainType.Electrum:
            return self.config.network_config.electrum_url
        if server_type == BlockchainType.Esplora:
            return self.config.network_config.esplora_url
        return None

    async def _resolve_server_host_async(self, host: str) -> tuple[tuple[str, str | None], list[str]]:
        proxy_info = (
            ProxyInfo.parse(self.config.network_config.proxy_url)
            if self.config.network_config.proxy_url
            else None
        )
        addresses = await resolve_host_addresses_async(host, proxy_info=proxy_info)
        return (host, self.config.network_config.proxy_url), addresses

    def _on_server_host_resolved(self, payload: tuple[tuple[str, str | None], list[str]]) -> None:
        request, addresses = payload
        if request != self._server_resolution_request:
            return

        self._server_resolution_pending = False
        self._resolved_server_host = next(
            (address for address in addresses if self.geoip.lookup_host(address)),
            None,
        )
        self.updateUi()

    def _build_mapped_points(
        self,
        hosts: list[str],
        source: PeerSource,
        label: str | None = None,
        tx_rates_by_host: dict[str, float] | None = None,
    ) -> list[PeerMapPoint]:
        points: list[PeerMapPoint] = []
        for host in hosts:
            location = self.geoip.lookup_host(host)
            if not location:
                continue
            points.append(
                PeerMapPoint(
                    latitude=location.latitude,
                    longitude=location.longitude,
                    host=host,
                    source=source,
                    country_code=location.country_code,
                    label=label,
                    tx_rate=tx_rates_by_host.get(host) if tx_rates_by_host is not None else None,
                )
            )
        return points

    @staticmethod
    @lru_cache(maxsize=4096)
    def _coordinate_jitter(host: str) -> tuple[float, float]:
        """Return stable offsets within five degrees, derived from the host IP."""
        digest = hashlib.blake2b(ipaddress.ip_address(host).packed, digest_size=8).digest()
        scale = 12.0 / (2**32 - 1)
        latitude_jitter = int.from_bytes(digest[:4], "big") * scale - 2.5
        longitude_jitter = int.from_bytes(digest[4:], "big") * scale - 2.5
        return latitude_jitter, longitude_jitter

    @classmethod
    def _jitter_collocated_points(cls, points: list[PeerMapPoint]) -> list[PeerMapPoint]:
        """Offset only peer markers that share the same mapped coordinates."""
        locations: dict[tuple[float, float], list[int]] = {}
        for index, point in enumerate(points):
            locations.setdefault((point.latitude, point.longitude), []).append(index)

        adjusted = list(points)
        for indexes in locations.values():
            if len({points[index].host for index in indexes}) < 2:
                continue
            for index in indexes:
                point = points[index]
                latitude_jitter, longitude_jitter = cls._coordinate_jitter(point.host)
                adjusted[index] = PeerMapPoint(
                    latitude=max(-90.0, min(90.0, point.latitude + latitude_jitter)),
                    longitude=(point.longitude + longitude_jitter + 180.0) % 360.0 - 180.0,
                    host=point.host,
                    source=point.source,
                    country_code=point.country_code,
                    label=point.label,
                    tx_rate=point.tx_rate,
                )
        return adjusted

    def _build_server_points(self) -> list[PeerMapPoint]:
        label = self._server_source_label()
        if not label or not self._resolved_server_host:
            return []
        configured_server_name = self._configured_server_name()
        if not configured_server_name:
            return []

        points = self._build_mapped_points([self._resolved_server_host], PeerSource.server, label=label)
        if not points:
            return []

        point = points[0]
        return [
            PeerMapPoint(
                latitude=point.latitude,
                longitude=point.longitude,
                host=configured_server_name,
                source=PeerSource.server,
                country_code=point.country_code,
                label=label,
            )
        ]

    def _sync_wallet_progress_visibility(self) -> None:
        has_cards = bool(self._wallet_progress_cards)
        self.wallet_progress_title_label.setVisible(False)
        self.progress_empty_label.setVisible(False)
        self.wallet_progress_cards_container.setVisible(has_cards)
        self.wallet_progress_section.setVisible(
            self.mode is NetworkMapWidgetMode.tools_tab
            and self.config.network_config.server_type == BlockchainType.CompactBlockFilter
            and has_cards
        )

    def _refresh_progress_card_styles(self) -> None:
        for card in [self.local_progress_card, *self._wallet_progress_cards.values()]:
            card.background_color = get_neutral_surface_colors().panel_background
            card.refresh_style()

    def _refresh_points_and_legend(self) -> None:
        p2p_connections = tuple(self._p2p_connections)
        nodes = tuple(self._nodes)
        cbf_peer_hosts = tuple(self._cbf_peer_hosts)
        cbf_peer_count = self._cbf_peer_count

        p2p_hosts = [peer.host for peer in p2p_connections]
        node_hosts = [peer.host for peer in nodes]
        tx_rates_by_host: dict[str, float] = {}
        for peer in p2p_connections:
            tx_rates_by_host.setdefault(peer.host, self._p2p_tx_rates.get(peer, 0.0))

        node_points = self._build_mapped_points(node_hosts, PeerSource.node)
        p2p_points = self._build_mapped_points(
            p2p_hosts,
            PeerSource.p2p_listener,
            tx_rates_by_host=tx_rates_by_host,
        )
        cbf_points = self._build_mapped_points(list(cbf_peer_hosts), PeerSource.cbf)
        peer_points = self._jitter_collocated_points(node_points + p2p_points + cbf_points)
        mapped_node_points: list[PeerMapPoint] = []
        mapped_p2p_points: list[PeerMapPoint] = []
        mapped_cbf_points: list[PeerMapPoint] = []
        for point in peer_points:
            if point.source == PeerSource.node:
                mapped_node_points.append(point)
            elif point.source == PeerSource.p2p_listener:
                mapped_p2p_points.append(point)
            else:
                mapped_cbf_points.append(point)
        server_points = self._build_server_points()

        points = peer_points + server_points
        self.map_widget.set_points(points)

        gray = self.map_widget._LAND_FILL.name()
        self.peer_legend_label.setText(
            self.tr(
                "<span style='color:{color}'>●</span> P2P listener peers: {total} "
                "<span style='color:{gray}'>(mapped: {mapped})</span> &nbsp;&nbsp;"
            ).format(
                total=len(p2p_connections),
                mapped=len(mapped_p2p_points),
                color=self.map_widget._P2P_COLOR.name(),
                gray=gray,
            )
        )
        self.peer_legend_label.set_icon_as_help(
            tooltip=self.tr(
                "Recently broadcasted messages are received\n"
                "from these peers via the bitcoin network.\n"
                "Current total receive rate: {rate:.2f} txs/s"
            ).format(rate=self._p2p_total_tx_rate)
        )

        show_cbf = self.config.network_config.server_type == BlockchainType.CompactBlockFilter
        self.cbf_legend_label.setVisible(show_cbf)
        if show_cbf:
            self.cbf_legend_label.setText(
                self.tr(
                    "<span style='color:{color}'>●</span> CBF peers: {total} "
                    "<span style='color:{gray}'>(mapped: {mapped})</span>"
                ).format(
                    total=cbf_peer_count,
                    mapped=len(mapped_cbf_points),
                    color=self.map_widget._CBF_COLOR.name(),
                    gray=gray,
                )
            )
            self.cbf_legend_label.set_icon_as_help(
                tooltip=self.tr(
                    "Short summaries (Compact Block Filters) and bitcoin blocks are"
                    "\nreceived from these peers via the bitcoin network."
                )
            )

        show_server = self.mode is NetworkMapWidgetMode.tools_tab and bool(server_points)
        self.server_legend_label.setVisible(show_server)
        if show_server:
            self.server_legend_label.setText(
                self.tr(
                    "<span style='color:{color}'>●</span> {server_label}: {total} "
                    "<span style='color:{gray}'>(mapped: {mapped})</span>"
                ).format(
                    total=1,
                    mapped=len(server_points),
                    server_label=self._server_source_label() or self.tr("Server"),
                    color=self.map_widget._CBF_COLOR.name(),
                    gray=gray,
                )
            )
            self.server_legend_label.set_icon_as_help(
                tooltip=self.tr("The currently configured wallet sync server.")
            )

        self.node_legend_label.setText(
            self.tr(
                "<span style='color:{color}'>●</span> Bitcoin nodes: {total} "
                "<span style='color:{gray}'>(mapped: {mapped})</span>"
            ).format(
                total=len(nodes),
                mapped=len(mapped_node_points),
                color=self.map_widget._NODE_COLOR.name(),
                gray=gray,
            )
        )
        self.node_legend_label.set_icon_as_help(tooltip=self.tr("Discovered bitcoin nodes."))

    def _open_network_settings(self) -> None:
        self.signal_request_open_network_settings.emit()

    def close(self) -> bool:
        self.signal_tracker.disconnect_all()
        if self._owns_loop_in_thread:
            self.loop_in_thread.stop()
        return super().close()
