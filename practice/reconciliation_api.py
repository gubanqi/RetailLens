from contextlib import asynccontextmanager
import json
import sqlite3

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict

from reconciliation_agent import compare_sales, parse_comparison
from reconciliation_real_sql import open_transactions


class ComparisonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    first_start: str
    first_end: str
    second_start: str
    second_end: str
    detail_code: str | None = None


@asynccontextmanager
async def lifespan(app):
    # Load the workbook once per server process. The async routes use this
    # read-only connection on its owning thread.
    with open_transactions() as db:
        app.state.transactions = db
        yield


app = FastAPI(title="RetailLens 本地对账接口", lifespan=lifespan)


@app.post("/reconciliation")
async def reconcile(request: ComparisonRequest):
    """Compare two inclusive date ranges and optionally return local detail."""
    try:
        periods, code = parse_comparison(json.dumps(request.model_dump()))
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    try:
        result, details = compare_sales(app.state.transactions, periods, code)
    except (sqlite3.Error, ValueError) as error:
        raise HTTPException(status_code=500, detail="对账查询未完成或金额校验失败。") from error

    if code:
        fields = (
            "excel_row", "invoice_no", "invoice_date", "description",
            "quantity", "unit_price_gbp", "net_amount_gbp",
        )
        result["details"] = [
            {
                "period_inclusive": period,
                "total_rows": count,
                "rows": [dict(zip(fields, row)) for row in rows],
            }
            for period, count, rows in details
        ]
    return result
