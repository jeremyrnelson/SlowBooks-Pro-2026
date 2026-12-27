"""include_lines=false on the document lists: the headers alone."""

import pytest

LINE = {"description": "Work", "quantity": 2, "rate": 50}


def _made(client, path, body):
    r = client.post(path, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _same_but_lines(client, db_session, path, field="lines"):
    db_session.expire_all()
    bare = client.get(f"{path}?include_lines=false").json()
    db_session.expire_all()
    full = client.get(path).json()
    assert len(full) == len(bare) == 1
    assert bare[0][field] == []
    assert full[0][field]
    assert {**bare[0], field: None} == {**full[0], field: None}
    return bare[0]


@pytest.mark.parametrize(
    "path,party,party_key",
    [
        ("/api/estimates", "/api/customers", "customer_id"),
        ("/api/credit-memos", "/api/customers", "customer_id"),
        ("/api/bills", "/api/vendors", "vendor_id"),
        ("/api/vendor-credits", "/api/vendors", "vendor_id"),
    ],
)
def test_document_list_leaves_lines_out(
    client, db_session, seed_accounts, path, party, party_key
):
    who = _made(client, party, {"name": "Lineless"})
    line = dict(LINE)
    if party == "/api/vendors":
        line["account_id"] = seed_accounts["6000"].id
    body = {party_key: who["id"], "date": "2026-03-01", "lines": [line]}
    if path == "/api/bills":
        body["bill_number"] = "B-1"
    doc = _made(client, path, body)
    _same_but_lines(client, db_session, path)
    # leaving them out of the list deletes nothing
    assert len(client.get(f"{path}/{doc['id']}").json()["lines"]) == 1


def test_sales_receipt_list_leaves_lines_out(client, db_session, seed_accounts):
    who = _made(client, "/api/customers", {"name": "Lineless"})
    _made(
        client,
        "/api/sales-receipts",
        {"customer_id": who["id"], "date": "2026-03-01", "lines": [LINE]},
    )
    _same_but_lines(client, db_session, "/api/sales-receipts")


def test_payment_list_leaves_allocations_out(client, db_session, seed_accounts):
    who = _made(client, "/api/customers", {"name": "Lineless"})
    invoice = _made(
        client,
        "/api/invoices",
        {"customer_id": who["id"], "date": "2026-03-01", "lines": [LINE]},
    )
    _made(
        client,
        "/api/payments",
        {
            "customer_id": who["id"],
            "date": "2026-03-02",
            "amount": 150,
            "allocations": [{"invoice_id": invoice["id"], "amount": 100}],
        },
    )
    bare = _same_but_lines(client, db_session, "/api/payments", "allocations")
    assert float(bare["unapplied"]) == 50


def test_expense_list_keeps_the_line_count(client, db_session, seed_accounts):
    account = seed_accounts["6000"].id
    _made(
        client,
        "/api/expenses",
        {
            "date": "2026-03-01",
            "payee": "Corner Shop",
            "paid_from_account_id": seed_accounts["1000"].id,
            "lines": [
                {"account_id": account, "amount": 10},
                {"account_id": account, "amount": 5},
            ],
        },
    )
    bare = _same_but_lines(client, db_session, "/api/expenses")
    assert bare["line_count"] == 2


def test_bill_list_without_lines_still_flags_a_carried_over_bill(
    client, db_session, seed_accounts
):
    """The carry-over flag is read from a bill's lines: every line on A/P and
    nothing posted."""
    from datetime import date

    from app.models.bills import Bill, BillLine

    vendor = _made(client, "/api/vendors", {"name": "Carried"})
    bill = Bill(
        vendor_id=vendor["id"],
        bill_number="QBO-1",
        date=date(2026, 3, 1),
        total=10,
        balance_due=10,
    )
    bill.lines = [BillLine(account_id=seed_accounts["2000"].id, amount=10)]
    db_session.add(bill)
    db_session.commit()

    bare = _same_but_lines(client, db_session, "/api/bills")
    assert bare["carried_over"] is True
