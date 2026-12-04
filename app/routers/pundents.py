
""" Application: PPPPdev    (P4)
    File: app/pundents_cvs_tests.py
    Purpose: Test CSV import/export for pundents table.

    """

from typing import Annotated

from fastapi import APIRouter, Body, Depends, HTTPException, Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.database import export_table_csv, get_db, replace_table_from_csv
from app.models.pundents import Pundent

router = APIRouter(prefix="/pundents", tags=["pundents"])
DbDep = Annotated[AsyncSession, Depends(get_db)]


@router.get("/csv", response_class=Response)
async def export_pundents_csv(db: DbDep) -> Response:
    contents = await export_table_csv(db, Pundent.__table__)
    return Response(
        content=contents,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="pundent_table.csv"'},
    )


@router.put("/csv", status_code=200)
async def import_pundents_csv(
    contents: Annotated[str, Body(media_type="text/csv")],
    db: DbDep,
) -> dict[str, int]:
    try:
        imported = await replace_table_from_csv(db, Pundent.__table__, contents)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=409,
            detail="CSV rows conflict with a database constraint",
        ) from exc
    return {"imported": imported}
