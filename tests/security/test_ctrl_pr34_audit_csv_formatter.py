"""Regression test for PR #34: extracted audit CSV formatter preserves output."""

import csv
import io
from datetime import UTC, datetime
from uuid import uuid4

from app.db.models import AuditLog
from app.services.audit_service import (
    AUDIT_CSV_COLUMNS,
    _format_audit_csv_row,
    render_audit_logs_csv,
)


def test_audit_csv_formatter_preserves_columns_and_escaping() -> None:
    assert AUDIT_CSV_COLUMNS == (
        "id",
        "tenant_id",
        "actor_id",
        "action",
        "resource_type",
        "resource_id",
        "details",
        "created_at",
    )

    now = datetime(2026, 1, 15, 12, 30, 0, tzinfo=UTC)
    entry = AuditLog(
        id=uuid4(),
        tenant_id=uuid4(),
        actor_id=uuid4(),
        action="=cmd|'/C calc'!A0",
        resource_type="invoice",
        resource_id=None,
        details={"note": "ok"},
        created_at=now,
    )

    row = _format_audit_csv_row(entry)
    assert len(row) == len(AUDIT_CSV_COLUMNS)
    assert row[3] == "'=cmd|'/C calc'!A0"
    assert row[5] == ""
    assert row[7] == now.isoformat()

    rendered = render_audit_logs_csv([entry])
    parsed = list(csv.reader(io.StringIO(rendered)))
    assert len(parsed) == 2
    assert tuple(parsed[0]) == AUDIT_CSV_COLUMNS
    assert parsed[1] == row

    empty_rendered = render_audit_logs_csv([])
    empty_parsed = list(csv.reader(io.StringIO(empty_rendered)))
    assert len(empty_parsed) == 1
    assert tuple(empty_parsed[0]) == AUDIT_CSV_COLUMNS
