"""PostgreSQL 兼容性 & 历史库迁移本地验证（不依赖真实 PG 实例）。

- 用 postgresql dialect 编译所有表 DDL，验证无 SQLite 专有类型；
- 验证 tasks 含 owner_id；
- 验证默认仍为 SQLite（降级保留）；
- 验证历史库（无 owner_id）经 ensure_schema 补列，且历史任务 owner_id 为空串（不分配）。
"""

from __future__ import annotations

import sqlalchemy
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from backend.product import db


def test_all_tables_compile_for_postgres() -> None:
    dialect = postgresql.dialect()
    for name, table in db._metadata.tables.items():
        ddl = str(CreateTable(table).compile(dialect=dialect))
        assert name in ddl, f"{name} DDL 编译失败"


def test_tasks_has_owner_id() -> None:
    assert "owner_id" in db.tasks.c


def test_sqlite_default_preserved() -> None:
    assert db.DEFAULT_URL.startswith("sqlite")


def test_ensure_schema_adds_owner_id_to_legacy(tmp_path, monkeypatch) -> None:
    url = "sqlite:///" + str(tmp_path / "legacy.db")
    monkeypatch.setenv("REFLEXID_DATABASE_URL", url)
    db._engine = None
    # 构造历史库：tasks 无 owner_id 列，并含一条历史记录
    engine = sqlalchemy.create_engine(url)
    with engine.begin() as con:
        con.execute(sqlalchemy.text(
            "CREATE TABLE tasks (id VARCHAR(24) PRIMARY KEY, template_key VARCHAR(64), "
            "template_name VARCHAR(128), device_model VARCHAR(128), delivery_type VARCHAR(64), "
            "region_rule VARCHAR(64), status VARCHAR(24), note TEXT, created_at VARCHAR(32), updated_at VARCHAR(32))"
        ))
        con.execute(sqlalchemy.text(
            "INSERT INTO tasks (id, template_key, template_name, created_at, updated_at) "
            "VALUES ('tLegacy','k','n','2026-01-01T00:00:00','2026-01-01T00:00:00')"
        ))
    engine.dispose()

    db.ensure_schema()
    cols = {c["name"] for c in sqlalchemy.inspect(db.get_engine()).get_columns("tasks")}
    assert "owner_id" in cols, "迁移未补出 owner_id 列"
    with db.conn() as con:
        owner = con.execute(sqlalchemy.text("SELECT owner_id FROM tasks WHERE id='tLegacy'")).scalar()
    assert owner in ("", None), "历史任务不应被分配给任何用户"
    db._engine = None
