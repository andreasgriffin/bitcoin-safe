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
import logging
import platform
import shutil
import socket
import webbrowser
from _thread import LockType
from concurrent.futures import Future
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import partial
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Lock
from types import TracebackType
from typing import Any, cast
from urllib.parse import parse_qs, urljoin, urlparse
from uuid import uuid4

from bitcoin_safe_lib.async_tools.loop_in_thread import LoopInThread
from bitcoin_safe_lib.gui.qt.signal_tracker import SignalProtocol
from bitcoin_safe_lib.proxy_info import ProxyInfo
from PyQt6.QtCore import (
    QSize,
    Qt,
    QTimer,
    QUrl,
    pyqtBoundSignal,
    pyqtSignal,
)
from PyQt6.QtGui import QCloseEvent
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from bitcoin_safe.config import BtcPayInvoiceDetails, UserConfig
from bitcoin_safe.constants import APP_NAME, LOGO_NAME, SUPPORT_EMAIL
from bitcoin_safe.gui.qt.util import svg_tools
from bitcoin_safe.gui.qt.website import homepage_url
from bitcoin_safe.logging_handlers import mail_help_contact
from bitcoin_safe.network_utils import post_form_async
from bitcoin_safe.plugin_framework.subscription_api_client import SubscriptionApiClient
from bitcoin_safe.util import SATOSHIS_PER_BTC, OptExcInfo
from bitcoin_safe.util_os import webopen

from ...fx import FX
from .ui_tx.spinbox import FiatSpinBox

logger = logging.getLogger(__name__)

DONATION_INVOICE_PATH = "/api/v1/invoices"
INVOICE_TIMEOUT = timedelta(minutes=15)


@dataclass
class CallbackServerState:
    invoice_details: BtcPayInvoiceDetails
    server: HTTPServer
    serve_future: Future[Any]
    port: int
    started_at: datetime
    invoice_url: str | None = None
    _lock: LockType = field(default_factory=Lock, init=False, repr=False)
    _received_at: datetime | None = field(default=None, init=False)
    _closed: bool = field(default=False, init=False)

    def record_callback(self) -> datetime | None:
        """Record receipt before the GUI can process an expiry event."""
        with self._lock:
            if self._closed:
                return None
            if self._received_at is not None:
                return self._received_at
            now = datetime.now()
            if now - self.started_at > INVOICE_TIMEOUT:
                return None
            self._received_at = now
            return now

    def is_pending(self, received_at: datetime) -> bool:
        with self._lock:
            return not self._closed and self._received_at == received_at

    def expire(self) -> bool:
        with self._lock:
            if self._received_at is not None or self._closed:
                return False
            self._closed = True
            return True

    def close(self) -> None:
        with self._lock:
            self._closed = True


class BTCPayWebButton(QPushButton):
    signal_payment_completed = cast(SignalProtocol[[BtcPayInvoiceDetails]], pyqtSignal(BtcPayInvoiceDetails))
    signal_update_status = cast(SignalProtocol[[str]], pyqtSignal(str))
    signal_callback_received = cast(
        SignalProtocol[[BtcPayInvoiceDetails, datetime]], pyqtSignal(BtcPayInvoiceDetails, object)
    )

    def __init__(
        self,
        config: UserConfig,
        loop_in_thread: LoopInThread,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.signal_callback_received.connect(self._handle_callback_request)
        self.config = config
        self.amount: int | None = None
        self.loop_in_thread = loop_in_thread
        self._callback_server_state: CallbackServerState | None = None
        self._callback_timeout_timer: QTimer | None = None
        self.future_invoice: Future[Any] | None = None
        self.invoice_id: str = str(uuid4())
        self._checkout_desc: str | None = None

        self.signal_update_status.emit(self.tr("Choose an amount and create a donation invoice."))
        self.updateUi()

    # ---------- public action ----------

    def set_amount(self, amount: int) -> None:
        self.amount = amount

    def set_checkout_desc(self, checkout_desc: str | None) -> None:
        self._checkout_desc = checkout_desc.strip() if checkout_desc else None

    def create_invoice(self) -> None:
        # cancel old creation
        self.cancel_invoice_task()
        self._stop_callback_server()

        if not self.amount:
            self.signal_update_status.emit(self.tr("Please choose an amount."))
            return

        invoice_details = BtcPayInvoiceDetails(
            id=self.invoice_id, amount=self.amount, url=None, bitcoin_address=None
        )

        redirect_url_override = self._start_callback_server(invoice_details=invoice_details)
        if redirect_url_override:
            self.signal_update_status.emit(
                self.tr(
                    "Requesting invoice... A browser will open and {app_name} will listen for the callback locally."
                ).format(app_name=APP_NAME)
            )
        else:
            self.signal_update_status.emit(
                self.tr(
                    "Could not start the local callback server. Opening the invoice in your browser without automatic confirmation."
                )
            )
            self.signal_update_status.emit(self.tr("Requesting invoice..."))

        self.setEnabled(False)

        self.future_invoice = self.loop_in_thread.run_task(
            self._create_invoice_request(
                redirect_url_override=redirect_url_override,
                invoice_details=invoice_details,
                checkout_desc=self._checkout_desc,
            ),
            on_success=self._on_invoice_created,
            on_error=partial(self._on_invoice_error, invoice_details),
            key="donation_invoice",
        )

    # ---------- async / network ----------

    async def _create_invoice_request(
        self,
        invoice_details: BtcPayInvoiceDetails,
        redirect_url_override: str | None = None,
        checkout_desc: str | None = None,
    ) -> tuple[int, BtcPayInvoiceDetails]:
        proxy_info = (
            ProxyInfo.parse(self.config.network_config.proxy_url)
            if self.config.network_config.proxy_url
            else None
        )
        if not invoice_details.amount:
            raise ValueError("Invoice must have an amount")

        proxy_dict = proxy_info.get_requests_proxy_dict() if proxy_info else None
        store = await asyncio.to_thread(SubscriptionApiClient(proxy_dict).fetch_store)
        invoice_endpoint = f"{store.base_url.rstrip('/')}{DONATION_INVOICE_PATH}"

        redirect_url = redirect_url_override or f"https://bitcoin-safe.org/redirecturl{uuid4()}"
        request_data: dict[str, str] = {
            "storeId": store.store_id,
            "currency": "BTC",
            "price": f"{invoice_details.amount / SATOSHIS_PER_BTC:.8f}",
            "browserRedirect": redirect_url,
        }
        if invoice_details.id:
            request_data["orderId"] = invoice_details.id
        if checkout_desc:
            request_data["checkoutDesc"] = checkout_desc

        response = await post_form_async(
            url=invoice_endpoint,
            data=request_data,
            proxy_info=proxy_info,
            timeout=20 if proxy_info else 10,
            allow_redirects=False,
        )
        status_code, invoice_url = response.status_code, response.headers.get("Location")

        invoice_details.url = urljoin(invoice_endpoint, invoice_url) if invoice_url else None

        return status_code, invoice_details

    # ---------- callbacks ----------

    def _on_invoice_created(self, result: tuple[int, BtcPayInvoiceDetails]) -> None:
        self.future_invoice = None
        status_code, invoice_details = result
        self.setEnabled(True)

        if not invoice_details.url:
            self.signal_update_status.emit(self.tr("Could not create invoice. Please try again."))
            self.signal_payment_completed.emit(invoice_details)
            self._stop_callback_server()
            return

        if status_code >= 400:
            self._stop_callback_server()
            self.signal_update_status.emit(
                self.tr("Invoice service returned an error ({code}).").format(code=status_code)
            )
            return

        if self._callback_server_state:
            self._callback_server_state.invoice_url = invoice_details.url

        callback_available = self._callback_server_state is not None
        if not self._open_invoice_in_browser(invoice_details.url):
            self._show_browser_open_failure(invoice_details.url)
            return

        if callback_available:
            message = self.tr("Complete the payment in your browser.")
            self.signal_update_status.emit(
                self._status_with_invoice_link(
                    message,
                    invoice_details.url,
                    support_email=SUPPORT_EMAIL,
                )
            )
        else:
            message = self.tr(
                "Invoice ready. Complete the payment in your browser. Automatic confirmation may not be available."
            )
            self.signal_update_status.emit(self._status_with_invoice_link(message, invoice_details.url))

    def _on_invoice_error(self, invoice_details: BtcPayInvoiceDetails, exc_info: OptExcInfo) -> None:
        self.future_invoice = None
        exc_info_for_logger: tuple[type[BaseException], BaseException, TracebackType | None] | None = None
        if exc_info and exc_info[0] and exc_info[1]:
            exc_info_for_logger = cast(
                tuple[type[BaseException], BaseException, "TracebackType | None"], exc_info
            )

        logger.error("Failed to create donation invoice", exc_info=exc_info_for_logger)
        self.setEnabled(True)
        self.signal_update_status.emit(
            self.tr("Unable to reach the donation server. Please try again later.")
        )
        invoice_details.paid = False
        self.signal_payment_completed.emit(invoice_details)
        self._stop_callback_server()

    def cancel_invoice_task(self) -> None:
        # cancel pending async task if supported
        if self.future_invoice is not None and not self.future_invoice.done():
            try:
                self.future_invoice.cancel()
            except Exception:
                pass
            self.future_invoice = None
        self._stop_callback_server()

    def _start_callback_timeout_timer(self) -> None:
        if self._callback_timeout_timer is None:
            self._callback_timeout_timer = QTimer(self)
            self._callback_timeout_timer.setSingleShot(True)
            self._callback_timeout_timer.timeout.connect(self._on_callback_timeout)
        self._callback_timeout_timer.start(int(INVOICE_TIMEOUT.total_seconds() * 1000))

    def _on_callback_timeout(self) -> None:
        state = self._callback_server_state
        if not state:
            return
        remaining = (state.started_at + INVOICE_TIMEOUT - datetime.now()).total_seconds()
        if remaining > 0:
            if self._callback_timeout_timer is not None:
                self._callback_timeout_timer.start(max(1, int(remaining * 1000)))
            return
        if not state.expire():
            return
        invoice_url = state.invoice_url
        self._stop_callback_server()
        if invoice_url:
            self.signal_update_status.emit(
                self.tr(
                    "No browser callback was received before the invoice timed out. Please retry the donation."
                )
            )
        else:
            self.signal_update_status.emit(
                self.tr("No browser callback was received before the invoice timed out. Please try again.")
            )

    def closeEvent(self, a0: QCloseEvent | None) -> None:
        self.cancel_invoice_task()
        self._stop_callback_server()

        super().closeEvent(a0)

    def updateUi(self):
        self.setText(self.tr("Create invoice"))

    # ---------- external browser callback helpers ----------

    def _build_callback_handler(self, invoice_details: BtcPayInvoiceDetails):
        parent = self

        class DonationCallbackHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                parsed = urlparse(self.path)
                if parsed.path != "/donation/callback":
                    self.send_error(404)
                    return

                query = parse_qs(parsed.query)
                invoice_query = query.get("invoice", [""])[0]
                if invoice_query != invoice_details.id:
                    self.send_error(400, "Unknown invoice")
                    return

                state = parent._callback_server_state
                if not state or state.invoice_details is not invoice_details:
                    self.send_error(410, "Invoice is no longer available")
                    return
                received_at = state.record_callback()
                if received_at is None:
                    self.send_error(410, "Invoice has expired")
                    return
                try:
                    parent.signal_callback_received.emit(invoice_details, received_at)
                except RuntimeError:
                    # The button may have been destroyed while this request arrived.
                    self.send_error(410, "Invoice is no longer available")
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(
                    (
                        "<!doctype html><html><body><h3>Thanks!</h3>"
                        f"<p>You can return to {APP_NAME}.</p></body></html>"
                    ).encode()
                )

            def log_message(self, format: str, *args: Any) -> None:
                logger.debug("Donation callback server: " + format % args)

        return DonationCallbackHandler

    def _start_callback_server(self, invoice_details: BtcPayInvoiceDetails) -> str | None:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
        except OSError:
            logger.exception("Failed to bind a local port for the callback listener")
            return None

        handler = self._build_callback_handler(invoice_details)
        try:
            server = HTTPServer(("127.0.0.1", port), handler)
        except OSError:
            logger.exception("Failed to start the callback HTTP server on port %s", port)
            return None

        serve_future = self.loop_in_thread.run_background(asyncio.to_thread(server.serve_forever))

        self._callback_server_state = CallbackServerState(
            invoice_details=invoice_details,
            server=server,
            serve_future=serve_future,
            port=port,
            started_at=datetime.now(),
        )
        logger.info(f"started  callback_server  {invoice_details.id=}, {port=}")
        self._start_callback_timeout_timer()
        return f"http://127.0.0.1:{port}/donation/callback?invoice={invoice_details.id}"

    def _request_stop_callback_server(self, state: CallbackServerState | None = None) -> None:
        self._stop_callback_server(state)

    def _stop_callback_server(self, state: CallbackServerState | None = None) -> None:
        state = self._consume_callback_server_state(state)
        if not state:
            return

        self.loop_in_thread.run_background(self._shutdown_callback_server(state))

    def _consume_callback_server_state(
        self, state: CallbackServerState | None = None
    ) -> CallbackServerState | None:
        if state is None:
            state = self._callback_server_state
        if state is None:
            return None
        if self._callback_server_state is state:
            if self._callback_timeout_timer is not None:
                self._callback_timeout_timer.stop()
            self._callback_server_state = None
        state.close()
        return state

    async def _shutdown_callback_server(self, state: CallbackServerState) -> None:
        await asyncio.to_thread(self._shutdown_callback_server_blocking, state)

    def _shutdown_callback_server_blocking(self, state: CallbackServerState) -> None:
        try:
            state.server.shutdown()
        except Exception:
            logger.exception("Failed to shutdown callback server cleanly")
        try:
            state.server.server_close()
        except Exception:
            logger.exception("Failed to close callback server socket cleanly")
        if not state.serve_future.done():
            try:
                state.serve_future.result(timeout=2)
            except Exception:
                logger.exception("Failed while waiting for callback server thread to stop")

    def _handle_callback_request(self, invoice_details: BtcPayInvoiceDetails, received_at: datetime) -> None:
        state = self._callback_server_state
        if not state or state.invoice_details is not invoice_details or not state.is_pending(received_at):
            return
        self._request_stop_callback_server(state)
        self.signal_update_status.emit(self.tr("Payment confirmed via browser callback. Thank you!"))

        invoice_details.paid = True
        self.signal_payment_completed.emit(invoice_details)

    def _show_browser_open_failure(self, invoice_url: str) -> None:
        self.signal_update_status.emit(
            self._status_with_invoice_link(self.tr("Could not open your browser automatically."), invoice_url)
        )

    def _status_with_invoice_link(
        self, message: str, invoice_url: str, support_email: str | None = None
    ) -> str:
        escaped_message = escape(message).replace("\n", "<br>")
        escaped_url = escape(invoice_url, quote=True)
        parts = [escaped_message]
        if support_email:
            escaped_email = escape(support_email, quote=True)
            parts.append(
                self.tr(
                    "If there is an issue, please do not hesitate to contact us at "
                    '<a href="mailto:{email}">{email}</a>.'
                ).format(email=escaped_email)
            )
        parts.append(
            self.tr('If the browser did not open, click <a href="{url}">here</a>.').format(url=escaped_url)
        )
        return "<br>".join(parts)

    def _has_url_handler(self, url: QUrl) -> bool:
        if not url.isValid():
            return False

        scheme = url.scheme().lower()
        if scheme not in {"http", "https"}:
            return False

        system = platform.system()
        if system == "Windows":
            return self._has_windows_url_handler(scheme) or self._has_stdlib_browser_handler()
        if system == "Darwin":
            return bool(shutil.which("open")) or self._has_stdlib_browser_handler()
        if system == "Linux":
            return any(shutil.which(helper) for helper in ("xdg-open", "gio", "gvfs-open")) or (
                self._has_stdlib_browser_handler()
            )

        return self._has_stdlib_browser_handler()

    def _has_stdlib_browser_handler(self) -> bool:
        try:
            webbrowser.get()
        except webbrowser.Error:
            return False
        return True

    def _has_windows_url_handler(self, scheme: str) -> bool:
        try:
            import winreg
        except ImportError:
            return False

        winreg_module = cast(Any, winreg)
        key_candidates: list[tuple[Any, str]] = []
        try:
            with winreg_module.OpenKey(
                winreg_module.HKEY_CURRENT_USER,
                rf"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\{scheme}\UserChoice",
            ) as key:
                prog_id, _ = winreg_module.QueryValueEx(key, "ProgId")
                if prog_id:
                    key_candidates.append((winreg_module.HKEY_CLASSES_ROOT, rf"{prog_id}\shell\open\command"))
        except OSError:
            pass

        key_candidates.append((winreg_module.HKEY_CLASSES_ROOT, rf"{scheme}\shell\open\command"))

        for root_key, key_path in key_candidates:
            try:
                with winreg_module.OpenKey(root_key, key_path) as key:
                    command, _ = winreg_module.QueryValueEx(key, "")
                    if isinstance(command, str) and command.strip():
                        return True
            except OSError:
                continue

        return False

    def _open_invoice_in_browser(self, invoice_url: str) -> bool:
        url = QUrl(invoice_url)
        if not url.isValid():
            logger.warning("Donation invoice URL is invalid: %s", invoice_url)
            return False

        if not self._has_url_handler(url):
            logger.warning("No browser handler detected for donation invoice URL: %s", invoice_url)

        opened = webopen(invoice_url)
        if not opened:
            logger.warning("Failed to open donation invoice URL in browser: %s", invoice_url)
        return bool(opened)


class DonationInvoiceWidget(QWidget):
    payment_completed = cast(SignalProtocol[[BtcPayInvoiceDetails]], pyqtSignal(BtcPayInvoiceDetails))

    def __init__(
        self,
        amount: float,
        currency_iso: str,
        fx: FX,
        loop_in_thread: LoopInThread,
        signal_currency_changed: SignalProtocol[[]] | pyqtBoundSignal,
        signal_language_switch: SignalProtocol[[]] | pyqtBoundSignal,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)

        self.fx = fx

        self.donate_row = QHBoxLayout()
        self.fiat_label = QLabel(self)
        self.fiat_unit = QLabel(self)
        self.fiat_label.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight)
        self.fiat_spin_box = FiatSpinBox(
            fx=fx,
            signal_currency_changed=signal_currency_changed,
            signal_language_switch=signal_language_switch,
        )
        self.message_label = QLabel(self)
        self.message_input = QLineEdit(self)
        self.message_input.textChanged.connect(self._sync_message_to_button)

        self.status_label = QLabel(self)
        self.status_label.setTextFormat(Qt.TextFormat.AutoText)
        self.status_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextBrowserInteraction | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        self.status_label.setOpenExternalLinks(True)
        self.status_label.setWordWrap(True)
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.payment_button = BTCPayWebButton(
            config=fx.config,
            loop_in_thread=loop_in_thread,
            parent=self,
        )
        self.payment_button.clicked.connect(self.payment_button.create_invoice)
        self.payment_button.signal_payment_completed.connect(self.payment_completed.emit)
        self.payment_button.signal_update_status.connect(self._update_status)

        self.donate_row.addStretch()
        self.donate_row.addWidget(self.fiat_label)
        self.donate_row.addWidget(self.fiat_spin_box)
        self.donate_row.addWidget(self.fiat_unit)
        self.donate_row.addWidget(self.payment_button)
        self.donate_row.addStretch()

        self.message_row = QHBoxLayout()
        self.message_row.addStretch()
        self.message_row.addWidget(self.message_label)
        self.message_row.addWidget(self.message_input)
        self.message_row.addStretch()

        self.fiat_spin_box.setValue(amount)
        self.fiat_spin_box.setCurrencyCode(currency_iso)
        self._sync_amount_to_button()
        self._sync_message_to_button()

        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        layout.addLayout(self.donate_row)
        layout.addLayout(self.message_row)
        layout.addWidget(self.status_label)

        self._update_status("")
        self.updateUi()

        self.fiat_spin_box.valueChanged.connect(self._sync_amount_to_button)
        signal_currency_changed.connect(self._sync_amount_to_button)

    def _update_status(self, message: str) -> None:
        logger.info(f"{message}")
        self.status_label.setText(str(message))

    def _sync_amount_to_button(self, *args) -> None:
        amount = self.fx.fiat_to_btc(self.fiat_spin_box.value(), self.fx.get_currency_iso())
        self.payment_button.set_amount(amount if amount is not None else 0)

    def _sync_message_to_button(self, *args) -> None:
        self.payment_button.set_checkout_desc(self.message_input.text())

    def closeEvent(self, a0: QCloseEvent | None) -> None:
        self.payment_button.close()
        super().closeEvent(a0)

    def updateUi(self):
        currency_symbol = self.fx.get_currency_symbol()
        self.fiat_unit.setText(currency_symbol)
        self.fiat_label.setText(self.tr("Value"))
        self.message_label.setText(self.tr("Message (optional)"))
        self.message_input.setPlaceholderText(self.tr("Thanks for {app_name}!").format(app_name=APP_NAME))
        self.payment_button.updateUi()


class DonateDialog(QWidget):
    aboutToClose = cast(SignalProtocol[[QWidget]], pyqtSignal(QWidget))

    def __init__(
        self,
        fx: FX,
        loop_in_thread: LoopInThread,
        signal_currency_changed: SignalProtocol[[]] | pyqtBoundSignal,
        signal_language_switch: SignalProtocol[[]] | pyqtBoundSignal,
        parent: QWidget | None = None,
        on_about_to_close: SignalProtocol[[QWidget]] | None = None,
    ):
        super().__init__(parent)

        self._on_about_to_close = on_about_to_close

        self.setWindowTitle(self.tr("Support {app_name}").format(app_name=APP_NAME))
        self.setWindowIcon(svg_tools.get_QIcon(LOGO_NAME))
        self.setMinimumWidth(420)
        self.setMinimumHeight(620)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(40, 40, 40, 40)

        logo_label = QLabel()
        logo_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo_label.setPixmap(svg_tools.get_QIcon(LOGO_NAME).pixmap(QSize(96, 96), self.devicePixelRatioF()))
        layout.addWidget(logo_label)

        title_label = QLabel(
            self.tr("Help {app_name} grow as Free and Open Source Software.").format(app_name=APP_NAME)
        )
        title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_label.setWordWrap(True)
        title_label.setStyleSheet("font-weight: 600; font-size: 14pt;")
        layout.addWidget(title_label)

        description = QLabel(
            self.tr(
                "{app_name} is community funded. Your support keeps development independent, "
                "lets us ship new features, and improves security reviews. Larger supporters "
                "can be featured on our <a href='{url}'>supporters page</a>."
            ).format(app_name=APP_NAME, url=homepage_url("donate/"))
        )
        description.setAlignment(Qt.AlignmentFlag.AlignCenter)
        description.setWordWrap(True)
        description.setOpenExternalLinks(True)
        layout.addWidget(description)

        currency_iso = fx.get_currency_iso()

        self.donation_widget = DonationInvoiceWidget(
            amount=fx.btc_to_fiat(fx.fiat_to_btc(10, "USD") or 10_000, currency=currency_iso) or 10,
            currency_iso=currency_iso,
            fx=fx,
            loop_in_thread=loop_in_thread,
            signal_currency_changed=signal_currency_changed,
            signal_language_switch=signal_language_switch,
            parent=self,
        )
        self.donation_widget.payment_completed.connect(self._on_payment_complete)
        layout.addWidget(self.donation_widget)

        contact_label = QLabel(
            self.tr(
                "Want to discuss a larger contribution or partnership? Use the contact button "
                "below to reach us."
            )
        )
        contact_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        contact_label.setWordWrap(True)
        layout.addWidget(contact_label)

        self.contact_button = QPushButton(self.tr("Email us"))
        self.contact_button.clicked.connect(mail_help_contact)
        layout.addWidget(self.contact_button, alignment=Qt.AlignmentFlag.AlignCenter)

    def _on_payment_complete(self, invoice_details: BtcPayInvoiceDetails) -> None:
        if not invoice_details.paid:
            return
        message = self.tr("Donation successful. Thank you so much for supporting {app_name}!").format(
            app_name=APP_NAME
        )
        QMessageBox.information(self, self.tr("Donation"), message)

    def closeEvent(self, a0: QCloseEvent | None):
        """CloseEvent."""
        self.donation_widget.close()
        self.aboutToClose.emit(self)  # Emit the signal when the window is about to close
        super().closeEvent(a0)
