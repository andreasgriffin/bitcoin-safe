#
# Bitcoin-Safe
# Copyright (C) 2026 Andreas Griffin
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of version 3 of the GNU General Public License as
# published by the Free Software Foundation.

from __future__ import annotations

from enum import Enum

import bdkpython as bdk

from .i18n import translate
from .pythonbdk_types import is_local


class TxConfirmationStatus(Enum):
    CONFIRMED = 1
    UNCONFIRMED = 0
    LOCAL = -2
    PSBT = -10
    DRAFT = -100

    @classmethod
    def to_str(cls, status: TxConfirmationStatus) -> str:
        """Return a localized label for a transaction confirmation status."""
        if status == cls.CONFIRMED:
            return translate("wallet", "Confirmed")
        if status == cls.UNCONFIRMED:
            return translate("wallet", "Unconfirmed")
        if status == cls.LOCAL:
            return translate("wallet", "Local")
        if status == cls.PSBT:
            return translate("wallet", "PSBT")
        if status == cls.DRAFT:
            return translate("wallet", "Draft")


def is_in_mempool(chain_position: bdk.ChainPosition | None) -> bool:
    """Return True if the chain position reflects a mempool transaction."""
    if chain_position is None:
        return False
    if isinstance(chain_position, bdk.ChainPosition.CONFIRMED):
        return False
    return not is_local(chain_position=chain_position)


class TxStatus:
    def __init__(
        self,
        tx: bdk.Transaction | None,
        chain_position: bdk.ChainPosition | None,
        height: int,
        fallback_confirmation_status: TxConfirmationStatus = TxConfirmationStatus.LOCAL,
    ) -> None:
        """Capture transaction data and derive the initial confirmation status."""
        self.tx = tx
        self.height = height
        self.chain_position = chain_position

        self.confirmation_status = fallback_confirmation_status
        if isinstance(chain_position, bdk.ChainPosition.CONFIRMED):
            self.confirmation_status = TxConfirmationStatus.CONFIRMED

        if self.confirmation_status.value <= TxConfirmationStatus.UNCONFIRMED.value and self.is_in_mempool():
            self.confirmation_status = TxConfirmationStatus.UNCONFIRMED

    def is_in_mempool(self) -> bool:
        """Return True if the tracked transaction is currently in the mempool."""
        return is_in_mempool(self.chain_position)

    def sort_id(self) -> int:
        """Return a sort key prioritizing confirmations over status order."""
        return confirmations if (confirmations := self.confirmations()) else self.confirmation_status.value

    def confirmations(self) -> int:
        """Return the number of confirmations derived from the chain position."""
        return (
            self.height - self.chain_position.confirmation_block_time.block_id.height + 1
            if self.chain_position and isinstance(self.chain_position, bdk.ChainPosition.CONFIRMED)
            else 0
        )

    def is_confirmed(self) -> bool:
        """Return True if the transaction has been confirmed."""
        return self.confirmation_status == TxConfirmationStatus.CONFIRMED

    def is_unconfirmed(self) -> bool:
        """Return True if the transaction is unconfirmed."""
        return self.confirmation_status == TxConfirmationStatus.UNCONFIRMED

    def can_do_initial_broadcast(self) -> bool:
        """Return True when the transaction can be broadcast for the first time."""
        return self.confirmation_status == TxConfirmationStatus.LOCAL

    def is_local(self) -> bool:
        """Return True if the transaction is local and unconfirmed."""
        return self.confirmation_status == TxConfirmationStatus.LOCAL

    def can_rbf(self) -> bool:
        """Return True if the transaction is eligible for RBF."""
        return self.is_unconfirmed()

    def is_psbt(self) -> bool:
        """Return True if the status represents an unbroadcast PSBT."""
        return self.confirmation_status == TxConfirmationStatus.PSBT

    def can_bump_fee(self) -> bool:
        """Return True if the transaction may be replaced or bumped."""
        return self.confirmation_status in (
            TxConfirmationStatus.UNCONFIRMED,
            TxConfirmationStatus.CONFIRMED,
        )

    def can_cpfp(self) -> bool:
        """Return True if the transaction may receive a CPFP."""
        return self.confirmation_status == TxConfirmationStatus.UNCONFIRMED

    def can_edit(self) -> bool:
        """Return True if the transaction details remain editable."""
        return self.confirmation_status.value <= TxConfirmationStatus.LOCAL.value

    def do_icon_check_on_chain_height_change(self) -> bool:
        """Return True if UI icons should refresh on height changes."""
        return self.confirmations() <= 6
