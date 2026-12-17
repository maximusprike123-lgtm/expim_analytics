"""Инициализация SQLite, сидирование тестовых данных и SQL-отчётность."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Any

DEFAULT_DB_PATH = Path(__file__).parent / "expim.db"

REPORT_SQL = """
SELECT
    p.id AS product_id,
    p.sku AS sku,
    p.name AS product_name,
    s.marketplace AS marketplace,
    COUNT(s.id) AS sales_count,
    COALESCE(SUM(s.quantity), 0) AS units_sold,
    ROUND(COALESCE(SUM(s.quantity * s.unit_price), 0), 2) AS revenue,
    ROUND(COALESCE(SUM(s.commission), 0), 2) AS commission,
    ROUND(COALESCE(SUM(s.logistics), 0), 2) AS logistics,
    ROUND(COALESCE(SUM(s.advertising), 0), 2) AS advertising,
    ROUND(COALESCE(SUM(s.commission + s.logistics + s.advertising), 0), 2) AS expenses
FROM sales s
JOIN products p ON p.id = s.product_id
WHERE s.sale_date BETWEEN :date_from AND :date_to
GROUP BY p.id, p.sku, p.name, s.marketplace
ORDER BY p.id, s.marketplace
""".strip()


def get_db_path() -> Path:
    """Возвращает путь к файлу SQLite (учитывает переменную окружения EXPIM_DB)."""
    env_path = os.environ.get("EXPIM_DB")
    return Path(env_path) if env_path else DEFAULT_DB_PATH


def get_connection(path: Path | str | None = None) -> sqlite3.Connection:
    """Открывает соединение SQLite с включёнными внешними ключами и Row-фабрикой."""
    db_path = Path(path) if path is not None else get_db_path()
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(conn: sqlite3.Connection, seed: bool = True) -> None:
    """Создаёт таблицы и индексы, а также заполняет тестовыми данными при пустой БД."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sku TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS batches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id INTEGER NOT NULL REFERENCES products(id),
            purchase_date TEXT NOT NULL,
            quantity INTEGER NOT NULL CHECK(quantity > 0),
            unit_cost REAL NOT NULL CHECK(unit_cost >= 0),
            external_id TEXT UNIQUE,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS sales (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id INTEGER NOT NULL REFERENCES products(id),
            marketplace TEXT NOT NULL CHECK(marketplace IN ('ozon', 'wildberries')),
            sale_date TEXT NOT NULL,
            quantity INTEGER NOT NULL CHECK(quantity > 0),
            unit_price REAL NOT NULL CHECK(unit_price >= 0),
            commission REAL NOT NULL DEFAULT 0 CHECK(commission >= 0),
            logistics REAL NOT NULL DEFAULT 0 CHECK(logistics >= 0),
            advertising REAL NOT NULL DEFAULT 0 CHECK(advertising >= 0),
            external_id TEXT UNIQUE,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE INDEX IF NOT EXISTS idx_batches_product_date
            ON batches(product_id, purchase_date);
        CREATE INDEX IF NOT EXISTS idx_sales_product_date
            ON sales(product_id, sale_date);
        CREATE INDEX IF NOT EXISTS idx_sales_date
            ON sales(sale_date);
        """
    )

    if not seed:
        conn.commit()
        return

    count = conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]
    if count == 0:
        _seed_data(conn)
    conn.commit()


def _seed_data(conn: sqlite3.Connection) -> None:
    """Заполняет БД демонстрационными товарами, партиями и продажами на Ozon и WB."""
    conn.execute(
        "INSERT INTO products (sku, name) VALUES (?, ?)",
        ("SKU-A", "Товар А"),
    )
    product_a_id = conn.execute(
        "SELECT id FROM products WHERE sku = ?", ("SKU-A",)
    ).fetchone()["id"]

    conn.execute(
        "INSERT INTO products (sku, name) VALUES (?, ?)",
        ("SKU-B", "Товар Б"),
    )
    product_b_id = conn.execute(
        "SELECT id FROM products WHERE sku = ?", ("SKU-B",)
    ).fetchone()["id"]

    batches = [
        (product_a_id, "2026-01-05", 10, 500.0, "seed-batch-a-1"),
        (product_a_id, "2026-02-01", 10, 600.0, "seed-batch-a-2"),
        (product_a_id, "2026-03-01", 5, 650.0, "seed-batch-a-3"),
        (product_b_id, "2026-01-10", 20, 300.0, "seed-batch-b-1"),
        (product_b_id, "2026-02-15", 15, 350.0, "seed-batch-b-2"),
    ]
    conn.executemany(
        """
        INSERT INTO batches (product_id, purchase_date, quantity, unit_cost, external_id)
        VALUES (?, ?, ?, ?, ?)
        """,
        batches,
    )

    sales = [
        (product_a_id, "ozon", "2026-01-15", 4, 1100.0, 660.0, 280.0, 150.0, "seed-sale-1"),
        (product_b_id, "wildberries", "2026-01-20", 8, 650.0, 780.0, 400.0, 200.0, "seed-sale-2"),
        # Эта продажа (12 шт.) списывает остаток 6 шт. из партии 1 и 6 шт. из партии 2
        (product_a_id, "wildberries", "2026-02-10", 12, 1150.0, 2070.0, 720.0, 450.0, "seed-sale-3"),
        # Эта продажа (15 шт.) списывает остаток 12 шт. из партии 4 и 3 шт. из партии 5
        (product_b_id, "ozon", "2026-02-20", 15, 680.0, 1530.0, 750.0, 350.0, "seed-sale-4"),
        (product_a_id, "ozon", "2026-02-22", 3, 1200.0, 540.0, 210.0, 120.0, "seed-sale-5"),
        # Эта продажа (4 шт.) списывает остаток 1 шт. из партии 2 и 3 шт. из партии 3
        (product_a_id, "wildberries", "2026-03-08", 4, 1250.0, 750.0, 260.0, 180.0, "seed-sale-6"),
        (product_b_id, "ozon", "2026-03-12", 7, 700.0, 735.0, 385.0, 210.0, "seed-sale-7"),
    ]
    conn.executemany(
        """
        INSERT INTO sales (
            product_id, marketplace, sale_date, quantity, unit_price,
            commission, logistics, advertising, external_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        sales,
    )


def fetch_all(
    conn: sqlite3.Connection,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Читает все товары, партии и продажи для расчёта FIFO."""
    products = [
        dict(row)
        for row in conn.execute("SELECT id, sku, name FROM products ORDER BY id").fetchall()
    ]
    batches = [
        dict(row)
        for row in conn.execute(
            """
            SELECT id, product_id, purchase_date, quantity, unit_cost, external_id
            FROM batches
            ORDER BY purchase_date, id
            """
        ).fetchall()
    ]
    sales = [
        dict(row)
        for row in conn.execute(
            """
            SELECT id, product_id, marketplace, sale_date, quantity, unit_price,
                   commission, logistics, advertising, external_id
            FROM sales
            ORDER BY sale_date, id
            """
        ).fetchall()
    ]
    return products, batches, sales


def fetch_sql_report(
    conn: sqlite3.Connection,
    date_from: str | None = None,
    date_to: str | None = None,
) -> list[dict[str, Any]]:
    """Выполняет REPORT_SQL за заданный период."""
    params = {
        "date_from": date_from or "0000-01-01",
        "date_to": date_to or "9999-12-31",
    }
    rows = conn.execute(REPORT_SQL, params).fetchall()
    return [dict(row) for row in rows]


def product_exists(conn: sqlite3.Connection, product_id: int) -> bool:
    """Проверяет существование товара по ID."""
    row = conn.execute("SELECT 1 FROM products WHERE id = ?", (product_id,)).fetchone()
    return row is not None


def insert_batch(
    conn: sqlite3.Connection,
    product_id: int,
    purchase_date: str,
    quantity: int,
    unit_cost: float,
    external_id: str | None = None,
) -> tuple[dict[str, Any], bool]:
    """Идемпотентно добавляет партию закупки; возвращает (запись, duplicate)."""
    ext = external_id.strip() if external_id and external_id.strip() else None
    cur = conn.execute(
        """
        INSERT INTO batches (product_id, purchase_date, quantity, unit_cost, external_id)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(external_id) DO NOTHING
        """,
        (product_id, purchase_date, quantity, unit_cost, ext),
    )
    if cur.rowcount == 0 and ext is not None:
        existing = conn.execute(
            """
            SELECT id, product_id, purchase_date, quantity, unit_cost, external_id
            FROM batches WHERE external_id = ?
            """,
            (ext,),
        ).fetchone()
        return dict(existing), True

    created = conn.execute(
        """
        SELECT id, product_id, purchase_date, quantity, unit_cost, external_id
        FROM batches WHERE id = ?
        """,
        (cur.lastrowid,),
    ).fetchone()
    conn.commit()
    return dict(created), False


def insert_sale(
    conn: sqlite3.Connection,
    product_id: int,
    marketplace: str,
    sale_date: str,
    quantity: int,
    unit_price: float,
    commission: float = 0.0,
    logistics: float = 0.0,
    advertising: float = 0.0,
    external_id: str | None = None,
) -> tuple[dict[str, Any], bool]:
    """Идемпотентно добавляет продажу; возвращает (запись, duplicate)."""
    ext = external_id.strip() if external_id and external_id.strip() else None
    cur = conn.execute(
        """
        INSERT INTO sales (
            product_id, marketplace, sale_date, quantity, unit_price,
            commission, logistics, advertising, external_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(external_id) DO NOTHING
        """,
        (
            product_id,
            marketplace,
            sale_date,
            quantity,
            unit_price,
            commission,
            logistics,
            advertising,
            ext,
        ),
    )
    if cur.rowcount == 0 and ext is not None:
        existing = conn.execute(
            """
            SELECT id, product_id, marketplace, sale_date, quantity, unit_price,
                   commission, logistics, advertising, external_id
            FROM sales WHERE external_id = ?
            """,
            (ext,),
        ).fetchone()
        return dict(existing), True

    created = conn.execute(
        """
        SELECT id, product_id, marketplace, sale_date, quantity, unit_price,
               commission, logistics, advertising, external_id
        FROM sales WHERE id = ?
        """,
        (cur.lastrowid,),
    ).fetchone()
    conn.commit()
    return dict(created), False
