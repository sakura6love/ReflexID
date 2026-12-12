"""视证通 · ReflexID — 数据层（SQLite 本地开发 / PostgreSQL 云上）。

用 SQLAlchemy Core 写，避免两套 SQL 方言；JSON 字段统一存 TEXT，
保证 SQLite 与 PostgreSQL 行为一致，导出时再解析。
"""

from __future__ import annotations

import json
import os
import secrets
import time
from contextlib import contextmanager
from typing import Any

from sqlalchemy import (
    Column,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    create_engine,
    func,
    select,
)
from sqlalchemy.engine import Engine

DEFAULT_URL = "sqlite:///./data/reflexid.db"

_metadata = MetaData()

tasks = Table(
    "tasks",
    _metadata,
    Column("id", String(24), primary_key=True),
    Column("template_key", String(64), nullable=False),
    Column("template_name", String(128), nullable=False),
    Column("device_model", String(128), default=""),
    Column("delivery_type", String(64), default=""),
    Column("region_rule", String(64), default=""),
    Column("status", String(24), default="collecting"),
    Column("note", Text, default=""),
    Column("created_at", String(32), nullable=False),
    Column("updated_at", String(32), nullable=False),
)

task_items = Table(
    "task_items",
    _metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("task_id", String(24), ForeignKey("tasks.id"), nullable=False),
    Column("item_key", String(64), nullable=False),
    Column("label", String(128), nullable=False),
    Column("hint", Text, default=""),
    Column("kind", String(24), default="sn"),  # sn / attr / coframe
    Column("required", Integer, default=1),
    Column("seq", Integer, default=0),
    Column("state", String(24), default="pending"),  # pending / ok / warn / fail
)

captures = Table(
    "captures",
    _metadata,
    Column("id", String(24), primary_key=True),
    Column("task_id", String(24), ForeignKey("tasks.id"), nullable=False),
    Column("item_key", String(64), nullable=False),
    Column("mode", String(24), default="single"),  # single / coframe / attr
    Column("image_path", Text, nullable=False),
    Column("thumb_path", Text, default=""),
    Column("width", Integer, default=0),
    Column("height", Integer, default=0),
    Column("quality", Text, default="{}"),
    Column("created_at", String(32), nullable=False),
)

results = Table(
    "results",
    _metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("capture_id", String(24), ForeignKey("captures.id"), nullable=False),
    Column("task_id", String(24), nullable=False),
    Column("item_key", String(64), nullable=False),
    Column("predicted_sn", String(128), default=""),
    Column("candidates", Text, default="[]"),
    Column("raw_texts", Text, default="[]"),
    Column("status", String(24), default="empty"),
    Column("score", String(16), default="0"),
    Column("orientation", Integer, default=0),
    Column("elapsed_ms", Integer, default=0),
    Column("engine", String(96), default=""),
    Column("created_at", String(32), nullable=False),
)

decisions = Table(
    "decisions",
    _metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("task_id", String(24), ForeignKey("tasks.id"), nullable=False),
    Column("status", String(24), nullable=False),  # pass / review / fail
    Column("checks", Text, default="[]"),
    Column("reasons", Text, default="[]"),
    Column("created_at", String(32), nullable=False),
)

audit_log = Table(
    "audit_log",
    _metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("task_id", String(24), default=""),
    Column("action", String(64), nullable=False),
    Column("detail", Text, default="{}"),
    Column("created_at", String(32), nullable=False),
)

_engine: Engine | None = None


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())


def new_id(prefix: str = "") -> str:
    return (prefix + secrets.token_hex(8))[:24]


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        url = os.environ.get("REFLEXID_DATABASE_URL", DEFAULT_URL)
        if url.startswith("sqlite:///"):
            path = url.replace("sqlite:///", "")
            directory = os.path.dirname(os.path.abspath(path))
            os.makedirs(directory, exist_ok=True)
        _engine = create_engine(url, pool_pre_ping=True, future=True)
        _metadata.create_all(_engine)
    return _engine


@contextmanager
def conn():
    engine = get_engine()
    with engine.begin() as connection:
        yield connection


def jdump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def jload(value: str | None, fallback: Any) -> Any:
    if not value:
        return fallback
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return fallback


def row_to_dict(row) -> dict:
    return dict(row._mapping)


def get_task(connection, task_id: str) -> dict | None:
    row = connection.execute(select(tasks).where(tasks.c.id == task_id)).first()
    return row_to_dict(row) if row else None


def list_items(connection, task_id: str) -> list[dict]:
    rows = connection.execute(
        select(task_items).where(task_items.c.task_id == task_id).order_by(task_items.c.seq)
    ).all()
    return [row_to_dict(r) for r in rows]


def list_captures(connection, task_id: str) -> list[dict]:
    rows = connection.execute(
        select(captures).where(captures.c.task_id == task_id).order_by(captures.c.created_at)
    ).all()
    out = []
    for r in rows:
        item = row_to_dict(r)
        item["quality"] = jload(item.get("quality"), {})
        out.append(item)
    return out


def list_results(connection, task_id: str) -> list[dict]:
    rows = connection.execute(
        select(results).where(results.c.task_id == task_id).order_by(results.c.id)
    ).all()
    out = []
    for r in rows:
        item = row_to_dict(r)
        item["candidates"] = jload(item.get("candidates"), [])
        item["raw_texts"] = jload(item.get("raw_texts"), [])
        out.append(item)
    return out


def latest_decision(connection, task_id: str) -> dict | None:
    row = connection.execute(
        select(decisions).where(decisions.c.task_id == task_id).order_by(decisions.c.id.desc())
    ).first()
    if not row:
        return None
    item = row_to_dict(row)
    item["checks"] = jload(item.get("checks"), [])
    item["reasons"] = jload(item.get("reasons"), [])
    return item


def audit(connection, task_id: str, action: str, detail: dict | None = None) -> None:
    connection.execute(
        audit_log.insert().values(
            task_id=task_id, action=action, detail=jdump(detail or {}), created_at=now_iso()
        )
    )


def count_tasks(connection) -> int:
    return int(connection.execute(select(func.count()).select_from(tasks)).scalar() or 0)
