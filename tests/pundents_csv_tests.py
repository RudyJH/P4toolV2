import csv
import io

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.db.database import AsyncSessionLocal, Base, engine
from app.main import app
from app.models.pundents import Pundent

CSV_URL = "/api/v1/pundents/csv"
CSV_HEADER = "id,pundent,username,first_name,last_name,created_at,updated_at"


@pytest_asyncio.fixture
async def clean_pundents():
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with AsyncSessionLocal() as session:
        await session.execute(delete(Pundent))
        await session.commit()
    yield
    async with AsyncSessionLocal() as session:
        await session.execute(delete(Pundent))
        await session.commit()


@pytest.mark.asyncio
async def test_csv_import_replaces_rows_and_export_round_trips(clean_pundents):
    first_row = (
        "00000000-0000-0000-0000-000000000001,Alex Example,alex,Alex,Example,"
        "2025-01-01T00:00:00,2025-01-01T00:00:00"
    )
    replacement_row = (
        "00000000-0000-0000-0000-000000000002,Sam Example,sam,Sam,Example,"
        "2025-02-01T00:00:00,2025-02-01T00:00:00"
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        imported = await client.put(
            CSV_URL,
            content=f"{CSV_HEADER}\n{first_row}\n",
            headers={"content-type": "text/csv"},
        )
        replaced = await client.put(
            CSV_URL,
            content=f"{CSV_HEADER}\n{replacement_row}\n",
            headers={"content-type": "text/csv"},
        )
        exported = await client.get(CSV_URL)

    assert imported.status_code == 200
    assert imported.json() == {"imported": 1}
    assert replaced.status_code == 200
    assert exported.status_code == 200
    rows = list(csv.DictReader(io.StringIO(exported.text)))
    assert len(rows) == 1
    assert rows[0]["id"] == "00000000-0000-0000-0000-000000000002"
    assert rows[0]["pundent"] == "Sam Example"


@pytest.mark.asyncio
async def test_invalid_csv_does_not_replace_existing_rows(clean_pundents):
    row = (
        "00000000-0000-0000-0000-000000000003,Alex Example,alex,Alex,Example,"
        "2025-01-01T00:00:00,2025-01-01T00:00:00"
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        await client.put(
            CSV_URL,
            content=f"{CSV_HEADER}\n{row}\n",
            headers={"content-type": "text/csv"},
        )
        response = await client.put(
            CSV_URL,
            content="id,pundent\n00000000-0000-0000-0000-000000000004,Sam",
            headers={"content-type": "text/csv"},
        )
        exported = await client.get(CSV_URL)

    assert response.status_code == 422
    rows = list(csv.DictReader(io.StringIO(exported.text)))
    assert len(rows) == 1
    assert rows[0]["id"] == "00000000-0000-0000-0000-000000000003"


@pytest.mark.asyncio
async def test_constraint_conflict_rolls_back_table_replacement(clean_pundents):
    existing_row = (
        "00000000-0000-0000-0000-000000000005,Alex Example,alex,Alex,Example,"
        "2025-01-01T00:00:00,2025-01-01T00:00:00"
    )
    conflicting_rows = (
        "00000000-0000-0000-0000-000000000006,Sam Example,sam,Sam,Example,"
        "2025-02-01T00:00:00,2025-02-01T00:00:00\n"
        "00000000-0000-0000-0000-000000000007,Pat Example,sam,Pat,Example,"
        "2025-03-01T00:00:00,2025-03-01T00:00:00"
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        await client.put(
            CSV_URL,
            content=f"{CSV_HEADER}\n{existing_row}\n",
            headers={"content-type": "text/csv"},
        )
        response = await client.put(
            CSV_URL,
            content=f"{CSV_HEADER}\n{conflicting_rows}\n",
            headers={"content-type": "text/csv"},
        )
        exported = await client.get(CSV_URL)

    assert response.status_code == 409
    rows = list(csv.DictReader(io.StringIO(exported.text)))
    assert len(rows) == 1
    assert rows[0]["id"] == "00000000-0000-0000-0000-000000000005"
