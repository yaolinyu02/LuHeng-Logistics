"""真实 HTTP 服务的端到端测试：启动临时主机、Cookie 登录、CSRF、建单、越权、备份、审计。

运行：python -m unittest tests.test_http_e2e -v
不使用 Flask 测试客户端或 mock；每个请求都经 TCP 进入与桌面安装版相同的 server.py。
"""
from __future__ import annotations

import http.cookiejar
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class HttpEndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = Path(tempfile.mkdtemp(prefix="logistics_http_e2e_"))
        cls.env = os.environ.copy()
        cls.env["LOGISTICS_DATA_DIR"] = str(cls.temp)
        cls.env["LOGISTICS_DISABLE_AUTO_BACKUP"] = "1"
        cls.env["PYTHONUTF8"] = "1"
        seed = subprocess.run(
            [sys.executable, "-X", "utf8", "-c",
             "import sys; sys.path.insert(0, '.'); import database as d, demo_seed as s; d.init_schema(); s.seed_demo()"],
            cwd=str(ROOT), env=cls.env, capture_output=True, text=True, timeout=60,
        )
        if seed.returncode != 0:
            raise RuntimeError("seed failed: " + seed.stderr[-2000:])
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            cls.port = s.getsockname()[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.log_path = cls.temp / "server.out"
        cls.log_handle = open(cls.log_path, "w", encoding="utf-8")
        cls.proc = subprocess.Popen(
            [sys.executable, "-X", "utf8", "server.py", "--host", "127.0.0.1", "--port", str(cls.port), "--no-auto-backup"],
            cwd=str(ROOT), env=cls.env, stdout=cls.log_handle, stderr=subprocess.STDOUT,
        )
        deadline = time.time() + 30
        while time.time() < deadline:
            if cls.proc.poll() is not None:
                raise RuntimeError("server exited early: " + cls.log_path.read_text(encoding="utf-8", errors="replace")[-3000:])
            try:
                with urllib.request.urlopen(cls.base + "/api/bootstrap/status", timeout=2) as r:
                    if r.status == 200:
                        break
            except Exception:
                time.sleep(0.25)
        else:
            cls.proc.terminate()
            raise RuntimeError("server did not become ready")

    @classmethod
    def tearDownClass(cls):
        if cls.proc.poll() is None:
            cls.proc.terminate()
            try:
                cls.proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                cls.proc.kill()
                cls.proc.wait(timeout=5)
        cls.log_handle.close()
        shutil.rmtree(cls.temp, ignore_errors=True)

    def client(self):
        jar = http.cookiejar.CookieJar()
        return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar)), jar

    def call(self, opener, method, path, data=None, csrf=None):
        headers = {"Accept": "application/json"}
        body = None
        if data is not None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        if csrf:
            headers["X-CSRF-Token"] = csrf
        req = urllib.request.Request(self.base + path, data=body, headers=headers, method=method)
        try:
            with opener.open(req, timeout=20) as resp:
                raw = resp.read()
                ctype = resp.headers.get("Content-Type", "")
                return resp.status, json.loads(raw) if "json" in ctype else raw
        except urllib.error.HTTPError as exc:
            with exc:
                raw = exc.read()
            try:
                return exc.code, json.loads(raw)
            except Exception:
                return exc.code, raw

    def login(self, opener, username, password):
        code, data = self.call(opener, "POST", "/api/auth/login", {"username": username, "password": password})
        self.assertEqual(code, 200, data)
        self.assertTrue(data["ok"])
        self.assertTrue(data["csrf_token"])
        return data["csrf_token"]

    def test_full_http_journey(self):
        anonymous, _ = self.client()
        code, boot = self.call(anonymous, "GET", "/api/bootstrap/status")
        self.assertEqual(code, 200)
        self.assertFalse(boot["needs_setup"])
        code, page = self.call(anonymous, "GET", "/")
        self.assertEqual(code, 200)
        self.assertIn(b"<!doctype html>", page.lower())
        for asset in ("app.css", "js/app.js", "js/core.js", "js/views-main.js", "js/views-manage.js"):
            req = urllib.request.Request(self.base + "/static/" + asset)
            with anonymous.open(req, timeout=10) as resp:
                self.assertEqual(resp.status, 200, asset)
        code, unauth = self.call(anonymous, "GET", "/api/orders")
        self.assertEqual(code, 401)
        self.assertEqual(unauth["error"]["code"], "UNAUTHENTICATED")

        gm, cookies = self.client()
        csrf = self.login(gm, "admin", "Admin@123456")
        self.assertTrue(any(c.name == "logistics_session" for c in cookies))
        # 读接口不要求 CSRF；写接口缺少 CSRF 必须被拒绝。
        code, blocked = self.call(gm, "POST", "/api/backups", {})
        self.assertEqual(code, 403)
        self.assertEqual(blocked["error"]["code"], "CSRF_FAILED")
        code, dash = self.call(gm, "GET", "/api/dashboard")
        self.assertEqual(code, 200, dash)
        self.assertTrue(dash["ok"])
        code, all_orders = self.call(gm, "GET", "/api/orders")
        self.assertEqual(code, 200)
        self.assertEqual(len(all_orders["orders"]), 10)

        payload = {
            "factory_id": 1, "origin": "南京", "destination": "杭州", "destination_region_id": 2,
            "pickup_start_at": "2026-12-28T01:00:00Z", "pickup_end_at": "2026-12-28T02:00:00Z",
            "delivery_deadline_at": "2026-12-29T10:00:00Z", "cargo_name": "HTTP端到端精密仪器",
            "cargo_description": "怕雨、怕震，4.2 米厢式", "weight_kg": 900, "volume_m3": 8.5,
            "min_length_m": 4.2, "required_body_type": "box", "rain_sensitive": True, "shock_sensitive": True,
            "precision_sensitive": True, "large_machinery": False, "customer_freight_yuan": 3980,
            "driver_freight_yuan": 2700, "notes": "端到端自动化测试订单",
        }
        payload.update(request_key="http-save", order_notes="订单", cargo_notes="货物")
        code, created = self.call(gm, "POST", "/api/orders", payload, csrf)
        self.assertEqual(code, 200, created)
        o = created["order"]
        oid = o["id"]
        code, retry = self.call(gm, "POST", "/api/orders", payload, csrf)
        self.assertEqual(retry["order"]["id"], oid)
        code, page = self.call(gm, "GET", "/api/orders?page=2&page_size=3")
        self.assertEqual((page["total"], page["page"], len(page["orders"])), (11, 2, 3))
        patch = {"revision": o["revision"], "volume_m3": 8}
        code, changed = self.call(gm, "PUT", f"/api/orders/{oid}", patch, csrf)
        self.assertEqual(code, 200, changed)
        self.assertEqual(changed["order"]["notes"], "订单")
        self.assertEqual(changed["order"]["shipments"][0]["notes"], "货物")
        self.assertEqual(changed["order"]["shipments"][0]["volume_m3"], 8)
        code, stale = self.call(gm, "PUT", f"/api/orders/{oid}", patch, csrf)
        self.assertEqual(code, 409, stale)
        self.assertEqual(o["customer_freight_yuan"], 3980)
        self.assertEqual(o["driver_freight_yuan"], 2700)
        self.assertEqual(o["gross_profit_yuan"], 1280)
        self.assertEqual(len(o["shipments"]), 1)
        sid = o["shipments"][0]["id"]
        code, out = self.call(gm, "GET", f"/api/orders/{oid}")
        self.assertEqual(out["order"]["order_no"], o["order_no"])

        # 推荐接口确实返回可派车的候选并给出规则解释，不自动创建派车记录。
        code, rec = self.call(gm, "GET", f"/api/shipments/{sid}/candidates")
        self.assertEqual(code, 200, rec)
        self.assertIn("candidates", rec)
        code, before_assign = self.call(gm, "GET", f"/api/orders/{oid}")
        self.assertEqual(before_assign["order"]["shipments"][0]["status"], "pending_dispatch")
        self.assertIsNone(before_assign["order"]["shipments"][0]["active_assignment"])

        # 另一名调度员既看不到新单，也不能直接按 id 读取或写入。
        zhou, _ = self.client()
        zhou_csrf = self.login(zhou, "zhouyu", "Dispatch@123")
        code, zhou_orders = self.call(zhou, "GET", "/api/orders")
        self.assertEqual(code, 200)
        self.assertNotIn(oid, [x["id"] for x in zhou_orders["orders"]])
        self.assertTrue(all(x["factory_code_snapshot"] in ("WX", "CZ") for x in zhou_orders["orders"]))
        code, blocked = self.call(zhou, "GET", f"/api/orders/{oid}")
        self.assertEqual(code, 403)
        self.assertEqual(blocked["error"]["code"], "FORBIDDEN")
        code, blocked = self.call(zhou, "POST", f"/api/shipments/{sid}/cancel", {"reason": "越权取消"}, zhou_csrf)
        self.assertEqual(code, 403)
        code, still = self.call(gm, "GET", f"/api/orders/{oid}")
        self.assertEqual(still["order"]["shipments"][0]["status"], "pending_dispatch")

        code, backup = self.call(gm, "POST", "/api/backups", {}, csrf)
        self.assertEqual(code, 200, backup)
        self.assertTrue(backup["backup"].endswith(".db"))
        code, audits = self.call(gm, "GET", "/api/audit?limit=100")
        self.assertEqual(code, 200)
        actions = [a["action"] for a in audits["logs"]]
        self.assertIn("order.create", actions)
        self.assertIn("backup.create", actions)
        self.assertIn("auth.login", actions)
        code, me = self.call(gm, "GET", "/api/auth/me")
        self.assertEqual(code, 200)
        self.assertEqual(me["user"]["role"], "general_manager")
        code, out = self.call(gm, "POST", "/api/auth/logout", {}, csrf)
        self.assertEqual(code, 200, out)
        code, out = self.call(gm, "GET", "/api/orders")
        self.assertEqual(code, 401)


if __name__ == "__main__":
    unittest.main(verbosity=2)
