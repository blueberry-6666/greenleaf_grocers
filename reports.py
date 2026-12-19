"""pandas-based analytics, KPIs and matplotlib charts."""
import base64
import io
from datetime import date, timedelta
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

GREEN = "#2e7d32"
PALETTE = ["#2e7d32", "#66bb6a", "#f9a825", "#ef6c00", "#1e88e5", "#8e24aa", "#6d4c41", "#546e7a"]


def _q(db, sql, params=()):
    cur = db.execute(sql, params)
    cols = [d[0] for d in cur.description]
    return pd.DataFrame([tuple(r) for r in cur.fetchall()], columns=cols)


def sales_df(db, start, end):
    return _q(db, "SELECT sale_id, sale_date, total_amount FROM sales WHERE sale_date BETWEEN ? AND ?", (start, end))


def items_df(db, start, end):
    return _q(db, "SELECT s.sale_date, p.name, p.category, si.quantity, si.quantity*si.price AS line_total "
                  "FROM sale_items si JOIN sales s ON s.sale_id=si.sale_id "
                  "JOIN products p ON p.product_id=si.product_id WHERE s.sale_date BETWEEN ? AND ?", (start, end))


def _period_report(db, start, end, key):
    s, i = sales_df(db, start, end), items_df(db, start, end)
    cols = ["period", "bills", "quantity", "revenue"]
    if s.empty:
        return pd.DataFrame(columns=cols)
    s["period"], i["period"] = s.sale_date.str[:key], i.sale_date.str[:key]
    a = s.groupby("period").agg(bills=("sale_id", "count"), revenue=("total_amount", "sum"))
    b = i.groupby("period").agg(quantity=("quantity", "sum"))
    out = a.join(b).fillna(0).reset_index()
    out["revenue"], out["quantity"] = out.revenue.round(2), out.quantity.astype(int)
    return out[cols]


def daily_report(db, start, end):
    return _period_report(db, start, end, 10)


def monthly_report(db, start, end):
    return _period_report(db, start, end, 7)


def top_products(db, start, end, metric="revenue", n=10):
    i = items_df(db, start, end)
    if i.empty:
        return pd.DataFrame(columns=["name", "category", "quantity", "revenue"])
    g = i.groupby(["name", "category"]).agg(quantity=("quantity", "sum"), revenue=("line_total", "sum")).reset_index()
    g["revenue"] = g.revenue.round(2)
    return g.sort_values(metric, ascending=False).head(n).reset_index(drop=True)


def category_share(db, start, end):
    i = items_df(db, start, end)
    if i.empty:
        return pd.DataFrame(columns=["category", "quantity", "revenue", "share_pct"])
    g = i.groupby("category").agg(quantity=("quantity", "sum"), revenue=("line_total", "sum")).reset_index()
    g["share_pct"] = (g.revenue / g.revenue.sum() * 100).round(1)
    g["revenue"] = g.revenue.round(2)
    return g.sort_values("revenue", ascending=False).reset_index(drop=True)


def slow_moving(db, today=None, days=30, max_units=2):
    """Products with <= max_units sold in the last `days` days that still have stock."""
    today = today or date.today()
    start = (today - timedelta(days=days)).isoformat()
    p = _q(db, "SELECT product_id, name, category, stock_qty FROM products")
    sold = _q(db, "SELECT si.product_id, SUM(si.quantity) AS sold FROM sale_items si "
                  "JOIN sales s ON s.sale_id=si.sale_id WHERE s.sale_date>=? GROUP BY si.product_id", (start,))
    m = p.merge(sold, on="product_id", how="left")
    m["sold"] = m.sold.fillna(0).astype(int)
    m = m[(m.sold <= max_units) & (m.stock_qty > 0)]
    return m.sort_values(["sold", "stock_qty"], ascending=[True, False]).reset_index(drop=True)


def low_stock(db):
    return _q(db, "SELECT product_id, name, category, stock_qty, reorder_level FROM products "
                  "WHERE stock_qty <= reorder_level ORDER BY stock_qty - reorder_level, name")


def expiring(db, today=None, days=15):
    today = today or date.today()
    p = _q(db, "SELECT product_id, name, category, stock_qty, expiry_date FROM products "
               "WHERE expiry_date IS NOT NULL AND expiry_date<=? ORDER BY expiry_date",
           ((today + timedelta(days=days)).isoformat(),))
    p["days_left"] = (pd.to_datetime(p.expiry_date) - pd.Timestamp(today)).dt.days
    return p


def forecast(db, today=None, days=7, weeks=8):
    """Next-`days` revenue forecast: average revenue of the same weekday over the last `weeks` weeks."""
    today = today or date.today()
    end, start = today - timedelta(days=1), today - timedelta(weeks=weeks)
    s = sales_df(db, start.isoformat(), end.isoformat())
    daily = s.groupby("sale_date").total_amount.sum().astype(float) if len(s) else pd.Series(dtype=float)
    daily.index = pd.to_datetime(daily.index)
    daily = daily.reindex(pd.date_range(start, end), fill_value=0.0)
    by_dow, overall = daily.groupby(daily.index.dayofweek).mean(), float(daily.mean())
    out = []
    for k in range(1, days + 1):
        d = today + timedelta(days=k)
        out.append({"date": d.isoformat(), "weekday": d.strftime("%a"),
                    "forecast_revenue": round(float(by_dow.get(d.weekday(), overall)), 2)})
    return pd.DataFrame(out)


def kpis(db, start, end, today=None):
    s, i = sales_df(db, start, end), items_df(db, start, end)
    revenue, bills = float(s.total_amount.sum()), len(s)
    units = int(i.quantity.sum()) if len(i) else 0
    stock = db.execute("SELECT COALESCE(SUM(stock_qty),0) FROM products").fetchone()[0]
    cat = category_share(db, start, end)
    return {
        "total_revenue": round(revenue, 2),
        "bills": bills,
        "avg_bill": round(revenue / bills, 2) if bills else 0.0,
        "stock_turnover": round(units / stock, 2) if stock else 0.0,   # units sold / units currently in stock
        "low_stock_count": len(low_stock(db)),
        "top_category": cat.category.iloc[0] if len(cat) else "-",
        "top_category_share": float(cat.share_pct.iloc[0]) if len(cat) else 0.0,
    }


# ---- charts ----------------------------------------------------------------
def _png(fig):
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=100, bbox_inches="tight")
    plt.close(fig)
    return base64.b64encode(buf.getvalue()).decode()


def _chart(title, draw, empty):
    fig, ax = plt.subplots(figsize=(6.4, 3.4))
    if empty:
        ax.text(0.5, 0.5, "No data for this period", ha="center", va="center", color="#888")
        ax.set_axis_off()
    else:
        draw(ax)
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
    ax.set_title(title, fontsize=11, fontweight="bold")
    return _png(fig)


def charts(db, start, end, metric="revenue"):
    metric = metric if metric in ("revenue", "quantity") else "revenue"
    lbl = "Revenue" if metric == "revenue" else "Units sold"
    d, m = daily_report(db, start, end), monthly_report(db, start, end)
    t, c = top_products(db, start, end, metric), category_share(db, start, end)

    def daily(ax):
        ax.plot(pd.to_datetime(d.period), d[metric], color=GREEN, linewidth=1.8)
        ax.fill_between(pd.to_datetime(d.period), d[metric], color=GREEN, alpha=0.12)
        ax.tick_params(axis="x", rotation=30, labelsize=8); ax.set_ylabel(lbl)

    def monthly(ax):
        ax.bar(m.period, m[metric], color=GREEN); ax.set_ylabel(lbl); ax.tick_params(axis="x", labelsize=8)

    def top(ax):
        ax.barh(t.name[::-1], t[metric][::-1], color="#66bb6a"); ax.tick_params(axis="y", labelsize=8)
        ax.set_xlabel(lbl)

    def pie(ax):
        ax.pie(c[metric], labels=c.category, autopct="%1.0f%%", colors=PALETTE, textprops={"fontsize": 8})

    today, f = date.today(), forecast(db)

    def fc(ax):
        h = daily_report(db, (today - timedelta(days=13)).isoformat(), today.isoformat())
        if len(h):
            ax.plot(pd.to_datetime(h.period), h.revenue, color=GREEN, marker="o", label="Actual")
        ax.plot(pd.to_datetime(f.date), f.forecast_revenue, "--o", color="#ef6c00", label="Forecast")
        ax.legend(); ax.set_ylabel("Revenue"); ax.tick_params(axis="x", rotation=30, labelsize=8)

    return {
        "forecast": _chart("Revenue forecast - next 7 days", fc, f.empty),
        "daily": _chart(f"Daily {lbl.lower()}", daily, d.empty),
        "monthly": _chart(f"Monthly {lbl.lower()}", monthly, m.empty),
        "top": _chart(f"Top 10 products by {lbl.lower()}", top, t.empty),
        "category": _chart(f"Category share ({lbl.lower()})", pie, c.empty),
    }
