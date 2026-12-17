"""Чистая логика хронологического расчёта себестоимости и остатков по FIFO."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any


class InsufficientStockError(ValueError):
    """Исключение при попытке продать больше товара, чем доступно на дату продажи."""

    def __init__(
        self,
        product_id: int,
        sale_id: Any,
        requested: int,
        available: int,
        sale_date: str,
    ) -> None:
        self.product_id = product_id
        self.sale_id = sale_id
        self.requested = requested
        self.available = available
        self.sale_date = sale_date
        super().__init__(
            f"Недостаточно остатка по товару id={product_id} на дату {sale_date} "
            f"(продажа id={sale_id}): запрошено {requested} шт., доступно {available} шт."
        )


def _to_date_str(value: date | datetime | str | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _empty_metrics() -> dict[str, Any]:
    return {
        "revenue": 0.0,
        "cogs": 0.0,
        "commission": 0.0,
        "logistics": 0.0,
        "advertising": 0.0,
        "expenses": 0.0,
        "profit": 0.0,
        "margin_pct": 0.0,
        "units_sold": 0,
        "sales_count": 0,
    }


def _accumulate_metrics(target: dict[str, Any], sale_entry: dict[str, Any]) -> None:
    target["revenue"] = round(target["revenue"] + sale_entry["revenue"], 2)
    target["cogs"] = round(target["cogs"] + sale_entry["cogs"], 2)
    target["commission"] = round(target["commission"] + sale_entry["commission"], 2)
    target["logistics"] = round(target["logistics"] + sale_entry["logistics"], 2)
    target["advertising"] = round(target["advertising"] + sale_entry["advertising"], 2)
    target["expenses"] = round(target["expenses"] + sale_entry["expenses"], 2)
    target["profit"] = round(target["profit"] + sale_entry["profit"], 2)
    target["units_sold"] += sale_entry["quantity"]
    target["sales_count"] += 1
    target["margin_pct"] = (
        round((target["profit"] / target["revenue"]) * 100, 2)
        if target["revenue"] > 0
        else 0.0
    )


def calculate_fifo(
    products: list[dict[str, Any]],
    batches: list[dict[str, Any]],
    sales: list[dict[str, Any]],
    date_from: date | datetime | str | None = None,
    date_to: date | datetime | str | None = None,
) -> dict[str, Any]:
    """Рассчитывает FIFO-списание, финансовые показатели и остатки.

    Обработка партий и продаж всегда идёт хронологически с начала истории
    до `date_to` (включительно), чтобы гарантировать корректность пересчёта
    задним числом. В финансовый отчёт попадают продажи в окне `[date_from, date_to]`.
    """
    df = _to_date_str(date_from)
    dt = _to_date_str(date_to)

    product_map: dict[int, dict[str, Any]] = {
        int(p["id"]): {
            "product_id": int(p["id"]),
            "sku": p["sku"],
            "name": p["name"],
        }
        for p in products
    }

    # Подготавливаем очереди партий по каждому товару (только до date_to, если задан)
    batches_by_product: dict[int, list[dict[str, Any]]] = {
        pid: [] for pid in product_map
    }
    sorted_batches = sorted(
        batches,
        key=lambda b: (_to_date_str(b["purchase_date"]) or "", int(b["id"])),
    )
    for b in sorted_batches:
        p_date = _to_date_str(b["purchase_date"]) or ""
        if dt is not None and p_date > dt:
            continue
        pid = int(b["product_id"])
        batches_by_product.setdefault(pid, []).append(
            {
                "batch_id": int(b["id"]),
                "product_id": pid,
                "purchase_date": p_date,
                "initial_qty": int(b["quantity"]),
                "remaining_qty": int(b["quantity"]),
                "unit_cost": float(b["unit_cost"]),
            }
        )

    # Продажи сортируем хронологически с начала истории
    sorted_sales = sorted(
        sales,
        key=lambda s: (_to_date_str(s["sale_date"]) or "", int(s["id"])),
    )

    totals = _empty_metrics()
    by_marketplace: dict[str, dict[str, Any]] = {
        "ozon": {"marketplace": "ozon", **_empty_metrics()},
        "wildberries": {"marketplace": "wildberries", **_empty_metrics()},
    }
    by_product: dict[int, dict[str, Any]] = {
        pid: {
            "product_id": pid,
            "sku": info["sku"],
            "product_name": info["name"],
            **_empty_metrics(),
        }
        for pid, info in product_map.items()
    }
    sales_detail: list[dict[str, Any]] = []

    for s in sorted_sales:
        s_date = _to_date_str(s["sale_date"]) or ""
        if dt is not None and s_date > dt:
            continue

        pid = int(s["product_id"])
        qty_needed = int(s["quantity"])
        product_batches = batches_by_product.get(pid, [])

        eligible = [
            b
            for b in product_batches
            if b["purchase_date"] <= s_date and b["remaining_qty"] > 0
        ]
        available = sum(b["remaining_qty"] for b in eligible)
        if available < qty_needed:
            raise InsufficientStockError(
                product_id=pid,
                sale_id=s["id"],
                requested=qty_needed,
                available=available,
                sale_date=s_date,
            )

        allocations: list[dict[str, Any]] = []
        raw_cogs = 0.0
        left = qty_needed
        for batch in eligible:
            if left == 0:
                break
            take = min(left, batch["remaining_qty"])
            batch["remaining_qty"] -= take
            left -= take
            alloc_cost = round(take * batch["unit_cost"], 2)
            raw_cogs += take * batch["unit_cost"]
            allocations.append(
                {
                    "batch_id": batch["batch_id"],
                    "purchase_date": batch["purchase_date"],
                    "quantity": take,
                    "unit_cost": round(batch["unit_cost"], 2),
                    "cost": alloc_cost,
                }
            )

        # Включаем в отчётность только продажи внутри [date_from, date_to]
        in_period = (df is None or s_date >= df) and (dt is None or s_date <= dt)
        if not in_period:
            continue

        unit_price = float(s["unit_price"])
        revenue = round(qty_needed * unit_price, 2)
        cogs = round(raw_cogs, 2)
        commission = round(float(s.get("commission", 0.0)), 2)
        logistics = round(float(s.get("logistics", 0.0)), 2)
        advertising = round(float(s.get("advertising", 0.0)), 2)
        expenses = round(commission + logistics + advertising, 2)
        profit = round(revenue - cogs - expenses, 2)
        margin_pct = round((profit / revenue) * 100, 2) if revenue > 0 else 0.0

        p_info = product_map.get(pid, {"sku": f"SKU-{pid}", "name": f"Товар {pid}"})
        marketplace = str(s["marketplace"])

        sale_entry = {
            "sale_id": int(s["id"]),
            "product_id": pid,
            "sku": p_info["sku"],
            "product_name": p_info["name"],
            "marketplace": marketplace,
            "sale_date": s_date,
            "quantity": qty_needed,
            "unit_price": round(unit_price, 2),
            "revenue": revenue,
            "cogs": cogs,
            "commission": commission,
            "logistics": logistics,
            "advertising": advertising,
            "expenses": expenses,
            "profit": profit,
            "margin_pct": margin_pct,
            "allocations": allocations,
        }
        sales_detail.append(sale_entry)

        _accumulate_metrics(totals, sale_entry)
        if marketplace not in by_marketplace:
            by_marketplace[marketplace] = {
                "marketplace": marketplace,
                **_empty_metrics(),
            }
        _accumulate_metrics(by_marketplace[marketplace], sale_entry)

        if pid not in by_product:
            by_product[pid] = {
                "product_id": pid,
                "sku": p_info["sku"],
                "product_name": p_info["name"],
                **_empty_metrics(),
            }
        _accumulate_metrics(by_product[pid], sale_entry)

    # Формируем остатки по партиям и товарам на дату date_to
    stock_by_batch: list[dict[str, Any]] = []
    stock_by_product: dict[int, dict[str, Any]] = {
        pid: {
            "product_id": pid,
            "sku": info["sku"],
            "product_name": info["name"],
            "remaining_qty": 0,
            "remaining_value": 0.0,
        }
        for pid, info in product_map.items()
    }
    stock_value_total = 0.0

    for pid, batch_list in sorted(batches_by_product.items()):
        p_info = product_map.get(pid, {"sku": f"SKU-{pid}", "name": f"Товар {pid}"})
        if pid not in stock_by_product:
            stock_by_product[pid] = {
                "product_id": pid,
                "sku": p_info["sku"],
                "product_name": p_info["name"],
                "remaining_qty": 0,
                "remaining_value": 0.0,
            }
        for b in batch_list:
            rem_value = round(b["remaining_qty"] * b["unit_cost"], 2)
            stock_by_batch.append(
                {
                    "batch_id": b["batch_id"],
                    "product_id": pid,
                    "sku": p_info["sku"],
                    "product_name": p_info["name"],
                    "purchase_date": b["purchase_date"],
                    "initial_qty": b["initial_qty"],
                    "remaining_qty": b["remaining_qty"],
                    "unit_cost": round(b["unit_cost"], 2),
                    "remaining_value": rem_value,
                }
            )
            stock_by_product[pid]["remaining_qty"] += b["remaining_qty"]
            stock_by_product[pid]["remaining_value"] = round(
                stock_by_product[pid]["remaining_value"] + rem_value, 2
            )
            stock_value_total = round(stock_value_total + rem_value, 2)

    stock_by_batch.sort(key=lambda item: (item["purchase_date"], item["batch_id"]))

    return {
        "period": {"date_from": df, "date_to": dt},
        "totals": totals,
        "by_marketplace": list(by_marketplace.values()),
        "by_product": list(by_product.values()),
        "stock": {
            "total_qty": sum(p["remaining_qty"] for p in stock_by_product.values()),
            "total_value": stock_value_total,
            "by_product": list(stock_by_product.values()),
            "by_batch": stock_by_batch,
        },
        "sales_detail": sales_detail,
    }
