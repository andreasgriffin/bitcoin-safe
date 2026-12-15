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

import asyncio
import ipaddress
import json
import logging
import multiprocessing
import socket
import ssl
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from dataclasses import dataclass, replace
from multiprocessing.connection import Connection
from pathlib import Path
from threading import BoundedSemaphore
from time import monotonic
from typing import Any, Literal
from urllib.parse import unquote, urlparse

import aiohttp
import bdkpython as bdk
import requests
import socks
from aiohttp_socks import ProxyConnector
from bitcoin_safe_lib.proxy_info import ProxyInfo
from cachetools.func import ttl_cache

from bitcoin_safe.util import default_timeout

logger = logging.getLogger(__name__)


class ExternalPluginError(Exception):
    """Error raised when an external plugin operation (e.g. downloading a
    plugin source) fails. Defined here so ``fetch_bytes`` can raise it and
    plugin-framework callers catch it via ``except ExternalPluginError``.
    """


class RequestsGetException(ExternalPluginError):
    pass


def _resolve_bdk_proxy_host(host: str, result: Connection) -> None:
    """Resolve in a separate process so a stuck system resolver can be terminated."""
    try:
        result.send((socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)[0][4][0], None))
    except OSError as exc:
        result.send((None, str(exc)))
    finally:
        result.close()


class BdkProxyResolver:
    """Bound concurrent DNS lookups and terminate them when their deadline expires."""

    def __init__(self) -> None:
        self._slots = BoundedSemaphore(4)
        self._context = multiprocessing.get_context("spawn")

    def resolve(self, proxy_info: ProxyInfo, timeout: float = 5.0) -> bdk.Socks5Proxy:
        # Validate the proxy before starting a process, without resolving its hostname.
        proxy_info.get_url()
        replace(proxy_info, host="127.0.0.1").to_bdk()
        assert proxy_info.host is not None
        if is_ip_address(proxy_info.host):
            return proxy_info.to_bdk()

        deadline = monotonic() + timeout
        if not self._slots.acquire(timeout=max(0, deadline - monotonic())):
            raise TimeoutError("Timed out resolving the BDK proxy host")
        try:
            reader, writer = self._context.Pipe(duplex=False)
            process = self._context.Process(
                target=_resolve_bdk_proxy_host, args=(proxy_info.host, writer), daemon=True
            )
            try:
                process.start()
                writer.close()
                if not reader.poll(max(0, deadline - monotonic())):
                    raise TimeoutError("Timed out resolving the BDK proxy host")
                try:
                    address, error = reader.recv()
                except EOFError as exc:
                    raise OSError("BDK proxy host resolver exited unexpectedly") from exc
                if error is not None:
                    raise OSError(error)
                return replace(proxy_info, host=address).to_bdk()
            finally:
                reader.close()
                writer.close()
                if process.pid is not None:
                    if process.is_alive():
                        process.terminate()
                    process.join()
                    process.close()
        finally:
            self._slots.release()


bdk_proxy_resolver = BdkProxyResolver()


class IpAddress(bdk.IpAddress):
    _RESOLVE_TIMEOUT_SECONDS = 5.0

    @staticmethod
    def _resolve_domain(host: str, timeout: float, proxy_info: ProxyInfo | None = None) -> str:
        """Resolve domain."""
        addresses = resolve_host_addresses(host, proxy_info=proxy_info, timeout=timeout)
        if not addresses:
            raise ValueError(f"Could not resolve domain {host!r} to an IP address")
        return addresses[0]

    @classmethod
    def from_host(cls, host: str, proxy_info: ProxyInfo | None = None):
        """From host."""
        try:
            host_ip = ipaddress.ip_address(host)
        except ValueError:
            resolved_host = cls._resolve_domain(host, cls._RESOLVE_TIMEOUT_SECONDS, proxy_info=proxy_info)
            host_ip = ipaddress.ip_address(resolved_host)
        host = str(host_ip.exploded)

        try:
            a1, a2, a3, a4 = host.split(".")
            return cls.from_ipv4(int(a1), int(a2), int(a3), int(a4))
        except Exception:
            pass

        try:
            a1, a2, a3, a4, a5, a6, a7, a8 = host.split(":")
            return cls.from_ipv6(
                int(a1, 16),
                int(a2, 16),
                int(a3, 16),
                int(a4, 16),
                int(a5, 16),
                int(a6, 16),
                int(a7, 16),
                int(a8, 16),
            )
        except Exception:
            pass
        raise Exception(f"{host=} could not be converted to {cls}")


@dataclass(frozen=True)
class ResolvedEndpoint:
    host: str
    port: int | None
    family: int


@dataclass(frozen=True)
class AsyncHttpResponse:
    status_code: int
    headers: dict[str, str]
    body: bytes


async def connect_https_proxy(
    host: str, port: int, proxy_info: ProxyInfo
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """Establish a verified TLS connection to the proxy, then request a CONNECT tunnel."""
    if proxy_info.username is not None or proxy_info.password is not None:
        raise ValueError("HTTPS proxy authentication is not supported")
    if not host or any(c.isspace() or ord(c) < 32 or ord(c) == 127 or c in "/?#@" for c in host):
        raise ValueError("Invalid destination host")
    if not 1 <= port <= 65535:
        raise ValueError("Invalid destination port")
    assert proxy_info.host is not None, "Proxy information incomplete"
    assert proxy_info.port is not None, "Proxy information incomplete"
    host = host.encode("idna").decode("ascii")
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    authority = f"{host}:{port}"
    reader, writer = await asyncio.open_connection(
        proxy_info.host, proxy_info.port, ssl=ssl.create_default_context(), server_hostname=proxy_info.host
    )
    try:
        writer.write(f"CONNECT {authority} HTTP/1.1\r\nHost: {authority}\r\n\r\n".encode("ascii"))
        await writer.drain()
        response = await reader.readuntil(b"\r\n\r\n")
        status_line = response.split(b"\r\n", 1)[0].split(b" ", 2)
        if (
            len(status_line) < 2
            or status_line[0] not in (b"HTTP/1.0", b"HTTP/1.1")
            or len(status_line[1]) != 3
            or not status_line[1].isdigit()
            or not 200 <= int(status_line[1]) < 300
        ):
            raise ConnectionError("HTTPS proxy CONNECT failed")
        return reader, writer
    except BaseException:
        writer.close()
        raise


def _aiohttp_session_kwargs(
    proxy_info: ProxyInfo | None, timeout: float
) -> tuple[dict[str, Any], dict[str, Any]]:
    session_kwargs: dict[str, Any] = {"timeout": aiohttp.ClientTimeout(total=timeout)}
    request_kwargs: dict[str, Any] = {}

    if not proxy_info:
        return session_kwargs, request_kwargs

    scheme = proxy_info.scheme.lower()
    if scheme.startswith("socks"):
        session_kwargs["connector"] = ProxyConnector.from_url(
            proxy_info.get_url_no_h(), rdns=scheme.endswith("h")
        )
        return session_kwargs, request_kwargs

    if scheme.startswith("http"):
        request_kwargs["proxy"] = proxy_info.get_url()
        return session_kwargs, request_kwargs

    raise ValueError(f"Unsupported proxy scheme for aiohttp: {proxy_info.scheme}")


async def post_form_async(
    url: str,
    data: dict[str, str],
    proxy_info: ProxyInfo | None,
    timeout: float,
    allow_redirects: bool = False,
) -> AsyncHttpResponse:
    session_kwargs, request_kwargs = _aiohttp_session_kwargs(proxy_info=proxy_info, timeout=timeout)
    async with aiohttp.ClientSession(**session_kwargs) as session:
        async with session.post(
            url, data=data, allow_redirects=allow_redirects, **request_kwargs
        ) as response:
            return AsyncHttpResponse(
                status_code=response.status,
                headers=dict(response.headers),
                body=await response.read(),
            )


def is_ip_address(host: str) -> bool:
    """Return True when the given host string is an IPv4 or IPv6 literal."""
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def uses_remote_dns(proxy_info: ProxyInfo | None) -> bool:
    """Return True when the proxy resolves hostnames on the proxy side."""
    return bool(proxy_info and proxy_info.scheme.endswith("h"))


def _family_for_ip_literal(host: str) -> int:
    address = ipaddress.ip_address(host)
    return socket.AF_INET if address.version == 4 else socket.AF_INET6


def resolve_host_endpoints(
    host: str,
    proxy_info: ProxyInfo | None,
    port: int | None = None,
    timeout: float | Literal["default"] = "default",
    family: int = socket.AF_UNSPEC,
    socktype: int = socket.SOCK_STREAM,
) -> list[ResolvedEndpoint]:
    """Resolve a host into socket endpoints according to the app's proxy policy."""
    if is_ip_address(host):
        return [ResolvedEndpoint(host=host, port=port, family=_family_for_ip_literal(host))]

    if uses_remote_dns(proxy_info):
        logger.debug("Skipping local DNS resolution for %s because remote-DNS proxy is enabled", host)
        return []

    timeout_seconds = default_timeout(proxy_info, timeout)

    def _resolve() -> list[ResolvedEndpoint]:
        infos = socket.getaddrinfo(host, port, family=family, type=socktype)
        endpoints: list[ResolvedEndpoint] = []
        for family_code, _, _, _, sockaddr in infos:
            resolved_family: int = family_code
            if resolved_family not in (socket.AF_INET, socket.AF_INET6):
                continue
            candidate = sockaddr[0]
            if not isinstance(candidate, str):
                continue
            candidate_port = None
            if len(sockaddr) > 1 and isinstance(sockaddr[1], int):
                candidate_port = sockaddr[1]
            endpoint = ResolvedEndpoint(host=candidate, port=candidate_port, family=resolved_family)
            if endpoint not in endpoints:
                endpoints.append(endpoint)
        return endpoints

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(_resolve)
        try:
            return future.result(timeout=timeout_seconds)
        except FutureTimeoutError:
            logger.warning("Timed out after %s seconds resolving host %r", timeout_seconds, host)
            return []
        except OSError as exc:
            logger.debug("Could not resolve host %r: %s", host, exc)
            return []


async def resolve_host_endpoints_async(
    host: str,
    proxy_info: ProxyInfo | None,
    port: int | None = None,
    timeout: float | Literal["default"] = "default",
    family: int = socket.AF_UNSPEC,
    socktype: int = socket.SOCK_STREAM,
) -> list[ResolvedEndpoint]:
    """Async wrapper around the centralized hostname endpoint resolver."""
    return await asyncio.to_thread(
        resolve_host_endpoints,
        host,
        proxy_info,
        port,
        timeout,
        family,
        socktype,
    )


def resolve_host_addresses(
    host: str,
    proxy_info: ProxyInfo | None,
    timeout: float | Literal["default"] = "default",
    family: int = socket.AF_UNSPEC,
    socktype: int = socket.SOCK_STREAM,
) -> list[str]:
    """Resolve a host into unique IP addresses according to the app's proxy policy."""
    addresses: list[str] = []
    for endpoint in resolve_host_endpoints(
        host=host,
        proxy_info=proxy_info,
        timeout=timeout,
        family=family,
        socktype=socktype,
    ):
        if endpoint.host not in addresses:
            addresses.append(endpoint.host)
    return addresses


async def resolve_host_addresses_async(
    host: str,
    proxy_info: ProxyInfo | None,
    timeout: float | Literal["default"] = "default",
    family: int = socket.AF_UNSPEC,
    socktype: int = socket.SOCK_STREAM,
) -> list[str]:
    """Async wrapper around the centralized hostname resolver."""
    endpoints = await resolve_host_endpoints_async(
        host=host,
        proxy_info=proxy_info,
        timeout=timeout,
        family=family,
        socktype=socktype,
    )
    addresses: list[str] = []
    for endpoint in endpoints:
        if endpoint.host not in addresses:
            addresses.append(endpoint.host)
    return addresses


def clean_electrum_url(url: str, electrum_use_ssl: bool) -> str:
    """Clean electrum url."""
    if electrum_use_ssl and not url.startswith("ssl://"):
        url = "ssl://" + url
    return url


def ensure_scheme(url, default_scheme="https://"):
    """Check if "://" is in the URL and split it."""
    if "://" in url:
        return url  # Return the original URL if   scheme is found
    else:
        return f"{default_scheme}{url}"


def get_host_and_port(url) -> tuple[str | None, int | None]:
    """Get host and port."""
    parsed_url = urlparse(ensure_scheme(url))

    # Extract the hostname and port
    return parsed_url.hostname, parsed_url.port


@ttl_cache(maxsize=1000, ttl=300)
def _cached_get(
    url: str, headers: tuple[tuple[str, str], ...], proxies: tuple[tuple[str, str], ...], timeout: float
) -> requests.Response:
    response = requests.get(url, headers=dict(headers), proxies=dict(proxies) or None, timeout=timeout)
    response.raise_for_status()
    return response


def cached_get(
    url: str, headers: dict[str, str], proxies: dict[str, str] | None, timeout: float, caching: bool = True
) -> requests.Response:
    args = (url, tuple(sorted(headers.items())), tuple(sorted((proxies or {}).items())), timeout)
    return _cached_get(*args) if caching else _cached_get.__wrapped__(*args)


def fetch_bytes(
    url: str,
    headers: dict[str, str],
    proxy_info: ProxyInfo | None,
) -> bytes:
    parsed = urlparse(url)
    if parsed.scheme in ("http", "https"):
        try:
            response = cached_get(
                url,
                headers=headers,
                timeout=default_timeout(proxy_info),
                proxies=proxy_info.get_requests_proxy_dict() if proxy_info else None,
            )
        except requests.RequestException as exc:
            raise RequestsGetException(f"Could not download plugin source URL {url}: {exc}") from exc
        return response.content
    if parsed.scheme == "file":
        return Path(unquote(parsed.path)).read_bytes()

    path = Path(url)
    if path.exists():
        return path.read_bytes()

    raise ValueError(f"Could not read plugin source URL {url}.")


def send_request_to_electrum_server(
    host: str,
    port: int,
    request: dict[str, Any],
    use_ssl: bool,
    proxy_info: ProxyInfo | None,
    timeout: float | Literal["default"] = "default",
) -> dict[str, Any] | None:
    """Sends an arbitrary JSON-RPC request to the Electrum server and returns the
    decoded JSON response.

    Args:
        host (str): The server hostname.
        port (int): The server port.
        request (Dict[str, Any]): The JSON-RPC request as a dictionary.
        use_ssl (bool): Whether to wrap the connection in SSL.
        timeout (int): Connection timeout in seconds.
        proxy_info (Optional[ProxyInfo]): Optional proxy configuration.

    Returns:
        Optional[Dict[str, Any]]: The server's response as a dictionary, or None on failure.
    """
    sock = None
    ssock: socket.socket | None | ssl.SSLContext = None
    timeout = default_timeout(proxy_info, timeout)
    try:
        # Set up the proxy if provided.
        if proxy_info:
            sock = socks.socksocket()
            sock.set_proxy(
                proxy_info.get_socks_scheme(),
                proxy_info.host,
                proxy_info.port,
                rdns=(proxy_info.scheme == "socks5h"),
                username=proxy_info.username,
                password=proxy_info.password,
            )
            sock.settimeout(timeout)
            sock.connect((host, port))
        else:
            sock = socket.create_connection((host, port), timeout=timeout)

        # Wrap the socket with SSL if requested.
        if use_ssl:
            context = ssl.create_default_context()
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            ssock = context.wrap_socket(sock, server_hostname=host)
        else:
            ssock = sock

        if not ssock:
            return None

        # Send the JSON-RPC request.
        request_str: str = json.dumps(request) + "\n"
        ssock.sendall(request_str.encode())

        # Read the response (assumes response fits in 4096 bytes and is newline terminated).
        response_data = ssock.recv(4096).decode()
        response_json: dict[str, Any] = json.loads(response_data.split("\n")[0])
        return response_json

    except Exception as e:
        logger.debug(f"Connection or communication error: {e}")
        return None

    finally:
        # Attempt to close the SSL-wrapped socket if it was created.
        if isinstance(ssock, socket.socket):
            try:
                ssock.close()
            except Exception as close_err:
                logger.debug(f"Error closing SSL socket: {close_err}")
        # If no SSL socket exists, close the plain socket if available.
        elif sock is not None:
            try:
                sock.close()
            except Exception as close_err:
                logger.debug(f"Error closing socket: {close_err}")


def get_electrum_blockheight(
    host: str,
    port: int,
    use_ssl: bool,
    proxy_info: ProxyInfo | None,
    timeout: int = 2,
) -> int | None:
    """Retrieves the current blockchain height from an Electrum server.

    Args:
        host (str): The server hostname.
        port (int): The server port.
        use_ssl (bool): Whether to use SSL for the connection.
        proxy_info (Optional[ProxyInfo]): Optional proxy configuration.
        timeout (int): Connection timeout in seconds. Defaults to 2.

    Returns:
        Optional[int]: The blockchain height if available, else None.
    """
    request: dict[str, Any] = {"id": 0, "method": "blockchain.headers.subscribe", "params": []}
    response = send_request_to_electrum_server(
        host=host, port=port, request=request, use_ssl=use_ssl, timeout=timeout, proxy_info=proxy_info
    )
    if response is None:
        return None
    result = response.get("result")
    if isinstance(result, dict) and "height" in result:
        return int(result["height"])
    return None


def get_electrum_server_version(
    host: str,
    port: int,
    use_ssl: bool,
    proxy_info: ProxyInfo | None,
    timeout: float | Literal["default"] = "default",
) -> str | None:
    """Retrieves the server version from an Electrum server.

    Args:
        host (str): The server hostname.
        port (int): The server port.
        use_ssl (bool): Whether to use SSL for the connection. Defaults to True.
        timeout (int): Connection timeout in seconds. Defaults to 2.
        proxy_info (Optional[ProxyInfo]): Optional proxy configuration.

    Returns:
        Optional[str]: The server version string if available, else None.
    """
    request: dict[str, Any] = {"id": 1, "method": "server.version", "params": ["1.4", "1.4"]}
    response = send_request_to_electrum_server(
        host=host, port=port, request=request, use_ssl=use_ssl, timeout=timeout, proxy_info=proxy_info
    )
    if response is None:
        return None
    if "result" in response:
        logger.debug(f"Server version: {response['result']}")
        return response["result"]
    else:
        logger.debug(f"Failed to retrieve server version for {(host, port, use_ssl)}.")
        return None


if __name__ == "__main__":
    hostname, port = get_host_and_port("electrum.blockstream.info:50002")
    height = get_electrum_blockheight(host=hostname, port=port, use_ssl=True, proxy_info=None)  # type: ignore

    print(height)
