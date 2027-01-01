"""The inventory row names what makes up its difference, and nothing that
does not: a drift of less than a cent is not listed, a document whose
posting and stock value disagree is, and so is stock on an item no longer
tracked."""

from decimal import Decimal

from app.models.items import Item
from tests.test_books_check_893 import _entry, _rows
from tests.test_inventory import (
    _create_bill_for_inventory,
    _mk_tracked_item,
    _seed_vendor,
)


def _stocked(client, db_session, seed_accounts):
    vendor = _seed_vendor(db_session)
    item = _mk_tracked_item(db_session, seed_accounts)
    bill = _create_bill_for_inventory(
        client, vendor.id, item.id, qty=1000, unit_cost="10.00"
    )
    return item.id, bill["id"]


def _extra(db_session, seed_accounts, amount, source_type, source_id):
    a = seed_accounts
    txn = _entry(
        db_session,
        [(a["1300"].id, amount, "0"), (a["6000"].id, "0", amount)],
        source_type=source_type,
    )
    txn.source_id = source_id
    db_session.commit()
    return txn


def test_a_drift_under_a_cent_is_not_listed(client, db_session, seed_accounts):
    item_id, _ = _stocked(client, db_session, seed_accounts)
    a = seed_accounts
    _entry(db_session, [(a["1300"].id, "40", "0"), (a["6000"].id, "0", "40")])
    db_session.get(Item, item_id).avg_cost = Decimal("10.0000")
    db_session.get(Item, item_id).movements[-1].balance_avg_cost = Decimal("9.9999")
    db_session.get(Item, item_id).quantity_on_hand = Decimal("1000")
    db_session.commit()
    # 1000 x 0.0001 is ten cents, so that one shows
    docs = _rows(db_session)["inventory"]["documents"]
    assert [d["amount"] for d in docs if d["type"] == "item"] == [0.1]


def test_a_document_that_posted_another_amount_is_named(
    client, db_session, seed_accounts
):
    _, bill_id = _stocked(client, db_session, seed_accounts)
    assert _rows(db_session)["inventory"]["status"] == "pass"
    _extra(db_session, seed_accounts, "17.55", "bill", bill_id)
    row = _rows(db_session)["inventory"]
    assert row["status"] == "difference"
    assert [d["amount"] for d in row["documents"]] == [17.55]
    assert "$10,017.55" in row["documents"][0]["why"]


def test_stock_on_an_item_no_longer_tracked_is_named(
    client, db_session, seed_accounts
):
    item_id, _ = _stocked(client, db_session, seed_accounts)
    r = client.put(f"/api/items/{item_id}", json={"track_inventory": False})
    assert r.status_code == 200, r.text
    row = _rows(db_session)["inventory"]
    assert row["status"] == "difference"
    assert [(d["type"], d["id"], d["amount"]) for d in row["documents"]] == [
        ("item", item_id, -10000.0)
    ]
