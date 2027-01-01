import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi.testclient import TestClient

from app import ApiGuard, create_app

TOKEN = "test-only-token"
HEADERS = {"Authorization": "Bearer " + TOKEN}
SAMPLE = dict(order_id="RJ-101", status="paid", subtotal_paise=50000, delivery_paise=0)


class OrderTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = str(Path(folder.name) / "test.sqlite3")
        self.client = TestClient(create_app(self.db, access_token=TOKEN), headers=HEADERS)
        self.addCleanup(self.client.close)

    def send(self, **changes):
        return self.client.post("/webhook/orders", json={**SAMPLE, **changes})

    def test_threshold_and_fees(self):
        cases = [
            ("paid", 49999, 4000, "correct_fee", 0),
            ("paid", 49999, 0, "undercharged", -4000),
            ("paid", 50000, 0, "correct_fee", 0),
            ("paid", 50001, 4000, "overcharged", 4000),
            ("cancelled", 200, 0, "correct_fee", 0),
            ("cancelled", 200, 1, "overcharged", 1),
        ]
        for i, (status, cost, fee, reason, delta) in enumerate(cases):
            with self.subTest(reason=reason, cost=cost):
                r = self.send(order_id=str(i), status=status, subtotal_paise=cost,
                              delivery_paise=fee).json()
                self.assertEqual(r["reason"], reason)
                self.assertEqual(r["decision"], "review" if delta else "verified")
                self.assertEqual(r["difference_paise"], delta)
                self.assertEqual(r["expected_paise"], fee - delta)

    def test_invalid_payloads(self):
        for change in [dict(order_id=" "), dict(status="unknown"), dict(subtotal_paise=-1),
                       dict(delivery_paise=True), dict(delivery_paise=1.5),
                       dict(subtotal_paise="50000"), dict(unexpected=1)]:
            self.assertEqual(self.send(**change).status_code, 422)
        for body in [{}, [], None]:
            self.assertEqual(self.client.post("/webhook/orders", json=body).status_code, 422)
        self.assertFalse(self.send().json()["duplicate"])

    def test_conflict_preserves_original_across_restarts(self):
        first = self.send().json()
        self.assertEqual(self.send(delivery_paise=50).status_code, 409)
        with TestClient(create_app(self.db, access_token=TOKEN), headers=HEADERS) as restarted:
            retry = restarted.post("/webhook/orders", json=SAMPLE).json()
        self.assertEqual(retry, {**first, "duplicate": True})

    def test_security(self):
        with TestClient(create_app(self.db, access_token=TOKEN)) as anonymous:
            self.assertEqual(anonymous.post("/webhook/orders", json=SAMPLE).status_code, 401)
        with TestClient(create_app(self.db, access_token="")) as unconfigured:
            self.assertEqual(unconfigured.post("/webhook/orders", json=SAMPLE).status_code, 503)
        self.assertEqual(self.client.post("/webhook/orders", json=SAMPLE, headers={"Origin": "https://untrusted.example"}).status_code, 403)
        self.assertEqual(self.client.post("/webhook/orders", content="x" * 17000, headers={"Content-Type": "application/json"}).status_code, 413)
        self.assertEqual(self.client.post("/webhook/orders", content="x", headers={"Content-Type": "text/plain"}).status_code, 415)
        self.assertEqual(self.send(order_id="<invalid>").status_code, 422)
        guard = ApiGuard(None, "/sample", limit=2)
        self.assertTrue(guard.allow("127.0.0.1"))
        self.assertTrue(guard.allow("127.0.0.1"))
        self.assertFalse(guard.allow("127.0.0.1"))

    def test_concurrent_retries(self):
        with ThreadPoolExecutor(6) as pool:
            results = list(pool.map(lambda _: self.send().json(), range(12)))
        self.assertEqual(sum(r["duplicate"] for r in results), 11)
        db = sqlite3.connect(self.db)
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM orders").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
