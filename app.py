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



# Security boundary for API requests; no paid dependency or browser-stored secret.
import hmac
import time
from collections import OrderedDict, deque
from threading import Lock
from starlette.responses import JSONResponse


class ApiGuard:
    """Single-process API throttling and bounded JSON requests.

    Use a shared limiter at the reverse proxy for multiple workers/instances.
    No account sessions are used; Bearer credentials are never sent in cookies.
    """
    def __init__(self, app, path, token=None, private=False, limit=60):
        self.app, self.path, self.token, self.private = app, path, token, private
        self.limit = limit
        self.clients = OrderedDict()
        self.total = deque()
        self.lock = Lock()

    def allow(self, peer):
        now = time.monotonic()
        with self.lock:
            while self.total and self.total[0] <= now - 60:
                self.total.popleft()
            if len(self.total) >= 240:
                return False
            events = self.clients.get(peer)
            if events is None:
                if len(self.clients) >= 2048:
                    # Do not evict live counters to admit arbitrary new addresses.
                    oldest, old_events = next(iter(self.clients.items()))
                    if old_events and old_events[-1] > now - 60:
                        return False
                    self.clients.pop(oldest)
                events = self.clients[peer] = deque()
            self.clients.move_to_end(peer)
            while events and events[0] <= now - 60:
                events.popleft()
            if len(events) >= self.limit:
                return False
            events.append(now)
            self.total.append(now)
            return True

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        async def secure_send(message):
            if message['type'] == 'http.response.start':
                headers = list(message.get('headers', []))
                headers.append((b'x-content-type-options', b'nosniff'))
                headers.append((b'referrer-policy', b'no-referrer'))
                if scope.get('path') == self.path:
                    headers.append((b'cache-control', b'no-store'))
                message = {**message, 'headers': headers}
            await send(message)
        if scope.get('method') != 'POST' or scope.get('path') != self.path:
            return await self.app(scope, receive, secure_send)
        async def reject(status, detail, headers=None):
            await JSONResponse({'detail': detail}, status_code=status,
                               headers=headers or {})(scope, receive, secure_send)
        peer = (scope.get('client') or ('unknown', 0))[0]
        # Do not trust client-supplied X-Forwarded-For as an identity.
        if not self.allow(peer):
            return await reject(429, 'Too many requests', {'Retry-After': '60'})
        headers = {k.lower(): v for k, v in scope.get('headers', [])}
        origin = headers.get(b'origin')
        host = headers.get(b'host', b'')
        scheme = scope.get('scheme', 'http').encode('ascii')
        if headers.get(b'sec-fetch-site') == b'cross-site' or (origin and origin != scheme + b'://' + host):
            return await reject(403, 'Cross-origin request rejected')
        if self.token:
            supplied = headers.get(b'authorization', b'')
            expected = b'Bearer ' + self.token.encode('utf-8')
            if not hmac.compare_digest(supplied, expected):
                return await reject(401, 'Authentication required', {'WWW-Authenticate': 'Bearer'})
        elif self.private:
            return await reject(503, 'Configure API_ACCESS_TOKEN before enabling the order webhook')
        raw_length = headers.get(b'content-length')
        if raw_length is not None:
            try:
                declared = int(raw_length)
                if declared < 0:
                    raise ValueError
            except ValueError:
                return await reject(400, 'Invalid content length')
            if declared > 16384:
                return await reject(413, 'Request too large')
        chunks = bytearray()
        while True:
            message = await receive()
            if message['type'] == 'http.disconnect':
                return
            chunks.extend(message.get('body', b''))
            if len(chunks) > 16384:
                return await reject(413, 'Request too large')
            if not message.get('more_body', False):
                break
        if chunks and headers.get(b'content-type', b'').split(b';', 1)[0].strip().lower() != b'application/json':
            return await reject(415, 'Use application/json')
        delivered = False
        async def replay():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {'type': 'http.request', 'body': bytes(chunks), 'more_body': False}
            return await receive()
        return await self.app(scope, replay, secure_send)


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


def create_app(database: str, *, access_token: str | None = None) -> FastAPI:
    app = FastAPI(title="Order verification", version="1.1.0")
    app.add_middleware(ApiGuard, path="/webhook/orders", token=access_token if access_token is not None else os.getenv("API_ACCESS_TOKEN"), private=True)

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
