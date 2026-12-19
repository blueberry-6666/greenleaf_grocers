"""Unit tests (unittest). Uses a temporary SQLite file, never the real database."""
import io
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import alerts, models, reports, seed_data
from app import create_app
from database import connect, init_db, migrate
from utils import ValidationError, validate_product


class Base(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db"); os.close(fd)
        init_db(self.path)
        self.db = connect(self.path)
        self.admin = models.create_user(self.db, "admin", "admin123", "admin")
        self.cashier = models.create_user(self.db, "cash", "cash1234", "cashier")
        today = date.today()
        self.milk = models.add_product(self.db, validate_product(
            {"name": "Milk", "category": "Dairy", "unit_price": "50", "stock_qty": "10", "reorder_level": "3",
             "expiry_date": (today + timedelta(days=5)).isoformat()}))
        self.rice = models.add_product(self.db, validate_product(
            {"name": "Rice", "category": "Staples", "unit_price": "100", "stock_qty": "5"}))
        self.old = models.add_product(self.db, validate_product(
            {"name": "Old Curd", "category": "Dairy", "unit_price": "30", "stock_qty": "4",
             "expiry_date": (today - timedelta(days=2)).isoformat()}))
        self.app = create_app({"TESTING": True, "DATABASE": self.path, "CSRF_ENABLED": False})
        self.client = self.app.test_client()

    def tearDown(self):
        self.db.close(); os.remove(self.path)

    def login(self, u, p):
        return self.client.post("/login", data={"username": u, "password": p})

    def stock(self, pid):
        return models.get_product(self.db, pid)["stock_qty"]


class TestLogin(Base):
    def test_password_is_hashed(self):
        h = models.get_user_by_name(self.db, "admin")["password_hash"]
        self.assertNotIn("admin123", h)

    def test_login_success_and_failure(self):
        self.assertEqual(self.login("admin", "admin123").status_code, 302)
        self.client.get("/logout")
        r = self.login("admin", "wrong")
        self.assertIn(b"Invalid username or password", r.data)

    def test_cashier_cannot_open_admin_pages(self):
        self.login("cash", "cash1234")
        for url in ("/products", "/reports"):
            self.assertEqual(self.client.get(url).status_code, 302)
        self.assertEqual(self.client.get("/billing").status_code, 200)

    def test_admin_can_open_admin_pages(self):
        self.login("admin", "admin123")
        for url in ("/", "/products", "/reports", "/billing"):
            self.assertEqual(self.client.get(url).status_code, 200, url)


class TestBilling(Base):
    def test_stock_deducted_after_bill(self):
        models.create_bill(self.db, self.admin, [(self.milk, 3), (self.rice, 2)])
        self.assertEqual(self.stock(self.milk), 7)
        self.assertEqual(self.stock(self.rice), 3)

    def test_total_and_discount(self):
        sid = models.create_bill(self.db, self.admin, [(self.milk, 2), (self.rice, 1)], discount="10")
        s, items = models.get_sale(self.db, sid)
        self.assertEqual((s["subtotal"], s["discount"], s["total_amount"]), (200.0, 20.0, 180.0))
        self.assertEqual(len(items), 1 + 1)

    def test_duplicate_lines_are_merged(self):
        sid = models.create_bill(self.db, self.admin, [(self.milk, 1), (self.milk, 2)])
        _, items = models.get_sale(self.db, sid)
        self.assertEqual([i["quantity"] for i in items], [3])

    def test_negative_or_zero_quantity_rejected(self):
        for q in ("-1", "0", "abc"):
            with self.assertRaises(ValidationError):
                models.create_bill(self.db, self.admin, [(self.milk, q)])
        self.assertEqual(self.stock(self.milk), 10)

    def test_oversell_rejected_and_stock_unchanged(self):
        with self.assertRaises(ValidationError):
            models.create_bill(self.db, self.admin, [(self.rice, 1), (self.milk, 11)])
        self.assertEqual((self.stock(self.milk), self.stock(self.rice)), (10, 5))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM sales").fetchone()[0], 0)

    def test_expired_product_cannot_be_sold(self):
        with self.assertRaises(ValidationError):
            models.create_bill(self.db, self.admin, [(self.old, 1)])

    def test_bad_discount_and_empty_bill_rejected(self):
        with self.assertRaises(ValidationError):
            models.create_bill(self.db, self.admin, [(self.milk, 1)], discount="150")
        with self.assertRaises(ValidationError):
            models.create_bill(self.db, self.admin, [])

    def test_billing_route_shows_friendly_error(self):
        self.login("cash", "cash1234")
        r = self.client.post("/billing", data={"product_id": [self.rice], "quantity": ["99"]})
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"in stock", r.data)


class TestProductsAndCSV(Base):
    def test_invalid_inputs_rejected(self):
        good = {"name": "X", "category": "Y", "unit_price": "5", "stock_qty": "1"}
        for bad in ({"stock_qty": "-4"}, {"unit_price": "-1"}, {"expiry_date": "2025-13-45"}, {"name": " "}):
            with self.assertRaises(ValidationError):
                validate_product({**good, **bad})

    def test_search_and_filter(self):
        self.assertEqual([p["name"] for p in models.search_products(self.db, "mil")], ["Milk"])
        self.assertEqual(len(models.search_products(self.db, "", "Dairy")), 2)

    def test_delete_product_with_sales_is_blocked(self):
        models.create_bill(self.db, self.admin, [(self.milk, 1)])
        self.login("admin", "admin123")
        r = self.client.post(f"/products/{self.milk}/delete", follow_redirects=True)
        self.assertIn(b"cannot be deleted", r.data)

    def test_csv_import_reports_bad_rows(self):
        text = ("name,category,unit_price,stock_qty\nTea,Beverages,120,10\nBad,Beverages,-5,3\n"
                "Juice,Beverages,60,abc\nCoffee,Beverages,200,4\n")
        added, errors = models.import_products_csv(self.db, text)
        self.assertEqual(added, 2)
        self.assertEqual(len(errors), 2)
        with self.assertRaises(ValidationError):
            models.import_products_csv(self.db, "foo,bar\n1,2\n")

    def test_unknown_page_does_not_crash(self):
        self.assertEqual(self.client.get("/nope").status_code, 404)


class TestReports(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fd, cls.path = tempfile.mkstemp(suffix=".db"); os.close(fd)
        seed_data.seed(cls.path)
        cls.db = connect(cls.path)
        cls.start, cls.end = (date.today() - timedelta(days=119)).isoformat(), date.today().isoformat()

    @classmethod
    def tearDownClass(cls):
        cls.db.close(); os.remove(cls.path)

    def test_seed_size(self):
        self.assertGreaterEqual(self.db.execute("SELECT COUNT(*) FROM products").fetchone()[0], 50)
        self.assertGreaterEqual(self.db.execute("SELECT COUNT(*) FROM sales").fetchone()[0], 500)

    def test_kpis_match_raw_sql(self):
        k = reports.kpis(self.db, self.start, self.end)
        raw = self.db.execute("SELECT SUM(total_amount), COUNT(*) FROM sales").fetchone()
        self.assertAlmostEqual(k["total_revenue"], raw[0], places=1)
        self.assertEqual(k["bills"], raw[1])
        self.assertAlmostEqual(k["avg_bill"], raw[0] / raw[1], places=1)

    def test_top_products_and_category_share(self):
        top = reports.top_products(self.db, self.start, self.end)
        self.assertEqual(len(top), 10)
        self.assertTrue(top.revenue.is_monotonic_decreasing)
        self.assertAlmostEqual(reports.category_share(self.db, self.start, self.end).share_pct.sum(), 100, delta=1)

    def test_alert_reports_and_charts(self):
        self.assertTrue((reports.low_stock(self.db).stock_qty <= reports.low_stock(self.db).reorder_level).all())
        self.assertTrue((reports.expiring(self.db).days_left <= 15).all())
        self.assertGreater(len(reports.slow_moving(self.db)), 0)
        self.assertEqual(set(reports.charts(self.db, self.start, self.end, "quantity")), {"daily", "forecast", "monthly", "top", "category"})
        reports.charts(self.db, "1990-01-01", "1990-01-02")   # empty range must not crash


class TestBonus(Base):
    def test_barcode_validation_and_search(self):
        with self.assertRaises(ValidationError):
            validate_product({"name": "X", "category": "Y", "unit_price": "1", "stock_qty": "1", "barcode": "no spaces!"})
        pid = models.add_product(self.db, validate_product(
            {"name": "Soap", "category": "Home", "unit_price": "10", "stock_qty": "5", "barcode": "8901234567890"}))
        self.assertEqual([p["product_id"] for p in models.search_products(self.db, "8901234567890")], [pid])
        with self.assertRaises(sqlite3.IntegrityError):    # barcodes are unique
            models.add_product(self.db, validate_product(
                {"name": "Soap2", "category": "Home", "unit_price": "10", "stock_qty": "5", "barcode": "8901234567890"}))

    def test_old_database_is_migrated(self):
        fd, p = tempfile.mkstemp(suffix=".db"); os.close(fd)
        c = sqlite3.connect(p)
        c.execute("CREATE TABLE products(product_id INTEGER PRIMARY KEY, name TEXT)"); c.commit(); c.close()
        c = connect(p); migrate(c)
        self.assertIn("barcode", [r[1] for r in c.execute("PRAGMA table_info(products)")])
        c.close(); os.remove(p)

    def test_forecast_shape_and_values(self):
        f = reports.forecast(self.db)
        self.assertEqual(len(f), 7)
        self.assertTrue((f.forecast_revenue == 0).all())       # no sales yet
        models.create_bill(self.db, self.admin, [(self.milk, 1)], now=datetime.now() - timedelta(days=7))
        self.assertGreater(reports.forecast(self.db).forecast_revenue.sum(), 0)

    def test_alert_email_content_and_sending(self):
        body = alerts.build_message(self.db)
        self.assertIn("Old Curd", body)
        sent = []

        class FakeSMTP:
            def __init__(self, *a, **k): pass
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def starttls(self): pass
            def login(self, *a): pass
            def send_message(self, m): sent.append(m)

        os.environ.pop("SMTP_HOST", None)
        with self.assertRaises(ValidationError):
            alerts.send_alert(self.db, smtp_cls=FakeSMTP)
        os.environ.update(SMTP_HOST="x", ALERT_TO="owner@example.com")
        try:
            self.assertIn("sent", alerts.send_alert(self.db, smtp_cls=FakeSMTP))
        finally:
            os.environ.pop("SMTP_HOST"); os.environ.pop("ALERT_TO")
        self.assertEqual(sent[0]["To"], "owner@example.com")


if __name__ == "__main__":
    unittest.main(verbosity=2)
