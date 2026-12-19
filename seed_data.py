"""Generate demo data: 2 users, 4 suppliers, 60 products, ~600 sales over the last 120 days.

Usage:  python seed_data.py            (re-creates greenleaf.db)
Logins: admin / admin123   cashier / cashier123
"""
import os
import random
import sys
from datetime import date, datetime, timedelta
from database import connect, init_db
from models import create_user

CATALOG = {
    "Fruits & Vegetables": [("Tomato 1kg", 40), ("Onion 1kg", 35), ("Potato 1kg", 30), ("Banana 1 dozen", 60), ("Apple 1kg", 160),
                            ("Carrot 500g", 35), ("Spinach Bunch", 20), ("Mango 1kg", 120), ("Cucumber 500g", 25), ("Lemon 250g", 30)],
    "Dairy & Eggs": [("Milk 1L", 62), ("Curd 500g", 45), ("Paneer 200g", 90), ("Butter 100g", 58), ("Cheese Slices", 120),
                     ("Eggs Tray (12)", 84), ("Ghee 500ml", 320), ("Buttermilk 200ml", 15), ("Yogurt Cup", 25), ("Cream 200ml", 75)],
    "Bakery & Snacks": [("Bread Loaf", 40), ("Biscuits Pack", 30), ("Potato Chips", 20), ("Namkeen 200g", 55), ("Cookies Box", 90),
                        ("Cake Rusk", 70), ("Peanut Chikki", 25), ("Popcorn Pack", 35), ("Bun Pack", 30), ("Chocolate Bar", 50)],
    "Beverages": [("Tea 250g", 130), ("Coffee 100g", 210), ("Cola 750ml", 40), ("Orange Juice 1L", 110), ("Mineral Water 1L", 20),
                  ("Green Tea Box", 180), ("Energy Drink", 99), ("Coconut Water", 45), ("Lassi Bottle", 30), ("Soda 600ml", 25)],
    "Staples & Grains": [("Rice 5kg", 320), ("Wheat Flour 5kg", 250), ("Toor Dal 1kg", 150), ("Sugar 1kg", 48), ("Salt 1kg", 22),
                         ("Sunflower Oil 1L", 140), ("Moong Dal 1kg", 130), ("Chana 1kg", 95), ("Poha 500g", 45), ("Besan 500g", 70)],
    "Household": [("Detergent 1kg", 130), ("Dish Soap", 45), ("Toothpaste", 85), ("Bath Soap", 38), ("Shampoo Sachet Pack", 60),
                  ("Floor Cleaner 1L", 175), ("Tissue Pack", 55), ("Garbage Bags", 80), ("Matchbox Pack", 12), ("Candles Pack", 40)],
}
PERISHABLE = {"Fruits & Vegetables": (3, 20), "Dairy & Eggs": (4, 30), "Bakery & Snacks": (5, 60)}


def seed(db_path, n_sales=600, rng_seed=42, today=None):
    rnd, today = random.Random(rng_seed), today or date.today()
    if os.path.exists(db_path):
        os.remove(db_path)
    init_db(db_path)
    db = connect(db_path)
    admin = create_user(db, "admin", "admin123", "admin")
    cashiers = [create_user(db, "cashier", "cashier123", "cashier"), create_user(db, "meena", "meena123", "cashier")]
    for n, ph in (("Fresh Farms Pvt Ltd", "9876500001"), ("Dairy Direct", "9876500002"),
                  ("Sunrise Wholesale", "9876500003"), ("HomeCare Distributors", "9876500004")):
        db.execute("INSERT INTO suppliers(name,phone,email) VALUES(?,?,?)",
                   (n, ph, n.split()[0].lower() + "@example.com"))
    pids, prices = [], {}
    for cat, items in CATALOG.items():
        for name, price in items:
            lo_hi = PERISHABLE.get(cat)
            exp = (today + timedelta(days=rnd.randint(*lo_hi) if lo_hi and rnd.random() < .6 else rnd.randint(60, 300))) \
                if cat != "Household" else None
            pid = db.execute("INSERT INTO products(name,category,unit_price,stock_qty,reorder_level,expiry_date,barcode,supplier_id) "
                             "VALUES(?,?,?,?,?,?,?,?)",
                             (name, cat, price, rnd.randint(0, 120), rnd.choice([10, 15, 20, 25]),
                              exp.isoformat() if exp else None, f"8901{len(pids) + 1:09d}", rnd.randint(1, 4))).lastrowid
            pids.append(pid); prices[pid] = price
    weight = {p: rnd.choice([1, 1, 2, 3, 5, 8]) for p in pids}
    dormant = set(rnd.sample(pids, 6))               # not sold in the last 45 days -> slow-moving
    for _ in range(n_sales):
        d = today - timedelta(days=rnd.randint(0, 119))
        pool = [p for p in pids if not (p in dormant and (today - d).days < 45)]
        chosen = set(rnd.choices(pool, [weight[p] for p in pool], k=rnd.randint(1, 6)))
        lines = [(p, rnd.randint(1, 4), prices[p]) for p in chosen]
        sub = round(sum(q * pr for _, q, pr in lines), 2)
        disc = round(sub * rnd.choice([0, 0, 0, 5, 10]) / 100, 2)
        t = datetime(2000, 1, 1, rnd.randint(8, 20), rnd.randint(0, 59), rnd.randint(0, 59)).strftime("%H:%M:%S")
        sid = db.execute("INSERT INTO sales(sale_date,sale_time,user_id,subtotal,discount,total_amount) VALUES(?,?,?,?,?,?)",
                         (d.isoformat(), t, rnd.choice(cashiers + [admin]), sub, disc, round(sub - disc, 2))).lastrowid
        db.executemany("INSERT INTO sale_items(sale_id,product_id,quantity,price) VALUES(?,?,?,?)",
                       [(sid, p, q, pr) for p, q, pr in lines])
    db.commit(); db.close()


if __name__ == "__main__":
    path = os.environ.get("DATABASE", os.path.join(os.path.dirname(os.path.abspath(__file__)), "greenleaf.db"))
    seed(path)
    print("Seeded", path, "- login: admin/admin123 or cashier/cashier123")
