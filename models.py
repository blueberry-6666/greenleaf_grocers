"""Data-access functions. All take an open sqlite3 connection as first argument."""
import csv
import io
import sqlite3
from datetime import datetime, date
from werkzeug.security import generate_password_hash
from utils import ValidationError, validate_product, parse_int, parse_float

COLS = "name,category,unit_price,stock_qty,reorder_level,expiry_date,barcode,supplier_id"
PARAMS = ",".join(":" + c for c in COLS.split(","))


# ---- users -----------------------------------------------------------------
def create_user(db, username, password, role):
    if role not in ("admin", "cashier"):
        raise ValidationError("Role must be admin or cashier.")
    if not username or len(password) < 6:
        raise ValidationError("Username required and password must be at least 6 characters.")
    cur = db.execute("INSERT INTO users(username,password_hash,role) VALUES(?,?,?)",
                     (username, generate_password_hash(password), role))
    db.commit()
    return cur.lastrowid


def get_user_by_name(db, username):
    return db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()


# ---- products --------------------------------------------------------------
def add_product(db, d):
    cur = db.execute(f"INSERT INTO products({COLS}) VALUES({PARAMS})", d)
    db.commit()
    return cur.lastrowid


def update_product(db, pid, d):
    sets = ",".join(f"{c}=:{c}" for c in COLS.split(","))
    db.execute(f"UPDATE products SET {sets} WHERE product_id=:pid", {**d, "pid": pid})
    db.commit()


def delete_product(db, pid):
    db.execute("DELETE FROM products WHERE product_id=?", (pid,))  # RESTRICT if it has sales
    db.commit()


def get_product(db, pid):
    return db.execute("SELECT * FROM products WHERE product_id=?", (pid,)).fetchone()


def search_products(db, q="", category=""):
    sql = ("SELECT p.*, s.name AS supplier FROM products p "
           "LEFT JOIN suppliers s ON s.supplier_id=p.supplier_id WHERE 1=1")
    args = []
    if q:
        sql += " AND (p.name LIKE ? OR CAST(p.product_id AS TEXT)=? OR p.barcode=?)"
        args += [f"%{q}%", q, q]
    if category:
        sql += " AND p.category=?"
        args.append(category)
    return db.execute(sql + " ORDER BY p.name", args).fetchall()


def categories(db):
    return [r[0] for r in db.execute("SELECT DISTINCT category FROM products ORDER BY category")]


def list_suppliers(db):
    return db.execute("SELECT * FROM suppliers ORDER BY name").fetchall()


def sellable_products(db, today=None):
    today = today or date.today().isoformat()
    return db.execute("SELECT * FROM products WHERE stock_qty>0 AND (expiry_date IS NULL OR expiry_date>=?) "
                      "ORDER BY name", (today,)).fetchall()


def import_products_csv(db, text):
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValidationError("The CSV file is empty.")
    cols = {c.strip().lower() for c in reader.fieldnames if c}
    missing = {"name", "category", "unit_price", "stock_qty"} - cols
    if missing:
        raise ValidationError("CSV is missing column(s): " + ", ".join(sorted(missing)))
    added, errors = 0, []
    for i, row in enumerate(reader, start=2):
        row = {(k or "").strip().lower(): v for k, v in row.items()}
        try:
            add_product(db, validate_product({k: (v if isinstance(v, str) else "") for k, v in row.items()}))
            added += 1
        except ValidationError as e:
            errors.append(f"Row {i}: {e}")
        except sqlite3.IntegrityError:
            db.rollback()
            errors.append(f"Row {i}: duplicate barcode or invalid supplier id.")
    return added, errors


# ---- billing ---------------------------------------------------------------
def create_bill(db, user_id, items, discount=0, now=None):
    """items: iterable of (product_id, quantity). Validates, saves the bill and deducts stock atomically."""
    now = now or datetime.now()
    pct = parse_float(discount if str(discount).strip() else 0, "Discount")
    if pct > 100:
        raise ValidationError("Discount cannot be more than 100%.")
    merged = {}
    for pid, qty in items:
        if not str(pid).strip() and not str(qty).strip():
            continue
        pid, qty = parse_int(pid, "Product", 1), parse_int(qty, "Quantity", 1)
        merged[pid] = merged.get(pid, 0) + qty
    if not merged:
        raise ValidationError("Add at least one item to the bill.")
    today, lines = now.date().isoformat(), []
    for pid, qty in merged.items():
        p = get_product(db, pid)
        if not p:
            raise ValidationError(f"Product #{pid} does not exist.")
        if p["expiry_date"] and p["expiry_date"] < today:
            raise ValidationError(f"{p['name']} has expired and cannot be sold.")
        if qty > p["stock_qty"]:
            raise ValidationError(f"Only {p['stock_qty']} unit(s) of {p['name']} in stock (requested {qty}).")
        lines.append((pid, qty, p["unit_price"]))
    subtotal = round(sum(q * pr for _, q, pr in lines), 2)
    disc_amt = round(subtotal * pct / 100, 2)
    total = round(subtotal - disc_amt, 2)
    try:
        sid = db.execute("INSERT INTO sales(sale_date,sale_time,user_id,subtotal,discount,total_amount) "
                         "VALUES(?,?,?,?,?,?)",
                         (today, now.strftime("%H:%M:%S"), user_id, subtotal, disc_amt, total)).lastrowid
        for pid, qty, price in lines:
            r = db.execute("UPDATE products SET stock_qty=stock_qty-? WHERE product_id=? AND stock_qty>=?",
                           (qty, pid, qty))
            if r.rowcount != 1:
                raise ValidationError("Stock changed while billing. Please try again.")
            db.execute("INSERT INTO sale_items(sale_id,product_id,quantity,price) VALUES(?,?,?,?)",
                       (sid, pid, qty, price))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return sid


def get_sale(db, sale_id):
    s = db.execute("SELECT s.*, u.username FROM sales s JOIN users u ON u.user_id=s.user_id "
                   "WHERE s.sale_id=?", (sale_id,)).fetchone()
    if not s:
        return None, []
    items = db.execute("SELECT si.*, p.name, si.quantity*si.price AS line_total FROM sale_items si "
                       "JOIN products p ON p.product_id=si.product_id WHERE si.sale_id=?", (sale_id,)).fetchall()
    return s, items


def recent_sales(db, limit=8, user_id=None, day=None):
    sql, args = ("SELECT s.*, u.username FROM sales s JOIN users u ON u.user_id=s.user_id WHERE 1=1", [])
    if user_id:
        sql += " AND s.user_id=?"; args.append(user_id)
    if day:
        sql += " AND s.sale_date=?"; args.append(day)
    return db.execute(sql + " ORDER BY s.sale_id DESC LIMIT ?", args + [limit]).fetchall()
