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

import inspect
import ipaddress
import json
import time
from datetime import timedelta
from typing import Any
from unittest.mock import patch

from PyQt6.QtCore import QEvent, QPointF, QRectF
from PyQt6.QtGui import QColor, QImage, QPainter, QPalette
from PyQt6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from bitcoin_safe.client import ProgressInfo, SyncStatus
from bitcoin_safe.geoip_rough import RoughGeoIpDatabase
from bitcoin_safe.gui.qt.network_map_widget import NetworkMapWidget, NetworkMapWidgetMode, PeerSource
from bitcoin_safe.gui.qt.util import get_neutral_surface_colors, to_color_name
from bitcoin_safe.network_config import Peer
from bitcoin_safe.pythonbdk_types import BlockchainType

from .helpers import Shutter


def write_geoip_fixture(db_path) -> None:
    """Write a tiny rough-GeoIP fixture DB used by this rendering test."""
    ipv4_prefix = 12
    ipv6_prefix = 32

    key_google = int(ipaddress.ip_address("8.8.8.8")) >> (32 - ipv4_prefix)
    key_cloudflare = int(ipaddress.ip_address("1.1.1.1")) >> (32 - ipv4_prefix)
    key_ipv6 = int(ipaddress.ip_address("2606:4700:4700::1111")) >> (128 - ipv6_prefix)

    payload = {
        "version": 1,
        "prefix_lengths": {"ipv4": ipv4_prefix, "ipv6": ipv6_prefix},
        "ipv4": {
            str(key_google): [37.422, -122.084, "US"],
            str(key_cloudflare): [48.857, 2.352, "FR"],
        },
        "ipv6": {
            str(key_ipv6): [35.689, 139.692, "JP"],
        },
    }
    db_path.write_text(json.dumps(payload), encoding="utf-8")


async def _resolve_to_google(*_args, **_kwargs) -> list[str]:
    return ["8.8.8.8"]


def test_network_map_widget_visual_smoke(
    qtbot: QtBot,
    tmp_path,
    mytest_start_time,
    test_config,
) -> None:
    frame = inspect.currentframe()
    assert frame
    shutter = Shutter(qtbot, name=f"{mytest_start_time.timestamp()}_{inspect.getframeinfo(frame).function}")

    db_file = tmp_path / "geoip_rough_v1.json"
    write_geoip_fixture(db_file)

    widget = NetworkMapWidget(config=test_config, mode=NetworkMapWidgetMode.cbf_initial_sync)
    widget.geoip = RoughGeoIpDatabase(db_path=db_file)
    qtbot.addWidget(widget)
    widget.resize(1100, 660)

    widget.set_progress_info(
        ProgressInfo(
            progress=0.41,
            passed_time=timedelta(seconds=33),
            remaining_time=timedelta(minutes=2, seconds=11),
            status_msg="",
            sync_status=SyncStatus.syncing,
        )
    )

    widget.set_p2p_listener_peers(
        [
            Peer(host="8.8.8.8", port=8333),
            Peer(host="1.1.1.1", port=8333),
        ]
    )
    widget.set_cbf_peer_hosts(["2606:4700:4700::1111"])
    widget.set_cbf_peer_count(2)

    widget.show()
    qtbot.waitExposed(widget)
    qtbot.wait(250)

    assert "P2P listener peers" in widget.peer_legend_label.textLabel.text()
    if test_config.network_config.server_type == BlockchainType.CompactBlockFilter:
        assert "CBF peers: 2" in widget.cbf_legend_label.textLabel.text()
        assert widget.title_label.text() == "Scanning Bitcoin blockchain"
        assert widget.server_info_label.isHidden()
        assert widget.progress_bar.value() == 41
    else:
        assert widget.cbf_legend_label.isHidden()
        assert widget.title_label.text() == "Network Map"
        assert widget.local_progress_card.isHidden()
        assert widget.server_info_label.isHidden()

    # Hover marker for 8.8.8.8 and verify tooltip information.
    map_widget = widget.map_widget
    frame_rect = QRectF(map_widget.rect().adjusted(1, 1, -1, -1))
    map_rect = map_widget._fit_map_rect(frame_rect)
    marker_position = map_widget._to_widget(longitude=-122.084, latitude=37.422, rect=map_rect)
    point_index = map_widget._point_index_at_position(marker_position, map_rect)
    assert point_index is not None
    tooltip = map_widget._tooltip_for_point(map_widget._points[point_index])
    assert "8.8.8.8" in tooltip
    assert "United" in tooltip

    screenshot_path = shutter.save_screenshot(widget, qtbot, shutter.name)
    assert screenshot_path.exists()


def test_network_map_widget_copies_mutable_inputs(qtbot: QtBot, test_config) -> None:
    widget = NetworkMapWidget(config=test_config, mode=NetworkMapWidgetMode.cbf_initial_sync)
    qtbot.addWidget(widget)

    p2p_connections = [Peer(host="8.8.8.8", port=8333)]
    nodes = {Peer(host="1.1.1.1", port=8333)}
    cbf_peer_hosts = ["2606:4700:4700::1111"]

    widget.set_p2p_listener_peers(p2p_connections)
    widget.set_nodes(nodes)
    widget.set_cbf_peer_hosts(cbf_peer_hosts)
    widget.set_cbf_peer_count(1)

    p2p_connections.clear()
    nodes.clear()
    cbf_peer_hosts.clear()

    assert "P2P listener peers: 1" in widget.peer_legend_label.textLabel.text()
    if test_config.network_config.server_type == BlockchainType.CompactBlockFilter:
        assert "CBF peers: 1" in widget.cbf_legend_label.textLabel.text()
        assert not widget.cbf_legend_label.isHidden()
    else:
        assert widget.cbf_legend_label.isHidden()
        assert widget.cbf_legend_label.textLabel.text() == ""
    assert "Bitcoin nodes: 1" in widget.node_legend_label.textLabel.text()

    point = next(point for point in widget.map_widget._points if point.host == "8.8.8.8")
    assert "0.00 txs/s" in widget.map_widget._tooltip_for_point(point)


def test_network_map_peer_data_batch_refreshes_once(qtbot: QtBot, test_config, monkeypatch) -> None:
    widget = NetworkMapWidget(config=test_config, mode=NetworkMapWidgetMode.tools_tab)
    qtbot.addWidget(widget)
    refreshes = 0

    def count_refreshes() -> None:
        nonlocal refreshes
        refreshes += 1

    monkeypatch.setattr(widget, "_refresh_points_and_legend", count_refreshes)
    widget.set_peer_data(
        p2p_connections=[Peer(host="8.8.8.8", port=8333)],
        nodes={Peer(host="1.1.1.1", port=8333)},
        cbf_peer_hosts=["8.8.4.4"],
        cbf_peer_count=3,
        tx_rates={},
    )

    assert refreshes == 1


def test_network_map_jitters_only_peers_with_same_location(qtbot: QtBot, tmp_path, test_config) -> None:
    db_file = tmp_path / "geoip_rough_v1.json"
    write_geoip_fixture(db_file)
    widget = NetworkMapWidget(config=test_config, mode=NetworkMapWidgetMode.tools_tab)
    widget.geoip = RoughGeoIpDatabase(db_path=db_file)
    qtbot.addWidget(widget)

    widget.set_p2p_listener_peers(
        [
            Peer(host="8.8.8.8", port=8333),
            Peer(host="8.8.4.4", port=8333),
            Peer(host="1.1.1.1", port=8333),
        ]
    )

    points = {point.host: point for point in widget.map_widget._points}
    google_location = widget.geoip.lookup_host("8.8.8.8")
    cloudflare_location = widget.geoip.lookup_host("1.1.1.1")
    assert google_location is not None
    assert cloudflare_location is not None
    assert (points["8.8.8.8"].latitude, points["8.8.8.8"].longitude) != (
        google_location.latitude,
        google_location.longitude,
    )
    assert (points["8.8.4.4"].latitude, points["8.8.4.4"].longitude) != (
        google_location.latitude,
        google_location.longitude,
    )
    assert (points["8.8.8.8"].latitude, points["8.8.8.8"].longitude) != (
        points["8.8.4.4"].latitude,
        points["8.8.4.4"].longitude,
    )
    assert (points["1.1.1.1"].latitude, points["1.1.1.1"].longitude) == (
        cloudflare_location.latitude,
        cloudflare_location.longitude,
    )


def test_world_peer_map_hides_tooltip_when_hidden(qtbot: QtBot, test_config) -> None:
    widget = NetworkMapWidget(config=test_config, mode=NetworkMapWidgetMode.cbf_initial_sync)
    qtbot.addWidget(widget)
    map_widget = widget.map_widget
    map_widget._hovered_point_index = 0

    with patch("bitcoin_safe.gui.qt.network_map_widget.QToolTip.hideText") as hide_tooltip:
        map_widget.hide()

    hide_tooltip.assert_called_once_with()
    assert map_widget._hovered_point_index is None


def test_network_map_draws_p2p_peer_above_discovered_node(qtbot: QtBot, tmp_path, test_config) -> None:
    db_file = tmp_path / "geoip_rough_v1.json"
    write_geoip_fixture(db_file)

    widget = NetworkMapWidget(config=test_config, mode=NetworkMapWidgetMode.cbf_initial_sync)
    widget.geoip = RoughGeoIpDatabase(db_path=db_file)
    qtbot.addWidget(widget)

    peer = Peer(host="8.8.8.8", port=8333)
    widget.set_p2p_listener_peers([peer])
    widget.set_nodes({peer})

    matching_points = [point for point in widget.map_widget._points if point.host == peer.host]
    assert {point.source.name for point in matching_points} == {"node", "p2p_listener"}

    map_widget = widget.map_widget
    map_rect = map_widget._fit_map_rect(QRectF(map_widget.rect().adjusted(1, 1, -1, -1)))
    center = map_widget._point_center(matching_points[0], map_rect)
    image = QImage(map_widget.size(), QImage.Format.Format_ARGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    map_widget._draw_points(painter, map_rect)
    painter.end()

    pixel = image.pixelColor(round(center.x()), round(center.y()))
    assert pixel == map_widget._P2P_COLOR
    point_index = map_widget._point_index_at_position(QPointF(center), map_rect)
    assert point_index is not None
    assert map_widget._points[point_index].source.name == "p2p_listener"


def test_network_map_jitter_is_deterministic_for_collocated_peers(
    qtbot: QtBot, tmp_path, test_config
) -> None:
    db_file = tmp_path / "geoip_rough_v1.json"
    write_geoip_fixture(db_file)

    widget = NetworkMapWidget(config=test_config, mode=NetworkMapWidgetMode.cbf_initial_sync)
    widget.geoip = RoughGeoIpDatabase(db_path=db_file)
    qtbot.addWidget(widget)

    first = widget._build_mapped_points(["8.8.8.8"], source=PeerSource.p2p_listener)
    repeated = widget._build_mapped_points(["8.8.8.8"], source=PeerSource.p2p_listener)
    collocated = widget._build_mapped_points(["8.8.9.1"], source=PeerSource.cbf)

    assert (first[0].latitude, first[0].longitude) == (repeated[0].latitude, repeated[0].longitude)
    assert (first[0].latitude, first[0].longitude) == (collocated[0].latitude, collocated[0].longitude)

    adjusted = widget._jitter_collocated_points(first + collocated)
    assert (adjusted[0].latitude, adjusted[0].longitude) != (first[0].latitude, first[0].longitude)
    assert (adjusted[0].latitude, adjusted[0].longitude) != (
        adjusted[1].latitude,
        adjusted[1].longitude,
    )


def test_network_map_widget_p2p_tooltip_contains_tx_rate(qtbot: QtBot, test_config) -> None:
    widget = NetworkMapWidget(config=test_config, mode=NetworkMapWidgetMode.tools_tab)
    qtbot.addWidget(widget)
    peer = Peer(host="8.8.8.8", port=8333)
    widget.set_p2p_listener_peers([peer], tx_rates={peer: 1.25})

    point = next(point for point in widget.map_widget._points if point.host == peer.host)
    assert "1.25 txs/s" in widget.map_widget._tooltip_for_point(point)
    assert "Current total receive rate: 1.25 txs/s" in widget.peer_legend_label.toolTip()


def test_network_map_widget_legend_tooltip_sums_p2p_rates(qtbot: QtBot, test_config) -> None:
    widget = NetworkMapWidget(config=test_config, mode=NetworkMapWidgetMode.tools_tab)
    qtbot.addWidget(widget)
    peer_a = Peer(host="8.8.8.8", port=8333)
    peer_b = Peer(host="1.1.1.1", port=8333)
    widget.set_p2p_listener_peers([peer_a, peer_b], tx_rates={peer_a: 1.25, peer_b: 0.75})

    assert "Current total receive rate: 2.00 txs/s" in widget.peer_legend_label.toolTip()


def test_network_map_maps_tx_rates_for_many_peers_in_one_pass(qtbot: QtBot, tmp_path, test_config) -> None:
    db_file = tmp_path / "geoip_rough_v1.json"
    write_geoip_fixture(db_file)
    widget = NetworkMapWidget(config=test_config, mode=NetworkMapWidgetMode.tools_tab)
    widget.geoip = RoughGeoIpDatabase(db_path=db_file)
    qtbot.addWidget(widget)

    peers = [Peer(host=f"8.8.0.{index}", port=8333) for index in range(1, 129)]
    rates = {peer: float(index) for index, peer in enumerate(peers, start=1)}
    widget.set_p2p_listener_peers(peers, rates)

    points = {point.host: point for point in widget.map_widget._points}
    assert len(points) == len(peers)
    assert all(points[peer.host].tx_rate == rates[peer] for peer in peers)


def test_network_map_refreshes_1000_nodes_within_reasonable_time(qtbot: QtBot, tmp_path, test_config) -> None:
    db_file = tmp_path / "geoip_rough_v1.json"
    write_geoip_fixture(db_file)
    widget = NetworkMapWidget(config=test_config, mode=NetworkMapWidgetMode.tools_tab)
    widget.geoip = RoughGeoIpDatabase(db_path=db_file)
    qtbot.addWidget(widget)
    nodes = {Peer(host=f"8.8.{index // 256}.{index % 256}", port=8333) for index in range(1, 1001)}

    started = time.perf_counter()
    widget.set_nodes(nodes)
    initial_elapsed = time.perf_counter() - started
    started = time.perf_counter()
    widget._refresh_points_and_legend()
    repeated_elapsed = time.perf_counter() - started

    assert len(widget.map_widget._points) == 1000
    assert initial_elapsed < 0.5
    assert repeated_elapsed < 0.5
    print(f"1000-node refresh: first={initial_elapsed:.3f}s, repeated={repeated_elapsed:.3f}s")


def test_network_map_wallet_progress_refresh_reuses_cards_and_map_geometry(qtbot: QtBot, test_config) -> None:
    widget = NetworkMapWidget(config=test_config, mode=NetworkMapWidgetMode.tools_tab)
    qtbot.addWidget(widget)
    widget.resize(1000, 700)
    widget.show()
    qtbot.waitExposed(widget)

    progress = ProgressInfo(
        progress=0.25,
        passed_time=timedelta(seconds=10),
        remaining_time=timedelta(seconds=30),
        status_msg="",
        sync_status=SyncStatus.syncing,
    )
    widget.set_wallet_progresses({"wallet-a": ("Wallet A", progress)})
    qtbot.wait(50)
    map_geometry = widget.map_widget.geometry()
    card = widget._wallet_progress_cards["wallet-a"]

    widget.set_wallet_progresses({"wallet-a": ("Wallet A", progress)})
    qtbot.wait(50)

    assert widget._wallet_progress_cards["wallet-a"] is card
    assert widget.map_widget.geometry() == map_geometry


def test_network_map_refresh_does_not_restart_unchanged_server_resolution(
    qtbot: QtBot, test_config, monkeypatch
) -> None:
    test_config.network_config.server_type = BlockchainType.Electrum
    test_config.network_config.electrum_url = "electrum.example:50002"
    resolution_calls = 0

    async def resolve_host(*_args, **_kwargs) -> list[str]:
        nonlocal resolution_calls
        resolution_calls += 1
        return ["8.8.8.8"]

    monkeypatch.setattr("bitcoin_safe.gui.qt.network_map_widget.resolve_host_addresses_async", resolve_host)
    widget = NetworkMapWidget(config=test_config, mode=NetworkMapWidgetMode.tools_tab)
    qtbot.addWidget(widget)
    qtbot.waitUntil(lambda: not widget._server_resolution_pending)
    resolved_host = widget._resolved_server_host
    initial_server_points = [point for point in widget.map_widget._points if point.source.name == "server"]

    for _ in range(5):
        widget.set_network_config()

    assert resolution_calls == 1
    assert widget._resolved_server_host == resolved_host
    assert [
        point for point in widget.map_widget._points if point.source.name == "server"
    ] == initial_server_points


def test_network_map_widget_visibility_depends_on_network_mode(
    qtbot: QtBot, tmp_path, monkeypatch, test_config
) -> None:
    db_file = tmp_path / "geoip_rough_v1.json"
    write_geoip_fixture(db_file)
    monkeypatch.setattr(
        "bitcoin_safe.gui.qt.network_map_widget.resolve_host_addresses_async",
        _resolve_to_google,
    )

    cases: list[dict[str, Any]] = [
        {
            "server_type": BlockchainType.CompactBlockFilter,
            "mode": NetworkMapWidgetMode.cbf_initial_sync,
            "expected": {
                "privacy_help_hidden": False,
                "server_info_hidden": True,
                "local_progress_hidden": False,
                "wallet_progress_hidden": True,
                "cbf_legend_hidden": False,
                "server_legend_hidden": True,
            },
        },
        {
            "server_type": BlockchainType.CompactBlockFilter,
            "mode": NetworkMapWidgetMode.tools_tab,
            "expected": {
                "privacy_help_hidden": True,
                "server_info_hidden": True,
                "local_progress_hidden": True,
                "wallet_progress_hidden": True,
                "cbf_legend_hidden": False,
                "server_legend_hidden": True,
            },
        },
        {
            "server_type": BlockchainType.Electrum,
            "mode": NetworkMapWidgetMode.tools_tab,
            "server_name": "electrum.example:50002",
            "expected": {
                "privacy_help_hidden": True,
                "server_info_hidden": False,
                "local_progress_hidden": True,
                "wallet_progress_hidden": True,
                "cbf_legend_hidden": True,
                "server_legend_hidden": False,
            },
        },
        {
            "server_type": BlockchainType.Esplora,
            "mode": NetworkMapWidgetMode.tools_tab,
            "server_name": "https://esplora.example/api",
            "expected": {
                "privacy_help_hidden": True,
                "server_info_hidden": False,
                "local_progress_hidden": True,
                "wallet_progress_hidden": True,
                "cbf_legend_hidden": True,
                "server_legend_hidden": False,
            },
        },
    ]

    for case in cases:
        test_config.network_config.server_type = case["server_type"]
        test_config.network_config.electrum_url = ""
        test_config.network_config.esplora_url = ""
        if case["server_type"] == BlockchainType.Electrum:
            test_config.network_config.electrum_url = case["server_name"]
        if case["server_type"] == BlockchainType.Esplora:
            test_config.network_config.esplora_url = case["server_name"]

        widget = NetworkMapWidget(config=test_config, mode=case["mode"])
        widget.geoip = RoughGeoIpDatabase(db_path=db_file)
        qtbot.addWidget(widget)
        widget.set_network_config()
        widget.show()
        qtbot.waitExposed(widget)
        if case["server_type"] in [BlockchainType.Electrum, BlockchainType.Esplora]:
            qtbot.waitUntil(lambda widget=widget: not widget._server_resolution_pending)

        expected = case["expected"]
        assert widget.privacy_help_label.isHidden() == expected["privacy_help_hidden"]
        assert widget.server_info_label.isHidden() == expected["server_info_hidden"]
        assert widget.local_progress_card.isHidden() == expected["local_progress_hidden"]
        assert widget.wallet_progress_section.isHidden() == expected["wallet_progress_hidden"]
        assert widget.cbf_legend_label.isHidden() == expected["cbf_legend_hidden"]
        assert widget.server_legend_label.isHidden() == expected["server_legend_hidden"]


def test_network_map_sync_progress_card_updates_background_on_palette_change(
    qtbot: QtBot, test_config
) -> None:
    app = QApplication.instance()
    assert app is not None
    original_palette = QPalette(app.palette())

    test_config.network_config.server_type = BlockchainType.CompactBlockFilter
    widget = NetworkMapWidget(config=test_config, mode=NetworkMapWidgetMode.cbf_initial_sync)
    qtbot.addWidget(widget)
    widget.show()
    qtbot.waitExposed(widget)

    def apply_palette(window: str, text: str) -> str:
        palette = QPalette(original_palette)
        palette.setColor(QPalette.ColorRole.Window, QColor(window))
        palette.setColor(QPalette.ColorRole.WindowText, QColor(text))
        app.setPalette(palette)
        QApplication.sendEvent(widget, QEvent(QEvent.Type.ApplicationPaletteChange))
        qtbot.wait(10)
        return to_color_name(get_neutral_surface_colors().panel_background)

    try:
        light_background = apply_palette("#ffffff", "#111111")
        assert f"background: {light_background};" in widget.local_progress_card.styleSheet()

        dark_background = apply_palette("#111111", "#f5f5f5")
        assert f"background: {dark_background};" in widget.local_progress_card.styleSheet()
    finally:
        app.setPalette(original_palette)
        QApplication.sendEvent(widget, QEvent(QEvent.Type.ApplicationPaletteChange))

    assert light_background != dark_background


def test_network_map_widget_renders_multiple_wallet_progress_rows(qtbot: QtBot, test_config) -> None:
    widget = NetworkMapWidget(config=test_config, mode=NetworkMapWidgetMode.tools_tab)
    qtbot.addWidget(widget)

    widget.set_wallet_progress(
        wallet_id="wallet-a",
        wallet_title="Wallet A",
        progress_info=ProgressInfo(
            progress=0.25,
            passed_time=timedelta(seconds=30),
            remaining_time=timedelta(minutes=3),
            status_msg="",
            sync_status=SyncStatus.syncing,
        ),
    )
    widget.set_wallet_progress(
        wallet_id="wallet-b",
        wallet_title="Wallet B",
        progress_info=ProgressInfo(
            progress=0.75,
            passed_time=timedelta(minutes=1),
            remaining_time=timedelta(seconds=15),
            status_msg="Downloading blocks",
            sync_status=SyncStatus.syncing,
        ),
    )

    assert len(widget._wallet_progress_cards) == 2
    assert widget._wallet_progress_cards["wallet-a"].wallet_title_label.text() == "Wallet A"
    assert widget._wallet_progress_cards["wallet-b"].progress_label.text() == "Downloading blocks"
    if test_config.network_config.server_type == BlockchainType.CompactBlockFilter:
        assert not widget.wallet_progress_section.isHidden()
    else:
        assert widget.wallet_progress_section.isHidden()


def test_network_map_widget_maps_electrum_server_hostnames(
    qtbot: QtBot, tmp_path, monkeypatch, test_config
) -> None:
    db_file = tmp_path / "geoip_rough_v1.json"
    write_geoip_fixture(db_file)
    test_config.network_config.server_type = BlockchainType.Electrum
    test_config.network_config.electrum_url = "electrum.example:50002"

    monkeypatch.setattr(
        "bitcoin_safe.gui.qt.network_map_widget.resolve_host_addresses_async",
        _resolve_to_google,
    )

    widget = NetworkMapWidget(config=test_config, mode=NetworkMapWidgetMode.tools_tab)
    widget.geoip = RoughGeoIpDatabase(db_path=db_file)
    qtbot.addWidget(widget)
    widget.set_network_config()
    qtbot.waitUntil(lambda: not widget._server_resolution_pending)

    assert not widget.server_legend_label.isHidden()
    assert "Electrum server: 1" in widget.server_legend_label.textLabel.text()
    assert any(point.host == "electrum.example:50002" for point in widget.map_widget._points)


def test_network_map_widget_skips_local_dns_resolution_for_remote_dns_proxy(
    qtbot: QtBot, test_config
) -> None:
    test_config.network_config.server_type = BlockchainType.Electrum
    test_config.network_config.electrum_url = "electrum.example:50002"
    test_config.network_config.proxy_url = "socks5h://127.0.0.1:9050"

    widget = NetworkMapWidget(config=test_config, mode=NetworkMapWidgetMode.tools_tab)
    qtbot.addWidget(widget)
    widget.set_network_config()
    qtbot.waitUntil(lambda: not widget._server_resolution_pending)

    assert "Location unavailable." in widget.server_info_label.text()
    assert not any(point.source.name == "server" for point in widget.map_widget._points)
