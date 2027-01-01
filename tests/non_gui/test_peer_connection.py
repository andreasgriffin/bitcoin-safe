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

import asyncio
import base64
import ssl
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import bdkpython as bdk
import pytest
from bitcoin_safe_lib.proxy_info import ProxyInfo
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from python_socks import ProxyType

from bitcoin_safe.gui.qt.network_settings import main as network_settings_main
from bitcoin_safe.network_config import NetworkConfig, P2pListenerType, Peer, Peers, PeerSelectionMode
from bitcoin_safe.p2p.p2p_client import (
    P2PClient,
    PeerConnectionResult,
    PeerConnectionTestResult,
    validate_peer_connections,
)
from bitcoin_safe.pythonbdk_types import BlockchainType
from bitcoin_safe.wallet import Wallet

from ..helpers import TestConfig


class _Reader:
    async def readexactly(self, size: int) -> bytes:
        return bytes(size)


class _Writer:
    def __init__(self) -> None:
        self.closed = False

    def write(self, data: bytes) -> None:
        pass

    async def drain(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True

    async def wait_closed(self) -> None:
        return None


@pytest.mark.parametrize(
    ("proxy_url", "displayed_proxy"),
    [
        ("socks5h://alice:secret@proxy.example:9050", "proxy.example:9050"),
        ("socks5h://ali%40ce:p%3Aass@[::1]:9050", "[::1]:9050"),
        ("localhost:9050", "localhost:9050"),
        ("socks5h://alice:secret@proxy.example:bad", "invalid proxy"),
    ],
)
def test_network_description_redacts_proxy_credentials(proxy_url: str, displayed_proxy: str) -> None:
    config = NetworkConfig(network=bdk.Network.REGTEST)
    config.proxy_url = proxy_url

    description = config.description_short()

    assert displayed_proxy in description
    assert "alice" not in description
    assert "secret" not in description
    assert "ali%40ce" not in description
    assert "p%3Aass" not in description


@pytest.mark.parametrize(
    ("scheme", "proxy_type", "rdns"),
    [
        ("socks4", ProxyType.SOCKS4, False),
        ("socks5", ProxyType.SOCKS5, False),
        ("socks5h", ProxyType.SOCKS5, True),
    ],
)
def test_p2p_connect_uses_authenticated_proxy(monkeypatch, scheme, proxy_type, rdns) -> None:
    async def fake_open_connection(**kwargs):
        assert kwargs == {
            "host": "example.com",
            "port": 8333,
            "rdns": rdns,
            "proxy_type": proxy_type,
            "username": "user@name",
            "password": "p:ass",
            "proxy_host": "127.0.0.1",
            "proxy_port": 9050,
        }
        return _Reader(), _Writer()

    monkeypatch.setattr("bitcoin_safe.p2p.p2p_client.socks_open_connection", fake_open_connection)
    proxy = ProxyInfo.parse(f"{scheme}://user%40name:p%3Aass@127.0.0.1:9050")

    reader, writer = asyncio.run(P2PClient._connect(Peer("example.com", 8333), proxy))
    assert isinstance(reader, _Reader)
    assert isinstance(writer, _Writer)


@pytest.mark.parametrize("authenticated", [False, True])
def test_p2p_connect_uses_http_connect_proxy(authenticated: bool) -> None:
    async def run_test() -> None:
        requests: list[bytes] = []

        async def handle_proxy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            requests.append(await reader.readuntil(b"\r\n\r\n"))
            writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await writer.drain()
            assert await reader.readexactly(4) == b"ping"
            writer.write(b"pong")
            await writer.drain()
            writer.close()
            await writer.wait_closed()

        server = await asyncio.start_server(handle_proxy, "127.0.0.1", 0)
        async with server:
            port = server.sockets[0].getsockname()[1]
            userinfo = "user%40name:p%3Aass@" if authenticated else ""
            proxy = ProxyInfo.parse(f"http://{userinfo}127.0.0.1:{port}")
            reader, writer = await P2PClient._connect(Peer("example.com", 8333), proxy)
            writer.write(b"ping")
            await writer.drain()
            assert await reader.readexactly(4) == b"pong"
            writer.close()
            await writer.wait_closed()

        assert len(requests) == 1
        assert requests[0].startswith(b"CONNECT example.com:8333 HTTP/1.1\r\n")
        authorization = b"proxy-authorization: basic " + base64.b64encode(b"user@name:p:ass").lower()
        assert (authorization in requests[0].lower()) == authenticated

    asyncio.run(run_test())


@pytest.mark.parametrize("userinfo", ["user:pass", "user", ":"])
def test_p2p_connect_rejects_authenticated_https_proxy(userinfo: str) -> None:
    proxy = ProxyInfo.parse(f"https://{userinfo}@127.0.0.1:9050")
    with pytest.raises(ValueError, match="HTTPS proxy authentication is not supported"):
        asyncio.run(P2PClient._connect(Peer("example.com", 8333), proxy))


@pytest.mark.parametrize(("trusted", "status"), [(False, 200), (True, 200), (True, 407)])
def test_p2p_connect_uses_verified_https_proxy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, trusted: bool, status: int
) -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
        .sign(key, hashes.SHA256())
    )
    cert_path = tmp_path / "proxy.pem"
    key_path = tmp_path / "proxy-key.pem"
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
    )
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.load_cert_chain(cert_path, key_path)
    client_context = ssl.create_default_context(cafile=str(cert_path) if trusted else None)
    monkeypatch.setattr("bitcoin_safe.network_utils.ssl.create_default_context", lambda: client_context)

    async def run_test() -> None:
        requests: list[bytes] = []

        async def handle_proxy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            requests.append(await reader.readuntil(b"\r\n\r\n"))
            writer.write(f"HTTP/1.1 {status} Response\r\n\r\n".encode())
            await writer.drain()
            if status != 200:
                writer.close()
                await writer.wait_closed()
                return
            assert await reader.readexactly(4) == b"ping"
            writer.write(b"pong")
            await writer.drain()
            writer.close()
            await writer.wait_closed()

        server = await asyncio.start_server(handle_proxy, "127.0.0.1", 0, ssl=server_context)
        async with server:
            port = server.sockets[0].getsockname()[1]
            proxy = ProxyInfo.parse(f"https://localhost:{port}")
            if not trusted:
                with pytest.raises(ssl.SSLCertVerificationError):
                    await P2PClient._connect(Peer("example.com", 8333), proxy)
                return
            if status != 200:
                with pytest.raises(ConnectionError, match="HTTPS proxy CONNECT failed"):
                    await P2PClient._connect(Peer("example.com", 8333), proxy)
                return
            reader, writer = await P2PClient._connect(Peer("2001:db8::1", 8333), proxy)
            writer.write(b"ping")
            await writer.drain()
            assert await reader.readexactly(4) == b"pong"
            writer.close()
            await writer.wait_closed()
        assert requests == [b"CONNECT [2001:db8::1]:8333 HTTP/1.1\r\nHost: [2001:db8::1]:8333\r\n\r\n"]

    asyncio.run(run_test())


@pytest.mark.parametrize("listener", [P2pListenerType.automatic, P2pListenerType.deactive])
def test_https_proxy_can_be_used_without_authentication(listener: P2pListenerType) -> None:
    config = NetworkConfig(network=bdk.Network.REGTEST)
    config.server_type = BlockchainType.Esplora
    config.proxy_url = "https://proxy.example:9050"
    config.p2p_listener_type = listener
    assert config.parse_proxy() == ProxyInfo.parse(config.proxy_url)


def test_authenticated_https_proxy_can_be_used_when_p2p_is_disabled() -> None:
    config = NetworkConfig(network=bdk.Network.REGTEST)
    config.server_type = BlockchainType.Esplora
    config.proxy_url = "https://user:pass@proxy.example:9050"
    config.p2p_listener_type = P2pListenerType.deactive
    assert config.parse_proxy() == ProxyInfo.parse(config.proxy_url)


@pytest.mark.parametrize(
    ("proxy_url", "server_type", "error"),
    [
        ("ftp://localhost:9050", BlockchainType.Electrum, "Unsupported proxy scheme"),
        ("socks5://localhost:bad", BlockchainType.Electrum, "Port could not be cast"),
        ("socks5://user:pass@127.0.0.1:9050", BlockchainType.CompactBlockFilter, "proxy authentication"),
        ("http://127.0.0.1:8080", BlockchainType.CompactBlockFilter, "only supports SOCKS5"),
        ("http://127.0.0.1:8080", BlockchainType.Electrum, "Electrum only supports SOCKS5"),
        ("https://127.0.0.1:8080", BlockchainType.Electrum, "Electrum only supports SOCKS5"),
        ("socks4://127.0.0.1:9050", BlockchainType.Electrum, "Electrum only supports SOCKS5"),
        ("https://user:pass@127.0.0.1:8080", BlockchainType.Esplora, "HTTPS proxy authentication"),
    ],
)
def test_invalid_network_proxies_are_reported(proxy_url, server_type, error) -> None:
    config = NetworkConfig(network=bdk.Network.REGTEST)
    config.server_type = server_type
    config.proxy_url = proxy_url

    result = network_settings_main.test_connection(config)

    assert not result.success
    assert error in result.details


@pytest.mark.parametrize("action", ["test_connection", "on_apply_click"])
@pytest.mark.parametrize(
    ("proxy_url", "server_type", "error"),
    [
        ("ftp://localhost:9050", BlockchainType.Electrum, "Unsupported proxy scheme"),
        ("socks5://user:pass@127.0.0.1:9050", BlockchainType.CompactBlockFilter, "proxy authentication"),
        ("https://user:pass@127.0.0.1:8080", BlockchainType.Esplora, "HTTPS proxy authentication"),
    ],
)
def test_settings_actions_report_invalid_proxy_without_testing_or_applying(
    monkeypatch, action, proxy_url, server_type, error
) -> None:
    config = NetworkConfig(network=bdk.Network.REGTEST)
    config.proxy_url = proxy_url
    config.server_type = server_type
    messages: list[str] = []

    class FakeSettings:
        _validate_proxy = network_settings_main.NetworkSettingsUI._validate_proxy

        def get_network_settings_from_ui(self):
            return config

        def tr(self, message):
            return message

        def _test_connection(self, network_config):
            raise AssertionError("Invalid settings must not be tested or applied")

    monkeypatch.setattr(network_settings_main, "Message", lambda message, parent: messages.append(message))
    settings = FakeSettings()
    if action == "test_connection":
        network_settings_main.NetworkSettingsUI.test_connection(settings)
    else:
        network_settings_main.NetworkSettingsUI.on_apply_click(settings)

    assert len(messages) == 1
    assert error in messages[0]


def test_peer_connections_tests_all_peers_and_applies_threshold(monkeypatch) -> None:
    peers = Peers([Peer("127.0.0.1", 18444), Peer("127.0.0.1", 18445), Peer("127.0.0.1", 18446)])
    attempted: list[tuple[Peer, ProxyInfo | None]] = []

    async def fake_connect(cls, peer, proxy_info, timeout):
        attempted.append((peer, proxy_info))
        if peer.port == 18446:
            raise ConnectionError("refused")
        return _Reader(), _Writer()

    monkeypatch.setattr(P2PClient, "_connect", classmethod(fake_connect))

    async def fake_is_peer_on_network(**kwargs):
        del kwargs
        return True

    monkeypatch.setattr("bitcoin_safe.p2p.p2p_client.is_peer_on_network", fake_is_peer_on_network)

    result = validate_peer_connections(
        peers, network=bdk.Network.REGTEST, proxy_info=None, required_connections=2
    )

    assert result.success
    assert result.successful_connections == 2
    assert [peer for peer, _ in attempted] == list(peers)
    assert "127.0.0.1:18446: Failed: refused" in result.format_details()


def test_peer_connections_passes_proxy_and_fails_below_threshold(monkeypatch) -> None:
    peer = Peer("example.com", 8333)
    proxy_info = ProxyInfo(host="127.0.0.1", port=9050)
    attempted: list[ProxyInfo | None] = []

    async def fake_connect(cls, peer, proxy_info, timeout):
        attempted.append(proxy_info)
        raise TimeoutError("timed out")

    monkeypatch.setattr(P2PClient, "_connect", classmethod(fake_connect))

    async def fake_is_peer_on_network(**kwargs):
        del kwargs
        return True

    monkeypatch.setattr("bitcoin_safe.p2p.p2p_client.is_peer_on_network", fake_is_peer_on_network)

    result = validate_peer_connections(
        [peer], network=bdk.Network.BITCOIN, proxy_info=proxy_info, required_connections=1
    )

    assert not result.success
    assert result.successful_connections == 0
    assert attempted == [proxy_info]


def test_peer_connections_rejects_peer_on_wrong_network(monkeypatch) -> None:
    peer = Peer("127.0.0.1", 18444)

    async def fake_connect(cls, peer, proxy_info, timeout):
        del cls, peer, proxy_info, timeout
        return _Reader(), _Writer()

    async def fake_is_peer_on_network(**kwargs):
        del kwargs
        return False

    monkeypatch.setattr(P2PClient, "_connect", classmethod(fake_connect))
    monkeypatch.setattr("bitcoin_safe.p2p.p2p_client.is_peer_on_network", fake_is_peer_on_network)

    result = validate_peer_connections(
        [peer], network=bdk.Network.REGTEST, proxy_info=None, required_connections=1
    )

    assert not result.success
    assert result.results[0].error == "Peer is not on the REGTEST network"


def test_cbf_connection_test_validates_configured_peers(monkeypatch) -> None:
    config = NetworkConfig(network=bdk.Network.REGTEST)
    config.server_type = BlockchainType.CompactBlockFilter
    config.peer_selection_mode = PeerSelectionMode.only_configured
    config.cbf_connections = 2
    config.configured_peers = Peers([Peer("127.0.0.1", 18444), Peer("127.0.0.1", 18445)])
    expected = PeerConnectionTestResult(
        results=tuple(PeerConnectionResult(peer=peer, connected=True) for peer in config.configured_peers),
        required_connections=2,
    )
    monkeypatch.setattr(network_settings_main, "validate_peer_connections", lambda **kwargs: expected)

    result = network_settings_main.test_connection(config)

    assert result.success
    assert result.peer_results == expected.results
    assert "Connected to 2/2 peers" in result.format_details()


def test_cbf_connection_test_reports_failed_peers(monkeypatch) -> None:
    config = NetworkConfig(network=bdk.Network.REGTEST)
    config.server_type = BlockchainType.CompactBlockFilter
    config.peer_selection_mode = PeerSelectionMode.only_configured
    config.cbf_connections = 2
    config.configured_peers = Peers([Peer("127.0.0.1", 18444), Peer("127.0.0.1", 18445)])
    expected = PeerConnectionTestResult(
        results=(
            PeerConnectionResult(peer=config.configured_peers[0], connected=True),
            PeerConnectionResult(peer=config.configured_peers[1], connected=False, error="refused"),
        ),
        required_connections=2,
    )
    monkeypatch.setattr(network_settings_main, "validate_peer_connections", lambda **kwargs: expected)

    result = network_settings_main.test_connection(config)

    assert not result.success
    details = result.format_details()
    assert "Connected: 127.0.0.1:18444" in details
    assert "Failed: 127.0.0.1:18445 (refused)" in details


@pytest.mark.parametrize(
    ("proxy_url", "server_type", "error"),
    [
        ("http://localhost:8080", BlockchainType.CompactBlockFilter, "only supports SOCKS5"),
        ("socks5://user:pass@localhost:9050", BlockchainType.CompactBlockFilter, "proxy authentication"),
        ("https://localhost:8080", BlockchainType.Electrum, "Electrum only supports SOCKS5"),
        ("https://user:pass@localhost:8080", BlockchainType.Esplora, "HTTPS proxy authentication"),
    ],
)
def test_wallet_rejects_invalid_proxy_before_creating_client(
    monkeypatch: pytest.MonkeyPatch, proxy_url: str, server_type: BlockchainType, error: str
) -> None:
    config = TestConfig()
    config.network = bdk.Network.REGTEST
    config.network_config.proxy_url = proxy_url
    config.network_config.server_type = server_type
    wallet = Wallet.__new__(Wallet)
    wallet.config = config
    wallet.client = None
    create_client = Mock()
    monkeypatch.setattr("bitcoin_safe.wallet.Client.from_cbf", create_client)
    monkeypatch.setattr("bitcoin_safe.wallet.Client.from_electrum", create_client)
    monkeypatch.setattr("bitcoin_safe.wallet.Client.from_esplora", create_client)

    with pytest.raises(ValueError, match=error):
        wallet.init_blockchain()
    create_client.assert_not_called()
