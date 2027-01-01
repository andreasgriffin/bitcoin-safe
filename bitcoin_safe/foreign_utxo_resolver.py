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

"""Resolve foreign transaction inputs from wallet data, PSBTs and an optional fetcher."""

from __future__ import annotations

from collections.abc import Iterable

import bdkpython as bdk

from .foreign_utxo import ForeignUtxo
from .psbt_util import PsbtInputVerification
from .pythonbdk_types import OutPoint
from .wallet import SpentWalletOutputError, Wallet
from .wallet_aggregation import collect_known_outputs_and_transactions


def resolve_psbt_inputs(
    verification: PsbtInputVerification, wallets: Iterable[Wallet]
) -> PsbtInputVerification:
    """Reuse wallet evidence without requiring that the inputs are spendable."""
    if missing := verification.missing_outpoints:
        _, parents = collect_known_outputs_and_transactions(missing, wallets)
        verification.add_transactions(parents.values())
    return verification


def collect_foreign_parents(
    outpoints: list[OutPoint],
    wallets: list[Wallet],
    psbt_inputs: dict[OutPoint, bdk.Input] | None = None,
    existing_inputs: dict[OutPoint, ForeignUtxo] | None = None,
) -> tuple[dict[OutPoint, bdk.TxOut | Exception | None], dict[str, bdk.Transaction | Exception | None]]:
    """Collect local evidence; None marks a parent that still needs downloading."""
    known_outputs, local_transactions = collect_known_outputs_and_transactions(set(outpoints), wallets)
    transactions: dict[str, bdk.Transaction | Exception | None] = dict(local_transactions)
    # Saved inputs override wallet parents; supplied PSBT parents override both.
    for point, item in (existing_inputs or {}).items():
        if item.psbt_input.non_witness_utxo is not None:
            transactions[point.txid_str] = item.psbt_input.non_witness_utxo
    for point, psbt_input in (psbt_inputs or {}).items():
        if psbt_input.non_witness_utxo is not None:
            transactions[point.txid_str] = psbt_input.non_witness_utxo
    # Two inputs spending txid:0 and txid:1 need only one parent.
    for point, known in known_outputs.items():
        if not isinstance(known, Exception):
            transactions.setdefault(point.txid_str, None)
    return {point: known_outputs[point] for point in outpoints}, transactions


def resolve_foreign_outpoints(
    active_wallet: Wallet,
    wallets: list[Wallet],
    known_outputs: dict[OutPoint, bdk.TxOut | Exception | None],
    transactions: dict[str, bdk.Transaction | Exception | None],
    psbt_inputs: dict[OutPoint, bdk.Input] | None = None,
    existing_inputs: dict[OutPoint, ForeignUtxo] | None = None,
    skip_spent: bool = False,
) -> tuple[dict[OutPoint, ForeignUtxo], list[str]]:
    """Resolve inputs from available evidence, without any network access."""
    resolved: dict[OutPoint, ForeignUtxo] = {}
    errors: list[str] = []
    supplied_inputs = psbt_inputs or {}
    saved_inputs = existing_inputs or {}
    descriptors = [(wallet.id, wallet.bdkwallet) for wallet in wallets]

    for outpoint, known in known_outputs.items():
        try:
            if skip_spent and isinstance(known, SpentWalletOutputError):
                continue
            if isinstance(known, Exception):
                raise known
            transaction = transactions.get(outpoint.txid_str)
            if transaction is None:
                raise ValueError("full previous transaction is not available locally")
            if isinstance(transaction, Exception):
                raise ValueError(f"Could not obtain full previous transaction: {transaction}")
            txout = ForeignUtxo.transaction_output(outpoint, transaction)
            if active_wallet.bdkwallet.is_mine(txout.script_pubkey):
                raise ValueError("This output belongs to the active wallet but is not spendable")
            resolved[outpoint] = ForeignUtxo.from_transaction(
                outpoint,
                transaction,
                descriptors,
                active_wallet.network,
                known=known,
                supplied=supplied_inputs.get(outpoint),
                existing=saved_inputs.get(outpoint),
            )
        except Exception as exc:
            errors.append(f"{outpoint}: {exc}")
    return resolved, errors
