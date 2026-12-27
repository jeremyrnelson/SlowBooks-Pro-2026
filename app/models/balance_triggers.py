"""Triggers that keep what has been used up and what is still open in step
with the rows that say so.

    invoices.amount_paid            = live payment allocations
                                      + live credit applications
    invoices.balance_due            = total - amount_paid - retainage_held
                                      + retainage_released (0 when void)
    credit_memos.amount_applied     = its credit applications (0 when void)
    credit_memos.balance_remaining  = total - amount_applied (0 when void)

Each value is recalculated from the source rows, never added to, so the code
that also writes these columns cannot count anything twice: an UPDATE of an
invoice or a credit memo ends with the calculated value whatever was written.
A new invoice or memo keeps what it was inserted with until its first
allocation, application or update.

Installed by migration c4b1a9d7e2f6, and after ``create_all`` for a database
built without the migrations. A SQLite migration that rebuilds one of these
tables (Alembic batch mode) drops its triggers: call ``install`` after it.
"""

from sqlalchemy import event, inspect, text

from app.database import Base

_PAID = """
(COALESCE((SELECT SUM(a.amount) FROM payment_allocations a
           JOIN payments p ON p.id = a.payment_id
           WHERE a.invoice_id = {id} AND p.is_voided IS NOT TRUE), 0)
 + COALESCE((SELECT SUM(a.amount) FROM credit_applications a
             JOIN credit_memos m ON m.id = a.credit_memo_id
             WHERE a.invoice_id = {id}
               AND UPPER(COALESCE(CAST(m.status AS TEXT), '')) <> 'VOID'), 0))
"""

_APPLIED = """
COALESCE((SELECT SUM(a.amount) FROM credit_applications a
          WHERE a.credit_memo_id = {id}), 0)
"""

_INVOICE_COLUMNS = (
    "amount_paid, balance_due, total, retainage_held, retainage_released, status"
)
_MEMO_COLUMNS = "amount_applied, balance_remaining, total, status"


def _is_void(row: str) -> str:
    return f"UPPER(COALESCE(CAST({row}.status AS TEXT), '')) = 'VOID'"


def _open(paid: str) -> str:
    return (
        f"CASE WHEN {_is_void('NEW')} THEN 0 ELSE COALESCE(NEW.total, 0) - {paid}"
        " - COALESCE(NEW.retainage_held, 0)"
        " + COALESCE(NEW.retainage_released, 0) END"
    )


# (trigger, table, event, the ids to recalculate: {row} is NEW or OLD)
_SOURCES = [
    (
        "payment_allocations",
        "UPDATE invoices SET amount_paid = amount_paid WHERE id = {row}.invoice_id;",
    ),
    (
        "credit_applications",
        "UPDATE invoices SET amount_paid = amount_paid WHERE id = {row}.invoice_id;\n"
        "UPDATE credit_memos SET amount_applied = amount_applied"
        " WHERE id = {row}.credit_memo_id;",
    ),
]

# a void of the payment or the memo changes what its invoices have had
_VOIDS = [
    (
        "payments",
        "is_voided",
        "UPDATE invoices SET amount_paid = amount_paid WHERE id IN"
        " (SELECT invoice_id FROM payment_allocations WHERE payment_id = NEW.id);",
    ),
    (
        "credit_memos",
        "status",
        "UPDATE invoices SET amount_paid = amount_paid WHERE id IN"
        " (SELECT invoice_id FROM credit_applications"
        " WHERE credit_memo_id = NEW.id);",
    ),
]

_EVENTS = {"insert": ("NEW",), "update": ("OLD", "NEW"), "delete": ("OLD",)}


def _names():
    """(trigger name, table) for every trigger installed."""
    for table, _ in _SOURCES:
        for op in _EVENTS:
            yield f"trg_{table}_{op}_totals", table
    for table, _, _ in _VOIDS:
        yield f"trg_{table}_void_totals", table
    for table in ("invoices", "credit_memos"):
        yield f"trg_{table}_totals", table


def _body(statements: str, rows) -> str:
    return "\n".join(statements.format(row=row) for row in rows)


def _postgres() -> list[str]:
    paid = _PAID.format(id="NEW.id")
    applied = _APPLIED.format(id="NEW.id")
    out = [
        f"""
CREATE OR REPLACE FUNCTION fn_invoices_totals() RETURNS trigger AS $$
BEGIN
    NEW.amount_paid := {paid};
    NEW.balance_due := {_open('NEW.amount_paid')};
    RETURN NEW;
END $$ LANGUAGE plpgsql
""",
        f"""
CREATE OR REPLACE FUNCTION fn_credit_memos_totals() RETURNS trigger AS $$
BEGIN
    IF {_is_void('NEW')} THEN
        NEW.amount_applied := 0;
        NEW.balance_remaining := 0;
    ELSE
        NEW.amount_applied := {applied};
        NEW.balance_remaining := COALESCE(NEW.total, 0) - NEW.amount_applied;
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql
""",
    ]
    for table, columns in (
        ("invoices", _INVOICE_COLUMNS),
        ("credit_memos", _MEMO_COLUMNS),
    ):
        out.append(
            f"CREATE TRIGGER trg_{table}_totals BEFORE UPDATE OF {columns} ON {table}"
            f" FOR EACH ROW EXECUTE FUNCTION fn_{table}_totals()"
        )

    def after(name, table, when, statements):
        out.append(
            f"CREATE OR REPLACE FUNCTION fn_{name}() RETURNS trigger AS $$\n"
            f"BEGIN\n{statements}\nRETURN NULL;\nEND $$ LANGUAGE plpgsql"
        )
        out.append(
            f"CREATE TRIGGER trg_{name} AFTER {when} ON {table}"
            f" FOR EACH ROW EXECUTE FUNCTION fn_{name}()"
        )

    for table, statements in _SOURCES:
        for op, rows in _EVENTS.items():
            after(f"{table}_{op}_totals", table, op.upper(), _body(statements, rows))
    for table, column, statements in _VOIDS:
        after(f"{table}_void_totals", table, f"UPDATE OF {column}", statements)
    return out


def _sqlite() -> list[str]:
    # SQLite cannot assign to NEW, so the row is rewritten after the update
    # (a trigger does not fire itself: recursive_triggers is off). ROUND
    # because it keeps money as floating point.
    paid = f"ROUND({_PAID.format(id='NEW.id')}, 2)"
    applied = f"ROUND({_APPLIED.format(id='NEW.id')}, 2)"
    void = _is_void("NEW")
    bodies = [
        (
            "invoices_totals",
            "invoices",
            f"UPDATE OF {_INVOICE_COLUMNS}",
            f"UPDATE invoices SET amount_paid = {paid},"
            f" balance_due = ROUND({_open(paid)}, 2) WHERE id = NEW.id;",
        ),
        (
            "credit_memos_totals",
            "credit_memos",
            f"UPDATE OF {_MEMO_COLUMNS}",
            "UPDATE credit_memos SET"
            f" amount_applied = CASE WHEN {void} THEN 0 ELSE {applied} END,"
            f" balance_remaining = CASE WHEN {void} THEN 0 ELSE"
            f" ROUND(COALESCE(NEW.total, 0) - {applied}, 2) END WHERE id = NEW.id;",
        ),
    ]
    for table, statements in _SOURCES:
        for op, rows in _EVENTS.items():
            bodies.append(
                (f"{table}_{op}_totals", table, op.upper(), _body(statements, rows))
            )
    for table, column, statements in _VOIDS:
        bodies.append(
            (f"{table}_void_totals", table, f"UPDATE OF {column}", statements)
        )
    return [
        f"CREATE TRIGGER trg_{name} AFTER {when} ON {table}"
        f" FOR EACH ROW BEGIN\n{body}\nEND"
        for name, table, when, body in bodies
    ]


def statements(dialect: str) -> list[str]:
    """The SQL that installs every trigger, replacing any already there."""
    if dialect not in ("postgresql", "sqlite"):
        return []
    on = dialect == "postgresql"
    drops = [
        f"DROP TRIGGER IF EXISTS {name}" + (f" ON {table}" if on else "")
        for name, table in _names()
    ]
    return drops + (_postgres() if on else _sqlite())


def drop_statements(dialect: str) -> list[str]:
    if dialect == "sqlite":
        return [f"DROP TRIGGER IF EXISTS {name}" for name, _ in _names()]
    if dialect != "postgresql":
        return []
    out = [f"DROP TRIGGER IF EXISTS {name} ON {table}" for name, table in _names()]
    return out + [
        f"DROP FUNCTION IF EXISTS fn_{name.removeprefix('trg_')}()"
        for name, _ in _names()
    ]


def install(connection) -> None:
    # a partial file (one restored before create_all has filled it in) may
    # lack a table; SQLite refuses a trigger that names one that is not there
    needed = {table for _, table in _names()}
    if not needed <= set(inspect(connection).get_table_names()):
        return
    for sql in statements(connection.dialect.name):
        connection.execute(text(sql))


def remove(connection) -> None:
    for sql in drop_statements(connection.dialect.name):
        connection.execute(text(sql))


@event.listens_for(Base.metadata, "after_create")
def _after_create(target, connection, tables=None, **kw):
    # only when create_all has just made the table: an existing database
    # gets its triggers from the migration
    if any(t.name == "credit_applications" for t in tables or ()):
        install(connection)
