"""Test the account-audit revision without a production database."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

_MIGRATIONS = Path(__file__).resolve().parents[4] / "packages" / "db" / "alembic"
_REVISION = "0055_account_audit_scope"


def test_account_audit_sqlite_migration_preserves_history() -> None:
    script = ScriptDirectory(str(_MIGRATIONS))
    revision = script.get_revision(_REVISION)
    assert revision is not None
    assert revision.down_revision == "0054_test_data_and_datasets"
    migration = revision.module
    engine = create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("CREATE TABLE workspaces (id VARCHAR(32) PRIMARY KEY)")
            connection.exec_driver_sql("INSERT INTO workspaces VALUES ('team')")
            connection.exec_driver_sql(
                "CREATE TABLE audit_logs (id INTEGER PRIMARY KEY, action TEXT NOT NULL, "
                "workspace_id VARCHAR(32) NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE)"
            )
            connection.exec_driver_sql(
                "CREATE INDEX ix_audit_workspace ON audit_logs(workspace_id)"
            )
            connection.exec_driver_sql("INSERT INTO audit_logs VALUES (1, 'team.action', 'team')")
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
            context = MigrationContext.configure(connection)
            with Operations.context(context):
                migration.upgrade()
                assert inspect(connection).get_columns("audit_logs")[2]["nullable"]
                migration.downgrade()
                assert not inspect(connection).get_columns("audit_logs")[2]["nullable"]
                # Simulate a v0054 record written on SQLite when FK checks were disabled.
                connection.exec_driver_sql("INSERT INTO audit_logs VALUES (2, 'user.rename', '')")
                migration.upgrade()
                assert connection.execute(text("SELECT * FROM audit_logs ORDER BY id")).all() == [
                    (1, "team.action", "team"),
                    (2, "user.rename", None),
                ]
                with pytest.raises(RuntimeError, match="account-scoped audit records"):
                    migration.downgrade()
                assert set(inspect(connection).get_table_names()) == {"audit_logs", "workspaces"}
                assert (
                    inspect(connection).get_indexes("audit_logs")[0]["name"] == "ix_audit_workspace"
                )
                assert inspect(connection).get_foreign_keys("audit_logs")[0]["referred_table"] == (
                    "workspaces"
                )
        with engine.connect() as connection:
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
            with pytest.raises(IntegrityError, match="FOREIGN KEY"):
                connection.exec_driver_sql(
                    "INSERT INTO audit_logs VALUES (3, 'unknown', 'missing')"
                )
    finally:
        engine.dispose()
