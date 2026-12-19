"""All web routes (single blueprint)."""
import csv
import io
import smtplib
import sqlite3
from datetime import date, timedelta
from flask import (Blueprint, Response, abort, flash, redirect, render_template,
                   request, session, url_for)
from werkzeug.security import check_password_hash
import models
import reports
from database import get_db
import alerts
from utils import ValidationError, login_required, make_bill_pdf, parse_date, role_required, validate_product

bp = Blueprint("main", __name__)


def rows(df):
    return df.to_dict("records")


def csv_response(df, name):
    return Response(df.to_csv(index=False), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={name}.csv"})


# ---- auth + dashboard --------------------------------------------------------
@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        u = models.get_user_by_name(get_db(), request.form.get("username", "").strip())
        if u and check_password_hash(u["password_hash"], request.form.get("password", "")):
            session.clear()
            session.update(user_id=u["user_id"], username=u["username"], role=u["role"])
            return redirect(url_for("main.dashboard"))
        flash("Invalid username or password.", "error")
    return render_template("login.html")


@bp.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("main.login"))


@bp.route("/")
@login_required
def dashboard():
    db, today = get_db(), date.today()
    if session["role"] == "admin":
        start = (today - timedelta(days=29)).isoformat()
        return render_template(
            "dashboard.html", kpis=reports.kpis(db, start, today.isoformat(), today),
            low=rows(reports.low_stock(db).head(6)), expiring=rows(reports.expiring(db, today).head(6)),
            recent=models.recent_sales(db))
    mine = models.recent_sales(db, 10, session["user_id"], today.isoformat())
    return render_template("dashboard.html", recent=mine, my_total=sum(s["total_amount"] for s in mine))


# ---- products ----------------------------------------------------------------
@bp.route("/products")
@role_required("admin")
def products():
    db, q, cat = get_db(), request.args.get("q", "").strip(), request.args.get("category", "")
    return render_template("products.html", products=models.search_products(db, q, cat),
                           categories=models.categories(db), q=q, cat=cat,
                           soon=(date.today() + timedelta(days=15)).isoformat())


def _product_form(pid=None):
    db = get_db()
    product = models.get_product(db, pid) if pid else {}
    if pid and not product:
        abort(404)
    if request.method == "POST":
        product = request.form
        try:
            data = validate_product(request.form)
            models.update_product(db, pid, data) if pid else models.add_product(db, data)
            flash("Product saved.", "success")
            return redirect(url_for("main.products"))
        except ValidationError as e:
            flash(str(e), "error")
        except sqlite3.IntegrityError:
            db.rollback()
            flash("Duplicate barcode or unknown supplier.", "error")
    return render_template("product_form.html", p=product, pid=pid, suppliers=models.list_suppliers(db))


@bp.route("/products/add", methods=["GET", "POST"])
@role_required("admin")
def product_add():
    return _product_form()


@bp.route("/products/<int:pid>/edit", methods=["GET", "POST"])
@role_required("admin")
def product_edit(pid):
    return _product_form(pid)


@bp.route("/products/<int:pid>/delete", methods=["POST"])
@role_required("admin")
def product_delete(pid):
    try:
        models.delete_product(get_db(), pid)
        flash("Product deleted.", "success")
    except sqlite3.IntegrityError:
        get_db().rollback()
        flash("This product has sales history and cannot be deleted. Set its stock to 0 instead.", "error")
    return redirect(url_for("main.products"))


@bp.route("/products/import", methods=["POST"])
@role_required("admin")
def product_import():
    f = request.files.get("file")
    if not f or not f.filename.lower().endswith(".csv"):
        flash("Please choose a .csv file.", "error")
        return redirect(url_for("main.products"))
    try:
        added, errors = models.import_products_csv(get_db(), f.read().decode("utf-8-sig"))
        flash(f"Imported {added} product(s).", "success")
        for e in errors[:10]:
            flash(e, "error")
        if len(errors) > 10:
            flash(f"...and {len(errors) - 10} more row error(s).", "error")
    except UnicodeDecodeError:
        flash("The file must be UTF-8 encoded text.", "error")
    except ValidationError as e:
        flash(str(e), "error")
    return redirect(url_for("main.products"))


@bp.route("/products/export")
@role_required("admin")
def product_export():
    return csv_response(reports._q(get_db(), "SELECT * FROM products ORDER BY name"), "products")


# ---- billing -----------------------------------------------------------------
@bp.route("/billing", methods=["GET", "POST"])
@login_required
def billing():
    db = get_db()
    if request.method == "POST":
        try:
            items = list(zip(request.form.getlist("product_id"), request.form.getlist("quantity")))
            sid = models.create_bill(db, session["user_id"], items, request.form.get("discount", "0"))
            flash("Bill created and stock updated.", "success")
            return redirect(url_for("main.bill", sale_id=sid))
        except ValidationError as e:
            flash(str(e), "error")
    pmap = {p["product_id"]: {"name": p["name"], "price": p["unit_price"], "stock": p["stock_qty"], "barcode": p["barcode"]}
            for p in models.sellable_products(db)}
    return render_template("billing.html", pmap=pmap)


def _load_bill(sale_id):
    sale, items = models.get_sale(get_db(), sale_id)
    if not sale or (session["role"] != "admin" and sale["user_id"] != session["user_id"]):
        abort(404)
    return sale, items


@bp.route("/bill/<int:sale_id>")
@login_required
def bill(sale_id):
    sale, items = _load_bill(sale_id)
    return render_template("bill.html", sale=sale, items=items)


@bp.route("/bill/<int:sale_id>/pdf")
@login_required
def bill_pdf(sale_id):
    sale, items = _load_bill(sale_id)
    return Response(make_bill_pdf(sale, items), mimetype="application/pdf",
                    headers={"Content-Disposition": f"attachment; filename=bill_{sale_id}.pdf"})


@bp.route("/bill/<int:sale_id>/csv")
@login_required
def bill_csv(sale_id):
    sale, items = _load_bill(sale_id)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["bill_id", "date", "time", "cashier", "product", "quantity", "price", "line_total"])
    for it in items:
        w.writerow([sale["sale_id"], sale["sale_date"], sale["sale_time"], sale["username"],
                    it["name"], it["quantity"], it["price"], round(it["line_total"], 2)])
    w.writerow([]); w.writerow(["subtotal", sale["subtotal"]]); w.writerow(["discount", sale["discount"]])
    w.writerow(["total", sale["total_amount"]])
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=bill_{sale_id}.csv"})


# ---- reports -----------------------------------------------------------------
def _range():
    today = date.today()
    try:
        start = parse_date(request.args.get("start")) or (today - timedelta(days=29)).isoformat()
        end = parse_date(request.args.get("end")) or today.isoformat()
    except ValidationError as e:
        flash(str(e) + " Showing the default range.", "error")
        start, end = (today - timedelta(days=29)).isoformat(), today.isoformat()
    if start > end:
        flash("Start date is after end date; the dates were swapped.", "error")
        start, end = end, start
    return start, end


@bp.route("/alerts/email", methods=["POST"])
@role_required("admin")
def email_alerts():
    try:
        flash(alerts.send_alert(get_db()), "success")
    except ValidationError as e:
        flash(str(e), "error")
    except (smtplib.SMTPException, OSError) as e:
        flash(f"Could not send the email: {e}", "error")
    return redirect(request.referrer or url_for("main.dashboard"))


@bp.route("/reports")
@role_required("admin")
def reports_page():
    db, (start, end) = get_db(), _range()
    metric = request.args.get("metric", "revenue")
    metric = metric if metric in ("revenue", "quantity") else "revenue"
    return render_template(
        "reports.html", start=start, end=end, metric=metric,
        kpis=reports.kpis(db, start, end), charts=reports.charts(db, start, end, metric),
        daily=rows(reports.daily_report(db, start, end)), monthly=rows(reports.monthly_report(db, start, end)),
        top=rows(reports.top_products(db, start, end, metric)),
        slow=rows(reports.slow_moving(db).head(15)), low=rows(reports.low_stock(db)),
        expiring=rows(reports.expiring(db)), forecast=rows(reports.forecast(db)))


@bp.route("/reports/export/<name>.csv")
@role_required("admin")
def report_export(name):
    db, (start, end) = get_db(), _range()
    makers = {"daily": lambda: reports.daily_report(db, start, end),
              "monthly": lambda: reports.monthly_report(db, start, end),
              "top": lambda: reports.top_products(db, start, end, request.args.get("metric", "revenue")),
              "category": lambda: reports.category_share(db, start, end),
              "low_stock": lambda: reports.low_stock(db), "expiry": lambda: reports.expiring(db),
              "slow_moving": lambda: reports.slow_moving(db),
              "forecast": lambda: reports.forecast(db)}
    if name not in makers:
        abort(404)
    return csv_response(makers[name](), f"{name}_report")
