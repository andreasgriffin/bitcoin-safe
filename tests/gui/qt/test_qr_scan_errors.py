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

import json
from collections.abc import Iterator
from typing import cast
from unittest.mock import MagicMock, patch

import bdkpython as bdk
import pytest
from bitcoin_safe_lib.bitcoin_data.utils import DecodingException, WrongNetwork
from bitcoin_safe_lib.gui.qt.signal_tracker import SignalProtocol
from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from bitcoin_safe.gui.qt.buttonedit import ButtonEdit
from bitcoin_safe.gui.qt.descriptor_edit import DescriptorEdit
from bitcoin_safe.gui.qt.main import MainWindow
from bitcoin_safe.gui.qt.simple_qr_scanner import SimpleQrScanner
from bitcoin_safe.gui.qt.util import MessageType
from bitcoin_safe.signer import SignatureImporterQR

XPUB = "xpub6BgBgsespWvERF3LHQu6CnqdvfEvtMcQjYrcRzx53QJjSxarj2afYWcLteoGVky7D3UKDP9QyrLprQ3VCECoY49yfdDEHGCtMMj92pReUsQ"
SIGNER_EXPORT = json.dumps({"xfp": "12345678", "p2wsh": XPUB, "p2wsh_deriv": "m/48'/0'/0'/2'"})


class ScannerSignals(QObject):
    close_all_video_widgets = cast(SignalProtocol[[]], pyqtSignal())


@pytest.fixture(autouse=True)
def no_camera() -> Iterator[None]:
    with (
        patch("bitcoin_qr_tools.gui.video_widget.CameraManager.start"),
        patch("bitcoin_qr_tools.gui.video_widget.CameraManager.close"),
    ):
        yield


def test_general_scanner_shows_wrong_network_and_raw_content(qtbot: QtBot) -> None:
    signals = ScannerSignals()
    with (
        patch("bitcoin_safe.gui.qt.simple_qr_scanner.do_copy"),
        patch("bitcoin_safe.gui.qt.simple_qr_scanner.show_textedit_message") as show_result,
        patch("bitcoin_safe.gui.qt.simple_qr_scanner.Message") as message,
    ):
        scanner = SimpleQrScanner(bdk.Network.REGTEST, signals.close_all_video_widgets, "QR Scanner")
        qtbot.addWidget(scanner)
        scanner.signal_raw_qr_data.emit(SIGNER_EXPORT.encode())

    assert show_result.call_args.kwargs["text"] == SIGNER_EXPORT
    assert show_result.call_args.kwargs["label_description"] == ""
    message.assert_called_once_with("Expected tpub... for REGTEST", type=MessageType.Error)


def test_general_scanner_still_shows_plain_text(qtbot: QtBot) -> None:
    signals = ScannerSignals()
    with (
        patch("bitcoin_safe.gui.qt.simple_qr_scanner.do_copy"),
        patch("bitcoin_safe.gui.qt.simple_qr_scanner.show_textedit_message") as show_result,
        patch("bitcoin_safe.gui.qt.simple_qr_scanner.Message") as message,
    ):
        scanner = SimpleQrScanner(bdk.Network.SIGNET, signals.close_all_video_widgets, "QR Scanner")
        qtbot.addWidget(scanner)
        scanner.signal_raw_qr_data.emit(b"plain text")

    assert show_result.call_args.kwargs["text"] == "plain text"
    assert show_result.call_args.kwargs["label_description"] == ""
    message.assert_not_called()


@pytest.mark.parametrize("close_on_result", [False, True])
def test_import_scanner_reports_wrong_network(qapp: QApplication, close_on_result: bool) -> None:
    signals = ScannerSignals()
    edit = ButtonEdit(signals.close_all_video_widgets)
    with (
        patch("bitcoin_safe.gui.qt.buttonedit.question_dialog") as question,
        patch("bitcoin_safe.gui.qt.buttonedit.Message") as message,
    ):
        edit.input_qr_from_camera(bdk.Network.REGTEST, close_camera_on_result=close_on_result)
        scanner = edit._temp_bitcoin_video_widget
        assert scanner is not None
        scanner.signal_raw_qr_data.emit(SIGNER_EXPORT.encode())

    question.assert_not_called()
    message.assert_called_once_with(
        "WrongNetwork\nExpected tpub... for REGTEST", type=MessageType.Error, parent=edit
    )
    assert not scanner.timer.isActive()
    edit.close()


def test_general_scanner_reports_errors_before_raw_content(qtbot: QtBot) -> None:
    signals = ScannerSignals()
    with patch("bitcoin_safe.gui.qt.simple_qr_scanner.Message") as message:
        scanner = SimpleQrScanner(bdk.Network.REGTEST, signals.close_all_video_widgets, "QR Scanner")
        qtbot.addWidget(scanner)
        with patch.object(
            scanner.meta_data_handler,
            "get_complete_raw_preserve_memory",
            side_effect=WrongNetwork("wrong network"),
        ):
            scanner.signal_raw_qr_data.emit(SIGNER_EXPORT.encode())
    message.assert_called_once_with("wrong network", type=MessageType.Error)


def test_raw_signature_scanner_does_not_report_bitcoin_decoding_errors(qtbot: QtBot) -> None:
    signals = ScannerSignals()
    with patch("bitcoin_safe.gui.qt.simple_qr_scanner.Message") as message:
        scanner = SimpleQrScanner(
            bdk.Network.REGTEST, signals.close_all_video_widgets, "Signed Message", display_result=False
        )
        qtbot.addWidget(scanner)
        scanner.signal_raw_qr_data.emit(SIGNER_EXPORT.encode())
    message.assert_not_called()


@pytest.mark.parametrize("retry", [False, True])
def test_transaction_import_shows_details(retry: bool) -> None:
    error = DecodingException("Invalid data")
    main_window = MagicMock()
    main_window.tr.side_effect = lambda text: text
    with patch("bitcoin_safe.gui.qt.main.question_dialog", return_value=retry) as question:
        MainWindow._load_tx_like_from_qr_exception_callback(main_window, error)
    assert question.call_args.args[0].endswith(f"\n\n{error}")
    assert main_window.load_tx_like_from_qr.called is retry


def test_descriptor_and_transaction_import_keep_wrong_network_error_message() -> None:
    error = WrongNetwork("Expected tpub")
    descriptor = MagicMock()
    with (
        patch("bitcoin_safe.gui.qt.descriptor_edit.question_dialog") as question,
        patch("bitcoin_safe.gui.qt.descriptor_edit.Message") as message,
    ):
        DescriptorEdit._exception_callback(descriptor, error)
    question.assert_not_called()
    assert str(error) in message.call_args.args[0]

    main_window = MagicMock()
    with (
        patch("bitcoin_safe.gui.qt.main.question_dialog") as question,
        patch("bitcoin_safe.gui.qt.main.Message") as message,
    ):
        MainWindow._load_tx_like_from_qr_exception_callback(main_window, error)
    question.assert_not_called()
    assert str(error) in message.call_args.args[0]


def test_signature_import_keeps_wrong_network_error_message(qapp: QApplication) -> None:
    importer = MagicMock()
    importer.network = bdk.Network.SIGNET
    with (
        patch("bitcoin_safe.signer.question_dialog") as question,
        patch("bitcoin_safe.signer.Message") as message,
    ):
        SignatureImporterQR.sign(importer, MagicMock())
        scanner = importer._temp_bitcoin_video_widget
        scanner.signal_raw_qr_data.emit(SIGNER_EXPORT.encode())
        scanner.close()
    question.assert_not_called()
    assert "Expected tpub... for SIGNET" in message.call_args.args[0]
