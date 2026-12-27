"""An invoice whose returned lines outweigh its sales charges negative tax
(an imported one can). Books Check compares it with its entries sign and
all, and does not name it when they agree."""

from datetime import date

from app.models.contacts import Customer
from app.models.invoices import Invoice, InvoiceStatus
from app.models.transactions import Transaction, TransactionLine
from app.services.books_check import books_check


def _invoice(db, a, posted):
    cust = Customer(name="Returns Co")
    txn = Transaction(date=date(2026, 3, 2), description="inv", source_type="invoice")
    db.add_all([cust, txn])
    db.flush()
    db.add_all(
        [
            TransactionLine(
                transaction_id=txn.id, account_id=a["2200"].id, debit=posted, credit=0
            ),
            TransactionLine(
                transaction_id=txn.id, account_id=a["4000"].id, debit=0, credit=posted
            ),
        ]
    )
    db.add(
        Invoice(
            invoice_number="NEG-1",
            customer_id=cust.id,
            status=InvoiceStatus.PAID,
            date=txn.date,
            subtotal=0,
            tax_amount=-6.30,
            total=-6.30,
            balance_due=0,
            transaction_id=txn.id,
        )
    )
    db.commit()


def _named(db):
    rows = {r["key"]: r for r in books_check(db, None)["rows"]}
    return [d for d in rows["sales_tax"]["documents"] if d["type"] == "invoice"]


def test_negative_tax_that_matches_its_entries_is_not_named(db_session, seed_accounts):
    _invoice(db_session, seed_accounts, 6.30)
    assert _named(db_session) == []


def test_negative_tax_that_differs_is_still_named(db_session, seed_accounts):
    # the control account is off by the part the entries did not take off
    _invoice(db_session, seed_accounts, 5.00)
    assert len(_named(db_session)) == 1


def test_a_collection_allowance_is_not_a_difference(db_session, seed_accounts):
    a = seed_accounts
    _invoice(db_session, a, 6.30)
    txn = Transaction(
        date=date(2026, 3, 31),
        description="Sales Tax Adjustment",
        source_type="sales_tax_payment",
    )
    db_session.add(txn)
    db_session.flush()
    db_session.add_all(
        [
            TransactionLine(
                transaction_id=txn.id, account_id=a["2200"].id, debit=1.66, credit=0
            ),
            TransactionLine(
                transaction_id=txn.id, account_id=a["4000"].id, debit=0, credit=1.66
            ),
        ]
    )
    db_session.commit()
    rows = {r["key"]: r for r in books_check(db_session, None)["rows"]}
    assert rows["sales_tax"]["subledger"] == rows["sales_tax"]["control"]
