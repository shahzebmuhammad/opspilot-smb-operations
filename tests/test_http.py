"""HTTP-level tests: run the real server on a random port against a temp database."""
import http.client
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["OPSPILOT_DB"] = os.path.join(tempfile.mkdtemp(), "http.db")

import app
import db


class HttpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init_db().close()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def req(self, method, path, body=None, cookie=None, raw=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Content-Type": "application/json"}
        if cookie:
            headers["Cookie"] = cookie
        data = raw if raw is not None else (json.dumps(body) if body is not None else None)
        c.request(method, path, body=data, headers=headers)
        r = c.getresponse()
        payload = r.read()
        try:
            parsed = json.loads(payload)
        except ValueError:
            parsed = payload
        return r.status, parsed, r

    def login(self, user="admin", password="admin123"):
        status, body, resp = self.req("POST", "/api/login", {"username": user, "password": password})
        self.assertEqual(status, 200)
        return resp.getheader("Set-Cookie").split(";")[0], resp

    def setUp(self):
        app._failures.clear()

    def test_login_cookie_flags_and_security_headers(self):
        _, resp = self.login()
        cookie = resp.getheader("Set-Cookie")
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)
        self.assertIn("default-src 'self'", resp.getheader("Content-Security-Policy"))
        self.assertEqual(resp.getheader("X-Frame-Options"), "DENY")

    def test_requires_login_and_logout_ends_only_this_session(self):
        self.assertEqual(self.req("GET", "/api/dashboard")[0], 401)
        a, _ = self.login(); b, _ = self.login()
        self.assertEqual(self.req("POST", "/api/logout", cookie=a)[0], 200)
        self.assertEqual(self.req("GET", "/api/dashboard", cookie=a)[0], 401)
        self.assertEqual(self.req("GET", "/api/dashboard", cookie=b)[0], 200)  # other device survives

    def test_bad_input_returns_json_errors_not_dropped_connections(self):
        ck, _ = self.login()
        s, body, _ = self.req("POST", "/api/invoices/99999/pay", {"amount": 5}, ck)
        self.assertEqual(s, 400); self.assertIn("not found", body["error"])
        s, body, _ = self.req("POST", "/api/invoices", {"customer_id": 99999,
                              "items": [{"description": "x", "unit_price": 1}], "due_date": "2030-01-01"}, ck)
        self.assertEqual(s, 400)
        s, body, _ = self.req("POST", "/api/products", {"sku": "SKU-1001", "name": "dup"}, ck)
        self.assertEqual(s, 409)
        s, _, _ = self.req("POST", "/api/leads", raw="not json", cookie=ck)
        self.assertEqual(s, 400)
        s, body, _ = self.req("POST", "/api/leads", raw="[1,2]", cookie=ck)
        self.assertEqual(s, 400)

    def test_staff_cannot_run_automations(self):
        ck, _ = self.login("staff", "staff123")
        self.assertEqual(self.req("POST", "/api/automations/run", {}, ck)[0], 403)

    def test_login_rate_limit(self):
        for _ in range(app.LOGIN_MAX_FAILURES):
            self.assertEqual(self.req("POST", "/api/login", {"username": "admin", "password": "x"})[0], 401)
        self.assertEqual(self.req("POST", "/api/login", {"username": "admin", "password": "admin123"})[0], 429)

    def test_static_files_and_traversal(self):
        s, body, resp = self.req("GET", "/")
        self.assertEqual(s, 200); self.assertIn(b"OpsPilot", body)
        self.assertEqual(self.req("GET", "/static/../app.py")[0], 404)
        self.assertEqual(self.req("GET", "/static/%2e%2e/app.py")[0], 404)

    def test_hidden_rule_present_in_css(self):
        with open(os.path.join(app.STATIC, "style.css")) as fh:
            css = fh.read()
        self.assertIn("[hidden]{display:none !important}", css)  # the original sign-in bug


if __name__ == "__main__":
    unittest.main()
