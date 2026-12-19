"""Validation helpers, auth decorators and bill PDF generation."""
import io
import math
import re
from datetime import datetime
from functools import wraps
from flask import session, redirect, url_for, flash


class ValidationError(Exception):
    """Raised for bad user input; the message is safe to show to the user."""


def parse_date(value, field="Date", required=False):
    value = (value or "").strip()
    if not value:
        if required:
            raise ValidationError(f"{field} is required.")
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date().isoformat()
    except ValueError:
        raise ValidationError(f"{field} must be a valid date (YYYY-MM-DD).")


def _limit_msg(field, minimum):
    return f"{field} cannot be negative." if minimum == 0 else f"{field} must be at least {minimum}."


def parse_int(value, field, minimum=0):
    try:
        n = int(str(value).strip())
    except (ValueError, TypeError):
        raise ValidationError(f"{field} must be a whole number.")
    if n < minimum:
        raise ValidationError(_limit_msg(field, minimum))
    return n


def parse_float(value, field, minimum=0.0):
    try:
        n = float(str(value).strip())
    except (ValueError, TypeError):
        raise ValidationError(f"{field} must be a number.")
    if math.isnan(n) or math.isinf(n):
        raise ValidationError(f"{field} must be a valid number.")
    if n < minimum:
        raise ValidationError(_limit_msg(field, minimum))
    return n


def validate_product(data):
    name = (data.get("name") or "").strip()
    category = (data.get("category") or "").strip()
    if not name or len(name) > 100:
        raise ValidationError("Product name is required (max 100 characters).")
    if not category or len(category) > 50:
        raise ValidationError("Category is required (max 50 characters).")
    reorder = data.get("reorder_level")
    supplier = str(data.get("supplier_id") or "").strip()
    barcode = str(data.get("barcode") or "").strip()
    if barcode and not re.fullmatch(r"[A-Za-z0-9-]{4,20}", barcode):
        raise ValidationError("Barcode must be 4-20 letters, digits or dashes.")
    return {
        "name": name,
        "category": category,
        "unit_price": round(parse_float(data.get("unit_price"), "Unit price"), 2),
        "stock_qty": parse_int(data.get("stock_qty"), "Stock quantity"),
        "reorder_level": parse_int(reorder if str(reorder or "").strip() else 10, "Reorder level"),
        "expiry_date": parse_date(data.get("expiry_date"), "Expiry date"),
        "barcode": barcode or None,
        "supplier_id": parse_int(supplier, "Supplier", 1) if supplier else None,
    }


def login_required(view):
    @wraps(view)
    def wrapped(*a, **kw):
        if "user_id" not in session:
            flash("Please log in to continue.", "error")
            return redirect(url_for("main.login"))
        return view(*a, **kw)
    return wrapped


def role_required(role):
    def deco(view):
        @wraps(view)
        @login_required
        def wrapped(*a, **kw):
            if session.get("role") != role:
                flash("You do not have permission to open that page.", "error")
                return redirect(url_for("main.dashboard"))
            return view(*a, **kw)
        return wrapped
    return deco


def make_bill_pdf(sale, items):
    from reportlab.lib.pagesizes import A5
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A5)
    w, h = A5
    y = h - 40
    c.setFont("Helvetica-Bold", 16); c.drawString(30, y, "GreenLeaf Grocers"); y -= 18
    c.setFont("Helvetica", 9)
    c.drawString(30, y, f"Bill #{sale['sale_id']}   {sale['sale_date']} {sale['sale_time']}   Cashier: {sale['username']}"); y -= 22
    c.setFont("Helvetica-Bold", 9)
    for x, t in ((30, "Item"), (230, "Qty"), (270, "Price"), (330, "Total")):
        c.drawString(x, y, t)
    y -= 12; c.setFont("Helvetica", 9)
    for it in items:
        c.drawString(30, y, it["name"][:38]); c.drawString(230, y, str(it["quantity"]))
        c.drawString(270, y, f"{it['price']:.2f}"); c.drawString(330, y, f"{it['line_total']:.2f}"); y -= 13
        if y < 80:
            c.showPage(); y = h - 40; c.setFont("Helvetica", 9)
    y -= 8
    c.drawString(230, y, f"Subtotal: Rs. {sale['subtotal']:.2f}"); y -= 13
    c.drawString(230, y, f"Discount: Rs. {sale['discount']:.2f}"); y -= 15
    c.setFont("Helvetica-Bold", 11); c.drawString(230, y, f"TOTAL: Rs. {sale['total_amount']:.2f}"); y -= 30
    c.setFont("Helvetica-Oblique", 9); c.drawString(30, y, "Thank you for shopping with us!")
    c.save()
    return buf.getvalue()
