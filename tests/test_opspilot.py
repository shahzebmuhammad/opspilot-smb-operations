"""OpsPilot test suite — run: python3 -m unittest discover -s tests -v"""
import os
import sys
import unittest
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import db
import services


def d(offset):
    return (date.today() + timedelta(days=offset)).isoformat()


class OpsPilotTest(unittest.TestCase):
    def setUp(self):
        self.conn = db.init_db(":memory:", seed=True)

    def tearDown(self):
        self.conn.close()

    # auth ------------------------------------------------------------
    def test_auth_success_and_failure(self):
        self.assertIsNotNone(services.authenticate(self.conn, "admin", "admin123"))
        self.assertEqual(
            services.authenticate(self.conn, "admin", "admin123")["role"], "admin")
        self.assertIsNone(services.authenticate(self.conn, "admin", "wrong"))
        self.assertIsNone(services.authenticate(self.conn, "nobody", "admin123"))

    def test_passwords_are_hashed(self):
        row = self.conn.execute(
            "SELECT password_hash FROM users WHERE username='admin'").fetchone()
        self.assertNotIn("admin123", row["password_hash"])
        self.assertEqual(len(row["password_hash"]), 64)

    # invoicing / aging ------------------------------------------------
    def test_aging_buckets(self):
        self.assertEqual(services.aging_bucket(0), "current")
        self.assertEqual(services.aging_bucket(15), "1-30")
        self.assertEqual(services.aging_bucket(45), "31-60")
        self.assertEqual(services.aging_bucket(75), "61-90")
        self.assertEqual(services.aging_bucket(120), "90+")

    def test_seed_invoices_span_aging_buckets(self):
        aging = services.ar_aging(self.conn)
        for bucket in ["current", "1-30", "31-60", "90+"]:
            self.assertGreater(aging[bucket]["count"], 0, bucket)
            self.assertGreater(aging[bucket]["amount"], 0, bucket)

    def test_invoice_lifecycle_and_payment(self):
        cust = self.conn.execute("SELECT id FROM customers LIMIT 1").fetchone()["id"]
        inv_id = services.create_invoice(
            self.conn, cust, [{"description": "Consulting", "qty": 2, "unit_price": 500}],
            issue_date=d(-40), due_date=d(-10))
        inv = [i for i in services.list_invoices(self.conn) if i["id"] == inv_id][0]
        self.assertEqual(inv["total"], 1000)
        self.assertEqual(inv["status"], "overdue")
        self.assertEqual(inv["days_overdue"], 10)
        self.assertEqual(services.record_payment(self.conn, inv_id, 400), "overdue")
        self.assertEqual(services.record_payment(self.conn, inv_id, 600), "paid")
        inv = [i for i in services.list_invoices(self.conn) if i["id"] == inv_id][0]
        self.assertEqual(inv["balance"], 0)

    def test_cashflow_outlook(self):
        outlook = services.cashflow_outlook(self.conn)
        self.assertGreater(outlook["overdue_total"], 0)
        self.assertGreaterEqual(outlook["expected_next_30_days"],
                                outlook["expected_next_7_days"])

    def test_reminder_message(self):
        overdue = [i for i in services.list_invoices(self.conn)
                   if i["status"] == "overdue"][0]
        reminder = services.queue_reminder(self.conn, overdue["id"])
        self.assertIn(overdue["number"], reminder["message"])
        self.assertIn("AED", reminder["message"])

    # CSV import / export ----------------------------------------------
    def test_csv_import_validation(self):
        text = ("name,email,city\n"
                "Good Co,good@example.com,Dubai\n"
                ",missing-name@example.com,Dubai\n"
                "Bad Email,not-an-email,Sharjah\n")
        result = services.import_csv(self.conn, "customers", text)
        self.assertEqual(result["imported"], 1)
        self.assertEqual(len(result["errors"]), 2)
        self.assertEqual(result["errors"][0]["row"], 3)

    def test_csv_import_missing_columns(self):
        result = services.import_csv(self.conn, "products", "name\nWidget\n")
        self.assertEqual(result["imported"], 0)
        self.assertIn("sku", result["errors"][0]["error"])

    def test_csv_export_roundtrip(self):
        exported = services.export_csv(self.conn, "customers")
        self.assertIn("Al Noor Retail Group", exported)
        self.assertTrue(exported.startswith("name,email"))

    # CRM ---------------------------------------------------------------
    def test_lead_pipeline_and_stats(self):
        lead_id = services.create_lead(self.conn, {
            "name": "Test Lead", "company": "Test Co", "value": 10000,
            "next_follow_up": d(-1)})
        lead = [l for l in services.list_leads(self.conn) if l["id"] == lead_id][0]
        self.assertTrue(lead["follow_up_overdue"])
        services.set_lead_stage(self.conn, lead_id, "won")
        stats = services.lead_stats(self.conn)
        self.assertGreaterEqual(stats["won"]["count"], 2)
        self.assertGreater(stats["conversion_rate"], 0)
        with self.assertRaises(ValueError):
            services.set_lead_stage(self.conn, lead_id, "bogus")

    # inventory ----------------------------------------------------------
    def test_stock_movements_and_guard(self):
        product = services.list_products(self.conn)[0]
        before = product["stock_qty"]
        self.assertEqual(
            services.adjust_stock(self.conn, product["id"], -5, "sale"), before - 5)
        movements = self.conn.execute(
            "SELECT COUNT(*) c FROM stock_movements WHERE product_id=?",
            (product["id"],)).fetchone()["c"]
        self.assertGreaterEqual(movements, 2)
        with self.assertRaises(ValueError):
            services.adjust_stock(self.conn, product["id"], -(before + 100), "sale")

    def test_low_stock_and_purchase_order_receiving(self):
        low = [p for p in services.list_products(self.conn) if p["low_stock"]]
        self.assertGreater(len(low), 0)
        product = low[0]
        po_id = services.create_purchase_order(
            self.conn, product["supplier_id"],
            [{"product_id": product["id"], "qty": 100}], status="sent")
        before = product["stock_qty"]
        services.receive_purchase_order(self.conn, po_id)
        after = [p for p in services.list_products(self.conn)
                 if p["id"] == product["id"]][0]["stock_qty"]
        self.assertEqual(after, before + 100)
        with self.assertRaises(ValueError):
            services.receive_purchase_order(self.conn, po_id)

    # automation ----------------------------------------------------------
    def test_automation_rules_and_idempotency(self):
        first = services.run_automations(self.conn)
        self.assertGreater(first["count"], 0)
        kinds = {r["kind"] for r in services.rows(
            self.conn.execute("SELECT kind FROM tasks WHERE status='open'"))}
        self.assertIn("invoice_chase", kinds)
        self.assertIn("reorder", kinds)
        self.assertIn("lead_follow_up", kinds)
        reminders = self.conn.execute(
            "SELECT COUNT(*) c FROM reminders").fetchone()["c"]
        self.assertGreater(reminders, 0)
        draft_pos = self.conn.execute(
            "SELECT COUNT(*) c FROM purchase_orders WHERE status='draft'").fetchone()["c"]
        self.assertGreater(draft_pos, 0)
        # second run must not duplicate tasks/reminders/POs
        second = services.run_automations(self.conn)
        self.assertEqual(second["count"], 0)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) c FROM reminders").fetchone()["c"],
            reminders)

    def test_dashboard_shape(self):
        dash = services.dashboard(self.conn)
        for key in ["revenue_collected", "receivables_outstanding", "ar_aging",
                    "cashflow", "pipeline", "low_stock_count", "inventory_value"]:
            self.assertIn(key, dash)
        self.assertGreater(dash["receivables_outstanding"], 0)

    # regression tests ---------------------------------------------------
    def test_second_chase_task_can_be_marked_done(self):
        """Finishing a task must not block (or crash on) later tasks for the same invoice."""
        services.run_automations(self.conn)
        tid = self.conn.execute(
            "SELECT id FROM tasks WHERE kind='invoice_chase' LIMIT 1").fetchone()["id"]
        self.conn.execute("UPDATE tasks SET status='done' WHERE id=?", (tid,))
        services.run_automations(self.conn)            # re-opens a fresh task for that invoice
        open_ids = [r["id"] for r in self.conn.execute(
            "SELECT id FROM tasks WHERE kind='invoice_chase' AND status='open'")]
        self.conn.execute("UPDATE tasks SET status='done' WHERE id=?", (open_ids[0],))  # no IntegrityError
        # but two OPEN tasks for the same reference are still prevented
        before = self.conn.execute("SELECT COUNT(*) c FROM tasks WHERE status='open'").fetchone()["c"]
        services.run_automations(self.conn); services.run_automations(self.conn)
        after = self.conn.execute("SELECT COUNT(*) c FROM tasks WHERE status='open'").fetchone()["c"]
        self.assertEqual(after - before, 1)  # only the one just-completed invoice re-opens, once

    def test_payment_validation(self):
        with self.assertRaises(ValueError):
            services.record_payment(self.conn, 99999, 10)           # unknown invoice
        inv = [i for i in services.list_invoices(self.conn) if i["balance"] > 0][0]
        with self.assertRaises(ValueError):
            services.record_payment(self.conn, inv["id"], inv["balance"] + 1)  # overpayment
        services.record_payment(self.conn, inv["id"], inv["balance"])
        after = [i for i in services.list_invoices(self.conn) if i["id"] == inv["id"]][0]
        self.assertEqual((after["balance"], after["status"]), (0, "paid"))

    def test_invoice_needs_valid_customer_even_with_due_date(self):
        with self.assertRaises(ValueError):
            services.create_invoice(self.conn, 99999, [{"description": "x", "unit_price": 1}],
                                    due_date=d(10))

    def test_list_invoices_is_read_only(self):
        self.conn.commit()
        before = self.conn.total_changes
        services.list_invoices(self.conn); services.dashboard(self.conn)
        self.assertEqual(self.conn.total_changes, before)

    def test_import_products_writes_ledger_and_rejects_bad_numbers(self):
        csv_text = ("sku,name,stock_qty,unit_price\nNEW-1,Widget,25,9.5\n"
                    "NEW-2,Gadget,-4,1\nNEW-3,Gizmo,1.5,1\n")
        result = services.import_csv(self.conn, "products", csv_text)
        self.assertEqual(result["imported"], 1)
        self.assertEqual(len(result["errors"]), 2)
        moves = self.conn.execute(
            "SELECT delta FROM stock_movements sm JOIN products p ON p.id=sm.product_id "
            "WHERE p.sku='NEW-1'").fetchall()
        self.assertEqual([m["delta"] for m in moves], [25])

    def test_imported_leads_have_last_activity(self):
        services.import_csv(self.conn, "leads", "name,company\nZed,Zed Co\n")
        row = self.conn.execute("SELECT last_activity FROM leads WHERE name='Zed'").fetchone()
        self.assertIsNotNone(row["last_activity"])

    def test_receiving_po_is_atomic_and_single_use(self):
        prod = self.conn.execute("SELECT id, stock_qty FROM products LIMIT 1").fetchone()
        po = services.create_purchase_order(
            self.conn, None, [{"product_id": prod["id"], "qty": 5}])
        services.receive_purchase_order(self.conn, po)
        qty = self.conn.execute("SELECT stock_qty FROM products WHERE id=?",
                                (prod["id"],)).fetchone()["stock_qty"]
        self.assertEqual(qty, prod["stock_qty"] + 5)
        with self.assertRaises(ValueError):
            services.receive_purchase_order(self.conn, po)

    def test_legacy_database_is_migrated(self):
        import tempfile
        path = os.path.join(tempfile.mkdtemp(), "old.db")
        old = db.connect(path)
        old.executescript(db.SCHEMA.replace("iterations INTEGER NOT NULL DEFAULT 120000,\n", "")
                          .replace("CREATE UNIQUE INDEX IF NOT EXISTS ux_tasks_open\n"
                                   "    ON tasks(kind, ref_type, ref_id) WHERE status='open';", "")
                          .replace("created_at TEXT NOT NULL DEFAULT (datetime('now'))\n);\n-- Only",
                                   "created_at TEXT NOT NULL DEFAULT (datetime('now')),\n"
                                   "UNIQUE(kind, ref_type, ref_id, status)\n);\n-- Only"))
        pw, salt = db.hash_password("secret", iterations=120_000)
        old.execute("INSERT INTO users(username,password_hash,salt,role) VALUES('u',?,?,'admin')",
                    (pw, salt))
        old.commit(); old.close()
        conn = db.init_db(path, seed=False)          # runs the migration
        self.assertIsNotNone(services.authenticate(conn, "u", "secret"))   # legacy hash still works
        row = conn.execute("SELECT iterations FROM users WHERE username='u'").fetchone()
        self.assertEqual(row["iterations"], db.PBKDF2_ITERATIONS)          # ...and was upgraded
        sql = conn.execute("SELECT sql FROM sqlite_master WHERE name='tasks'").fetchone()["sql"]
        self.assertNotIn("UNIQUE(", sql)
        conn.close()


if __name__ == "__main__":
    unittest.main()
