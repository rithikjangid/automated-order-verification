"""Local order verification webhook. All amounts are integer paise."""
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field


class Order(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    order_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")
    status: Literal["paid", "cancelled"]
    subtotal_paise: int = Field(ge=0, le=100_000_000)
    delivery_paise: int = Field(ge=0, le=100_000_000)


def verify(order: Order) -> dict:
    free = order.status == "cancelled" or order.subtotal_paise >= 50_000
    expected = 0 if free else 4_000
    difference = order.delivery_paise - expected
    reason = "correct_fee"
    if difference > 0:
        reason = "overcharged"
    elif difference < 0:
        reason = "undercharged"
    return {
        "order_id": order.order_id,
        "decision": "review" if difference else "verified",
        "reason": reason,
        "expected_paise": expected,
        "difference_paise": difference,
    }


def create_app(database: str) -> FastAPI:
    app = FastAPI(title="Order verification", version="1.0.0")

    @app.get("/", include_in_schema=False)
    def home():
        return FileResponse(Path(__file__).with_name("index.html"))

    @app.post("/webhook/orders")
    def receive(order: Order):
        """Save the first result. Exact retries replay it. Changed details need review."""
        payload = json.dumps(order.model_dump(), sort_keys=True)
        result = verify(order)
        with closing(sqlite3.connect(database, timeout=10)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS orders (
                order_id TEXT PRIMARY KEY, payload TEXT NOT NULL,
                result TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )""")
            # Let SQLite arbitrate simultaneous deliveries of the same ID.
            inserted = db.execute(
                """INSERT INTO orders(order_id,payload,result) VALUES (?,?,?)
                   ON CONFLICT(order_id) DO NOTHING""",
                (order.order_id, payload, json.dumps(result)),
            ).rowcount
            if inserted:
                return {**result, "duplicate": False}
            original, stored = db.execute(
                "SELECT payload,result FROM orders WHERE order_id=?", (order.order_id,)
            ).fetchone()
            if original != payload:
                raise HTTPException(409, "Order ID already exists with different details. Original kept.")
            return {**json.loads(stored), "duplicate": True}

    return app


app = create_app(os.environ.get("ORDER_DB", "orders.sqlite3"))

# Standalone web assets
@app.get("/project.css", include_in_schema=False)
def styles():
    return FileResponse(Path(__file__).with_name("project.css"))


@app.get("/project.js", include_in_schema=False)
def script():
    return FileResponse(Path(__file__).with_name("project.js"))


@app.get("/order-workflow.json", include_in_schema=False)
def workflow_download():
    return FileResponse(Path(__file__).with_name("order-workflow.json"))
