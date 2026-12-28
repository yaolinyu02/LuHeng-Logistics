"""物流调度系统后端回归测试（标准库 unittest，无额外依赖）。

运行：python -m unittest discover -s tests -v
每个用例都重建独立临时数据库并载入演示数据，不读取也不改动真实 data 目录。
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMP = Path(tempfile.mkdtemp(prefix="logistics_tests_"))
os.environ["LOGISTICS_DATA_DIR"] = str(TEMP)
os.environ["LOGISTICS_DISABLE_AUTO_BACKUP"] = "1"
sys.path.insert(0, str(ROOT))

import database as db  # noqa: E402
import demo_seed  # noqa: E402
import services  # noqa: E402


class LogisticsBackendTests(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TEMP, ignore_errors=True)

    def setUp(self):
        for suffix in ("", "-wal", "-shm"):
            p = Path(str(db.DB_PATH) + suffix)
            if p.exists():
                p.unlink()
        db.init_schema()
        demo_seed.seed_demo()
        self.gm = self.actor("admin")
        self.chen = self.actor("chenlin")
        self.zhou = self.actor("zhouyu")

    @staticmethod
    def actor(username):
        with db.read_conn() as conn:
            row = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        return services.actor_from_user(row)

    @staticmethod
    def one(sql, params=()):
        with db.read_conn() as conn:
            return conn.execute(sql, params).fetchone()

    @staticmethod
    def all(sql, params=()):
        with db.read_conn() as conn:
            return conn.execute(sql, params).fetchall()

    def detail(self, actor, order_id):
        return services.get_order(actor, order_id)["order"]

    def dispatcher_login(self, order_id):
        row = self.one(
            "SELECT u.username FROM customer_orders o JOIN factory_assignments fa ON fa.factory_id=o.factory_id "
            "AND fa.ended_at IS NULL JOIN users u ON u.id=fa.dispatcher_user_id WHERE o.id=?", (order_id,))
        return row["username"]

    def order_payload(self, username="chenlin", **changes):
        row = self.one("SELECT id FROM factories WHERE code='JX'")
        payload = {
            "factory_id": row["id"], "origin": "南京", "destination": "杭州",
            "destination_region_id": self.one("SELECT id FROM regions WHERE name LIKE '%浙北%'")["id"],
            "pickup_start_at": "2026-12-25T01:00:00Z", "pickup_end_at": "2026-12-25T02:00:00Z",
            "delivery_deadline_at": "2026-12-26T10:00:00Z", "cargo_name": "精密仪器",
            "cargo_description": "怕雨怕震的测试货物", "weight_kg": 800, "volume_m3": 8,
            "min_length_m": 4.2, "required_body_type": "box", "rain_sensitive": True,
            "shock_sensitive": True, "precision_sensitive": True, "large_machinery": False,
            "customer_freight_yuan": 3800, "driver_freight_yuan": 2600, "notes": "自动化测试",
        }
        payload.update(changes)
        return payload

    def test_order_revision_notes_retry_and_split(self):
        s = services
        p = self.order_payload(request_key="save-1", order_notes="提前联系", cargo_notes="轻放")
        o = s.create_order(self.chen, p)["order"]
        oid = o["id"]
        self.assertEqual(s.create_order(self.chen, p)["order"]["id"], oid)
        with self.assertRaises(s.ApiError):
            s.create_order(self.chen, dict(p, volume_m3=10))
        change = {"volume_m3": 12, "revision": o["revision"]}
        updated = s.update_order(self.chen, oid, change)["order"]
        leg = updated["shipments"][0]
        self.assertEqual((updated["notes"], leg["notes"], leg["volume_m3"]), ("提前联系", "轻放", 12))
        self.assertEqual(leg["weight_kg"], 800)
        with self.assertRaises(s.ApiError) as err:
            s.update_order(self.chen, oid, dict(p, revision=o["revision"]))
        self.assertEqual(err.exception.code, "ORDER_CHANGED")
        split = dict(revision=updated["revision"], legs=[dict(p, customer_freight_yuan=1900)] * 2)
        with self.assertRaises(s.ApiError):
            s.split_order(self.chen, oid, split)
        self.assertEqual(len(self.detail(self.chen, oid)["shipments"]), 1)
        s.split_order(self.chen, oid, dict(split, quantity_reason="工厂补货"))

    def test_restore_retention_and_malformed_schema(self):
        import sqlite3
        services.update_settings(self.gm, {"backup_retention": 5})
        paths = [db.backup_database("scheduled") for _ in range(5)]
        services.restore_backup(self.gm, paths[0].name)
        self.assertTrue(paths[0].exists())
        bad = TEMP / "恢复#含%号.db"
        shutil.copyfile(paths[0], bad)
        db.restore_from_file(bad)
        con = sqlite3.connect(bad)
        try:
            con.execute("ALTER TABLE shipments RENAME COLUMN volume_m3 TO invalid_volume")
        finally:
            con.close()
        with self.assertRaises(ValueError):
            db.restore_from_file(bad)
        self.assertIsNotNone(self.one("SELECT volume_m3 FROM shipments LIMIT 1"))
        self.assertFalse(self.all("PRAGMA foreign_key_check"))

    def test_pagination_and_pool_scope(self):
        for func, key in ((services.list_orders,"orders"),(services.list_shipments,"shipments")):
            pages = func(self.gm, {"page_size": 3})
            ids = [item["id"] for i in range(1, pages["pages"] + 1)
                   for item in func(self.gm, {"page_size": 3, "page": i})[key]]
            self.assertEqual(len(ids), pages["total"])
            self.assertEqual(len(set(ids)), len(ids))
        factory = self.one("SELECT id FROM factories WHERE code='JX'")[0]
        services.assign_factory(self.gm, factory, {"dispatcher_user_id": self.zhou["id"], "reason":"转交"})
        for func, key in ((services.list_drivers,"drivers"), (services.list_vehicles,"vehicles")):
            hidden = [task for item in func(self.chen)[key] for task in item["active_tasks"] if "shipment_id" not in task]
            self.assertTrue(hidden)
            for task in hidden:
                self.assertEqual(set(task), {"status_label","shipment_no","reserved_until_at"})

    def test_dispatch_lifecycle_guards(self):
        s = services
        def new(day):
            date = f"2031-06-{day}T"
            p = self.order_payload(pickup_start_at=date+"01:00:00Z", pickup_end_at=date+"02:00:00Z",
                                   delivery_deadline_at=date+"10:00:00Z", shock_sensitive=False, precision_sensitive=False)
            return s.create_order(self.chen, p)["order"]["shipments"][0]
        x,y,z = [new(d) for d in (11,12,12)]
        a = self.chen
        pair = dict(s.recommend_candidates(a, x["id"])["candidates"][0], temp_change_reason="调配")
        s.assign_shipment(a, x["id"], pair)
        aid = self.one("SELECT id FROM assignments WHERE shipment_id=?", (x["id"],))[0]
        for fn, key, state, code in ((s.update_driver,"driver_id","disabled","DRIVER_UNAVAILABLE"),
                                     (s.update_vehicle,"vehicle_id","maintenance","VEHICLE_UNAVAILABLE")):
            fn(self.gm,pair[key],{"manual_status":state})
            with self.assertRaises(s.ApiError) as err:
                s.respond_assignment(a, aid, {"response":"accepted"})
            self.assertEqual(err.exception.code,code)
            self.assertTrue(any("resource_unavailable" in r["types"] for r in s.list_alerts(a)["alerts"]))
            fn(self.gm,pair[key],{"manual_status":"available"})
        import concurrent.futures
        def dispatch(sh):
            try:
                s.assign_shipment(a, sh["id"], pair)
                return "ok"
            except s.ApiError as error:
                return error.code
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(dispatch, (y,z)), ["ok","RESOURCE_CONFLICT"])
        s.respond_assignment(a, aid, {"response":"accepted"})
        def track(status):
            s.add_tracking(a,x["id"],dict(status=status,location_text="现场",note="现场记录",eta_at="2031-06-12T06:00:00Z"))
        for status in ("loaded","in_transit","arrived","exception"):
            track(status)
        overlaps = [r for r in s.list_alerts(a)["alerts"] if "resource_overlap" in r["types"]]
        self.assertGreaterEqual(len(overlaps), 2)
        track("exception")
        s.add_tracking(a,x["id"],dict(status="exception",location_text="现场",note="已恢复计划",eta_at="2031-06-11T09:00:00Z"))
        self.assertFalse(any("resource_overlap" in r["types"] and r["shipment_id"] == x["id"]
                             for r in s.list_alerts(a)["alerts"]))
        with self.assertRaises(s.ApiError):
            track("loaded")
        for fn, key in ((s.cancel_order,"customer_order_id"),(s.cancel_shipment,"id")):
            with self.assertRaises(s.ApiError):
                fn(a,x[key],{"reason":"测试取消"})
        track("completed")
        self.assertFalse(any(r["shipment_id"] == x["id"] for r in s.list_alerts(a)["alerts"]))

    # ---------------- authentication / permissions ----------------
    def test_login_logout_and_bad_password(self):
        result = services.login("admin", "Admin@123456", "127.0.0.1")
        self.assertEqual(result["user"]["role"], "general_manager")
        self.assertTrue(result.get("token"))
        authed = services.authenticate(result["token"])
        self.assertEqual(authed["username"], "admin")
        self.assertTrue(authed.get("csrf_token"))
        with self.assertRaises(services.ApiError) as ctx:
            services.login("admin", "definitely-wrong", "127.0.0.1")
        self.assertEqual(ctx.exception.status, 401)
        services.logout(authed, result["token"])
        self.assertIsNone(services.authenticate(result["token"]))
        self.assertEqual(self.one("SELECT COUNT(*) n FROM audit_logs WHERE action='auth.login_failed'")["n"] > 0, True)

    def test_bootstrap_status_and_settings_need_login(self):
        status = services.bootstrap_status()
        self.assertFalse(status["needs_setup"])
        self.assertEqual(status["app_name"], db.APP_NAME)
        self.assertIsNone(services.authenticate("fake-token"))
        self.assertEqual(services.get_settings(self.gm)["settings"]["stale_hours"], 4)
        changed = services.update_settings(self.gm, {"stale_hours": 12})
        self.assertEqual(changed["settings"]["stale_hours"], 12)
        self.assertTrue(self.one("SELECT COUNT(*) n FROM audit_logs WHERE action='settings.update'")["n"] >= 1)
        with self.assertRaises(services.ApiError) as ctx:
            services.update_settings(self.chen, {"stale_hours": 12})
        self.assertEqual(ctx.exception.status, 403)

    def test_dispatcher_scope_cannot_cross_factory_or_admin(self):
        chen_orders = services.list_orders(self.chen, {})["orders"]
        zhou_orders = services.list_orders(self.zhou, {})["orders"]
        self.assertTrue(chen_orders and zhou_orders)
        chen_ids = {o["id"] for o in chen_orders}
        self.assertFalse(chen_ids & {o["id"] for o in zhou_orders})
        outsider = next(o for o in zhou_orders if o["derived_status"] != "cancelled")
        with self.assertRaises(services.ApiError) as ctx:
            services.get_order(self.chen, outsider["id"])
        self.assertEqual(ctx.exception.status, 403)
        with self.assertRaises(services.ApiError) as ctx:
            services.create_factory(self.chen, {
                "name": "越权工厂", "code": "X1", "contact_name": "测试联系人",
                "contact_phone": "13800000000", "address": "南京市测试路 1 号"})
        self.assertEqual(ctx.exception.status, 403)
        with self.assertRaises(services.ApiError) as ctx:
            services.assign_factory(self.chen, self.one("SELECT id FROM factories WHERE code='YC'")["id"], {"dispatcher_user_id": self.chen["id"], "reason": "越权"})
        self.assertEqual(ctx.exception.status, 403)
        # 全公司司机/车辆池可读，用于跨工厂调度
        self.assertTrue(services.list_drivers(self.chen)["drivers"])
        self.assertTrue(services.list_vehicles(self.chen)["vehicles"])

    def test_gm_factory_assignment_is_logged_and_keeps_history(self):
        f = self.one("SELECT id FROM factories WHERE code='YC'")
        target = self.one("SELECT id FROM users WHERE username='zhouyu'")
        before = self.one("SELECT COUNT(*) n FROM audit_logs WHERE action='factory.assign'")["n"]
        services.assign_factory(self.gm, f["id"], {"dispatcher_user_id": target["id"], "reason": "新增苏中片区"})
        self.assertEqual(self.one("SELECT dispatcher_user_id FROM factory_assignments WHERE factory_id=? AND ended_at IS NULL", (f["id"],))["dispatcher_user_id"], target["id"])
        self.assertEqual(self.one("SELECT COUNT(*) n FROM audit_logs WHERE action='factory.assign'")["n"], before + 1)
        hist = self.one("SELECT * FROM audit_logs WHERE action='factory.assign' ORDER BY id DESC LIMIT 1")
        self.assertIn("新增苏中片区", hist["detail"])
        # 旧负责关系进入历史表，不是覆盖删除
        self.assertTrue(self.one("SELECT COUNT(*) n FROM factory_assignments")["n"] >= 5)

    # ---------------- pricing (fen integer) / split / cancel ----------------
    def test_split_pricing_then_partial_cancel_excludes_only_that_leg(self):
        row = self.one("SELECT * FROM customer_orders WHERE factory_id=(SELECT id FROM factories WHERE code='CZ') AND customer_freight_cents=420000 ORDER BY id LIMIT 1")
        self.assertIsNotNone(row, "演示数据应包含 CZ 4200 元待调度订单")
        detail = self.detail(self.zhou, row["id"])
        self.assertEqual(detail["customer_freight_yuan"], 4200)
        leg = {k: detail["shipments"][0][k] for k in (
            "cargo_name", "cargo_description", "weight_kg", "volume_m3", "min_length_m",
            "required_body_type", "rain_sensitive", "shock_sensitive", "precision_sensitive", "large_machinery",
        )}
        leg2 = dict(leg)
        leg.update(customer_freight_yuan=2400, driver_freight_yuan=1000)
        leg2.update(customer_freight_yuan=1800, driver_freight_yuan=1200, cargo_name="精密仪器（分车）")
        services.split_order(self.zhou, row["id"], {"revision": detail["revision"], "quantity_reason": "客户新增一车", "legs": [leg, leg2]})
        split = self.detail(self.zhou, row["id"])
        self.assertEqual(split["contract_freight_yuan"], 4200)
        self.assertEqual(split["customer_freight_yuan"], 4200)
        self.assertEqual(split["driver_freight_yuan"], 2200)
        self.assertEqual(split["gross_profit_yuan"], 2000)
        second = sorted(split["shipments"], key=lambda s: s["seq_no"])[1]
        services.cancel_shipment(self.zhou, second["id"], {"reason": "客户减少一台车"})
        after = self.detail(self.zhou, row["id"])
        self.assertEqual(after["contract_freight_yuan"], 4200)
        self.assertEqual(after["customer_freight_yuan"], 2400)
        self.assertEqual(after["driver_freight_yuan"], 1000)
        self.assertEqual(after["gross_profit_yuan"], 1400)

    def test_split_rejects_wrong_allocation_and_multi_leg_whole_edit(self):
        row = self.one("SELECT * FROM customer_orders WHERE customer_freight_cents=420000 ORDER BY id LIMIT 1")
        d = self.detail(self.gm, row["id"])
        s = d["shipments"][0]
        leg = {k: s[k] for k in ("cargo_name", "cargo_description", "weight_kg", "volume_m3", "min_length_m", "required_body_type", "rain_sensitive", "shock_sensitive", "precision_sensitive", "large_machinery", "notes", "driver_freight_yuan")}
        a = dict(leg, customer_freight_yuan=3000)
        b = dict(leg, customer_freight_yuan=1000, cargo_name="第二车", driver_freight_yuan=500)
        with self.assertRaises(services.ApiError) as ctx:
            services.split_order(self.gm, row["id"], {"revision": d["revision"], "quantity_reason": "调整货量", "legs": [a, b]})
        self.assertEqual(ctx.exception.status, 400)
        self.assertIn("4200", ctx.exception.message)
        self.assertIn("合计", ctx.exception.message)
        a.update(customer_freight_yuan=2400, cargo_name="第一车")
        b.update(customer_freight_yuan=1800)
        services.split_order(self.gm, row["id"], {"revision": d["revision"], "quantity_reason": "调整货量", "legs": [a, b]})
        with self.assertRaises(services.ApiError) as ctx:
            services.update_order(self.gm, row["id"], {"customer_freight_yuan": 5000})
        self.assertEqual(ctx.exception.code, "SPLIT_ORDER_EDIT_UNSUPPORTED")

    def test_create_order_rejects_invalid_money_and_computes_integer_gross(self):
        with self.assertRaises(services.ApiError) as ctx:
            services.create_order(self.chen, self.order_payload(customer_freight_yuan=-1))
        self.assertEqual(ctx.exception.status, 400)
        created = services.create_order(self.chen, self.order_payload())["order"]
        self.assertEqual(created["customer_freight_yuan"], 3800)
        self.assertEqual(created["driver_freight_yuan"], 2600)
        self.assertEqual(created["gross_profit_yuan"], 1200)
        self.assertEqual(len(created["shipments"]), 1)
        self.assertRegex(created["order_no"], r"^JX-\d{8}-\d{4}-\d{2}$")

    # ---------------- vehicle matching / resource conflict ----------------
    def test_vehicle_compatibility_rejects_wrong_box_length_and_rain_protection(self):
        box = self.one("SELECT * FROM vehicles WHERE id=3")
        flat = self.one("SELECT * FROM vehicles WHERE id=1")
        pending = self.one("SELECT * FROM shipments WHERE status='pending_dispatch' AND large_machinery=1 ORDER BY id LIMIT 1")
        self.assertTrue(pending)
        issues = services.compatibility_issues(pending, box)
        self.assertTrue(any("平板" in i for i in issues))
        self.assertTrue(any("大型机械" in i for i in issues))
        with self.assertRaises(services.ApiError) as ctx:
            services.assign_shipment(self.gm, pending["id"], {"driver_id": 3, "vehicle_id": 3})
        self.assertEqual(ctx.exception.code, "VEHICLE_INCOMPATIBLE")
        self.assertEqual(ctx.exception.status, 422)
        rain = self.one("SELECT * FROM shipments WHERE rain_sensitive=1 AND required_body_type='box' AND status IN ('pending_dispatch','pending_confirmation') ORDER BY id LIMIT 1")
        if rain:
            self.assertIn("怕雨", " ".join(services.compatibility_issues(rain, flat)))

    def test_internal_driver_must_not_refuse_and_partner_refusal_returns_to_dispatch(self):
        pending = self.one(
            "SELECT a.*, o.id AS customer_order_id, u.username FROM assignments a "
            "JOIN shipments s ON s.id=a.shipment_id JOIN customer_orders o ON o.id=s.customer_order_id "
            "JOIN factory_assignments fa ON fa.factory_id=o.factory_id AND fa.ended_at IS NULL "
            "JOIN users u ON u.id=fa.dispatcher_user_id "
            "WHERE a.status='pending_confirmation' AND a.driver_category_snapshot='internal' AND a.active=1 ORDER BY a.id LIMIT 1")
        if pending is None:
            self.skipTest("本套演示数据无待内部司机确认任务")
        dispatcher = self.actor(pending["username"])
        with self.assertRaises(services.ApiError) as ctx:
            services.respond_assignment(dispatcher, pending["id"], {"response": "refused", "reason": "不想去"})
        self.assertEqual(ctx.exception.status, 400)
        with self.assertRaises(services.ApiError) as ctx:
            services.respond_assignment(dispatcher, pending["id"], {"response": "unable"})
        self.assertEqual(ctx.exception.status, 400)
        ship_before = self.one("SELECT status FROM shipments WHERE id=?", (pending["shipment_id"],))["status"]
        res = services.respond_assignment(dispatcher, pending["id"], {"response": "unable", "reason": "车辆年检冲突"})
        self.assertTrue(res["ok"])
        ship = self.one("SELECT status FROM shipments WHERE id=?", (pending["shipment_id"],))
        self.assertEqual(ship["status"], "pending_dispatch")
        self.assertEqual(self.one("SELECT status FROM assignments WHERE id=?", (pending["id"],))["status"], "unable")
        actions = [r["action"] for r in self.all("SELECT action FROM audit_logs WHERE target_id=?", (str(pending["id"]),))]
        self.assertTrue(any(a.startswith("assignment.") and a != "assignment.propose" for a in actions), actions)
        self.assertNotEqual(ship_before, "pending_dispatch")

    # ---------------- tracking / audit / backup ----------------
    def test_tracking_preserves_timeline_and_updates_shipment(self):
        ship = self.one(
            "SELECT s.*, o.id AS order_id, u.username FROM shipments s JOIN customer_orders o ON o.id=s.customer_order_id "
            "JOIN factory_assignments fa ON fa.factory_id=o.factory_id AND fa.ended_at IS NULL JOIN users u ON u.id=fa.dispatcher_user_id "
            "WHERE o.factory_code_snapshot='JX' AND s.status IN ('in_transit','arrived') ORDER BY s.id LIMIT 1")
        if ship is None:
            self.skipTest("无进行中任务")
        dispatcher = self.actor(ship["username"])
        before = self.one("SELECT COUNT(*) n FROM tracking_updates WHERE shipment_id=?", (ship["id"],))["n"]
        services.add_tracking(dispatcher, ship["id"], {
            "status": "in_transit", "location_text": "安徽滁州段", "location_province": "安徽省", "location_city": "滁州市",
            "eta_at": "2026-12-21T04:00:00Z", "note": "电话联系，路况正常",
        })
        self.assertEqual(self.one("SELECT COUNT(*) n FROM tracking_updates WHERE shipment_id=?", (ship["id"],))["n"], before + 1)
        ev = self.one("SELECT * FROM tracking_updates WHERE shipment_id=? ORDER BY id DESC LIMIT 1", (ship["id"],))
        self.assertEqual(ev["location_text"], "安徽滁州段")
        self.assertEqual(ev["created_by"], dispatcher["id"])
        self.assertEqual(ev["status"], "in_transit")
        self.assertIn("电话联系", self.one("SELECT detail FROM audit_logs WHERE action='shipment.tracking_update' ORDER BY id DESC LIMIT 1")["detail"])
        timeline = self.detail(self.gm, ship["order_id"])
        self.assertTrue(any(t["shipment_id"] == ship["id"] and t["note"] == "电话联系，路况正常" for t in timeline["tracking"]))
        self.assertTrue(any(t["event_type"] == "tracking_update" for t in timeline["timeline"]))

    def test_backup_create_list_and_restore_roundtrip(self):
        original_name = self.one("SELECT name FROM factories WHERE code='JX'")["name"]
        target = self.one("SELECT id FROM factories WHERE code='JX'")["id"]
        created = services.create_backup(self.gm)
        self.assertTrue(created.get("backup"))
        backups = services.list_backups(self.gm)
        self.assertTrue(len(backups["backups"]) >= 1)
        # 通过公开恢复入口恢复备份（校验码、安全文件名、恢复前保护均由服务层负责）
        latest = backups["backups"][0]
        name = latest.get("name") or latest.get("filename") or created["backup"]
        services.update_factory(self.gm, target, {"name": "南京精工（已修改）"})
        self.assertEqual(self.one("SELECT name FROM factories WHERE id=?", (target,))["name"], "南京精工（已修改）")
        try:
            result = services.restore_backup(self.gm, name)
        except services.ApiError as exc:
            self.fail(f"恢复测试备份失败：{exc.message}")
        self.assertTrue(result["ok"])
        self.assertEqual(self.one("SELECT name FROM factories WHERE id=?", (target,))["name"], original_name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
