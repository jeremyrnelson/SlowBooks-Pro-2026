"""GET /api/payments reads its discount answers once for the page; each row
must still say what the payment's own view says, and the number of queries
must not grow with the number of payments."""

from sqlalchemy import event

from tests.test_payment_terms_664 import TWO_TEN, _account_id, _invoice, _term


def _pay(client, customer_id, invoice_id, amount="98.00"):
    r = client.post(
        "/api/payments",
        json={
            "customer_id": customer_id,
            "date": "2026-10-12",
            "amount": amount,
            "allocations": [{"invoice_id": invoice_id, "amount": amount}],
        },
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _list_queries(client, db_session):
    seen = []

    def count(*args):
        seen.append(1)

    engine = db_session.get_bind()
    db_session.expire_all()
    event.listen(engine, "before_cursor_execute", count)
    try:
        r = client.get("/api/payments")
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert r.status_code == 200, r.text
    return r.json(), len(seen)


def test_the_list_matches_each_payments_view(
    client, db_session, seed_accounts, seed_customer
):
    _term(client, **TWO_TEN)

    def invoice():
        return _invoice(client, seed_customer.id, "2% 10 Net 30")["id"]

    open_to_discount = _pay(client, seed_customer.id, invoice())

    invoice_id = invoice()
    discounted = _pay(client, seed_customer.id, invoice_id)
    r = client.post(
        f"/api/payments/{discounted}/discount",
        json={
            "invoice_id": invoice_id,
            "discount": "2.00",
            "discount_account_id": _account_id(db_session, "4900"),
        },
    )
    assert r.status_code in (200, 201), r.text

    voided = _pay(client, seed_customer.id, invoice())
    assert client.post(f"/api/payments/{voided}/void").status_code == 200

    rows, _ = _list_queries(client, db_session)
    by_id = {row["id"]: row for row in rows}
    for payment_id, row in by_id.items():
        view = client.get(f"/api/payments/{payment_id}").json()
        assert row["allocations"] == view["allocations"]
        assert row["discounts"] == view["discounts"]

    assert by_id[open_to_discount]["allocations"][0]["can_take_discount"] is True
    assert by_id[discounted]["allocations"][0]["can_take_discount"] is False
    assert by_id[discounted]["discounts"][0]["amount"] == "2.00"
    assert by_id[discounted]["discounts"][0]["account_id"] is not None
    assert by_id[voided]["allocations"][0]["can_take_discount"] is False


def test_the_list_does_not_query_once_per_payment(
    client, db_session, seed_accounts, seed_customer
):
    _term(client, **TWO_TEN)

    def add():
        inv = _invoice(client, seed_customer.id, "2% 10 Net 30")
        _pay(client, seed_customer.id, inv["id"])

    add()
    _, one = _list_queries(client, db_session)
    for _n in range(5):
        add()
    rows, six = _list_queries(client, db_session)
    assert len(rows) == 6
    assert six == one
