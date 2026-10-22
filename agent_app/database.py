import random
import sqlite3
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

SCHEMA = """orders(order_id INTEGER PRIMARY KEY, order_date TEXT YYYY-MM-DD,
shop TEXT in ['一食堂','二食堂','咖啡屋'], category TEXT in ['正餐','饮品','甜品'],
status TEXT in ['completed','cancelled','refunded'], total_cents INTEGER).
金额字段是分，营收统计仅包括 status='completed'；金额除以 100.0 后是元。
仅此一张表，无用户隐私字段。用户未指定日期时查询全部日期，不附加日期条件。"""


def seed_database(path: Path, seed: int = 20261014) -> dict:
    """Never overwrite an existing user database."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise FileExistsError(f"Database already exists: {path}")
    rng = random.Random(seed)
    rows = []
    for day in range(90):
        for slot in range(4):
            rows.append((len(rows) + 1, str(date(2026, 7, 1) + timedelta(days=day)),
                         rng.choice(["一食堂", "二食堂", "咖啡屋"]),
                         rng.choice(["正餐", "饮品", "甜品"]),
                         rng.choices(["completed", "cancelled", "refunded"], [8, 1, 1])[0],
                         rng.randrange(8, 51) * 100))
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("CREATE TABLE orders(order_id INTEGER PRIMARY KEY, order_date TEXT NOT NULL, shop TEXT NOT NULL, category TEXT NOT NULL, status TEXT NOT NULL, total_cents INTEGER NOT NULL)")
        conn.executemany("INSERT INTO orders VALUES (?,?,?,?,?,?)", rows)
    return {"orders": len(rows), "seed": seed, "synthetic": True}
