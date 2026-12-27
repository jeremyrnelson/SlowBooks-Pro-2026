"""GET /api/invoices?include_lines=false: the headers alone, for the list page."""


def test_list_leaves_lines_out_only_when_asked(client, db_session, seed_accounts):
    customer = client.post("/api/customers", json={"name": "Lineless"}).json()
    made = client.post(
        "/api/invoices",
        json={
            "customer_id": customer["id"],
            "date": "2026-03-01",
            "lines": [{"description": "Work", "quantity": 2, "rate": 50}],
        },
    )
    assert made.status_code == 201, made.text
    db_session.expire_all()

    [bare] = client.get("/api/invoices?include_lines=false").json()
    db_session.expire_all()
    [full] = client.get("/api/invoices").json()

    assert bare["lines"] == []
    assert len(full["lines"]) == 1
    assert {**bare, "lines": None} == {**full, "lines": None}
    # leaving them out of the list deletes nothing
    assert len(client.get(f"/api/invoices/{full['id']}").json()["lines"]) == 1
