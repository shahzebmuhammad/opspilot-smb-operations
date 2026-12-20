#!/usr/bin/env python3
"""OpsPilot — SMB Operations Platform.

Run:  python3 app.py            (http://localhost:8000)
Demo login: admin / admin123   (staff / staff123)

Standard library only: http.server + sqlite3. See README.md for the
problem research, feature map, and REST API documentation.
"""
import json
import os
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import db
import services

BASE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(BASE, "static")
PORT = int(os.environ.get("PORT", "8000"))

MIME = {".html": "text/html; charset=utf-8", ".css": "text/css",
        ".js": "application/javascript", ".svg": "image/svg+xml"}


class Handler(BaseHTTPRequestHandler):
    conn = None  # set in main(); one connection guarded by ThreadingHTTPServer + WAL-less sqlite is fine for demo scale, but we open per-request below

    def log_message(self, fmt, *args):  # quieter logs
        pass

    # ---------------------------------------------------------- helpers
    def _db(self):
        return db.connect()

    def _send(self, code, body, content_type="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            return json.loads(raw or b"{}")
        except json.JSONDecodeError:
            return {}

    def _body_text(self):
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length).decode("utf-8", "replace") if length else ""

    def _current_user(self, conn):
        cookie = self.headers.get("Cookie") or ""
        token = None
        for part in cookie.split(";"):
            if part.strip().startswith("session="):
                token = part.strip().split("=", 1)[1]
        if not token:
            auth = self.headers.get("Authorization") or ""
            if auth.startswith("Bearer "):
                token = auth[7:]
        if not token:
            return None
        row = conn.execute(
            """SELECT u.id,u.username,u.role,u.display_name FROM sessions s
               JOIN users u ON u.id=s.user_id WHERE s.token=?""", (token,)
        ).fetchone()
        return dict(row) if row else None

    def _require_user(self, conn, admin_only=False):
        user = self._current_user(conn)
        if not user:
            self._send(401, {"error": "login required"})
            return None
        if admin_only and user["role"] != "admin":
            self._send(403, {"error": "admin role required"})
            return None
        return user

    # -------------------------------------------------------------- GET
    def do_GET(self):
        path = urlparse(self.path).path
        conn = self._db()
        try:
            if path in ("/", "/index.html"):
                return self._static("index.html")
            if path.startswith("/static/"):
                return self._static(path[len("/static/"):])
            if path == "/api/health":
                return self._send(200, {"status": "ok", "app": "OpsPilot"})
            if not path.startswith("/api/"):
                return self._send(404, {"error": "not found"})
            if not self._require_user(conn):
                return
            routes = {
                "/api/me": lambda: self._current_user(conn),
                "/api/dashboard": lambda: services.dashboard(conn),
                "/api/customers": lambda: services.rows(conn.execute(
                    "SELECT * FROM customers ORDER BY name")),
                "/api/suppliers": lambda: services.rows(conn.execute(
                    "SELECT * FROM suppliers ORDER BY name")),
                "/api/invoices": lambda: services.list_invoices(conn),
                "/api/reminders": lambda: services.rows(conn.execute(
                    "SELECT * FROM reminders ORDER BY id DESC")),
                "/api/leads": lambda: services.list_leads(conn),
                "/api/leads/stats": lambda: services.lead_stats(conn),
                "/api/products": lambda: services.list_products(conn),
                "/api/stock-movements": lambda: services.rows(conn.execute(
                    """SELECT sm.*, p.sku FROM stock_movements sm
                       JOIN products p ON p.id=sm.product_id ORDER BY sm.id DESC LIMIT 100""")),
                "/api/purchase-orders": lambda: services.list_purchase_orders(conn),
                "/api/tasks": lambda: services.rows(conn.execute(
                    "SELECT * FROM tasks ORDER BY status, due_date, id DESC")),
                "/api/automation-log": lambda: services.rows(conn.execute(
                    "SELECT * FROM automation_log ORDER BY id DESC LIMIT 100")),
                "/api/activities": lambda: services.rows(conn.execute(
                    "SELECT * FROM activities ORDER BY id DESC LIMIT 100")),
            }
            if path in routes:
                return self._send(200, routes[path]())
            if path.startswith("/api/export/") and path.endswith(".csv"):
                kind = path[len("/api/export/"):-4]
                return self._send(200, services.export_csv(conn, kind), "text/csv")
            return self._send(404, {"error": "not found"})
        except ValueError as exc:
            return self._send(400, {"error": str(exc)})
        finally:
            conn.close()

    def _static(self, name):
        safe = os.path.normpath(os.path.join(STATIC, name))
        if not safe.startswith(STATIC) or not os.path.isfile(safe):
            return self._send(404, {"error": "not found"})
        ext = os.path.splitext(safe)[1]
        with open(safe, "rb") as fh:
            return self._send(200, fh.read(), MIME.get(ext, "application/octet-stream"))

    # ------------------------------------------------------------- POST
    def do_POST(self):
        path = urlparse(self.path).path
        conn = self._db()
        try:
            if path == "/api/login":
                data = self._body_json()
                user = services.authenticate(conn, data.get("username", ""),
                                             data.get("password", ""))
                if not user:
                    return self._send(401, {"error": "invalid username or password"})
                token = secrets.token_urlsafe(32)
                conn.execute("INSERT INTO sessions(token,user_id) VALUES(?,?)",
                             (token, user["id"]))
                conn.commit()
                body = json.dumps({"user": {k: user[k] for k in
                                            ("id", "username", "role", "display_name")},
                                   "token": token}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Set-Cookie", f"session={token}; Path=/; HttpOnly")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if path == "/api/logout":
                user = self._current_user(conn)
                if user:
                    conn.execute("DELETE FROM sessions WHERE user_id=?", (user["id"],))
                    conn.commit()
                return self._send(200, {"ok": True})

            user = self._require_user(conn)
            if not user:
                return

            if path == "/api/customers":
                data = self._body_json()
                if not data.get("name"):
                    return self._send(400, {"error": "name is required"})
                cur = conn.execute(
                    "INSERT INTO customers(name,email,phone,city,payment_terms_days) "
                    "VALUES(?,?,?,?,?)",
                    (data["name"], data.get("email"), data.get("phone"),
                     data.get("city"), int(data.get("payment_terms_days", 30))))
                conn.commit()
                return self._send(201, {"id": cur.lastrowid})

            if path == "/api/invoices":
                data = self._body_json()
                inv_id = services.create_invoice(
                    conn, data["customer_id"], data.get("items", []),
                    data.get("issue_date"), data.get("due_date"), data.get("notes"))
                return self._send(201, {"id": inv_id})

            if path.startswith("/api/invoices/") and path.endswith("/pay"):
                inv_id = int(path.split("/")[3])
                data = self._body_json()
                status = services.record_payment(conn, inv_id, float(data["amount"]),
                                                 data.get("paid_on"),
                                                 data.get("method", "bank transfer"))
                return self._send(200, {"status": status})

            if path.startswith("/api/invoices/") and path.endswith("/remind"):
                inv_id = int(path.split("/")[3])
                data = self._body_json()
                return self._send(201, services.queue_reminder(
                    conn, inv_id, data.get("channel", "email")))

            if path == "/api/leads":
                lead_id = services.create_lead(conn, self._body_json())
                return self._send(201, {"id": lead_id})

            if path.startswith("/api/leads/") and path.endswith("/stage"):
                lead_id = int(path.split("/")[3])
                data = self._body_json()
                services.set_lead_stage(conn, lead_id, data["stage"],
                                        data.get("next_follow_up"))
                return self._send(200, {"ok": True})

            if path == "/api/products":
                data = self._body_json()
                cur = conn.execute(
                    """INSERT INTO products(sku,name,category,unit_cost,unit_price,
                       stock_qty,reorder_point,reorder_qty,supplier_id)
                       VALUES(?,?,?,?,?,?,?,?,?)""",
                    (data["sku"], data["name"], data.get("category"),
                     float(data.get("unit_cost", 0)), float(data.get("unit_price", 0)),
                     int(data.get("stock_qty", 0)), int(data.get("reorder_point", 10)),
                     int(data.get("reorder_qty", 50)), data.get("supplier_id")))
                if int(data.get("stock_qty", 0)):
                    conn.execute(
                        "INSERT INTO stock_movements(product_id,delta,reason) VALUES(?,?,?)",
                        (cur.lastrowid, int(data["stock_qty"]), "opening stock"))
                conn.commit()
                return self._send(201, {"id": cur.lastrowid})

            if path.startswith("/api/products/") and path.endswith("/adjust"):
                product_id = int(path.split("/")[3])
                data = self._body_json()
                qty = services.adjust_stock(conn, product_id, int(data["delta"]),
                                            data.get("reason", "manual adjustment"))
                return self._send(200, {"stock_qty": qty})

            if path == "/api/purchase-orders":
                data = self._body_json()
                po_id = services.create_purchase_order(
                    conn, data.get("supplier_id"), data.get("items", []),
                    data.get("status", "draft"))
                return self._send(201, {"id": po_id})

            if path.startswith("/api/purchase-orders/") and path.endswith("/receive"):
                po_id = int(path.split("/")[3])
                return self._send(200, {"received": services.receive_purchase_order(conn, po_id)})

            if path.startswith("/api/tasks/") and path.endswith("/done"):
                task_id = int(path.split("/")[3])
                conn.execute("UPDATE tasks SET status='done' WHERE id=?", (task_id,))
                conn.commit()
                return self._send(200, {"ok": True})

            if path == "/api/automations/run":
                if user["role"] != "admin":
                    return self._send(403, {"error": "admin role required"})
                data = self._body_json()
                return self._send(200, services.run_automations(
                    conn,
                    overdue_days=int(data.get("overdue_days", 3)),
                    idle_lead_days=int(data.get("idle_lead_days", 5))))

            if path.startswith("/api/import/"):
                kind = path[len("/api/import/"):]
                return self._send(200, services.import_csv(conn, kind, self._body_text()))

            return self._send(404, {"error": "not found"})
        except (ValueError, KeyError) as exc:
            return self._send(400, {"error": str(exc)})
        finally:
            conn.close()


def main():
    conn = db.init_db()
    conn.close()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"OpsPilot running at http://localhost:{PORT}  (demo login: admin / admin123)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
