# 🌿 GreenLeaf Grocers – Inventory, Billing & Sales Reporting

A Flask + SQLite web application that lets a grocery store manage products and stock, bill customers,
get low-stock / near-expiry alerts, and view sales reports with charts.

## Features
| Area | What it does |
|---|---|
| Login & roles | **admin**: products + reports + billing. **cashier**: billing only. Passwords hashed with `werkzeug.security`. |
| Products | Add / edit / delete / search / filter by category; LOW and EXPIRY badges; CSV import & export |
| Billing | Multi-item bill, live total, % discount, automatic stock deduction, print / PDF / CSV bill |
| Validation | Rejects negative or zero quantities, invalid dates, overselling and expired products; friendly messages, no crashes |
| Reports | Daily, monthly, top-10, category share, slow-moving, low-stock, expiry (15 days); date range; Revenue ⇄ Quantity chart switch; CSV export |
| KPIs | Total revenue, average bill value, stock turnover, low-stock count, top-category share |
| Barcode input | Products have a unique barcode; on the billing page focus the search box and scan (or type) the code + Enter |
| Sales forecast | 7-day revenue forecast (same-weekday average of the last 8 weeks) with chart and CSV on the Reports page |
| Email alerts | Admin dashboard button (or `python alerts.py` from cron) emails low-stock and expiring items via SMTP |
| Docker | `docker compose up --build` runs the app with gunicorn and a persistent data volume |
| Security | CSRF tokens, role checks, parameterised SQL |

## Setup
```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python seed_data.py                # creates greenleaf.db with 60 products, ~600 sales
python app.py                      # open http://127.0.0.1:5000
```
Logins: `admin / admin123` · `cashier / cashier123` (change these before real use; set `SECRET_KEY` env var in production).

## Optional features
**Email alerts** – set these environment variables, then click *Email stock alerts* on the dashboard (or schedule `python alerts.py`):
`SMTP_HOST`, `SMTP_PORT` (587 default, 465 = SSL), `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, `ALERT_TO`. For Gmail use an app password.

**Docker** – `docker compose up --build`, then open http://localhost:5000. The database is seeded on first start and kept in the `greenleaf-data` volume.
Set a real `SECRET_KEY` in `docker-compose.yml`. Add the SMTP variables there to enable email alerts.

**Barcodes** – seed data includes barcodes like `8901000000001`. Any USB barcode scanner works: it types the code and presses Enter.
Databases created before this feature are upgraded automatically on start-up.

## Run tests
```bash
python -m unittest discover -s tests -v      # 25 tests, uses a temporary database
```

## Project structure
```
app.py          app factory, CSRF, error pages      models.py   database operations + billing logic
database.py     schema + connections                reports.py  pandas analytics, KPIs, matplotlib charts
routes.py       all pages                           utils.py    validation, auth decorators, PDF bill
seed_data.py    sample data generator           alerts.py   email alerts               tests/      unit tests
templates/ static/
```

## ER diagram
```mermaid
erDiagram
  users ||--o{ sales : "creates"
  sales ||--|{ sale_items : "contains"
  products ||--o{ sale_items : "sold as"
  suppliers ||--o{ products : "supplies"
  users { int user_id PK  text username UK  text password_hash  text role }
  suppliers { int supplier_id PK  text name  text phone  text email }
  products { int product_id PK  text name  text category  real unit_price  int stock_qty  int reorder_level  text expiry_date  int supplier_id FK }
  sales { int sale_id PK  text sale_date  text sale_time  int user_id FK  real subtotal  real discount  real total_amount }
  sale_items { int sale_item_id PK  int sale_id FK  int product_id FK  int quantity  real price }
```
Normalised to 3NF: each fact lives in one table; `sale_items.price` stores the price at time of sale so later price changes don't alter history.
Constraints: `CHECK` on price/stock ≥ 0, quantity > 0, role ∈ {admin, cashier}; foreign keys enforced; a product with sales history cannot be deleted.

## Design notes / definitions
- **Stock turnover** = units sold in the period ÷ units currently in stock.
- **Slow-moving** = ≤ 2 units sold in the last 30 days and still in stock.
- **Expiry report** = products already expired or expiring within 15 days.
- `sales.discount` is the discount *amount* (₹); the percentage is entered on the billing page.

## Screenshots
### Login
![Login page](SS/login.png)

### Admin dashboard
![Dashboard](SS/dash_board.png)

### Products
![Products](SS/products.png)

### Billing
![Billing](SS/billing.png)

### Bill
![Bill](SS/bill.png)

### Reports and charts
![Reports](SS/reports.png)

### Tests passing
![Tests](SS/tests.png)


