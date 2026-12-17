"""Автотесты для чистой логики расчёта FIFO."""

import pytest

from fifo import InsufficientStockError, calculate_fifo


@pytest.fixture
def sample_products():
    return [
        {"id": 1, "sku": "SKU-A", "name": "Товар А"},
    ]


def test_sale_spans_multiple_batches_and_margin(sample_products):
    """Одна продажа списывается из нескольких партий по FIFO с точным расчётом маржи."""
    batches = [
        {"id": 1, "product_id": 1, "purchase_date": "2026-01-01", "quantity": 10, "unit_cost": 100.0},
        {"id": 2, "product_id": 1, "purchase_date": "2026-01-10", "quantity": 10, "unit_cost": 150.0},
    ]
    sales = [
        {
            "id": 1,
            "product_id": 1,
            "marketplace": "ozon",
            "sale_date": "2026-01-15",
            "quantity": 15,
            "unit_price": 300.0,
            "commission": 200.0,
            "logistics": 100.0,
            "advertising": 50.0,
        }
    ]

    report = calculate_fifo(sample_products, batches, sales)

    assert report["totals"]["revenue"] == 4500.0
    assert report["totals"]["cogs"] == 1750.0  # 10 * 100 + 5 * 150
    assert report["totals"]["expenses"] == 350.0
    assert report["totals"]["profit"] == 2400.0  # 4500 - 1750 - 350
    assert report["totals"]["margin_pct"] == 53.33  # round(2400 / 4500 * 100, 2)

    allocations = report["sales_detail"][0]["allocations"]
    assert len(allocations) == 2
    assert allocations[0] == {
        "batch_id": 1,
        "purchase_date": "2026-01-01",
        "quantity": 10,
        "unit_cost": 100.0,
        "cost": 1000.0,
    }
    assert allocations[1] == {
        "batch_id": 2,
        "purchase_date": "2026-01-10",
        "quantity": 5,
        "unit_cost": 150.0,
        "cost": 750.0,
    }

    assert report["stock"]["total_qty"] == 5
    assert report["stock"]["total_value"] == 750.0


def test_oversell_raises(sample_products):
    """Попытка продать больше доступного остатка (или до даты прихода партии) вызывает ошибку."""
    batches = [
        {"id": 1, "product_id": 1, "purchase_date": "2026-02-01", "quantity": 5, "unit_cost": 200.0},
    ]
    oversell = [
        {
            "id": 1,
            "product_id": 1,
            "marketplace": "wildberries",
            "sale_date": "2026-02-05",
            "quantity": 6,
            "unit_price": 500.0,
            "commission": 0.0,
            "logistics": 0.0,
            "advertising": 0.0,
        }
    ]
    with pytest.raises(InsufficientStockError) as exc_info:
        calculate_fifo(sample_products, batches, oversell)
    assert exc_info.value.requested == 6
    assert exc_info.value.available == 5

    # Продажа до даты закупки партии также недопустима
    early_sale = [
        {
            "id": 2,
            "product_id": 1,
            "marketplace": "ozon",
            "sale_date": "2026-01-25",
            "quantity": 2,
            "unit_price": 500.0,
            "commission": 0.0,
            "logistics": 0.0,
            "advertising": 0.0,
        }
    ]
    with pytest.raises(InsufficientStockError) as exc_early:
        calculate_fifo(sample_products, batches, early_sale)
    assert exc_early.value.available == 0


def test_recalc_after_new_batch_and_sale(sample_products):
    """Добавление новой партии (в т.ч. задним числом) и продажи корректно пересчитывает остатки."""
    batches = [
        {"id": 1, "product_id": 1, "purchase_date": "2026-01-10", "quantity": 10, "unit_cost": 500.0},
    ]
    sales = [
        {
            "id": 1,
            "product_id": 1,
            "marketplace": "ozon",
            "sale_date": "2026-01-15",
            "quantity": 6,
            "unit_price": 900.0,
            "commission": 100.0,
            "logistics": 50.0,
            "advertising": 0.0,
        }
    ]

    initial = calculate_fifo(sample_products, batches, sales)
    assert initial["stock"]["total_qty"] == 4
    assert initial["stock"]["total_value"] == 2000.0
    assert initial["totals"]["cogs"] == 3000.0

    # Добавляем более раннюю партию задним числом (5 шт. по 400 ₽ от 2026-01-05)
    # и ещё одну продажу на 5 шт. от 2026-01-20
    batches.append(
        {"id": 2, "product_id": 1, "purchase_date": "2026-01-05", "quantity": 5, "unit_cost": 400.0}
    )
    sales.append(
        {
            "id": 2,
            "product_id": 1,
            "marketplace": "wildberries",
            "sale_date": "2026-01-20",
            "quantity": 5,
            "unit_price": 950.0,
            "commission": 120.0,
            "logistics": 60.0,
            "advertising": 20.0,
        }
    )

    updated = calculate_fifo(sample_products, batches, sales)

    # Первая продажа (6 шт.) теперь берёт 5 шт. из партии #2 (400 ₽) и 1 шт. из партии #1 (500 ₽)
    first_sale = updated["sales_detail"][0]
    assert first_sale["cogs"] == 2500.0
    assert [a["batch_id"] for a in first_sale["allocations"]] == [2, 1]

    # Вторая продажа (5 шт.) берёт 5 шт. из партии #1 (500 ₽) -> остаётся 4 шт. из партии #1
    second_sale = updated["sales_detail"][1]
    assert second_sale["cogs"] == 2500.0

    assert updated["stock"]["total_qty"] == 4
    assert updated["stock"]["total_value"] == 2000.0
    assert updated["totals"]["units_sold"] == 11
