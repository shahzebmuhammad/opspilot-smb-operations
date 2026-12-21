"""Database layer for OpsPilot: SQLite schema, seeding, and helpers.

Only the Python standard library is used, so the whole platform runs
anywhere Python 3.10+ is available:  python3 app.py
"""
import hashlib
import os
import secrets
import sqlite3
from datetime import date, timedelta

DB_PATH = os.environ.get(
    "OPSPILOT_DB",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "opspilot.db"),
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    salt TEXT NOT NULL,
    iterations INTEGER NOT NULL DEFAULT 120000,
    role TEXT NOT NULL DEFAULT 'staff' CHECK (role IN ('admin','staff')),
    display_name TEXT
);
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS customers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT, phone TEXT, city TEXT,
    payment_terms_days INTEGER NOT NULL DEFAULT 30,
    created_at TEXT NOT NULL DEFAULT (date('now'))
);
CREATE TABLE IF NOT EXISTS suppliers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL, email TEXT, phone TEXT, lead_time_days INTEGER DEFAULT 7
);
CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sku TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    category TEXT,
    unit_cost REAL NOT NULL DEFAULT 0,
    unit_price REAL NOT NULL DEFAULT 0,
    stock_qty INTEGER NOT NULL DEFAULT 0,
    reorder_point INTEGER NOT NULL DEFAULT 10,
    reorder_qty INTEGER NOT NULL DEFAULT 50,
    supplier_id INTEGER REFERENCES suppliers(id)
);
CREATE TABLE IF NOT EXISTS invoices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    number TEXT UNIQUE NOT NULL,
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    issue_date TEXT NOT NULL,
    due_date TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'sent'
        CHECK (status IN ('draft','sent','partial','paid','overdue','cancelled')),
    notes TEXT
);
CREATE TABLE IF NOT EXISTS invoice_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
    description TEXT NOT NULL,
    qty REAL NOT NULL DEFAULT 1,
    unit_price REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id),
    amount REAL NOT NULL,
    paid_on TEXT NOT NULL,
    method TEXT DEFAULT 'bank transfer'
);
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id),
    channel TEXT NOT NULL DEFAULT 'email',
    message TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    status TEXT NOT NULL DEFAULT 'queued'
);
CREATE TABLE IF NOT EXISTS leads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL, company TEXT, email TEXT, phone TEXT,
    source TEXT DEFAULT 'website',
    stage TEXT NOT NULL DEFAULT 'new'
        CHECK (stage IN ('new','contacted','qualified','quoted','won','lost')),
    value REAL NOT NULL DEFAULT 0,
    next_follow_up TEXT,
    last_activity TEXT,
    created_at TEXT NOT NULL DEFAULT (date('now'))
);
CREATE TABLE IF NOT EXISTS activities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id INTEGER REFERENCES leads(id),
    kind TEXT NOT NULL, note TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS stock_movements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER NOT NULL REFERENCES products(id),
    delta INTEGER NOT NULL,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS purchase_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    number TEXT UNIQUE NOT NULL,
    supplier_id INTEGER REFERENCES suppliers(id),
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft','sent','received','cancelled')),
    created_at TEXT NOT NULL DEFAULT (date('now')),
    expected_date TEXT
);
CREATE TABLE IF NOT EXISTS po_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    po_id INTEGER NOT NULL REFERENCES purchase_orders(id) ON DELETE CASCADE,
    product_id INTEGER NOT NULL REFERENCES products(id),
    qty INTEGER NOT NULL,
    unit_cost REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'general',
    ref_type TEXT, ref_id INTEGER,
    due_date TEXT,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','done')),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
-- Only one OPEN task per (kind, ref): finished tasks must not block new ones
-- and several finished tasks for the same reference may coexist.
CREATE UNIQUE INDEX IF NOT EXISTS ux_tasks_open
    ON tasks(kind, ref_type, ref_id) WHERE status='open';
CREATE TABLE IF NOT EXISTS automation_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule TEXT NOT NULL, action TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def connect(path=None):
    conn = sqlite3.connect(path or DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


PBKDF2_ITERATIONS = int(os.environ.get("OPSPILOT_PBKDF2_ITERATIONS", "600000"))


def hash_password(password, salt=None, iterations=None):
    salt = salt or secrets.token_hex(16)
    iterations = iterations or PBKDF2_ITERATIONS
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), iterations)
    return digest.hex(), salt


def verify_password(password, password_hash, salt, iterations=120_000):
    candidate, _ = hash_password(password, salt, iterations)
    return secrets.compare_digest(candidate, password_hash)


def _migrate(conn):
    """Bring databases created by older versions up to the current schema."""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(users)")}
    if "iterations" not in cols:  # legacy hashes used 120k iterations
        conn.execute("ALTER TABLE users ADD COLUMN iterations INTEGER NOT NULL DEFAULT 120000")
    # tasks used UNIQUE(kind, ref_type, ref_id, status), which crashed when a second
    # task for the same reference was marked done. Rebuild without it.
    sql = conn.execute("SELECT sql FROM sqlite_master WHERE name='tasks'").fetchone()
    if sql and "UNIQUE(" in sql["sql"]:
        conn.executescript("""
            ALTER TABLE tasks RENAME TO tasks_old;
            CREATE TABLE tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                kind TEXT NOT NULL DEFAULT 'general',
                ref_type TEXT, ref_id INTEGER,
                due_date TEXT,
                status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','done')),
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            INSERT INTO tasks(id,title,kind,ref_type,ref_id,due_date,status,created_at)
                SELECT id,title,kind,ref_type,ref_id,due_date,status,created_at FROM tasks_old;
            DROP TABLE tasks_old;
            CREATE UNIQUE INDEX IF NOT EXISTS ux_tasks_open
                ON tasks(kind, ref_type, ref_id) WHERE status='open';
        """)
    conn.commit()


def init_db(path=None, seed=True):
    conn = connect(path)
    # executescript on an old DB would fail on the new index before _migrate runs
    has_tasks = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE name='tasks'").fetchone()
    if has_tasks:
        _migrate(conn)
    conn.executescript(SCHEMA)
    _migrate(conn)
    if (path or DB_PATH) != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    conn.commit()
    if seed and conn.execute("SELECT COUNT(*) c FROM users").fetchone()["c"] == 0:
        seed_demo(conn)
    return conn


def _d(offset_days):
    return (date.today() + timedelta(days=offset_days)).isoformat()


def seed_demo(conn):
    """Realistic demo data: a Dubai trading company (fictional)."""
    # Override the well-known demo passwords for anything that is not a local demo.
    for username, password, role, name in [
        ("admin", os.environ.get("OPSPILOT_ADMIN_PASSWORD", "admin123"), "admin",
         "Muhammad Shahzeb Malik"),
        ("staff", os.environ.get("OPSPILOT_STAFF_PASSWORD", "staff123"), "staff",
         "Operations Staff"),
    ]:
        pw_hash, salt = hash_password(password)
        conn.execute(
            "INSERT INTO users(username,password_hash,salt,iterations,role,display_name) "
            "VALUES(?,?,?,?,?,?)",
            (username, pw_hash, salt, PBKDF2_ITERATIONS, role, name),
        )

    customers = [
        ("Al Noor Retail Group", "accounts@alnoor.example", "+971 4 555 0101", "Dubai", 30),
        ("Gulf Build Contracting", "finance@gulfbuild.example", "+971 4 555 0102", "Dubai", 45),
        ("Sharjah Mart LLC", "payables@sharjahmart.example", "+971 6 555 0103", "Sharjah", 30),
        ("Emirates Hospitality Supplies", "ap@ehs.example", "+971 4 555 0104", "Abu Dhabi", 30),
        ("Desert Rose Interiors", "hello@desertrose.example", "+971 4 555 0105", "Dubai", 15),
        ("Palm Logistics FZE", "billing@palmlog.example", "+971 4 555 0106", "Jebel Ali", 60),
    ]
    cust_ids = []
    for c in customers:
        cur = conn.execute(
            "INSERT INTO customers(name,email,phone,city,payment_terms_days) VALUES(?,?,?,?,?)", c
        )
        cust_ids.append(cur.lastrowid)

    suppliers = [
        ("Shenzhen Bright Trading", "sales@bright.example", "+86 755 555 010", 21),
        ("RAK Ceramics Distribution", "orders@rakdist.example", "+971 7 555 011", 7),
        ("Gulf Packaging Co", "sales@gulfpack.example", "+971 4 555 012", 5),
    ]
    sup_ids = []
    for s in suppliers:
        cur = conn.execute(
            "INSERT INTO suppliers(name,email,phone,lead_time_days) VALUES(?,?,?,?)", s
        )
        sup_ids.append(cur.lastrowid)

    # sku, name, category, cost, price, stock, reorder_point, reorder_qty, supplier idx
    products = [
        ("SKU-1001", "LED Panel Light 60x60", "Lighting", 42, 78, 240, 60, 200, 0),
        ("SKU-1002", "Ceramic Floor Tile 60x60 (box)", "Tiles", 55, 96, 38, 50, 150, 1),
        ("SKU-1003", "Packing Carton Large (pack of 25)", "Packaging", 18, 34, 12, 40, 200, 2),
        ("SKU-1004", "Stainless Steel Water Bottle 1L", "Homeware", 9, 24, 860, 150, 500, 0),
        ("SKU-1005", "Office Chair Ergonomic", "Furniture", 210, 399, 27, 15, 40, 0),
        ("SKU-1006", "A4 Copy Paper (box of 5 reams)", "Office", 46, 72, 9, 30, 120, 2),
        ("SKU-1007", "Wall Paint Matte White 20L", "Paint", 88, 145, 64, 25, 80, 1),
        ("SKU-1008", "USB-C Charging Cable 2m", "Electronics", 4, 15, 1500, 300, 1000, 0),
    ]
    for sku, name, cat, cost, price, stock, rp, rq, si in products:
        cur = conn.execute(
            """INSERT INTO products(sku,name,category,unit_cost,unit_price,stock_qty,
               reorder_point,reorder_qty,supplier_id) VALUES(?,?,?,?,?,?,?,?,?)""",
            (sku, name, cat, cost, price, stock, rp, rq, sup_ids[si]),
        )
        conn.execute(
            "INSERT INTO stock_movements(product_id,delta,reason) VALUES(?,?,?)",
            (cur.lastrowid, stock, "opening stock"),
        )

    # Invoices spread across aging buckets: (customer idx, issued, due, items, paid)
    invoice_seed = [
        (0, -12, 18, [("LED Panel Light 60x60 x120", 120, 78)], 0),
        (1, -50, -5, [("Ceramic Floor Tile x300 boxes", 300, 96)], 10000),
        (2, -75, -45, [("A4 Copy Paper x200 boxes", 200, 72), ("Packing Cartons x100", 100, 34)], 0),
        (3, -125, -95, [("Office Chair Ergonomic x40", 40, 399)], 5000),
        (4, -6, 9, [("Wall Paint Matte White x30", 30, 145)], 4350),
        (5, -20, 40, [("USB-C Cable x2000", 2000, 15)], 0),
        (0, -35, -5, [("Stainless Steel Bottle x500", 500, 24)], 0),
        (1, -3, 42, [("LED Panel Light x80", 80, 78)], 0),
    ]
    for i, (ci, issued, due, items, paid) in enumerate(invoice_seed, start=1):
        total = sum(q * p for _, q, p in items)
        status = "paid" if paid >= total else ("partial" if paid > 0 else "sent")
        cur = conn.execute(
            "INSERT INTO invoices(number,customer_id,issue_date,due_date,status) VALUES(?,?,?,?,?)",
            (f"INV-{1000+i}", cust_ids[ci], _d(issued), _d(due), status),
        )
        inv_id = cur.lastrowid
        for desc, qty, price in items:
            conn.execute(
                "INSERT INTO invoice_items(invoice_id,description,qty,unit_price) VALUES(?,?,?,?)",
                (inv_id, desc, qty, price),
            )
        if paid:
            conn.execute(
                "INSERT INTO payments(invoice_id,amount,paid_on,method) VALUES(?,?,?,?)",
                (inv_id, paid, _d(due - 2), "bank transfer"),
            )

    leads = [
        ("Sara Khan", "Bloom Cafe Chain", "sara@bloomcafe.example", "+971 50 555 0201",
         "instagram", "new", 8500, -1, -3),
        ("Omar Farouk", "Farouk Fit Gyms", "omar@faroukfit.example", "+971 55 555 0202",
         "referral", "contacted", 22000, 0, -6),
        ("Priya Nair", "Nair Dental Clinics", "priya@nairdental.example", "+971 52 555 0203",
         "website", "qualified", 36000, 2, -2),
        ("Ahmed Saleh", "Saleh Auto Parts", "ahmed@salehauto.example", "+971 56 555 0204",
         "whatsapp", "quoted", 54000, -2, -9),
        ("Lena Thomas", "Thomas Events", "lena@thomasevents.example", "+971 58 555 0205",
         "website", "won", 17500, None, -1),
        ("Yusuf Ali", "Ali Textiles", "yusuf@alitextiles.example", "+971 50 555 0206",
         "exhibition", "lost", 12000, None, -20),
        ("Maha Ibrahim", "Ibrahim Pharmacies", "maha@ibrahimpharm.example", "+971 54 555 0207",
         "referral", "new", 29000, 1, -1),
    ]
    for name, comp, email, phone, src, stage, value, follow, last in leads:
        cur = conn.execute(
            """INSERT INTO leads(name,company,email,phone,source,stage,value,
               next_follow_up,last_activity,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (name, comp, email, phone, src, stage, value,
             _d(follow) if follow is not None else None, _d(last), _d(last - 2)),
        )
        conn.execute(
            "INSERT INTO activities(lead_id,kind,note) VALUES(?,?,?)",
            (cur.lastrowid, "note", f"Lead captured via {src}; stage set to {stage}."),
        )

    conn.commit()
