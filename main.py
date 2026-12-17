"""FastAPI-бэкенд сервиса управленческой аналитики EXPIM (Ozon & Wildberries)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from db import (
    fetch_all,
    fetch_sql_report,
    get_connection,
    init_db,
    insert_batch,
    insert_sale,
    product_exists,
)
from fifo import InsufficientStockError, calculate_fifo

BASE_DIR = Path(__file__).parent
STATIC_DIR = BASE_DIR / "static"


class BatchIn(BaseModel):
    product_id: int
    purchase_date: date
    quantity: int = Field(gt=0, description="Количество должно быть больше 0")
    unit_cost: float = Field(ge=0, description="Себестоимость единицы не может быть отрицательной")
    external_id: Optional[str] = None


class SaleIn(BaseModel):
    product_id: int
    marketplace: Literal["ozon", "wildberries"]
    sale_date: date
    quantity: int = Field(gt=0, description="Количество должно быть больше 0")
    unit_price: float = Field(ge=0, description="Цена продажи не может быть отрицательной")
    commission: float = Field(default=0.0, ge=0)
    logistics: float = Field(default=0.0, ge=0)
    advertising: float = Field(default=0.0, ge=0)
    external_id: Optional[str] = None


@asynccontextmanager
async def lifespan(_app: FastAPI):
    conn = get_connection()
    try:
        init_db(conn, seed=True)
    finally:
        conn.close()
    yield


app = FastAPI(
    title="EXPIM Analytics API",
    description="Управленческая аналитика Ozon & Wildberries с хронологическим расчётом FIFO",
    version="1.0.0",
    lifespan=lifespan,
)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
def serve_index() -> FileResponse:
    """Отдаёт главную страницу веб-дашборда."""
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/products")
def get_products() -> dict[str, Any]:
    """Возвращает справочник товаров."""
    conn = get_connection()
    try:
        products, _, _ = fetch_all(conn)
        return {"products": products}
    finally:
        conn.close()


@app.get("/api/dashboard")
def get_dashboard(
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
) -> dict[str, Any]:
    """Возвращает агрегированную аналитику FIFO, остатки и детализацию продаж."""
    if date_from and date_to and date_from > date_to:
        raise HTTPException(
            status_code=400,
            detail="Дата начала периода (date_from) не может быть больше даты окончания (date_to).",
        )

    conn = get_connection()
    try:
        products, batches, sales = fetch_all(conn)
        try:
            fifo_report = calculate_fifo(
                products=products,
                batches=batches,
                sales=sales,
                date_from=date_from,
                date_to=date_to,
            )
        except InsufficientStockError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        sql_report = fetch_sql_report(
            conn,
            date_from=date_from.isoformat() if date_from else None,
            date_to=date_to.isoformat() if date_to else None,
        )
        return {
            **fifo_report,
            "products": products,
            "sql_report": sql_report,
        }
    finally:
        conn.close()


@app.post("/api/batches", status_code=201)
def create_batch(payload: BatchIn) -> dict[str, Any]:
    """Добавляет партию закупки с поддержкой идемпотентности по external_id."""
    conn = get_connection()
    try:
        if not product_exists(conn, payload.product_id):
            raise HTTPException(
                status_code=404,
                detail=f"Товар с id={payload.product_id} не найден.",
            )

        batch, duplicate = insert_batch(
            conn=conn,
            product_id=payload.product_id,
            purchase_date=payload.purchase_date.isoformat(),
            quantity=payload.quantity,
            unit_cost=payload.unit_cost,
            external_id=payload.external_id,
        )
        return {"batch": batch, "duplicate": duplicate}
    finally:
        conn.close()


@app.post("/api/sales", status_code=201)
def create_sale(payload: SaleIn) -> dict[str, Any]:
    """Добавляет продажу после проверки хронологического остатка FIFO."""
    conn = get_connection()
    try:
        if not product_exists(conn, payload.product_id):
            raise HTTPException(
                status_code=404,
                detail=f"Товар с id={payload.product_id} не найден.",
            )

        ext = (
            payload.external_id.strip()
            if payload.external_id and payload.external_id.strip()
            else None
        )
        if ext is not None:
            existing = conn.execute(
                """
                SELECT id, product_id, marketplace, sale_date, quantity, unit_price,
                       commission, logistics, advertising, external_id
                FROM sales WHERE external_id = ?
                """,
                (ext,),
            ).fetchone()
            if existing is not None:
                return {"sale": dict(existing), "duplicate": True}

        products, batches, sales = fetch_all(conn)
        next_id = max((int(s["id"]) for s in sales), default=0) + 1
        candidate = {
            "id": next_id,
            "product_id": payload.product_id,
            "marketplace": payload.marketplace,
            "sale_date": payload.sale_date.isoformat(),
            "quantity": payload.quantity,
            "unit_price": payload.unit_price,
            "commission": payload.commission,
            "logistics": payload.logistics,
            "advertising": payload.advertising,
            "external_id": ext,
        }
        try:
            calculate_fifo(products=products, batches=batches, sales=[*sales, candidate])
        except InsufficientStockError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        sale, duplicate = insert_sale(
            conn=conn,
            product_id=payload.product_id,
            marketplace=payload.marketplace,
            sale_date=payload.sale_date.isoformat(),
            quantity=payload.quantity,
            unit_price=payload.unit_price,
            commission=payload.commission,
            logistics=payload.logistics,
            advertising=payload.advertising,
            external_id=ext,
        )
        return {"sale": sale, "duplicate": duplicate}
    finally:
        conn.close()
