"""The database keeps invoice and credit memo balances in step with the
payment allocations and credit applications (migration c4b1a9d7e2f6)."""

from datetime import date
from decimal import Decimal

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from app.models import balance_triggers
from app.models.contacts import Customer
from app.models.credit_memos import CreditApplication, CreditMemo, CreditMemoStatus
from app.models.invoices import Invoice, InvoiceStatus
from app.models.payments import Payment, PaymentAllocation

DAY = date(2026, 5, 1)


def _invoice(db, total="100.00", number="T-1", **kw):
    customer = db.query(Customer).first()
    if customer is None:
        customer = Customer(name="Trigger Co")
        db.add(customer)
        db.flush()
    inv = Invoice(
        invoice_number=number,
        customer_id=customer.id,
        date=DAY,
        status=InvoiceStatus.SENT,
        total=Decimal(total),
        amount_paid=Decimal("0"),
        balance_due=Decimal(total),
        **kw,
    )
    db.add(inv)
    db.flush()
    return inv


def _pay(db, inv, amount):
    p = Payment(customer_id=inv.customer_id, date=DAY, amount=Decimal(amount))
    db.add(p)
    db.flush()
    a = PaymentAllocation(payment_id=p.id, invoice_id=inv.id, amount=Decimal(amount))
    db.add(a)
    db.flush()
    return p, a


def _credit(db, inv, amount, total="50.00"):
    memo = CreditMemo(
        memo_number="CM-T1",
        customer_id=inv.customer_id,
        date=DAY,
        status=CreditMemoStatus.ISSUED,
        total=Decimal(total),
        amount_applied=Decimal("0"),
        balance_remaining=Decimal(total),
    )
    db.add(memo)
    db.flush()
    app = CreditApplication(
        credit_memo_id=memo.id, invoice_id=inv.id, amount=Decimal(amount)
    )
    db.add(app)
    db.flush()
    return memo, app


def _values(db, row, *names):
    db.flush()
    db.refresh(row)
    return tuple(Decimal(str(getattr(row, n))) for n in names)


def _inv(db, inv):
    return _values(db, inv, "amount_paid", "balance_due")


def _memo(db, memo):
    return _values(db, memo, "amount_applied", "balance_remaining")


def test_allocation_insert_change_and_delete(db_session):
    inv = _invoice(db_session)
    _, alloc = _pay(db_session, inv, "30.10")
    assert _inv(db_session, inv) == (Decimal("30.10"), Decimal("69.90"))
    alloc.amount = Decimal("100.00")
    assert _inv(db_session, inv) == (100, 0)
    db_session.delete(alloc)
    assert _inv(db_session, inv) == (0, 100)


def test_moving_an_allocation_recalculates_both_invoices(db_session):
    one, two = _invoice(db_session), _invoice(db_session, number="T-2")
    _, alloc = _pay(db_session, one, "40.00")
    alloc.invoice_id = two.id
    assert _inv(db_session, one) == (0, 100)
    assert _inv(db_session, two) == (40, 60)


def test_voided_payment_no_longer_counts(db_session):
    inv = _invoice(db_session)
    first, _ = _pay(db_session, inv, "30.00")
    _pay(db_session, inv, "20.00")
    first.is_voided = True
    db_session.flush()
    assert _inv(db_session, inv) == (20, 80)


def test_credit_application_updates_invoice_and_memo(db_session):
    inv = _invoice(db_session)
    memo, app = _credit(db_session, inv, "15.00")
    assert _inv(db_session, inv) == (15, 85)
    assert _memo(db_session, memo) == (15, 35)
    db_session.delete(app)
    assert _inv(db_session, inv) == (0, 100)
    assert _memo(db_session, memo) == (0, 50)


def test_voided_memo_is_empty_and_stops_counting(db_session):
    inv = _invoice(db_session)
    memo, _ = _credit(db_session, inv, "15.00")
    memo.status = CreditMemoStatus.VOID
    db_session.flush()
    assert _memo(db_session, memo) == (0, 0)
    assert _inv(db_session, inv) == (0, 100)


def test_a_written_value_is_replaced_by_the_calculated_one(db_session):
    inv = _invoice(db_session)
    memo, _ = _credit(db_session, inv, "15.00")
    inv.amount_paid, inv.balance_due = Decimal("999"), Decimal("-999")
    memo.amount_applied, memo.balance_remaining = Decimal("999"), Decimal("-999")
    db_session.flush()
    assert _inv(db_session, inv) == (15, 85)
    assert _memo(db_session, memo) == (15, 35)


def test_total_and_retainage_changes(db_session):
    inv = _invoice(db_session, retainage_held=Decimal("10.00"))
    _pay(db_session, inv, "50.00")
    assert _inv(db_session, inv) == (50, 40)
    inv.total = Decimal("120.00")
    assert _inv(db_session, inv) == (50, 60)
    inv.retainage_released = Decimal("10.00")
    assert _inv(db_session, inv) == (50, 70)


def test_void_invoice_has_nothing_open(db_session):
    inv = _invoice(db_session)
    inv.status = InvoiceStatus.VOID
    db_session.flush()
    assert _inv(db_session, inv) == (0, 0)


def test_app_flow_pay_credit_and_void(client, seed_accounts, seed_customer):
    """The routes also write these columns; the two must not add up twice."""

    def post(url, **body):
        r = client.post(url, json=body) if body else client.post(url)
        assert r.status_code in (200, 201), r.text
        return r.json()

    who = seed_customer.id
    line = {"description": "work", "quantity": 1}
    iid = post(
        "/api/invoices",
        customer_id=who,
        date="2026-05-01",
        lines=[{**line, "rate": 100}],
    )["id"]

    def state():
        got = client.get(f"/api/invoices/{iid}").json()
        return float(got["amount_paid"]), float(got["balance_due"]), got["status"]

    def pay(amount):
        return post(
            "/api/payments",
            customer_id=who,
            date="2026-05-02",
            amount=amount,
            allocations=[{"invoice_id": iid, "amount": amount}],
        )["id"]

    first = pay(30)
    pay(20)
    assert state() == (50, 50, "partial")
    memo = post(
        "/api/credit-memos",
        customer_id=who,
        date="2026-05-03",
        lines=[{**line, "rate": 50}],
    )["id"]
    post(f"/api/credit-memos/{memo}/apply", invoice_id=iid, amount=50)
    assert state() == (100, 0, "paid")
    post(f"/api/payments/{first}/void")
    assert state() == (70, 30, "partial")
    post(f"/api/credit-memos/{memo}/void")
    assert state() == (20, 80, "partial")
    got = client.get(f"/api/credit-memos/{memo}").json()
    assert float(got["amount_applied"]) == 0
    assert float(got["balance_remaining"]) == 0


def test_migration_installs_and_removes_the_triggers(tmp_path):
    url = "sqlite:///" + (tmp_path / "t.db").as_posix()
    cfg = Config("alembic.ini")
    cfg.attributes["database_url"] = url
    command.upgrade(cfg, "c4b1a9d7e2f6")
    engine = create_engine(url)
    names = {name for name, _ in balance_triggers._names()}

    def installed():
        with engine.connect() as conn:
            rows = conn.execute(
                text("SELECT name FROM sqlite_master WHERE type = 'trigger'")
            )
            return names & {r[0] for r in rows}

    assert installed() == names
    command.upgrade(cfg, "head")  # a run with nothing to do keeps them
    assert installed() == names
    command.downgrade(cfg, "a7c3e9f1b5d2")
    assert installed() == set()
    engine.dispose()
