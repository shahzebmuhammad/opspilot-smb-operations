"""Business logic for OpsPilot.

Each service maps to one of the five operational problems the platform
solves (see README): receivables, spreadsheet chaos, lost leads,
inventory errors, and disconnected tools / no visibility.
"""
import csv
import io
import re
from datetime import date, timedelta

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
LEAD_STAGES = ["new", "contacted", "qualified", "quoted", "won", "lost"]


def rows(cursor):
    return [dict(r) for r in cursor.fetchall()]


def today():
    return date.today()


def _parse_date(value):
    return date.fromisoformat(value) if value else None


# ---------------------------------------------------------------- auth
def authenticate(conn, username, password):
    import db
    user = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    if not user:
        # spend comparable time so response timing does not reveal valid usernames
        db.hash_password(password or "")
        return None
    if not db.verify_password(password or "", user["password_hash"], user["salt"],
                              user["iterations"]):
        return None
    if user["iterations"] < db.PBKDF2_ITERATIONS:  # upgrade legacy hash on login
        new_hash, new_salt = db.hash_password(password)
        conn.execute("UPDATE users SET password_hash=?, salt=?, iterations=? WHERE id=?",
                     (new_hash, new_salt, db.PBKDF2_ITERATIONS, user["id"]))
        conn.commit()
        user = conn.execute("SELECT * FROM users WHERE id=?", (user["id"],)).fetchone()
    return dict(user)


# ------------------------------------------------- 1. invoicing / AR
def invoice_total(conn, invoice_id):
    row = conn.execute(
        "SELECT COALESCE(SUM(qty*unit_price),0) t FROM invoice_items WHERE invoice_id=?",
        (invoice_id,),
    ).fetchone()
    return round(row["t"], 2)


def invoice_paid(conn, invoice_id):
    row = conn.execute(
        "SELECT COALESCE(SUM(amount),0) t FROM payments WHERE invoice_id=?", (invoice_id,)
    ).fetchone()
    return round(row["t"], 2)


def _status_for(inv_status, due_date, total, paid, as_of):
    """Derived invoice status. Draft/cancelled invoices keep their manual status."""
    if inv_status in ("draft", "cancelled"):
        return inv_status
    if total - paid <= 0.005:
        return "paid"
    if _parse_date(due_date) < as_of:
        return "overdue"
    return "partial" if paid > 0 else "sent"


def refresh_invoice_status(conn, invoice_id, as_of=None):
    as_of = as_of or today()
    inv = conn.execute("SELECT * FROM invoices WHERE id=?", (invoice_id,)).fetchone()
    if not inv:
        return None
    status = _status_for(inv["status"], inv["due_date"], invoice_total(conn, invoice_id),
                         invoice_paid(conn, invoice_id), as_of)
    if status != inv["status"]:
        conn.execute("UPDATE invoices SET status=? WHERE id=?", (status, invoice_id))
    return status


def list_invoices(conn, as_of=None):
    """All invoices with totals, balances and derived status in ONE query.

    Read-only: derived statuses are persisted only when a payment is recorded,
    so a GET request never writes to the database.
    """
    as_of = as_of or today()
    result = []
    for inv in rows(conn.execute(
        """SELECT i.*, c.name customer_name, c.email customer_email,
                  COALESCE((SELECT SUM(qty*unit_price) FROM invoice_items
                            WHERE invoice_id=i.id),0) total,
                  COALESCE((SELECT SUM(amount) FROM payments
                            WHERE invoice_id=i.id),0) paid
           FROM invoices i JOIN customers c ON c.id=i.customer_id
           ORDER BY i.due_date"""
    )):
        inv["total"] = round(inv["total"], 2)
        inv["paid"] = round(inv["paid"], 2)
        inv["balance"] = round(inv["total"] - inv["paid"], 2)
        inv["status"] = _status_for(inv["status"], inv["due_date"], inv["total"],
                                    inv["paid"], as_of)
        inv["days_overdue"] = max(0, (as_of - _parse_date(inv["due_date"])).days) \
            if inv["balance"] > 0 else 0
        result.append(inv)
    return result


def create_invoice(conn, customer_id, items, issue_date=None, due_date=None, notes=None):
    issue = _parse_date(issue_date) or today()
    cust = conn.execute(
        "SELECT payment_terms_days FROM customers WHERE id=?", (customer_id,)
    ).fetchone()
    if not cust:
        raise ValueError("customer not found")
    if not items:
        raise ValueError("an invoice needs at least one line item")
    due = _parse_date(due_date) if due_date else issue + timedelta(
        days=cust["payment_terms_days"])
    count = conn.execute("SELECT COUNT(*) c FROM invoices").fetchone()["c"]
    number = f"INV-{1001 + count}"
    while conn.execute("SELECT 1 FROM invoices WHERE number=?", (number,)).fetchone():
        count += 1
        number = f"INV-{1001 + count}"
    cur = conn.execute(
        "INSERT INTO invoices(number,customer_id,issue_date,due_date,status,notes) "
        "VALUES(?,?,?,?, 'sent', ?)",
        (number, customer_id, issue.isoformat(), due.isoformat(), notes),
    )
    inv_id = cur.lastrowid
    for item in items:
        conn.execute(
            "INSERT INTO invoice_items(invoice_id,description,qty,unit_price) VALUES(?,?,?,?)",
            (inv_id, item["description"], float(item.get("qty", 1)),
             float(item.get("unit_price", 0))),
        )
    conn.commit()
    return inv_id


def record_payment(conn, invoice_id, amount, paid_on=None, method="bank transfer"):
    if amount <= 0:
        raise ValueError("payment amount must be positive")
    inv = conn.execute("SELECT status FROM invoices WHERE id=?", (invoice_id,)).fetchone()
    if not inv:
        raise ValueError("invoice not found")
    if inv["status"] == "cancelled":
        raise ValueError("cannot record a payment on a cancelled invoice")
    balance = invoice_total(conn, invoice_id) - invoice_paid(conn, invoice_id)
    if amount > balance + 0.005:
        raise ValueError(f"payment exceeds the outstanding balance ({balance:,.2f})")
    conn.execute(
        "INSERT INTO payments(invoice_id,amount,paid_on,method) VALUES(?,?,?,?)",
        (invoice_id, float(amount), paid_on or today().isoformat(), method),
    )
    status = refresh_invoice_status(conn, invoice_id)
    conn.commit()
    return status


def aging_bucket(days_overdue):
    if days_overdue <= 0:
        return "current"
    if days_overdue <= 30:
        return "1-30"
    if days_overdue <= 60:
        return "31-60"
    if days_overdue <= 90:
        return "61-90"
    return "90+"


def ar_aging(conn, as_of=None, invoices=None):
    buckets = {b: {"amount": 0.0, "count": 0}
               for b in ["current", "1-30", "31-60", "61-90", "90+"]}
    for inv in (invoices if invoices is not None else list_invoices(conn, as_of)):
        if inv["balance"] <= 0 or inv["status"] == "cancelled":
            continue
        bucket = aging_bucket(inv["days_overdue"])
        buckets[bucket]["amount"] = round(buckets[bucket]["amount"] + inv["balance"], 2)
        buckets[bucket]["count"] += 1
    return buckets


def cashflow_outlook(conn, as_of=None, invoices=None):
    as_of = as_of or today()
    expected_7 = expected_30 = overdue_total = 0.0
    for inv in (invoices if invoices is not None else list_invoices(conn, as_of)):
        if inv["balance"] <= 0:
            continue
        due = _parse_date(inv["due_date"])
        if due < as_of:
            overdue_total += inv["balance"]
        if as_of <= due <= as_of + timedelta(days=7):
            expected_7 += inv["balance"]
        if as_of <= due <= as_of + timedelta(days=30):
            expected_30 += inv["balance"]
    return {
        "expected_next_7_days": round(expected_7, 2),
        "expected_next_30_days": round(expected_30, 2),
        "overdue_total": round(overdue_total, 2),
    }


def queue_reminder(conn, invoice_id, channel="email"):
    inv = conn.execute(
        """SELECT i.*, c.name customer_name, c.email customer_email
           FROM invoices i JOIN customers c ON c.id=i.customer_id WHERE i.id=?""",
        (invoice_id,),
    ).fetchone()
    if not inv:
        raise ValueError("invoice not found")
    balance = invoice_total(conn, invoice_id) - invoice_paid(conn, invoice_id)
    days = max(0, (today() - _parse_date(inv["due_date"])).days)
    message = (
        f"Hello {inv['customer_name']}, a friendly reminder that invoice {inv['number']} "
        f"for AED {balance:,.2f} was due on {inv['due_date']}"
        + (f" ({days} days ago)" if days else "")
        + ". Please arrange payment or reply if you need anything from us. Thank you."
    )
    cur = conn.execute(
        "INSERT INTO reminders(invoice_id,channel,message) VALUES(?,?,?)",
        (invoice_id, channel, message),
    )
    conn.commit()
    return {"id": cur.lastrowid, "message": message, "channel": channel,
            "to": inv["customer_email"]}


# ------------------------------------------- 2. spreadsheet replacement
IMPORT_SPECS = {
    "customers": {
        "required": ["name"],
        "fields": ["name", "email", "phone", "city", "payment_terms_days"],
    },
    "products": {
        "required": ["sku", "name"],
        "fields": ["sku", "name", "category", "unit_cost", "unit_price",
                   "stock_qty", "reorder_point", "reorder_qty"],
    },
    "leads": {
        "required": ["name"],
        "fields": ["name", "company", "email", "phone", "source", "value"],
    },
}
NUMERIC_FIELDS = {"payment_terms_days", "unit_cost", "unit_price", "stock_qty",
                  "reorder_point", "reorder_qty", "value"}
INTEGER_FIELDS = {"payment_terms_days", "stock_qty", "reorder_point", "reorder_qty"}


def import_csv(conn, kind, text):
    """Import CSV with per-row validation; returns imported count + errors."""
    if kind not in IMPORT_SPECS:
        raise ValueError(f"unknown import type: {kind}")
    spec = IMPORT_SPECS[kind]
    reader = csv.DictReader(io.StringIO(text.strip()))
    if not reader.fieldnames:
        return {"imported": 0, "errors": [{"row": 0, "error": "empty CSV / missing header"}]}
    headers = [h.strip().lower() for h in reader.fieldnames]
    missing = [f for f in spec["required"] if f not in headers]
    if missing:
        return {"imported": 0,
                "errors": [{"row": 0, "error": f"missing required columns: {', '.join(missing)}"}]}
    imported, errors = 0, []
    for lineno, raw in enumerate(reader, start=2):
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
        problem = None
        for field in spec["required"]:
            if not row.get(field):
                problem = f"'{field}' is required"
        if not problem and row.get("email") and not EMAIL_RE.match(row["email"]):
            problem = f"invalid email: {row['email']}"
        values = {}
        if not problem:
            for field in spec["fields"]:
                value = row.get(field, "")
                if field in NUMERIC_FIELDS and value:
                    try:
                        number = float(value)
                        if number < 0 or number != number:  # negative or NaN
                            raise ValueError
                        if field in INTEGER_FIELDS:
                            if number != int(number):
                                raise ValueError
                            number = int(number)
                    except (ValueError, OverflowError):
                        kind_txt = "a whole number" if field in INTEGER_FIELDS else "a number"
                        problem = f"'{field}' must be {kind_txt} \u2265 0, got '{value}'"
                        break
                    values[field] = number
                elif value:
                    values[field] = value
        if problem:
            errors.append({"row": lineno, "error": problem})
            continue
        try:
            cols = ", ".join(values)
            marks = ", ".join("?" for _ in values)
            if kind == "leads":
                cols += ", last_activity"
                marks += ", date('now')"
            cur = conn.execute(f"INSERT INTO {kind}({cols}) VALUES({marks})",
                               list(values.values()))
            if kind == "products" and values.get("stock_qty"):
                conn.execute(  # keep the stock ledger consistent with opening stock
                    "INSERT INTO stock_movements(product_id,delta,reason) VALUES(?,?,?)",
                    (cur.lastrowid, values["stock_qty"], "opening stock (import)"))
            imported += 1
        except Exception as exc:  # e.g. duplicate SKU
            errors.append({"row": lineno, "error": str(exc)})
    conn.commit()
    return {"imported": imported, "errors": errors}


def export_csv(conn, kind):
    if kind not in IMPORT_SPECS:
        raise ValueError(f"unknown export type: {kind}")
    fields = IMPORT_SPECS[kind]["fields"]
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(fields)
    for row in rows(conn.execute(f"SELECT {', '.join(fields)} FROM {kind} ORDER BY id")):
        writer.writerow([row[f] if row[f] is not None else "" for f in fields])
    return out.getvalue()


# ------------------------------------------------------------ 3. CRM
def list_leads(conn, as_of=None):
    as_of = as_of or today()
    leads = rows(conn.execute("SELECT * FROM leads ORDER BY created_at DESC, id DESC"))
    for lead in leads:
        follow = _parse_date(lead["next_follow_up"])
        lead["follow_up_overdue"] = bool(
            follow and follow < as_of and lead["stage"] not in ("won", "lost"))
    return leads


def create_lead(conn, data):
    if not data.get("name"):
        raise ValueError("lead name is required")
    stage = data.get("stage", "new")
    if stage not in LEAD_STAGES:
        raise ValueError(f"invalid stage: {stage}")
    cur = conn.execute(
        """INSERT INTO leads(name,company,email,phone,source,stage,value,
           next_follow_up,last_activity) VALUES(?,?,?,?,?,?,?,?,date('now'))""",
        (data["name"], data.get("company"), data.get("email"), data.get("phone"),
         data.get("source", "website"), stage, float(data.get("value", 0)),
         data.get("next_follow_up")),
    )
    conn.execute("INSERT INTO activities(lead_id,kind,note) VALUES(?,?,?)",
                 (cur.lastrowid, "created", f"Lead created at stage '{stage}'."))
    conn.commit()
    return cur.lastrowid


def set_lead_stage(conn, lead_id, stage, next_follow_up=None):
    if stage not in LEAD_STAGES:
        raise ValueError(f"invalid stage: {stage}")
    conn.execute(
        "UPDATE leads SET stage=?, last_activity=date('now'), "
        "next_follow_up=COALESCE(?, next_follow_up) WHERE id=?",
        (stage, next_follow_up, lead_id),
    )
    conn.execute("INSERT INTO activities(lead_id,kind,note) VALUES(?,?,?)",
                 (lead_id, "stage", f"Stage changed to '{stage}'."))
    conn.commit()


def lead_stats(conn):
    stats = {s: {"count": 0, "value": 0.0} for s in LEAD_STAGES}
    for row in rows(conn.execute(
            "SELECT stage, COUNT(*) c, COALESCE(SUM(value),0) v FROM leads GROUP BY stage")):
        stats[row["stage"]] = {"count": row["c"], "value": round(row["v"], 2)}
    closed = stats["won"]["count"] + stats["lost"]["count"]
    stats["conversion_rate"] = round(100 * stats["won"]["count"] / closed, 1) if closed else 0.0
    stats["open_pipeline_value"] = round(
        sum(stats[s]["value"] for s in ["new", "contacted", "qualified", "quoted"]), 2)
    return stats


# -------------------------------------------------------- 4. inventory
def list_products(conn):
    products = rows(conn.execute(
        """SELECT p.*, s.name supplier_name FROM products p
           LEFT JOIN suppliers s ON s.id=p.supplier_id ORDER BY p.sku"""))
    for p in products:
        p["low_stock"] = p["stock_qty"] <= p["reorder_point"]
        p["stock_value"] = round(p["stock_qty"] * p["unit_cost"], 2)
    return products


def adjust_stock(conn, product_id, delta, reason, commit=True):
    product = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
    if not product:
        raise ValueError("product not found")
    new_qty = product["stock_qty"] + int(delta)
    if new_qty < 0:
        raise ValueError("stock cannot go below zero")
    conn.execute("UPDATE products SET stock_qty=? WHERE id=?", (new_qty, product_id))
    conn.execute("INSERT INTO stock_movements(product_id,delta,reason) VALUES(?,?,?)",
                 (product_id, int(delta), reason))
    if commit:
        conn.commit()
    return new_qty


def create_purchase_order(conn, supplier_id, items, status="draft"):
    if not items:
        raise ValueError("a purchase order needs at least one item")
    count = conn.execute("SELECT COUNT(*) c FROM purchase_orders").fetchone()["c"]
    number = f"PO-{2001 + count}"
    while conn.execute("SELECT 1 FROM purchase_orders WHERE number=?", (number,)).fetchone():
        count += 1
        number = f"PO-{2001 + count}"
    supplier = conn.execute(
        "SELECT lead_time_days FROM suppliers WHERE id=?", (supplier_id,)).fetchone()
    lead = supplier["lead_time_days"] if supplier else 7
    cur = conn.execute(
        "INSERT INTO purchase_orders(number,supplier_id,status,expected_date) VALUES(?,?,?,?)",
        (number, supplier_id, status, (today() + timedelta(days=lead or 7)).isoformat()),
    )
    po_id = cur.lastrowid
    for item in items:
        product = conn.execute(
            "SELECT unit_cost FROM products WHERE id=?", (item["product_id"],)).fetchone()
        if not product:
            raise ValueError(f"product {item['product_id']} not found")
        if int(item["qty"]) <= 0:
            raise ValueError("quantity must be positive")
        conn.execute(
            "INSERT INTO po_items(po_id,product_id,qty,unit_cost) VALUES(?,?,?,?)",
            (po_id, item["product_id"], int(item["qty"]),
             float(item.get("unit_cost", product["unit_cost"] if product else 0))),
        )
    conn.commit()
    return po_id


def receive_purchase_order(conn, po_id):
    po = conn.execute("SELECT * FROM purchase_orders WHERE id=?", (po_id,)).fetchone()
    if not po:
        raise ValueError("purchase order not found")
    if po["status"] == "received":
        raise ValueError("purchase order already received")
    if po["status"] == "cancelled":
        raise ValueError("purchase order is cancelled")
    for item in rows(conn.execute("SELECT * FROM po_items WHERE po_id=?", (po_id,))):
        # one transaction: either the whole PO is received or nothing is
        adjust_stock(conn, item["product_id"], item["qty"], f"received {po['number']}",
                     commit=False)
    conn.execute("UPDATE purchase_orders SET status='received' WHERE id=?", (po_id,))
    conn.commit()
    return po["number"]


def list_purchase_orders(conn):
    orders = rows(conn.execute(
        """SELECT po.*, s.name supplier_name FROM purchase_orders po
           LEFT JOIN suppliers s ON s.id=po.supplier_id ORDER BY po.id DESC"""))
    for po in orders:
        po["items"] = rows(conn.execute(
            """SELECT pi.*, p.sku, p.name product_name FROM po_items pi
               JOIN products p ON p.id=pi.product_id WHERE pi.po_id=?""", (po["id"],)))
        po["total"] = round(sum(i["qty"] * i["unit_cost"] for i in po["items"]), 2)
    return orders


# --------------------------------------- 5. dashboard + automation
def dashboard(conn, as_of=None):
    as_of = as_of or today()
    invoices = list_invoices(conn, as_of)
    leads = list_leads(conn, as_of)
    products = list_products(conn)
    revenue_paid = round(sum(i["paid"] for i in invoices), 2)
    return {
        "revenue_collected": revenue_paid,
        "receivables_outstanding": round(sum(i["balance"] for i in invoices
                                             if i["balance"] > 0), 2),
        "overdue_invoices": sum(1 for i in invoices if i["status"] == "overdue"),
        "ar_aging": ar_aging(conn, as_of, invoices),
        "cashflow": cashflow_outlook(conn, as_of, invoices),
        "pipeline": lead_stats(conn),
        "overdue_follow_ups": sum(1 for l in leads if l["follow_up_overdue"]),
        "low_stock_count": sum(1 for p in products if p["low_stock"]),
        "inventory_value": round(sum(p["stock_value"] for p in products), 2),
        "open_tasks": conn.execute(
            "SELECT COUNT(*) c FROM tasks WHERE status='open'").fetchone()["c"],
        "customers": conn.execute("SELECT COUNT(*) c FROM customers").fetchone()["c"],
    }


def _add_task(conn, title, kind, ref_type, ref_id, due=None):
    cur = conn.execute(
        """INSERT OR IGNORE INTO tasks(title,kind,ref_type,ref_id,due_date)
           VALUES(?,?,?,?,?)""",
        (title, kind, ref_type, ref_id, due or today().isoformat()),
    )
    return cur.rowcount > 0


def run_automations(conn, as_of=None, overdue_days=3, idle_lead_days=5):
    """Rules engine. Idempotent: open tasks are de-duplicated by kind+ref."""
    as_of = as_of or today()
    actions = []

    # Rule 1: invoice overdue >= X days -> reminder queued + chase task
    for inv in list_invoices(conn, as_of):
        if inv["balance"] > 0 and inv["days_overdue"] >= overdue_days:
            if _add_task(conn, f"Chase payment for {inv['number']} "
                               f"({inv['customer_name']}, AED {inv['balance']:,.2f}, "
                               f"{inv['days_overdue']}d overdue)",
                         "invoice_chase", "invoice", inv["id"]):
                reminder = queue_reminder(conn, inv["id"])
                actions.append(f"Queued payment reminder for {inv['number']} "
                               f"to {reminder['to']}")

    # Rule 2: stock at/below reorder point -> draft PO + task
    for product in list_products(conn):
        if product["low_stock"]:
            existing = conn.execute(
                """SELECT po.id FROM purchase_orders po JOIN po_items pi ON pi.po_id=po.id
                   WHERE pi.product_id=? AND po.status IN ('draft','sent')""",
                (product["id"],),
            ).fetchone()
            if not existing:
                po_id = create_purchase_order(
                    conn, product["supplier_id"],
                    [{"product_id": product["id"], "qty": product["reorder_qty"]}],
                    status="draft")
                po = conn.execute("SELECT number FROM purchase_orders WHERE id=?",
                                  (po_id,)).fetchone()
                _add_task(conn, f"Review draft {po['number']}: reorder "
                                f"{product['reorder_qty']} x {product['sku']} "
                                f"({product['name']}, {product['stock_qty']} left)",
                          "reorder", "product", product["id"])
                actions.append(f"Created draft {po['number']} for low stock "
                               f"{product['sku']}")

    # Rule 3: lead idle >= X days or follow-up overdue -> follow-up task
    for lead in list_leads(conn, as_of):
        if lead["stage"] in ("won", "lost"):
            continue
        last = _parse_date(lead["last_activity"]) or as_of
        idle = (as_of - last).days
        if lead["follow_up_overdue"] or idle >= idle_lead_days:
            if _add_task(conn, f"Follow up {lead['name']} ({lead['company'] or '—'}) "
                               f"— stage {lead['stage']}, idle {idle}d, "
                               f"value AED {lead['value']:,.0f}",
                         "lead_follow_up", "lead", lead["id"]):
                actions.append(f"Created follow-up task for lead {lead['name']}")

    for action in actions:
        conn.execute("INSERT INTO automation_log(rule,action) VALUES(?,?)",
                     ("run_automations", action))
    conn.commit()
    return {"actions": actions, "count": len(actions)}
