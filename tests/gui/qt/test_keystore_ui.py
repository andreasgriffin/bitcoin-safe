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

from unittest.mock import patch

import bdkpython as bdk
import pytest
from bitcoin_safe_lib.async_tools.loop_in_thread import LoopInThread
from bitcoin_safe_lib.bitcoin_data.data import Data, DataType
from bitcoin_safe_lib.bitcoin_data.signer_info import SignerInfo
from bitcoin_usb.address_types import AddressType, AddressTypes
from bitcoin_usb.dialogs import AutoScanMode
from bitcoin_usb.firmware.capabilities import FirmwareAction, supported_model_ids
from bitcoin_usb.tool_gui import FirmwareModelDialog
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from bitcoin_safe.gui.qt.custom_edits import AnalyzerState
from bitcoin_safe.gui.qt.keystore_ui import KeyStoreUI, KeyStoreUiState
from bitcoin_safe.gui.qt.util import ColorScheme, svg_tools_hardware_signer
from bitcoin_safe.hardware_signers import HardwareSigners
from bitcoin_safe.signals import SignalsMin
from bitcoin_safe.wallet import ProtoWallet

from ...non_gui.utils import create_test_seed_keystores


def _make_widget(
    qtbot: QtBot,
    loop_in_thread: LoopInThread,
    read_only_mode: bool = False,
    network: bdk.Network = bdk.Network.REGTEST,
    show_register_button: bool = True,
    address_type: AddressType = AddressTypes.p2wsh,
    proxy_url: str | None = None,
) -> KeyStoreUI:
    widget = KeyStoreUI(
        network=network,
        get_address_type=lambda: address_type,
        signals_min=SignalsMin(),
        loop_in_thread=loop_in_thread,
        hardware_signer_label="Signer 1",
        read_only_mode=read_only_mode,
        show_register_button=show_register_button,
        proxy_url=proxy_url,
    )
    qtbot.addWidget(widget)
    widget.show()
    return widget


def _select_signer(widget: KeyStoreUI, signer_id: str) -> None:
    hardware_signer = HardwareSigners.from_id(signer_id)
    assert hardware_signer
    widget.combo_brand.setCurrentText(hardware_signer.brand_name)
    widget.combo_model.setCurrentText(hardware_signer.display_name)
    widget.confirm_device_type_selection()


def _set_account_number(widget: KeyStoreUI, monkeypatch, account_number: int) -> None:
    monkeypatch.setattr(
        "bitcoin_safe.gui.qt.keystore_ui.QInputDialog.getInt",
        lambda *args, **kwargs: (account_number, True),
    )
    widget.action_set_account_number.trigger()


def _make_descriptor_strings(
    address_type: AddressType, network: bdk.Network = bdk.Network.REGTEST
) -> tuple[SignerInfo, str, str]:
    key_origin = address_type.key_origin(network)
    keystore = create_test_seed_keystores(signers=1, key_origins=[key_origin], network=network)[0]
    proto = ProtoWallet(
        wallet_id="descriptor-test",
        threshold=1,
        network=network,
        keystores=[keystore],
        address_type=address_type,
    )
    multipath_descriptor = proto.to_multipath_descriptor()
    assert multipath_descriptor
    return (
        SignerInfo(keystore.fingerprint, keystore.key_origin, keystore.xpub),
        str(multipath_descriptor.to_single_descriptors()[0]),
        str(multipath_descriptor),
    )


def test_keystore_ui_add_state(qtbot: QtBot, loop_in_thread: LoopInThread) -> None:
    widget = _make_widget(qtbot, loop_in_thread)

    assert widget.state == KeyStoreUiState.Add
    actual_pixmap = widget.header_icon.pixmap()
    assert actual_pixmap is not None
    expected_icon = svg_tools_hardware_signer.get_QIcon(HardwareSigners.generic.icon_name)
    expected_pixmap = expected_icon.pixmap(34, 34)
    assert actual_pixmap.toImage() == expected_pixmap.toImage()
    assert widget.sizePolicy().verticalPolicy() == widget.sizePolicy().Policy.Fixed
    assert widget.combo_brand.isVisible()
    assert widget.combo_model.isVisible()
    assert widget.button_confirm_signer.isVisible()
    assert not widget.left_widget.isVisible()
    assert not widget.right_widget.isVisible()


def test_keystore_ui_empty_state(qtbot: QtBot, loop_in_thread: LoopInThread) -> None:
    widget = _make_widget(qtbot, loop_in_thread)
    _select_signer(widget, HardwareSigners.krux_diy.id)

    assert widget.state == KeyStoreUiState.Empty
    assert widget.left_widget.isVisible()
    assert widget.right_widget.isVisible()
    assert widget.connect_help_label.isVisible()
    assert widget.connect_help_label.textLabel.text() == "Device instructions"
    assert widget.button_connect_qr.isVisible()
    assert not widget.edit_fingerprint.isVisible()
    assert widget.edit_seed.isVisible()
    assert widget.textEdit_description.isVisible()


def test_selecting_device_type_updates_header_label_before_xpub(
    qtbot: QtBot, loop_in_thread: LoopInThread
) -> None:
    widget = _make_widget(qtbot, loop_in_thread)

    _select_signer(widget, HardwareSigners.krux_diy.id)

    assert widget.hardware_signer_label == HardwareSigners.krux_diy.display_name
    assert widget.header_title.text() == HardwareSigners.krux_diy.display_name


def test_update_ui_keeps_selected_signer_name_in_header(qtbot: QtBot, loop_in_thread: LoopInThread) -> None:
    widget = _make_widget(qtbot, loop_in_thread)

    _select_signer(widget, HardwareSigners.krux_diy.id)
    widget.updateUi()

    assert widget.header_title.text() == HardwareSigners.krux_diy.display_name


def test_keystore_ui_empty_state_hides_seed_on_mainnet(qtbot: QtBot, loop_in_thread: LoopInThread) -> None:
    widget = _make_widget(qtbot, loop_in_thread, network=bdk.Network.BITCOIN)
    _select_signer(widget, HardwareSigners.krux_diy.id)

    assert widget.state == KeyStoreUiState.Empty
    assert not widget.edit_seed.isVisible()


def test_keystore_ui_empty_state_hides_seed_in_demo_mode(
    qtbot: QtBot, loop_in_thread: LoopInThread, monkeypatch
) -> None:
    monkeypatch.setattr("bitcoin_safe.gui.qt.keystore_ui.DEMO_MODE", True)
    widget = _make_widget(qtbot, loop_in_thread)
    _select_signer(widget, HardwareSigners.krux_diy.id)

    assert widget.state == KeyStoreUiState.Empty
    assert not widget.edit_seed.isVisible()


def test_brand_selection_defaults_to_latest_model(qtbot: QtBot, loop_in_thread: LoopInThread) -> None:
    widget = _make_widget(qtbot, loop_in_thread)

    widget.combo_brand.setCurrentText("Coinkite")

    assert widget.combo_model.count() == 3
    assert widget.combo_model.currentData() == HardwareSigners.coldcard_mk5.id
    assert widget.button_confirm_signer.isEnabled()

    widget.combo_model.setCurrentIndex(widget.combo_model.findData(HardwareSigners.coldcard.id))
    widget._on_brand_changed()
    assert widget.combo_model.currentData() == HardwareSigners.coldcard.id


def test_model_selection_displays_signer_icons(qtbot: QtBot, loop_in_thread: LoopInThread) -> None:
    widget = _make_widget(qtbot, loop_in_thread)

    for brand in HardwareSigners.list_brands():
        widget.combo_brand.setCurrentText(brand)
        for index, signer in enumerate(HardwareSigners.models_for_brand(brand)):
            icon = widget.combo_model.itemIcon(index)
            expected = svg_tools_hardware_signer.get_QIcon(signer.icon_name)
            assert widget.combo_model.itemData(index) == signer.id
            assert not icon.isNull()
            assert icon.pixmap(24, 24).toImage() == expected.pixmap(24, 24).toImage()


def test_brand_selection_displays_latest_device_icons(qtbot: QtBot, loop_in_thread: LoopInThread) -> None:
    widget = _make_widget(qtbot, loop_in_thread)

    for signer in (HardwareSigners.coldcard_mk5, HardwareSigners.jade_core, HardwareSigners.passport_prime):
        index = widget.combo_brand.findText(signer.brand_name)
        assert index >= 0
        icon = widget.combo_brand.itemIcon(index)
        expected = svg_tools_hardware_signer.get_QIcon(signer.icon_name)
        assert not icon.isNull()
        assert icon.pixmap(24, 24).toImage() == expected.pixmap(24, 24).toImage()


def test_device_selection_expands_collapsed_card(qtbot: QtBot, loop_in_thread: LoopInThread) -> None:
    widget = _make_widget(qtbot, loop_in_thread)
    widget.collapse()

    _select_signer(widget, HardwareSigners.krux_diy.id)

    assert widget.is_expanded
    assert widget.left_widget.isVisible()
    assert widget.right_widget.isVisible()


def test_keystore_ui_filled_state(qtbot: QtBot, loop_in_thread: LoopInThread) -> None:
    widget = _make_widget(qtbot, loop_in_thread)
    _select_signer(widget, HardwareSigners.krux_diy.id)
    keystore = create_test_seed_keystores(
        signers=1,
        key_origins=[AddressTypes.p2wsh.key_origin(bdk.Network.REGTEST)],
        network=bdk.Network.REGTEST,
    )[0]
    widget.set_using_signer_info(SignerInfo(keystore.fingerprint, keystore.key_origin, keystore.xpub))

    assert widget.state == KeyStoreUiState.Filled
    assert widget.button_connect_qr.isVisible()
    assert widget.edit_fingerprint.isVisible()
    assert widget.edit_xpub.isVisible()
    assert widget.header_status_icon.isVisible()


def test_set_using_signer_info_emits_one_completed_change(qtbot: QtBot, loop_in_thread: LoopInThread) -> None:
    widget = _make_widget(qtbot, loop_in_thread)
    _select_signer(widget, HardwareSigners.krux_diy.id)
    keystore = create_test_seed_keystores(
        signers=1,
        key_origins=[AddressTypes.p2wsh.key_origin(bdk.Network.REGTEST)],
        network=bdk.Network.REGTEST,
    )[0]
    states: list[KeyStoreUiState] = []
    widget.signal_ui_changed.connect(lambda: states.append(widget.state))
    widget.format_all_fields()
    assert "Missing Key origin" in widget.edit_key_origin.toolTip()

    widget.set_using_signer_info(SignerInfo(keystore.fingerprint, keystore.key_origin, keystore.xpub))

    assert states == [KeyStoreUiState.Filled]
    assert widget.edit_key_origin.toolTip() == ""
    assert widget.edit_xpub.toolTip() == ""


def test_keystore_ui_imports_singlesig_descriptor(qtbot: QtBot, loop_in_thread: LoopInThread) -> None:
    widget = _make_widget(qtbot, loop_in_thread, address_type=AddressTypes.p2wpkh)
    _select_signer(widget, HardwareSigners.krux_diy.id)
    expected_signer, descriptor, _ = _make_descriptor_strings(AddressTypes.p2wpkh)

    widget._on_handle_input(Data.from_str(descriptor, network=bdk.Network.REGTEST))

    assert widget.edit_fingerprint.text() == expected_signer.fingerprint.lower()
    assert widget.key_origin == expected_signer.key_origin
    assert widget.edit_xpub.text() == expected_signer.xpub


def test_keystore_ui_imports_singlesig_multipath_descriptor(
    qtbot: QtBot, loop_in_thread: LoopInThread
) -> None:
    widget = _make_widget(qtbot, loop_in_thread, address_type=AddressTypes.p2wpkh)
    _select_signer(widget, HardwareSigners.krux_diy.id)
    expected_signer, _, multipath_descriptor = _make_descriptor_strings(AddressTypes.p2wpkh)

    widget._on_handle_input(Data(multipath_descriptor, DataType.MultiPathDescriptor, bdk.Network.REGTEST))

    assert widget.edit_fingerprint.text() == expected_signer.fingerprint.lower()
    assert widget.key_origin == expected_signer.key_origin
    assert widget.edit_xpub.text() == expected_signer.xpub


def test_keystore_ui_rejects_multisig_descriptor_in_signer_slot(
    qtbot: QtBot, loop_in_thread: LoopInThread, monkeypatch
) -> None:
    widget = _make_widget(qtbot, loop_in_thread)
    _select_signer(widget, HardwareSigners.krux_diy.id)
    messages: list[str] = []
    key_origins = [AddressTypes.p2wsh.key_origin(bdk.Network.REGTEST)] * 2
    keystores = create_test_seed_keystores(signers=2, key_origins=key_origins, network=bdk.Network.REGTEST)
    proto = ProtoWallet(
        wallet_id="multisig-test",
        threshold=2,
        network=bdk.Network.REGTEST,
        keystores=keystores,
        address_type=AddressTypes.p2wsh,
    )
    multisig_descriptor = str(proto.to_multipath_descriptor())

    class DummyMessage:
        def __init__(self, msg: str, **kwargs) -> None:
            messages.append(msg)

    monkeypatch.setattr("bitcoin_safe.gui.qt.keystore_ui.Message", DummyMessage)

    widget._on_handle_input(Data.from_str(multisig_descriptor, network=bdk.Network.REGTEST))

    assert widget.edit_fingerprint.text() == ""
    assert widget.key_origin == ""
    assert widget.edit_xpub.text() == ""
    assert messages == ["Please paste descriptors into the descriptor field in the top right."]


def test_keystore_ui_descriptor_warning_can_be_accepted(
    qtbot: QtBot, loop_in_thread: LoopInThread, monkeypatch
) -> None:
    widget = _make_widget(qtbot, loop_in_thread)
    _select_signer(widget, HardwareSigners.krux_diy.id)
    expected_signer, descriptor, _ = _make_descriptor_strings(AddressTypes.p2wpkh)
    prompts: list[str] = []

    def fake_question_dialog(message: str, **kwargs) -> bool:
        prompts.append(message)
        return True

    monkeypatch.setattr("bitcoin_safe.gui.qt.keystore_ui.question_dialog", fake_question_dialog)

    widget._on_handle_input(Data.from_str(descriptor, network=bdk.Network.REGTEST))

    assert prompts
    assert widget.edit_fingerprint.text() == expected_signer.fingerprint.lower()
    assert widget.key_origin == expected_signer.key_origin
    assert widget.edit_xpub.text() == expected_signer.xpub


def test_change_device_type_keeps_existing_details_visible(
    qtbot: QtBot, loop_in_thread: LoopInThread
) -> None:
    widget = _make_widget(qtbot, loop_in_thread)
    _select_signer(widget, HardwareSigners.krux_diy.id)
    keystore = create_test_seed_keystores(
        signers=1,
        key_origins=[AddressTypes.p2wsh.key_origin(bdk.Network.REGTEST)],
        network=bdk.Network.REGTEST,
    )[0]
    widget.set_using_signer_info(SignerInfo(keystore.fingerprint, keystore.key_origin, keystore.xpub))

    widget.start_device_type_change()

    assert widget.edit_fingerprint.isVisible()
    assert widget.edit_xpub.isVisible()
    assert widget.button_confirm_signer.isVisible()
    assert not widget.button_device_instructions.isVisible()
    assert not widget.button_register.isVisible()
    assert widget.state == KeyStoreUiState.Filled


def test_device_instructions_open_in_top_level_window(qtbot: QtBot, loop_in_thread: LoopInThread) -> None:
    widget = _make_widget(qtbot, loop_in_thread)
    _select_signer(widget, HardwareSigners.krux_diy.id)

    widget.show_device_instructions()

    assert widget._device_help_widget is not None
    assert widget._device_help_widget.parentWidget() is None
    assert widget._device_help_widget.isWindow()


def test_device_instruction_cleanup_ignores_previous_window(
    qtbot: QtBot, loop_in_thread: LoopInThread
) -> None:
    widget = _make_widget(qtbot, loop_in_thread)
    _select_signer(widget, HardwareSigners.krux_diy.id)

    widget.show_device_instructions()
    first_window = widget._device_help_widget

    widget.show_device_instructions()
    second_window = widget._device_help_widget

    assert first_window is not None
    assert second_window is not None
    assert second_window is not first_window

    widget._clear_device_help_widget(first_window)
    assert widget._device_help_widget is second_window

    widget._clear_device_help_widget(second_window)
    assert widget._device_help_widget is None


def test_keystore_ui_read_only_state(qtbot: QtBot, loop_in_thread: LoopInThread) -> None:
    widget = _make_widget(qtbot, loop_in_thread, read_only_mode=True)
    keystore = create_test_seed_keystores(
        signers=1,
        key_origins=[AddressTypes.p2wsh.key_origin(bdk.Network.REGTEST)],
        network=bdk.Network.REGTEST,
    )[0]
    keystore.hardware_signer_id = HardwareSigners.passport.id
    widget.set_ui_from_keystore(keystore)

    assert widget.state == KeyStoreUiState.ReadOnly
    assert not widget.connect_help_label.isVisible()
    assert not widget.button_device_instructions.isVisible()
    assert widget.action_device_instructions.isVisible()
    assert not widget.action_set_account_number.isVisible()
    assert widget.button_register.isVisible()
    assert widget.edit_fingerprint.input_field.isReadOnly()
    widget.counter_register_button_clicked = 1
    widget.updateUi()
    assert not widget.button_register.isVisible()


def test_keystore_ui_read_only_state_can_hide_register_button(
    qtbot: QtBot, loop_in_thread: LoopInThread
) -> None:
    widget = _make_widget(qtbot, loop_in_thread, read_only_mode=True, show_register_button=False)
    keystore = create_test_seed_keystores(
        signers=1,
        key_origins=[AddressTypes.p2wsh.key_origin(bdk.Network.REGTEST)],
        network=bdk.Network.REGTEST,
    )[0]
    keystore.hardware_signer_id = HardwareSigners.passport.id
    widget.set_ui_from_keystore(keystore)

    assert widget.state == KeyStoreUiState.ReadOnly
    assert not widget.button_register.isVisible()


def test_keystore_ui_refreshes_detail_warning_colors_on_palette_change(
    qtbot: QtBot, loop_in_thread: LoopInThread
) -> None:
    widget = _make_widget(qtbot, loop_in_thread)
    app = QApplication.instance()
    assert app is not None
    original_palette = QPalette(app.palette())

    def apply_palette(window: str, text: str) -> tuple[str, str]:
        palette = QPalette(original_palette)
        palette.setColor(QPalette.ColorRole.Window, QColor(window))
        palette.setColor(QPalette.ColorRole.WindowText, QColor(text))
        palette.setColor(QPalette.ColorRole.Base, QColor(window))
        palette.setColor(QPalette.ColorRole.Text, QColor(text))
        palette.setColor(QPalette.ColorRole.Button, QColor(window))
        palette.setColor(QPalette.ColorRole.ButtonText, QColor(text))
        app.setPalette(palette)
        qtbot.wait(10)
        widget.edit_xpub.format_edit(AnalyzerState.Warning)
        return widget.edit_xpub.input_field.styleSheet(), widget.background_color.name()

    try:
        light_stylesheet, light_background = apply_palette("#ffffff", "#101010")
        dark_stylesheet, dark_background = apply_palette("#111111", "#f5f5f5")
    finally:
        app.setPalette(original_palette)
        qtbot.wait(10)

    assert "#ffd49a" in light_stylesheet
    assert "#8a4b00" in dark_stylesheet
    assert light_stylesheet != dark_stylesheet
    assert light_background != dark_background


def test_register_multisig_emit_request_signal(qtbot: QtBot, loop_in_thread: LoopInThread) -> None:
    widget = _make_widget(qtbot, loop_in_thread, read_only_mode=True)
    keystore = create_test_seed_keystores(
        signers=1,
        key_origins=[AddressTypes.p2wsh.key_origin(bdk.Network.REGTEST)],
        network=bdk.Network.REGTEST,
    )[0]
    keystore.hardware_signer_id = HardwareSigners.passport.id
    widget.set_ui_from_keystore(keystore)

    with qtbot.waitSignal(widget.request_show_register_multisig) as blocker:
        widget.button_register.click()

    assert blocker.args == [HardwareSigners.passport]
    assert widget.counter_register_button_clicked == 1


def test_keystore_ui_connect_buttons_follow_capabilities(qtbot: QtBot, loop_in_thread: LoopInThread) -> None:
    widget = _make_widget(qtbot, loop_in_thread)

    _select_signer(widget, HardwareSigners.passport.id)
    assert widget.button_connect_qr.isVisible()
    assert not widget.button_connect_usb.isVisible()
    assert not widget.button_connect_bluetooth.isVisible()
    assert widget.button_connect_import.isVisible()

    _select_signer(widget, HardwareSigners.q.id)
    assert widget.button_connect_qr.isVisible()
    assert widget.button_connect_usb.isVisible()
    assert not widget.button_connect_bluetooth.isVisible()
    assert widget.button_connect_import.isVisible()

    _select_signer(widget, HardwareSigners.jade.id)
    assert widget.button_connect_qr.isVisible()
    assert widget.button_connect_usb.isVisible()
    assert widget.button_connect_bluetooth.isVisible()
    assert widget.button_connect_import.isVisible()

    _select_signer(widget, HardwareSigners.jade_core.id)
    assert not widget.button_connect_qr.isVisible()
    assert widget.button_connect_usb.isVisible()
    assert widget.button_connect_bluetooth.isVisible()
    assert widget.button_connect_import.isVisible()

    _select_signer(widget, HardwareSigners.generic.id)
    assert widget.button_connect_qr.isVisible()
    assert widget.button_connect_usb.isVisible()
    assert widget.button_connect_bluetooth.isVisible()
    assert widget.button_connect_import.isVisible()


def test_keystore_ui_transport_buttons_set_matching_autoscan_mode(
    qtbot: QtBot, loop_in_thread: LoopInThread, monkeypatch
) -> None:
    widget = _make_widget(qtbot, loop_in_thread)
    autoscan_modes: list[AutoScanMode] = []
    key_origins: list[str] = []
    _select_signer(widget, HardwareSigners.jade.id)
    _set_account_number(widget, monkeypatch, 1)

    monkeypatch.setattr(widget.usb_gui, "set_autoscan_mode", lambda mode: autoscan_modes.append(mode))
    monkeypatch.setattr(
        widget.usb_gui,
        "get_fingerprint_and_xpub",
        lambda key_origin: key_origins.append(key_origin) or None,
    )

    widget.button_connect_usb.click()
    widget.button_connect_bluetooth.click()

    assert autoscan_modes == [AutoScanMode.USB, AutoScanMode.BLUETOOTH]
    assert key_origins == [
        "m/48h/1h/1h/2h",
        "m/48h/1h/1h/2h",
    ]


def test_keystore_ui_unexpected_key_origin_uses_warning_styling(
    qtbot: QtBot, loop_in_thread: LoopInThread
) -> None:
    widget = _make_widget(qtbot, loop_in_thread)
    _select_signer(widget, HardwareSigners.krux_diy.id)
    keystore = create_test_seed_keystores(
        signers=1,
        key_origins=[AddressTypes.p2wsh.key_origin(bdk.Network.REGTEST)],
        network=bdk.Network.REGTEST,
    )[0]

    widget.edit_key_origin.setText("m/48h/1h/1h/2h")
    widget.edit_xpub.setText(keystore.xpub)
    widget.format_all_fields()

    warning_color = ColorScheme.WARNING.as_color(background=True).name()
    assert warning_color in widget.edit_key_origin.input_field.styleSheet()
    assert warning_color in widget.edit_xpub.input_field.styleSheet()


@pytest.mark.parametrize("wrong_origin", ["m/48h/1h/0h", "m/48h/1h/0h/3h"])
def test_xpub_origin_mismatch_is_reported_and_clears_when_corrected(
    qtbot: QtBot, loop_in_thread: LoopInThread, wrong_origin: str
) -> None:
    widget = _make_widget(qtbot, loop_in_thread)
    _select_signer(widget, HardwareSigners.krux_diy.id)
    keystore = create_test_seed_keystores(
        signers=1,
        key_origins=[AddressTypes.p2wsh.key_origin(bdk.Network.REGTEST)],
        network=bdk.Network.REGTEST,
    )[0]
    widget.set_using_signer_info(SignerInfo(keystore.fingerprint, keystore.key_origin, keystore.xpub))
    message = "The xPub depth or final child number does not match the key origin."
    error_color = ColorScheme.ERROR.as_color(background=True).name()

    widget.edit_key_origin.setText(wrong_origin)

    assert widget.get_worst_analysis().state == AnalyzerState.Invalid
    assert message in widget.header_status_icon.toolTip()
    for field in (widget.edit_key_origin, widget.edit_xpub):
        assert error_color in field.input_field.styleSheet()
        assert message in field.toolTip()

    widget.edit_key_origin.setText(keystore.key_origin)
    assert widget.get_worst_analysis().state == AnalyzerState.Valid
    assert message not in widget.header_status_icon.toolTip()
    for field in (widget.edit_key_origin, widget.edit_xpub):
        assert error_color not in field.input_field.styleSheet()
        assert message not in field.toolTip()

    mismatched_keystore = create_test_seed_keystores(
        signers=1, key_origins=[wrong_origin], network=bdk.Network.REGTEST
    )[0]
    widget.edit_xpub.setText(mismatched_keystore.xpub)
    assert widget.get_worst_analysis().state == AnalyzerState.Invalid
    assert message in widget.edit_xpub.toolTip()
    widget.edit_xpub.setText(keystore.xpub)
    assert widget.get_worst_analysis().state == AnalyzerState.Valid
    assert message not in widget.edit_xpub.toolTip()

    widget.edit_key_origin.setText(wrong_origin)
    widget.edit_xpub.setText("invalid")
    assert all(analysis.msg != message for analysis in widget.get_analysis_list())


def test_entered_m_origin_accepts_root_and_account_xpubs(qtbot: QtBot, loop_in_thread: LoopInThread) -> None:
    widget = _make_widget(qtbot, loop_in_thread)
    _select_signer(widget, HardwareSigners.krux_diy.id)
    account = create_test_seed_keystores(signers=1, key_origins=["m/84h/1h/0h"], network=bdk.Network.REGTEST)[
        0
    ]
    root_xpub = "tpubD6NzVbkrYhZ4XYa9MoLt4BiMZ4gkt2faZ4BcmKu2a9te4LDpQmvEz2L2yDERivHxFPnxXXhqDRkUNnQCpZggCyEZLBktV7VaSmwayqMJy1s"
    widget.edit_fingerprint.setText(account.fingerprint)
    widget.edit_key_origin.setText("m")
    widget.edit_xpub.setText(root_xpub)

    assert widget.xpub_validator()
    assert widget.get_worst_analysis().state != AnalyzerState.Invalid
    assert widget.get_ui_values_as_keystore().key_origin == "m"

    widget.edit_xpub.setText(account.xpub)
    assert widget.xpub_validator()
    assert widget.get_worst_analysis().state != AnalyzerState.Invalid
    assert widget.get_ui_values_as_keystore().key_origin == "m"


def test_empty_key_origin_and_xpub_stay_neutral_but_invalid_input_is_colored(
    qtbot: QtBot, loop_in_thread: LoopInThread
) -> None:
    widget = _make_widget(qtbot, loop_in_thread)
    _select_signer(widget, HardwareSigners.krux_diy.id)
    error_color = ColorScheme.ERROR.as_color(background=True).name()

    widget.format_all_fields()
    assert widget.get_worst_analysis().state == AnalyzerState.Invalid
    assert error_color not in widget.edit_key_origin.input_field.styleSheet()
    assert error_color not in widget.edit_xpub.input_field.styleSheet()

    widget.edit_key_origin.setText("invalid")
    widget.format_all_fields()
    assert error_color in widget.edit_key_origin.input_field.styleSheet()
    assert error_color not in widget.edit_xpub.input_field.styleSheet()

    widget.edit_key_origin.setText("")
    widget.edit_xpub.setText("invalid")
    widget.format_all_fields()
    assert error_color not in widget.edit_key_origin.input_field.styleSheet()
    assert error_color in widget.edit_xpub.input_field.styleSheet()

    widget.edit_key_origin.setText("")
    widget.edit_xpub.setText("")
    widget.format_all_fields()
    assert error_color not in widget.edit_key_origin.input_field.styleSheet()
    assert error_color not in widget.edit_xpub.input_field.styleSheet()


def test_set_account_number_updates_key_origin_and_clears_xpub(
    qtbot: QtBot, loop_in_thread: LoopInThread, monkeypatch
) -> None:
    widget = _make_widget(qtbot, loop_in_thread)
    _select_signer(widget, HardwareSigners.jade.id)
    keystore = create_test_seed_keystores(
        signers=1,
        key_origins=[AddressTypes.p2wsh.key_origin(bdk.Network.REGTEST)],
        network=bdk.Network.REGTEST,
    )[0]
    widget.set_using_signer_info(SignerInfo(keystore.fingerprint, keystore.key_origin, keystore.xpub))
    widget.counter_register_button_clicked = 1

    _set_account_number(widget, monkeypatch, 1)

    assert widget.key_origin == "m/48h/1h/1h/2h"
    assert widget.edit_xpub.text() == ""
    assert widget.counter_register_button_clicked == 0
    assert widget.label_account_number.isVisible()
    assert widget.edit_account_number.isVisible()
    assert widget.edit_account_number.text() == "1"


def test_account_number_row_hidden_for_default_account(
    qtbot: QtBot, loop_in_thread: LoopInThread, monkeypatch
) -> None:
    widget = _make_widget(qtbot, loop_in_thread)
    _select_signer(widget, HardwareSigners.jade.id)

    _set_account_number(widget, monkeypatch, 0)

    assert widget.key_origin == AddressTypes.p2wsh.key_origin(bdk.Network.REGTEST)
    assert not widget.label_account_number.isVisible()
    assert not widget.edit_account_number.isVisible()


def test_collapsed_keystore_ui_expands_on_header_click(qtbot: QtBot, loop_in_thread: LoopInThread) -> None:
    widget = _make_widget(qtbot, loop_in_thread)
    _select_signer(widget, HardwareSigners.krux_diy.id)

    widget.collapse()

    assert not widget.is_expanded
    assert not widget.left_widget.isVisible()

    with qtbot.waitSignal(widget.signal_expand_requested):
        qtbot.mouseClick(widget.header_title, Qt.MouseButton.LeftButton)


def test_expanded_keystore_ui_collapses_on_header_click(qtbot: QtBot, loop_in_thread: LoopInThread) -> None:
    widget = _make_widget(qtbot, loop_in_thread)
    _select_signer(widget, HardwareSigners.krux_diy.id)

    assert widget.is_expanded
    assert widget.left_widget.isVisible()

    qtbot.mouseClick(widget.header_title, Qt.MouseButton.LeftButton)

    assert not widget.is_expanded
    assert not widget.left_widget.isVisible()


def test_keystore_ui_details_menu_toggles_card(qtbot: QtBot, loop_in_thread: LoopInThread) -> None:
    widget = _make_widget(qtbot, loop_in_thread)
    _select_signer(widget, HardwareSigners.krux_diy.id)

    assert widget.action_toggle_details.text() == "Hide details"

    widget.action_toggle_details.trigger()

    assert not widget.is_expanded
    assert widget.action_toggle_details.text() == "Show details"

    widget.action_toggle_details.trigger()

    assert widget.is_expanded
    assert widget.action_toggle_details.text() == "Hide details"


def test_keystore_ui_learn_more_menu_opens_signer_guide(
    qtbot: QtBot, loop_in_thread: LoopInThread, monkeypatch
) -> None:
    widget = _make_widget(qtbot, loop_in_thread)
    _select_signer(widget, HardwareSigners.krux_diy.id)
    opened_urls: list[str] = []
    monkeypatch.setattr("bitcoin_safe.gui.qt.keystore_ui.webopen", opened_urls.append)

    widget.action_learn_more_about_signer.trigger()

    assert HardwareSigners.krux_diy.info_url
    assert opened_urls == [HardwareSigners.krux_diy.info_url]


@pytest.mark.parametrize("read_only_mode", [False, True])
def test_firmware_menu_follows_signer_capabilities(
    qtbot: QtBot, loop_in_thread: LoopInThread, read_only_mode: bool
) -> None:
    widget = _make_widget(qtbot, loop_in_thread, read_only_mode=read_only_mode)
    for signer in HardwareSigners.as_list():
        widget.set_selected_hardware_signer(signer)
        widget.updateUi()
        installed = signer.id in supported_model_ids(FirmwareAction.INSTALLED_VERSION)
        latest = signer.id in supported_model_ids(FirmwareAction.LATEST_VERSION)
        assert widget.action_installed_firmware.isVisible() == installed
        assert widget.action_latest_firmware.isVisible() == latest
        assert widget.menu_firmware.menuAction().isVisible() == (installed or latest)


def test_goldfish_shows_latest_firmware_action(qtbot: QtBot, loop_in_thread: LoopInThread) -> None:
    widget = _make_widget(qtbot, loop_in_thread)
    widget.set_selected_hardware_signer(HardwareSigners.goldfish)
    widget.updateUi()
    assert widget.action_latest_firmware.isVisible()
    assert not widget.action_installed_firmware.isVisible()


def test_firmware_actions_use_selected_model_and_proxy(qtbot: QtBot, loop_in_thread: LoopInThread) -> None:
    widget = _make_widget(qtbot, loop_in_thread, proxy_url="socks5h://127.0.0.1:9050")
    _select_signer(widget, HardwareSigners.jade.id)
    widget.usb_gui.set_autoscan_mode(AutoScanMode.BLUETOOTH)

    with (
        patch.object(widget.usb_gui, "get_firmware_version", return_value="1.2.3") as read_version,
        patch("bitcoin_safe.gui.qt.keystore_ui.Message") as message,
        patch("bitcoin_safe.gui.qt.keystore_ui.FirmwareModelDialog") as dialog,
    ):
        widget.action_installed_firmware.trigger()
        read_version.assert_called_once_with()
        assert widget.usb_gui.autoscan_mode == AutoScanMode.USB
        assert message.call_args.args == ("Installed firmware version: 1.2.3",)

        widget.action_latest_firmware.trigger()
        assert dialog.call_args.args[0] is widget
        assert dialog.call_args.args[1].get_url() == "socks5h://127.0.0.1:9050"
        assert dialog.call_args.kwargs == {
            "model_id": HardwareSigners.jade.id,
            "hide_vendor": True,
            "hide_model": True,
        }
        dialog.return_value.exec.assert_called_once_with()

        read_version.return_value = None
        message.reset_mock()
        widget.action_installed_firmware.trigger()
        message.assert_not_called()


def test_latest_firmware_dialog_accepts_supported_signers(qtbot: QtBot, loop_in_thread: LoopInThread) -> None:
    widget = _make_widget(qtbot, loop_in_thread)
    with patch.object(FirmwareModelDialog, "exec"):
        for signer in HardwareSigners.as_list():
            if signer.id not in supported_model_ids(FirmwareAction.LATEST_VERSION):
                continue
            widget.set_selected_hardware_signer(signer)
            widget.show_latest_firmware()
            dialog = widget.findChild(FirmwareModelDialog)
            assert dialog is not None
            assert dialog.model_combo.currentData() == signer.id
            dialog.setParent(None)
