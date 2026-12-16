#
# Bitcoin-Safe
# Copyright (C) 2024-2026 Andreas Griffin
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

import logging
from typing import cast

from bitcoin_safe_lib.async_tools.loop_in_thread import LoopInThread
from bitcoin_safe_lib.bitcoin_data.data import Data
from bitcoin_safe_lib.bitcoin_data.multipath_descriptor import is_valid_descriptor
from bitcoin_safe_lib.gui.qt.signal_tracker import SignalProtocol, SignalTools, SignalTracker
from bitcoin_safe_lib.gui.qt.util import question_dialog
from bitcoin_usb.address_types import get_address_types
from PyQt6.QtCore import QSignalBlocker, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QComboBox,
    QDialogButtonBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from bitcoin_safe.config import UserConfig
from bitcoin_safe.constants import FORM_LABEL_FIELD_SPACING
from bitcoin_safe.gui.qt.descriptor_edit import DescriptorEdit
from bitcoin_safe.gui.qt.icon_label import IconLabel
from bitcoin_safe.gui.qt.keystore_uis import KeyStoreUIs
from bitcoin_safe.gui.qt.register_multisig import RegisterMultisigInteractionWidget
from bitcoin_safe.gui.qt.util import Message, MessageType, configure_combobox_popup, set_margins, svg_tools
from bitcoin_safe.hardware_signers import HardwareSigner
from bitcoin_safe.signals import WalletFunctions
from bitcoin_safe.wallet import ProtoWallet, Wallet

from ...descriptors import AddressType, get_default_address_type

logger = logging.getLogger(__name__)


class DescriptorUI(QWidget):
    signal_qtwallet_apply_setting_changes = cast(SignalProtocol[[]], pyqtSignal())
    signal_qtwallet_cancel_setting_changes = cast(SignalProtocol[[]], pyqtSignal())
    signal_qtwallet_cancel_wallet_creation = cast(SignalProtocol[[]], pyqtSignal())
    signal_wallet_name_changed = cast(SignalProtocol[[str]], pyqtSignal(str))

    def __init__(
        self,
        protowallet: ProtoWallet,
        wallet_functions: WalletFunctions,
        loop_in_thread: LoopInThread,
        wallet: Wallet | None = None,
        parent: QWidget | None = None,
        config: UserConfig | None = None,
    ) -> None:
        """Initialize instance."""
        super().__init__(parent)
        self.signal_tracker = SignalTracker()
        self._layout = QVBoxLayout(self)
        # if we are in the wallet setp process, then wallet = None
        self.protowallet = protowallet
        self.wallet = wallet
        self.wallet_functions = wallet_functions
        self.loop_in_thread = loop_in_thread
        self._register_dialog: RegisterMultisigInteractionWidget | None = None

        self.create_wallet_type_and_descriptor(loop_in_thread=loop_in_thread)
        self.repopulate_comboBox_address_type(self.protowallet.is_multisig())

        self.edit_descriptor.signal_descriptor_change.connect(self.on_descriptor_change)

        self.keystore_uis = KeyStoreUIs(
            get_editable_protowallet=self.get_editable_protowallet,
            get_address_type=self.get_address_type_from_ui,
            signals_min=wallet_functions.signals,
            loop_in_thread=self.loop_in_thread,
            read_only_mode=self.wallet is not None,
            show_register_button=False,
            show_empty_details=self.wallet is None,
            config=config,
        )
        self.keystore_uis.request_show_register_multisig.connect(self.show_register_multisig)
        self._layout.addWidget(self.keystore_uis)

        self.keystore_uis.setCurrentIndex(0)

        self.set_all_ui_from_protowallet()
        self._set_initial_keystore_card_visibility()
        # diasbeling fields MUST be done after the ui is filled
        self.disable_fields()

        self.box_button_bar = self.create_button_bar()
        self.updateUi()
        wallet_functions.signals.language_switch.connect(self.updateUi)

    def get_editable_protowallet(self):
        """Get editable protowallet."""
        return self.protowallet

    def _set_initial_keystore_card_visibility(self) -> None:
        """Apply the default keystore card expansion for this descriptor view."""
        if self.keystore_uis.count() <= 1:
            self.keystore_uis.setCurrentIndex(0)
            return
        if self.wallet is not None:
            self.keystore_uis.collapse_all()
            return
        self.keystore_uis.setCurrentIndex(0)

    def show_register_multisig(self, hardware_signer: HardwareSigner | None = None) -> None:
        """Show the multisig registration dialog for the current wallet."""
        if not self.wallet:
            return
        if not self.wallet.is_multisig():
            Message(
                self.tr("Please select a Multisignature wallet first"),
                type=MessageType.Warning,
                parent=self,
            )
            return
        if self._register_dialog:
            self._register_dialog.close()
        self._register_dialog = RegisterMultisigInteractionWidget(
            wallet=self.wallet,
            loop_in_thread=self.loop_in_thread,
            hardware_signer=hardware_signer,
            wallet_name=self.wallet.id,
            wallet_functions=self.wallet_functions,
        )
        self._register_dialog.set_minimum_size_as_floating_window()
        self._register_dialog.show()
        self._register_dialog.raise_()

    def updateUi(self) -> None:
        """UpdateUi."""
        self.label_signers.setText(self.tr("Required Signers"))
        self.label_wallet_name.setText(self.tr("Wallet name"))
        self.label_gap.textLabel.setText(self.tr("Scan Addresses ahead"))
        self.label_gap.set_icon_as_help(
            tooltip=self.tr(
                "While scanning the blockchain the wallet will create additional addresses to discover transactions\nThe bigger the gap limit value is, the more time it will take to initial sync to complete.\nA reasonable minimum value is 20"
            )
        )
        self.box_wallet_type.setTitle(self.tr("Wallet Properties"))
        self.label_address_type.setText(self.tr("Address Type"))
        self.groupBox_wallet_descriptor.setTitle(self.tr("Wallet Descriptor"))
        self.edit_descriptor.updateUi()

    def set_protowallet(self, protowallet: ProtoWallet) -> None:
        """Set protowallet."""
        self.protowallet = protowallet
        self.set_all_ui_from_protowallet()
        self.disable_fields()

    def on_wallet_ui_changes(self) -> None:
        """On wallet ui changes."""
        logger.debug("on_wallet_ui_changes")
        try:
            self.set_protowallet_from_ui()

            self.set_ui_descriptor()
            self.keystore_uis.set_keystore_ui_from_protowallet()
            self.set_wallet_ui_from_protowallet()
        except Exception as e:
            logger.debug(f"{self.__class__.__name__}: {e}")
            logger.warning("on_wallet_ui_changes: Invalid input")
            self._set_keystore_tabs()

    def on_spin_threshold_changed(self, new_value: int) -> None:
        """On spin threshold changed."""
        self.on_wallet_ui_changes()

    def on_spin_signer_changed(self, new_value: int) -> None:
        """On spin signer changed."""
        self.repopulate_comboBox_address_type(new_value > 1)

        self.on_wallet_ui_changes()

    def set_protowallet_from_descriptor_str(self, descriptor: str) -> None:
        """Set protowallet from descriptor str."""
        self.protowallet = ProtoWallet.from_descriptor(
            self.protowallet.id,
            descriptor,
            self.protowallet.network,
        )

    def _set_keystore_tabs(self) -> None:
        """Set keystore tabs."""
        self.keystore_uis._set_keystore_cards()

        self.spin_req.setMinimum(1)
        self.spin_req.setMaximum(self.spin_signers.value())
        self.spin_signers.setMinimum(self.spin_req.value())
        self.spin_signers.setMaximum(10)

    def _set_spin_box_state(self, spin_box: QSpinBox, minimum: int, maximum: int, value: int) -> bool:
        """Update a spin box only where its state differs."""
        changed = False
        if spin_box.minimum() != minimum:
            spin_box.setMinimum(minimum)
            changed = True
        if spin_box.maximum() != maximum:
            spin_box.setMaximum(maximum)
            changed = True
        if spin_box.value() != value:
            spin_box.setValue(value)
            changed = True
        return changed

    def _set_combo_index_if_different(self, combo_box: QComboBox, index: int) -> bool:
        """Update a combo box index only when needed."""
        if combo_box.currentIndex() != index:
            combo_box.setCurrentIndex(index)
            return True
        return False

    def _set_text_if_different(self, line_edit: QLineEdit, value: str) -> bool:
        """Update a line edit only when the text changed."""
        if line_edit.text() != value:
            line_edit.setText(value)
            return True
        return False

    def set_wallet_ui_from_protowallet(self) -> None:
        """Set wallet ui from protowallet."""
        logger.debug(f"{self.__class__.__name__} set_wallet_ui_from_protowallet")

        desired_wallet_name = self.protowallet.id
        desired_signer_count = len(self.protowallet.keystores)
        desired_threshold = self.protowallet.threshold
        desired_address_type = self.protowallet.address_type
        desired_gap = self.protowallet.gap

        combo_index = self.comboBox_address_type.findData(desired_address_type)
        if combo_index < 0:
            self.repopulate_comboBox_address_type(self.protowallet.is_multisig())
            combo_index = self.comboBox_address_type.findData(desired_address_type)

        blockers = [
            QSignalBlocker(self.edit_wallet_name),
            QSignalBlocker(self.comboBox_address_type),
            QSignalBlocker(self.spin_req),
            QSignalBlocker(self.spin_signers),
            QSignalBlocker(self.spin_gap),
        ]
        try:
            self._set_text_if_different(self.edit_wallet_name, desired_wallet_name)
            if combo_index >= 0:
                self._set_combo_index_if_different(self.comboBox_address_type, combo_index)
            self._set_spin_box_state(
                self.spin_req, minimum=1, maximum=desired_signer_count, value=desired_threshold
            )
            self._set_spin_box_state(
                self.spin_signers,
                minimum=desired_threshold,
                maximum=10,
                value=desired_signer_count,
            )
            if self.spin_gap.value() != desired_gap:
                self.spin_gap.setValue(desired_gap)
        finally:
            del blockers

        if self.spin_req.value() < self.spin_signers.value():
            labels_of_recovery_signers = [
                f'"{keystore_ui.hardware_signer_label}"'
                for keystore_ui in self.keystore_uis.getAllTabData().values()
            ][self.spin_req.value() :]
            self.spin_req.setToolTip(
                f"In the chosen multisig setup, you need {self.spin_req.value()} devices (signers) to sign every outgoing transaction.\n"
                f"In case of loss of 1 of the devices, you can recover your funds using\n {' or '.join(labels_of_recovery_signers)} and send the funds to a new wallet."
            )
        if self.spin_req.value() == self.spin_signers.value() != 1:
            self.spin_req.setToolTip(
                "Warning!  Choosing a multisig setup where ALL signers need to sign every transaction\n is very RISKY and does not offer any benefits of multisig. Recommended multisig setups are 2-of-3 or 3-of-5"
            )
        if self.spin_req.value() == self.spin_signers.value() == 1:
            self.spin_req.setToolTip("A single signing device can sign outgoing transactions.")

    def set_all_ui_from_protowallet(self) -> None:
        """Updates the 3 parts.

        - wallet ui (e.g. gap)
        - Keystore UI  (e.g. xpubs)
        - descriptor ui
        """
        # do not do BlockChangesSignals here
        # otherwise the tab count wont update
        self.set_wallet_ui_from_protowallet()
        self.set_ui_descriptor()
        self.keystore_uis.set_keystore_ui_from_protowallet()

    def set_protowallet_from_ui(self) -> None:
        """Set protowallet from ui."""
        logger.debug("set_protowallet_from_keystore_ui")

        # these wallet settings must come first
        self.protowallet.id = self.get_wallet_id_from_ui()
        m, n = self.get_m_of_n_from_ui()
        self.protowallet.set_number_of_keystores(n)
        self.protowallet.set_threshold(m)
        self.protowallet.set_address_type(self.get_address_type_from_ui())
        self.protowallet.set_gap(self.get_gap_from_ui())

        self.keystore_uis.set_protowallet_from_keystore_ui()

    def set_combo_box_address_type_from_protowallet(self) -> None:
        """Set combo box address type from protowallet."""
        address_types = get_address_types(self.protowallet.is_multisig())
        desired_index = address_types.index(self.protowallet.address_type)
        self._set_combo_index_if_different(self.comboBox_address_type, desired_index)

    def get_address_type_from_ui(self) -> AddressType:
        """Get address type from ui."""
        address_types = get_address_types(self.protowallet.is_multisig())

        # sanity check
        assert (
            self.comboBox_address_type.currentText()
            == address_types[self.comboBox_address_type.currentIndex()].name
        )
        assert (
            self.comboBox_address_type.currentData()
            == address_types[self.comboBox_address_type.currentIndex()]
        )

        return self.comboBox_address_type.currentData()

    def get_m_of_n_from_ui(self) -> tuple[int, int]:
        """Get m of n from ui."""
        return (self.spin_req.value(), self.spin_signers.value())

    def get_wallet_id_from_ui(self) -> str:
        """Get wallet id from ui."""
        return self.edit_wallet_name.text().strip()

    def get_gap_from_ui(self) -> int:
        """Get gap from ui."""
        return self.spin_gap.value()

    def set_ui_descriptor(self) -> None:
        """Set ui descriptor."""
        logger.debug(f"{self.__class__.__name__} set_ui_descriptor")
        # check if the descriptor actually CAN be calculated to a reasonable degree
        try:
            multipath_descriptor = self.protowallet.to_multipath_descriptor()
            if multipath_descriptor:
                self.edit_descriptor.edit.setText(multipath_descriptor.to_string_with_secret())
            else:
                self.edit_descriptor.edit.setText("")
        except Exception as e:
            logger.debug(f"{self.__class__.__name__}: {e}")
            self.edit_descriptor.edit.setText("")
        self.edit_descriptor.edit.format_and_apply_validator()

    def disable_fields(self) -> None:
        """Disable fields."""
        is_existing_wallet = self.wallet is not None

        self.label_address_type.setHidden(False)
        self.label_wallet_name.setHidden(False)
        self.spin_signers.setHidden(False)
        self.spin_req.setHidden(False)
        self.label_signers.setHidden(False)
        self.label_of.setHidden(False)

        desired_signer_count = len(self.protowallet.keystores)
        desired_combo_index = self.comboBox_address_type.findData(self.protowallet.address_type)
        blockers = [
            QSignalBlocker(self.comboBox_address_type),
            QSignalBlocker(self.spin_signers),
        ]
        try:
            if desired_combo_index >= 0:
                self._set_combo_index_if_different(self.comboBox_address_type, desired_combo_index)
            if self.spin_signers.value() != desired_signer_count:
                self.spin_signers.setValue(desired_signer_count)
        finally:
            del blockers

        self.comboBox_address_type.setEnabled(not is_existing_wallet)
        self.edit_wallet_name.setEnabled(True)
        self.spin_req.setEnabled(not is_existing_wallet)
        self.spin_signers.setEnabled(not is_existing_wallet)
        self.spin_gap.setEnabled(True)
        self.edit_descriptor.set_descriptor_editable(not is_existing_wallet)
        self.label_of.setEnabled(True)

    def repopulate_comboBox_address_type(self, is_multisig: bool) -> None:
        """Repopulate comboBox address type."""
        address_types = get_address_types(is_multisig)
        address_type_names = [address_type.name for address_type in address_types]
        current_names = [
            self.comboBox_address_type.itemText(i) for i in range(self.comboBox_address_type.count())
        ]

        if address_type_names == current_names:
            return

        blocker = QSignalBlocker(self.comboBox_address_type)
        try:
            self.comboBox_address_type.clear()
            for address_type in address_types:
                self.comboBox_address_type.addItem(address_type.name, userData=address_type)

            default_address_type = get_default_address_type(is_multisig).name
            if default_address_type in address_type_names:
                self.comboBox_address_type.setCurrentIndex(address_type_names.index(default_address_type))
        finally:
            del blocker

    def create_wallet_type_and_descriptor(self, loop_in_thread: LoopInThread) -> None:
        """Create wallet type and descriptor."""
        box_wallet_type_and_descriptor = QWidget(self)
        box_wallet_type_and_descriptor_layout = QHBoxLayout(box_wallet_type_and_descriptor)

        set_margins(
            box_wallet_type_and_descriptor_layout,
            {
                Qt.Edge.LeftEdge: 0,
                Qt.Edge.TopEdge: 0,
                Qt.Edge.RightEdge: 0,
            },
        )

        # Removed the unnecessary parent widgets. Using QGroupBox directly as the container.
        self.box_wallet_type = QGroupBox()

        # Create a QFormLayout
        form_wallet_type = QGridLayout(self.box_wallet_type)
        form_wallet_type.setColumnMinimumWidth(1, FORM_LABEL_FIELD_SPACING)

        # box_signers_with_slider
        row = 0
        self.label_wallet_name = QLabel(self.box_wallet_type)
        self.edit_wallet_name = QLineEdit(self.box_wallet_type)
        if self.wallet is None:
            self.edit_wallet_name.textChanged.connect(self.signal_wallet_name_changed.emit)
        form_wallet_type.addWidget(self.label_wallet_name, row, 0)
        form_wallet_type.addWidget(self.edit_wallet_name, row, 2, 1, 3)
        row += 1

        self.label_signers = QLabel()

        self.spin_req = QSpinBox()
        self.spin_req.setObjectName("spin_req")
        self.spin_req.setMinimum(1)
        self.spin_req.setMaximum(10)

        self.label_of = QLabel()
        self.label_of.setText("of")
        self.label_of.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.spin_signers = QSpinBox()
        self.spin_signers.setObjectName("spin_signers")
        self.spin_signers.setMinimum(1)
        self.spin_signers.setMaximum(10)

        # Add widgets to the layout
        form_wallet_type.addWidget(self.label_signers, row, 0)
        form_wallet_type.addWidget(self.spin_req, row, 2)
        form_wallet_type.addWidget(self.label_of, row, 3)
        form_wallet_type.addWidget(self.spin_signers, row, 4)

        # box_address_type
        self.label_address_type = QLabel()
        self.label_address_type.setObjectName("this label")

        self.comboBox_address_type = QComboBox()
        configure_combobox_popup(self.comboBox_address_type)
        self.comboBox_address_type.setObjectName("this QComboBox")
        self.comboBox_address_type.currentIndexChanged.connect(self.on_wallet_ui_changes)
        form_wallet_type.addWidget(self.label_address_type, row + 1, 0)
        form_wallet_type.setObjectName("this form_wallet_type")
        form_wallet_type.addWidget(self.comboBox_address_type, row + 1, 2, 1, 3)

        # box_gap
        self.label_gap = IconLabel()
        self.label_gap.textLabel.setWordWrap(True)

        self.spin_gap = QSpinBox()
        self.spin_gap.setMinimum(20)
        self.spin_gap.setMaximum(int(1e6))

        # Add widgets to the layout
        form_wallet_type.addWidget(self.label_gap, row + 2, 0)
        form_wallet_type.addWidget(self.spin_gap, row + 2, 2, 1, 3)

        self.box_wallet_type.setLayout(form_wallet_type)
        box_wallet_type_and_descriptor_layout.addWidget(self.box_wallet_type)

        # now the descriptor
        self.groupBox_wallet_descriptor = QGroupBox()
        self.groupBox_wallet_descriptor.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum
        )
        self.horizontalLayout_4 = QVBoxLayout(self.groupBox_wallet_descriptor)
        self.edit_descriptor = DescriptorEdit(
            network=self.protowallet.network,
            wallet_functions=self.wallet_functions,
            wallet=self.wallet,
            signal_update=self.wallet_functions.signals.language_switch,
            loop_in_thread=loop_in_thread,
        )
        self.edit_descriptor.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.horizontalLayout_4.addWidget(self.edit_descriptor)

        box_wallet_type_and_descriptor_layout.addWidget(self.groupBox_wallet_descriptor)

        self._layout.addWidget(box_wallet_type_and_descriptor)

        self.spin_signers.valueChanged.connect(self.on_spin_signer_changed)
        self.spin_req.valueChanged.connect(self.on_spin_threshold_changed)

    def on_descriptor_change(self, user_input: str) -> None:
        # try converting it to a descriptor
        """On descriptor change."""
        data = self._input_to_data(s=user_input)
        if not data:
            logger.debug("Descriptor input could not be decoded into data")
            return
        corrected_descriptor = self.edit_descriptor._data_to_descriptor(data)
        if not corrected_descriptor:
            logger.debug("data could not be decoded into a descriptor")
            return

        if corrected_descriptor != user_input:
            if not question_dialog(
                text=self.tr(
                    f"The input was non-standard, and was auto-corrected to\n{corrected_descriptor}\n Do you want to proceed?",
                ).format(autocorrected_descriptor=corrected_descriptor),
                title=self.tr("Input corrected"),
                true_button=QMessageBox.StandardButton.Ok,
                false_button=QMessageBox.StandardButton.Cancel,
            ):
                self.edit_descriptor.edit.input_field.clear()
                self.edit_descriptor.edit.reset_formatting()
                return
            else:
                self.edit_descriptor.edit.input_field.setText(corrected_descriptor)
                self.edit_descriptor.edit.reset_formatting()
                logger.debug("Descriptor autocorrection denied")
                return

        if not is_valid_descriptor(user_input, network=self.protowallet.network):
            logger.debug("Descriptor invalid")
            return

        old_descriptor = self.protowallet.to_multipath_descriptor()

        if old_descriptor and (user_input == str(old_descriptor)):
            logger.info(self.tr("Descriptor unchanged"))
            return
        else:
            logger.info("Descriptor changed")
            if not question_dialog(
                text=self.tr(
                    "Fill signer information based on the new descriptor?",
                ),
                title=self.tr("New descriptor entered"),
                true_button=QMessageBox.StandardButton.Ok,
                false_button=QMessageBox.StandardButton.No,
            ):
                return

        try:
            self.set_protowallet_from_descriptor_str(user_input)
            logger.info("Successfully set protwallet from descriptor")

            self.set_wallet_ui_from_protowallet()
            self.keystore_uis.set_keystore_ui_from_protowallet()
            self.disable_fields()
        except Exception as e:
            logger.debug(f"{self.__class__.__name__}: {e}")
            Message(str(e), title="Error", type=MessageType.Error, parent=self)
            return

    def _input_to_data(self, s: str) -> Data | None:
        """Input to data."""
        s = s.strip(" \n")
        try:
            return Data.from_str(s, network=self.protowallet.network)
        except Exception:
            logger.debug("Could not decode descriptor input")

        # perhaps the \n are \\n, then try
        if "\\n" in s:
            try:
                return Data.from_str(s.replace("\\n", "\n"), network=self.protowallet.network)
            except Exception:
                logger.debug("Could not decode descriptor input with escaped newlines")
        return None

    def create_button_bar(self) -> QDialogButtonBox:
        """Create button bar."""
        self.button_box = QDialogButtonBox(self)
        discard_button = QPushButton(self.tr("Discard"), self.button_box)
        discard_button.clicked.connect(self.signal_qtwallet_cancel_setting_changes.emit)
        discard_button.clicked.connect(self.signal_qtwallet_cancel_wallet_creation.emit)
        self.button_box.addButton(discard_button, QDialogButtonBox.ButtonRole.ResetRole)

        apply_button = QPushButton(self.tr("Apply"), self.button_box)
        apply_button.setIcon(svg_tools.get_QIcon("checkmark.svg"))
        apply_button.clicked.connect(self.signal_qtwallet_apply_setting_changes.emit)
        self.button_box.addButton(apply_button, QDialogButtonBox.ButtonRole.AcceptRole)

        self._layout.addWidget(self.button_box)
        return self.button_box

    def close(self):
        """Close."""
        if self._register_dialog:
            self._register_dialog.close()
        self.edit_descriptor.close()
        self.signal_tracker.disconnect_all()
        SignalTools.disconnect_all_signals_from(self)
        self.setParent(None)
        return super().close()
