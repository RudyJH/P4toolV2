""" With help from Pilot, Claude and ChatGPT,
    this file handles the database connection and session management for the FastAPI application.
    It uses SQLAlchemy's async capabilities to create an 
    asynchronous engine and session maker. 
    The `get_db` function is a FastAPI dependency that yields a 
    database session for each request, ensuring proper commit, 
    rollback, and cleanup of the session.
    Meant to be DB agnostic, but currently configured for None, SQLLite or 
    PostgreSQL with asyncpg.
    The database URL is loaded from environment variables or a .env file.
    CRUD stands for Create, Read, Update, and Delete, which are the
    four basic functions used to manage persistent data in a database.
     """

import base64
import binascii
import csv
from datetime import date, datetime, time
from decimal import Decimal
import io
import json
from typing import AsyncGenerator
from uuid import UUID

from sqlalchemy import Column, Table, delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import StaticPool

from app.core.config import settings

# Pilot came up with the idea of using a static pool for SQLite to avoid 
# issues with multiple threads.

# Pilot came up with this test for using SQLite in-memory database for testing.
is_sqlite = settings.DATABASE_URL.startswith("sqlite")
engine_kwargs = {"echo": False}
if is_sqlite:
    engine_kwargs["connect_args"] = {"check_same_thread": False}
    engine_kwargs["poolclass"] = StaticPool
else:
    engine_kwargs["pool_size"] = 10
    engine_kwargs["max_overflow"] = 20

engine = create_async_engine(settings.DATABASE_URL, **engine_kwargs)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    pass


def _csv_value(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, separators=(",", ":"))
    if isinstance(value, bytes):
        return base64.b64encode(value).decode("ascii")
    return str(value)


def _parse_csv_value(value: str | None, column: Column) -> object:
    if value is None:
        raise ValueError(f"Missing value for column '{column.name}'")
    if value == "" and column.nullable:
        return None

    python_type = column.type.python_type
    try:
        if python_type is str:
            return value
        if python_type is bool:
            normalized = value.strip().lower()
            if normalized not in {"true", "false", "1", "0"}:
                raise ValueError("expected true, false, 1, or 0")
            return normalized in {"true", "1"}
        if python_type is datetime:
            return datetime.fromisoformat(value)
        if python_type is time:
            return time.fromisoformat(value)
        if python_type is date:
            return date.fromisoformat(value)
        if python_type is Decimal:
            return Decimal(value)
        if python_type is UUID:
            return UUID(value)
        if python_type is bytes:
            return base64.b64decode(value, validate=True)
        if python_type in (dict, list):
            parsed = json.loads(value)
            if not isinstance(parsed, python_type):
                raise ValueError(f"expected a JSON {python_type.__name__}")
            return parsed
        return python_type(value)
    except (TypeError, ValueError, binascii.Error, json.JSONDecodeError) as exc:
        raise ValueError(
            f"Invalid value for column '{column.name}': {value!r}"
        ) from exc


async def export_table_csv(session: AsyncSession, table: Table) -> str:
    """Return all rows of a SQLAlchemy table as CSV, including a header row."""
    columns = list(table.columns)
    statement = select(table)
    primary_key = list(table.primary_key.columns)
    if primary_key:
        statement = statement.order_by(*primary_key)

    result = await session.execute(statement)
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow([column.name for column in columns])
    for row in result.mappings():
        writer.writerow([_csv_value(row[column.name]) for column in columns])
    return output.getvalue()


async def replace_table_from_csv(
    session: AsyncSession,
    table: Table,
    contents: str,
    *,
    max_bytes: int = 10 * 1024 * 1024,
) -> int:
    """Replace a table's rows from a CSV whose header matches all table columns."""
    if len(contents.encode("utf-8")) > max_bytes:
        raise ValueError(f"CSV file exceeds the {max_bytes}-byte limit")

    reader = csv.DictReader(io.StringIO(contents, newline=""))
    headers = reader.fieldnames
    expected_headers = [column.name for column in table.columns]
    if (
        headers is None
        or len(headers) != len(set(headers))
        or set(headers) != set(expected_headers)
    ):
        raise ValueError(
            "CSV header must contain each table column exactly once: "
            + ", ".join(expected_headers)
        )

    columns = {column.name: column for column in table.columns}
    rows = []
    for row_number, raw_row in enumerate(reader, start=2):
        if None in raw_row:
            raise ValueError(f"CSV row {row_number} has more values than the header")
        try:
            rows.append(
                {
                    name: _parse_csv_value(raw_row[name], columns[name])
                    for name in headers
                }
            )
        except ValueError as exc:
            raise ValueError(f"CSV row {row_number}: {exc}") from exc

    await session.execute(delete(table))
    if rows:
        await session.execute(table.insert(), rows)
    await session.flush()
    return len(rows)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency — yields a DB session per request."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()
