"""Triggers for invoice and credit memo balances

amount_paid and balance_due on invoices, and amount_applied and
balance_remaining on credit_memos, are recalculated from the allocation and
application rows (app/models/balance_triggers.py).

The upgrade changes no stored value. A row whose stored values disagree with
its sources is corrected the next time it or a source row is updated.

Revision ID: c4b1a9d7e2f6
Revises: a7c3e9f1b5d2
Create Date: 2026-12-27
"""

from typing import Sequence, Union

from alembic import op

from app.models import balance_triggers

revision: str = "c4b1a9d7e2f6"
down_revision: Union[str, None] = "a7c3e9f1b5d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    balance_triggers.install(op.get_bind())


def downgrade() -> None:
    balance_triggers.remove(op.get_bind())
