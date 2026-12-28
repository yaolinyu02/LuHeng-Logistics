"""Business rules for the logistics dispatch system.

Every function takes an authenticated actor dict and raises ApiError for
expected validation/permission failures.  All writes are transactional and
produce an immutable audit-log row.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

import database as db

PBKDF2_ITERATIONS = 240_000
SESSION_HOURS = 12
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,24}$")
FACTORY_CODE_RE = re.compile(r"^[A-Z0-9]{2,12}$")
AUDIT_PAGE_LIMIT = 200


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, details: Any = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details

    def as_dict(self) -> dict:
        out: dict[str, Any] = {"ok": False, "error": {"code": self.code, "message": self.message}}
        if self.details is not None:
            out["error"]["details"] = self.details
        return out


def _bad(message: str, code: str = "VALIDATION", status: int = 400, details: Any = None) -> ApiError:
    return ApiError(status, code, message, details)


def _forbidden(message: str = "没有权限执行此操作") -> ApiError:
    return ApiError(403, "FORBIDDEN", message)


def _not_found(message: str) -> ApiError:
    return ApiError(404, "NOT_FOUND", message)


# ---------------------------------------------------------------------------
# Password, session and audit helpers
# ---------------------------------------------------------------------------

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algorithm, iterations, salt_hex, digest_hex = stored.split("$")
        if algorithm != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iterations)
        )
        return hmac.compare_digest(digest.hex(), digest_hex)
    except Exception:
        return False


def _validate_password(password: Any, field: str = "密码") -> str:
    if not isinstance(password, str) or len(password) < 8:
        raise _bad(f"{field}至少需要 8 位")
    if len(password) > 128:
        raise _bad(f"{field}不能超过 128 位")
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        raise _bad(f"{field}必须同时包含字母和数字")
    return password


def _validate_username(username: Any) -> str:
    if not isinstance(username, str) or not USERNAME_RE.match(username.strip()):
        raise _bad("账号需为 3–24 位字母、数字、下划线、点或短横线")
    return username.strip()


def _public_user(row: sqlite3.Row | dict) -> dict:
    return {
        "id": row["id"],
        "username": row["username"],
        "display_name": row["display_name"],
        "role": row["role"],
        "role_label": "调度总经理" if row["role"] == "general_manager" else "调度业务员",
        "active": bool(row["active"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def actor_from_user(row: sqlite3.Row, ip: str = "") -> dict:
    data = _public_user(row)
    data["ip"] = ip
    return data


def _actor(conn: sqlite3.Connection, actor: dict) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM users WHERE id=?", (actor["id"],)).fetchone()
    if not row or not row["active"]:
        raise ApiError(401, "UNAUTHENTICATED", "账号已停用或不存在，请重新登录")
    return row


def _gm(conn: sqlite3.Connection, actor: dict) -> sqlite3.Row:
    row = _actor(conn, actor)
    if row["role"] != "general_manager":
        raise _forbidden("此操作仅调度总经理可用")
    return row


def _audit(
    conn: sqlite3.Connection, actor: dict | None, action: str, target_type: str = "",
    target_id: Any = "", target_label: str = "", detail: Any = "", actor_name: str | None = None,
) -> None:
    if detail and not isinstance(detail, str):
        detail = json.dumps(detail, ensure_ascii=False, sort_keys=True)
    name = actor_name if actor_name is not None else (actor.get("display_name") if actor else "未登录访客")
    actor_id = actor.get("id") if actor else None
    conn.execute(
        "INSERT INTO audit_logs(created_at,actor_user_id,actor_name,action,target_type,target_id,target_label,detail,ip_address) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (db.utcnow(), actor_id, name, action, target_type, str(target_id or ""), target_label or "",
         detail or "", (actor or {}).get("ip", "")),
    )


def _timeline(
    conn: sqlite3.Connection, order_id: int, shipment_id: int | None, event_type: str,
    title: str, detail: str, actor: dict | None,
) -> None:
    conn.execute(
        "INSERT INTO timeline_events(customer_order_id,shipment_id,event_type,title,detail,created_by,actor_name,created_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (order_id, shipment_id, event_type, title, detail, (actor or {}).get("id"),
         (actor or {}).get("display_name", "系统"), db.utcnow()),
    )


def _clean(value: Any, name: str, required: bool = False, maxlen: int = 200) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        value = str(value)
    value = value.strip()
    if required and not value:
        raise _bad(f"请填写{name}")
    if len(value) > maxlen:
        raise _bad(f"{name}不能超过 {maxlen} 个字符")
    return value


def _number(value: Any, name: str, minimum: float = 0.0, maximum: float = 1_000_000.0,
            required: bool = True, allow_none: bool = False) -> float | None:
    if value is None or value == "":
        if allow_none and not required:
            return None
        raise _bad(f"请填写{name}")
    try:
        num = float(value)
    except (TypeError, ValueError):
        raise _bad(f"{name}必须是数字")
    if not math.isfinite(num):
        raise _bad(f"{name}必须是有效数字")
    if num < minimum or num > maximum:
        raise _bad(f"{name}需在 {minimum:g} 到 {maximum:g} 之间")
    return num


def _money_cents(value: Any, name: str) -> int:
    """Parse a yuan amount to integer fen with at most two decimal places."""
    if value is None or isinstance(value, bool) or (isinstance(value, str) and not value.strip()):
        raise _bad(f"请填写{name}")
    try:
        amount = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise _bad(f"{name}必须是数字")
    if not amount.is_finite():
        raise _bad(f"{name}必须是有效数字")
    if amount < 0:
        raise _bad(f"{name}不能为负数")
    if amount > Decimal("100000000"):
        raise _bad(f"{name}不能超过 100000000 元")
    if amount != amount.quantize(Decimal("0.01")):
        raise _bad(f"{name}最多保留两位小数")
    return int((amount * 100).to_integral_exact())


def _yuan(cents: Any) -> float:
    return round((int(cents or 0)) / 100, 2)


def _bool(value: Any) -> int:
    return 1 if value in (True, 1, "1", "true", "True", "on") else 0


def _int_id(value: Any, name: str) -> int:
    try:
        result = int(value)
    except (TypeError, ValueError):
        raise _bad(f"{name}无效")
    if result <= 0:
        raise _bad(f"{name}无效")
    return result


def _parse_local_dt(value: str) -> datetime:
    text = value.strip()
    if text.endswith("Z"):
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).astimezone(db.APP_TZ)
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=db.APP_TZ)
        except ValueError:
            continue
    raise ValueError("invalid datetime")


def _to_utc(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise _bad(f"请填写{name}")
    try:
        return _parse_local_dt(value).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        raise _bad(f"{name}格式不正确")


def _optional_utc(value: Any, name: str) -> str | None:
    if value is None or value == "":
        return None
    return _to_utc(value, name)


def _utc_to_local_iso(value: str | None) -> str | None:
    if not value:
        return None
    return db.parse_utc(value).astimezone(db.APP_TZ).strftime("%Y-%m-%dT%H:%M:%S")


def _settings(conn: sqlite3.Connection) -> dict:
    data = dict(db.DEFAULT_SETTINGS)
    for row in conn.execute("SELECT key,value FROM settings"):
        data[row["key"]] = row["value"]
    try:
        return {
            "stale_hours": int(data["stale_hours"]),
            "pending_hours": int(data["pending_hours"]),
            "confirm_hours": int(data["confirm_hours"]),
            "backup_interval_hours": int(data["backup_interval_hours"]),
            "backup_retention": int(data["backup_retention"]),
            "is_demo": data.get("is_demo") == "1",
        }
    except (TypeError, ValueError):
        return {
            "stale_hours": 4, "pending_hours": 4, "confirm_hours": 2,
            "backup_interval_hours": 6, "backup_retention": 40, "is_demo": False,
        }


def _require_factory_access(conn: sqlite3.Connection, actor: dict, factory_id: int) -> sqlite3.Row:
    row = _actor(conn, actor)
    factory = conn.execute("SELECT * FROM factories WHERE id=?", (factory_id,)).fetchone()
    if not factory:
        raise _not_found("工厂不存在")
    if row["role"] != "general_manager":
        assigned = conn.execute(
            "SELECT 1 FROM factory_assignments WHERE factory_id=? AND dispatcher_user_id=? AND ended_at IS NULL",
            (factory_id, row["id"]),
        ).fetchone()
        if not assigned:
            raise _forbidden("只能处理自己名下工厂的订单和任务")
    return factory


def _order_for_actor(conn: sqlite3.Connection, actor: dict, order_id: int) -> sqlite3.Row:
    order = conn.execute("SELECT * FROM customer_orders WHERE id=?", (order_id,)).fetchone()
    if not order:
        raise _not_found("客户订单不存在")
    _require_factory_access(conn, actor, order["factory_id"])
    return order


def _shipment_for_actor(conn: sqlite3.Connection, actor: dict, shipment_id: int) -> sqlite3.Row:
    shipment = conn.execute("SELECT * FROM shipments WHERE id=?", (shipment_id,)).fetchone()
    if not shipment:
        raise _not_found("运输单不存在")
    _require_factory_access(conn, actor, conn.execute(
        "SELECT factory_id FROM customer_orders WHERE id=?", (shipment["customer_order_id"],)
    ).fetchone()["factory_id"])
    return shipment


# ---------------------------------------------------------------------------
# Authentication and account management
# ---------------------------------------------------------------------------

def bootstrap_status() -> dict:
    with db.read_conn() as conn:
        count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    return {"needs_setup": count == 0, "app_name": db.APP_NAME, "version": db.APP_VERSION}


def bootstrap_gm(payload: dict, ip: str = "") -> dict:
    display_name = _clean(payload.get("display_name"), "姓名", True, 40)
    username = _validate_username(payload.get("username"))
    password = _validate_password(payload.get("password"))
    with db.write_tx() as conn:
        if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] != 0:
            raise ApiError(409, "ALREADY_SETUP", "系统已经完成首次配置，请直接登录")
        now = db.utcnow()
        cur = conn.execute(
            "INSERT INTO users(username,display_name,role,password_hash,active,created_at,updated_at) "
            "VALUES (?,?,?,?,1,?,?)",
            (username, display_name, "general_manager", hash_password(password), now, now),
        )
        actor = {"id": cur.lastrowid, "display_name": display_name, "ip": ip}
        _audit(conn, actor, "system.bootstrap", "user", cur.lastrowid, display_name, "首次使用，创建调度总经理账号")
        _audit(conn, actor, "user.create", "user", cur.lastrowid, display_name, {"role": "general_manager"})
    return {"ok": True}


def login(username: str, password: str, ip: str = "") -> dict:
    username = (username or "").strip()
    with db.write_tx() as conn:
        row = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        valid = bool(row) and bool(row["active"]) and verify_password(password or "", row["password_hash"])
        if not valid:
            _audit(conn, None, "auth.login_failed", "user", row["id"] if row else "", username,
                   "账号或密码错误，或账号已停用", actor_name=username or "未知访客")
            # Commit the failed attempt before reporting failure.
            failed = True
        else:
            failed = False
            now = db.utcnow()
            conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
            token = secrets.token_urlsafe(32)
            csrf = secrets.token_urlsafe(24)
            expires = (datetime.now(timezone.utc) + timedelta(hours=SESSION_HOURS)).replace(microsecond=0)
            expires_at = expires.strftime("%Y-%m-%dT%H:%M:%SZ")
            conn.execute(
                "INSERT INTO sessions(token_hash,user_id,csrf_token,created_at,expires_at,ip_address) VALUES (?,?,?,?,?,?)",
                (hashlib.sha256(token.encode()).hexdigest(), row["id"], csrf, now, expires_at, ip),
            )
            actor = actor_from_user(row, ip)
            _audit(conn, actor, "auth.login", "user", row["id"], row["display_name"], {"username": row["username"]})
            result = {"ok": True, "token": token, "csrf_token": csrf, "user": actor,
                      "expires_at": expires_at, "max_age": SESSION_HOURS * 3600}
    if failed:
        raise ApiError(401, "LOGIN_FAILED", "账号或密码错误，或账号已停用")
    return result


def authenticate(token: str | None) -> dict | None:
    if not token:
        return None
    with db.read_conn() as conn:
        row = conn.execute(
            "SELECT s.csrf_token, s.expires_at, u.* FROM sessions s JOIN users u ON u.id=s.user_id "
            "WHERE s.token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),),
        ).fetchone()
        if not row or not row["active"] or row["expires_at"] <= db.utcnow():
            return None
        actor = actor_from_user(row)
        actor["csrf_token"] = row["csrf_token"]
        actor["session_expires_at"] = row["expires_at"]
        return actor


def logout(actor: dict, token: str) -> dict:
    with db.write_tx() as conn:
        conn.execute("DELETE FROM sessions WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),))
        _audit(conn, actor, "auth.logout", "user", actor["id"], actor["display_name"], "主动退出登录")
    return {"ok": True}


def change_password(actor: dict, payload: dict) -> dict:
    current = payload.get("current_password") or ""
    new = _validate_password(payload.get("new_password"), "新密码")
    with db.write_tx() as conn:
        row = _actor(conn, actor)
        if not verify_password(current, row["password_hash"]):
            raise _bad("当前密码不正确", "WRONG_PASSWORD")
        if verify_password(new, row["password_hash"]):
            raise _bad("新密码不能与当前密码相同")
        now = db.utcnow()
        conn.execute("UPDATE users SET password_hash=?,updated_at=? WHERE id=?",
                     (hash_password(new), now, row["id"]))
        # Keep the current session; revoke all others.
        conn.execute("DELETE FROM sessions WHERE user_id=? AND token_hash<>?",
                     (row["id"], hashlib.sha256(actor.get("token", "").encode()).hexdigest()))
        _audit(conn, actor, "user.password_change", "user", row["id"], row["display_name"], "修改本人密码，其他会话已失效")
    return {"ok": True}


def list_users(actor: dict) -> dict:
    with db.read_conn() as conn:
        _gm(conn, actor)
        rows = conn.execute(
            "SELECT u.*, (SELECT GROUP_CONCAT(f.name,'、') FROM factory_assignments fa JOIN factories f ON f.id=fa.factory_id "
            "WHERE fa.dispatcher_user_id=u.id AND fa.ended_at IS NULL) AS factories "
            "FROM users u ORDER BY u.role='dispatcher', u.id"
        ).fetchall()
        users = []
        for r in rows:
            u = _public_user(r)
            u["factories"] = r["factories"] or ""
            u["factory_count"] = conn.execute(
                "SELECT COUNT(*) FROM factory_assignments WHERE dispatcher_user_id=? AND ended_at IS NULL", (r["id"],)
            ).fetchone()[0]
            users.append(u)
        return {"users": users}


def create_user(actor: dict, payload: dict) -> dict:
    display_name = _clean(payload.get("display_name"), "姓名", True, 40)
    username = _validate_username(payload.get("username"))
    password = _validate_password(payload.get("password"))
    role = payload.get("role") or "dispatcher"
    if role != "dispatcher":
        raise _bad("本系统仅由调度总经理管理调度员账号，新账号角色只能为调度业务员")
    with db.write_tx() as conn:
        _gm(conn, actor)
        if conn.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
            raise _bad("该账号已存在，请更换账号名", "DUPLICATE")
        now = db.utcnow()
        cur = conn.execute(
            "INSERT INTO users(username,display_name,role,password_hash,active,created_by,created_at,updated_at) "
            "VALUES (?,?,?,?,1,?,?,?)",
            (username, display_name, role, hash_password(password), actor["id"], now, now),
        )
        _audit(conn, actor, "user.create", "user", cur.lastrowid, display_name,
               {"username": username, "role": role})
        row = conn.execute("SELECT * FROM users WHERE id=?", (cur.lastrowid,)).fetchone()
        return {"ok": True, "user": _public_user(row)}


def update_user(actor: dict, user_id: int, payload: dict) -> dict:
    with db.write_tx() as conn:
        _gm(conn, actor)
        target = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if not target:
            raise _not_found("账号不存在")
        if target["role"] == "general_manager":
            raise _bad("调度总经理账号请在个人信息中维护，不能在此修改")
        changes: dict[str, Any] = {}
        display_name = _clean(payload.get("display_name", target["display_name"]), "姓名", True, 40)
        active = _bool(payload.get("active", target["active"]))
        if not active:
            assigned = conn.execute(
                "SELECT COUNT(*) FROM factory_assignments WHERE dispatcher_user_id=? AND ended_at IS NULL", (user_id,)
            ).fetchone()[0]
            if assigned:
                raise _bad(f"该调度员仍负责 {assigned} 家工厂，请先由总经理改派工厂后再停用账号", "HAS_FACTORIES")
            conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
        if display_name != target["display_name"]:
            changes["display_name"] = {"from": target["display_name"], "to": display_name}
        if active != target["active"]:
            changes["active"] = {"from": bool(target["active"]), "to": bool(active)}
        params: list[Any] = [display_name, active]
        sql = "UPDATE users SET display_name=?, active=?, updated_at=?"
        params.append(db.utcnow())
        if payload.get("password"):
            new_password = _validate_password(payload["password"], "新密码")
            sql += ", password_hash=?"
            params.append(hash_password(new_password))
            changes["password"] = "重置为新的临时密码，已有会话失效"
            conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
        params.append(user_id)
        conn.execute(sql + " WHERE id=?", params)
        _audit(conn, actor, "user.update", "user", user_id, display_name, changes or "更新账号信息")
        row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        return {"ok": True, "user": _public_user(row)}


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

def get_settings(actor: dict) -> dict:
    with db.read_conn() as conn:
        _actor(conn, actor)
        return {"settings": _settings(conn)}


def update_settings(actor: dict, payload: dict) -> dict:
    limits = {
        "stale_hours": (1, 168), "pending_hours": (1, 168), "confirm_hours": (1, 48),
        "backup_interval_hours": (1, 168), "backup_retention": (5, 200),
    }
    with db.write_tx() as conn:
        _gm(conn, actor)
        current = _settings(conn)
        changes: dict[str, Any] = {}
        values: dict[str, int] = {}
        for key, (low, high) in limits.items():
            raw = payload.get(key, current[key])
            try:
                if isinstance(raw, bool):
                    raise ValueError
                val = int(raw)
            except (TypeError, ValueError):
                raise _bad(f"{key} 必须是整数")
            if val < low or val > high:
                raise _bad(f"{key} 需要在 {low}–{high} 之间")
            values[key] = val
            if val != current[key]:
                changes[key] = {"from": current[key], "to": val}
        now = db.utcnow()
        for key, val in values.items():
            conn.execute(
                "INSERT INTO settings(key,value,updated_by,updated_at) VALUES (?,?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_by=excluded.updated_by,updated_at=excluded.updated_at",
                (key, str(val), actor["id"], now),
            )
        _audit(conn, actor, "settings.update", "settings", "thresholds", "监督与备份设置", changes or "未改变取值")
        return {"ok": True, "settings": _settings(conn)}


# ---------------------------------------------------------------------------
# Regions
# ---------------------------------------------------------------------------

def list_regions(actor: dict) -> dict:
    with db.read_conn() as conn:
        _actor(conn, actor)
        rows = conn.execute("SELECT * FROM regions ORDER BY name").fetchall()
        return {"regions": [dict(r) for r in rows]}


def create_region(actor: dict, payload: dict) -> dict:
    name = _clean(payload.get("name"), "区域名称", True, 30)
    with db.write_tx() as conn:
        _gm(conn, actor)
        if conn.execute("SELECT 1 FROM regions WHERE name=?", (name,)).fetchone():
            raise _bad("该区域已存在", "DUPLICATE")
        cur = conn.execute("INSERT INTO regions(name,created_at) VALUES (?,?)", (name, db.utcnow()))
        _audit(conn, actor, "region.create", "region", cur.lastrowid, name, "新增常用服务区域字典")
        return {"ok": True, "region": {"id": cur.lastrowid, "name": name}}


# ---------------------------------------------------------------------------
# Factories and primary-dispatcher assignment history
# ---------------------------------------------------------------------------

def _factory_rows(conn: sqlite3.Connection, where: str, params: tuple) -> list[dict]:
    rows = conn.execute(
        "SELECT f.*, fa.dispatcher_user_id, u.display_name AS dispatcher_name, fa.assigned_at "
        "FROM factories f LEFT JOIN factory_assignments fa ON fa.factory_id=f.id AND fa.ended_at IS NULL "
        "LEFT JOIN users u ON u.id=fa.dispatcher_user_id " + where + " ORDER BY f.id DESC", params
    ).fetchall()
    result = []
    for r in rows:
        item = dict(r)
        item["active"] = bool(item["active"])
        item["dispatcher_name"] = item.get("dispatcher_name") or ""
        result.append(item)
    return result


def list_factories(actor: dict) -> dict:
    with db.read_conn() as conn:
        row = _actor(conn, actor)
        if row["role"] == "general_manager":
            factories = _factory_rows(conn, "", ())
        else:
            factories = _factory_rows(
                conn,
                "JOIN factory_assignments mine ON mine.factory_id=f.id AND mine.ended_at IS NULL AND mine.dispatcher_user_id=? ",
                (row["id"],),
            )
        return {"factories": factories}


def _factory_fields(payload: dict, existing: sqlite3.Row | None = None) -> dict:
    e = existing
    code = _clean(payload.get("code", e["code"] if e else ""), "工厂代码", True, 12).upper()
    if not FACTORY_CODE_RE.match(code):
        raise _bad("工厂代码需为 2–12 位大写字母或数字（用于订单号，例如 JX、XJ）")
    return {
        "code": code,
        "name": _clean(payload.get("name", e["name"] if e else ""), "工厂名称", True, 80),
        "contact_name": _clean(payload.get("contact_name", e["contact_name"] if e else ""), "联系人", True, 40),
        "contact_phone": _clean(payload.get("contact_phone", e["contact_phone"] if e else ""), "联系电话", True, 40),
        "province": _clean(payload.get("province", e["province"] if e else ""), "省份", False, 30),
        "city": _clean(payload.get("city", e["city"] if e else ""), "城市", False, 30),
        "address": _clean(payload.get("address", e["address"] if e else ""), "地址", True, 200),
        "usual_cargo": _clean(payload.get("usual_cargo", e["usual_cargo"] if e else ""), "常运货物", False, 300),
        "notes": _clean(payload.get("notes", e["notes"] if e else ""), "备注", False, 1000),
        "active": _bool(payload.get("active", e["active"] if e else 1)),
    }


def create_factory(actor: dict, payload: dict) -> dict:
    fields = _factory_fields(payload)
    with db.write_tx() as conn:
        _gm(conn, actor)
        if conn.execute("SELECT 1 FROM factories WHERE code=?", (fields["code"],)).fetchone():
            raise _bad("工厂代码已存在，每家工厂的代码必须唯一", "DUPLICATE")
        now = db.utcnow()
        columns = ",".join(fields)
        cur = conn.execute(
            f"INSERT INTO factories({columns},created_at,updated_at) VALUES ({','.join('?' * len(fields))},?,?)",
            (*fields.values(), now, now),
        )
        _audit(conn, actor, "factory.create", "factory", cur.lastrowid, fields["name"],
               {"code": fields["code"], "contact_name": fields["contact_name"]})
        item = _factory_rows(conn, "WHERE f.id=?", (cur.lastrowid,))[0]
        return {"ok": True, "factory": item}


def update_factory(actor: dict, factory_id: int, payload: dict) -> dict:
    with db.write_tx() as conn:
        _gm(conn, actor)
        existing = conn.execute("SELECT * FROM factories WHERE id=?", (factory_id,)).fetchone()
        if not existing:
            raise _not_found("工厂不存在")
        fields = _factory_fields(payload, existing)
        if conn.execute("SELECT 1 FROM factories WHERE code=? AND id<>?", (fields["code"], factory_id)).fetchone():
            raise _bad("工厂代码已被其它工厂使用", "DUPLICATE")
        changes = {k: {"from": existing[k], "to": v} for k, v in fields.items() if existing[k] != v}
        assignments = ",".join(f"{k}=?" for k in fields)
        conn.execute(f"UPDATE factories SET {assignments},updated_at=? WHERE id=?",
                     (*fields.values(), db.utcnow(), factory_id))
        _audit(conn, actor, "factory.update", "factory", factory_id, fields["name"], changes or "未修改字段")
        return {"ok": True, "factory": _factory_rows(conn, "WHERE f.id=?", (factory_id,))[0]}


def assign_factory(actor: dict, factory_id: int, payload: dict) -> dict:
    reason = _clean(payload.get("reason"), "分配/调整原因", True, 300)
    raw_target = payload.get("dispatcher_user_id")
    with db.write_tx() as conn:
        _gm(conn, actor)
        factory = conn.execute("SELECT * FROM factories WHERE id=?", (factory_id,)).fetchone()
        if not factory:
            raise _not_found("工厂不存在")
        current = conn.execute(
            "SELECT fa.*,u.display_name FROM factory_assignments fa JOIN users u ON u.id=fa.dispatcher_user_id "
            "WHERE fa.factory_id=? AND fa.ended_at IS NULL", (factory_id,)
        ).fetchone()
        target = None
        if raw_target not in (None, "", 0, "0"):
            target = conn.execute("SELECT * FROM users WHERE id=?", (_int_id(raw_target, "调度员"),)).fetchone()
            if not target or target["role"] != "dispatcher":
                raise _bad("请选择有效的调度业务员账号")
            if not target["active"]:
                raise _bad("该调度员账号已停用，不能分配工厂")
            if current and current["dispatcher_user_id"] == target["id"]:
                raise _bad("该工厂当前已由这名调度员负责")
        elif not current:
            raise _bad("该工厂当前没有主责调度员")
        now = db.utcnow()
        old_name = current["display_name"] if current else "未分配"
        new_name = target["display_name"] if target else "未分配"
        if current:
            conn.execute(
                "UPDATE factory_assignments SET ended_at=?,ended_by=?,end_reason=? WHERE id=?",
                (now, actor["id"], reason, current["id"]),
            )
        new_id = None
        if target:
            cur = conn.execute(
                "INSERT INTO factory_assignments(factory_id,dispatcher_user_id,assigned_by,assigned_at,reason) "
                "VALUES (?,?,?,?,?)",
                (factory_id, target["id"], actor["id"], now, reason),
            )
            new_id = cur.lastrowid
        _audit(conn, actor, "factory.assign", "factory", factory_id, factory["name"],
               {"from": old_name, "to": new_name, "reason": reason, "assignment_id": new_id})
        return {"ok": True, "factory": _factory_rows(conn, "WHERE f.id=?", (factory_id,))[0]}


def factory_assignment_history(actor: dict, factory_id: int) -> dict:
    with db.read_conn() as conn:
        row = _actor(conn, actor)
        factory = conn.execute("SELECT * FROM factories WHERE id=?", (factory_id,)).fetchone()
        if not factory:
            raise _not_found("工厂不存在")
        if row["role"] != "general_manager":
            assigned = conn.execute(
                "SELECT 1 FROM factory_assignments WHERE factory_id=? AND dispatcher_user_id=? AND ended_at IS NULL",
                (factory_id, row["id"]),
            ).fetchone()
            if not assigned:
                raise _forbidden("只能查看自己名下工厂的分配记录")
        rows = conn.execute(
            "SELECT fa.*, u.display_name AS dispatcher_name, b.display_name AS assigned_by_name, "
            "eb.display_name AS ended_by_name FROM factory_assignments fa "
            "JOIN users u ON u.id=fa.dispatcher_user_id LEFT JOIN users b ON b.id=fa.assigned_by "
            "LEFT JOIN users eb ON eb.id=fa.ended_by WHERE fa.factory_id=? ORDER BY fa.id DESC",
            (factory_id,),
        ).fetchall()
        return {"history": [dict(r) for r in rows]}


# ---------------------------------------------------------------------------
# Vehicle templates and fleet
# ---------------------------------------------------------------------------

def _template_fields(payload: dict, existing: sqlite3.Row | None = None) -> dict:
    e = existing
    def pick(key: str, default: Any = "") -> Any:
        if key in payload:
            return payload[key]
        return e[key] if e is not None else default
    name = _clean(pick("name"), "车型名称", True, 80)
    body_type = pick("body_type")
    if body_type not in db.BODY_TYPES:
        raise _bad("请选择有效的厢体类型（厢式、高栏、平板或栏板）")
    volume = _number(pick("volume_m3"), "参考容积", 0.01, 200.0, required=False, allow_none=True)
    if body_type == "box" and volume is None:
        raise _bad("厢式车型必须维护有效参考容积")
    return {
        "name": name, "body_type": body_type,
        "length_m": _number(pick("length_m"), "车长", 1.0, 30.0),
        "inner_length_m": _number(pick("inner_length_m"), "内部长度", 0.5, 30.0, required=False, allow_none=True),
        "inner_width_m": _number(pick("inner_width_m"), "内部宽度", 0.5, 4.0, required=False, allow_none=True),
        "inner_height_m": _number(pick("inner_height_m"), "内部高度", 0.5, 5.0, required=False, allow_none=True),
        "rated_load_kg": _number(pick("rated_load_kg"), "额定载重", 100.0, 100_000.0),
        "volume_m3": volume,
        "rain_protected": _bool(pick("rain_protected", 0)),
        "shock_protected": _bool(pick("shock_protected", 0)),
        "precision_suitable": _bool(pick("precision_suitable", 0)),
        "machinery_suitable": _bool(pick("machinery_suitable", 0)),
        "notes": _clean(pick("notes", ""), "说明", False, 600),
        "source_title": _clean(pick("source_title", ""), "资料来源", False, 200),
        "source_url": _clean(pick("source_url", ""), "来源链接", False, 400),
        "active": _bool(pick("active", 1)),
    }


def list_templates(actor: dict) -> dict:
    with db.read_conn() as conn:
        _actor(conn, actor)
        rows = conn.execute("SELECT * FROM vehicle_templates ORDER BY active DESC, length_m, id").fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["body_label"] = db.BODY_TYPES[r["body_type"]]
            for k in ("rain_protected", "shock_protected", "precision_suitable", "machinery_suitable", "active"):
                item[k] = bool(item[k])
            out.append(item)
        return {"templates": out}


def create_template(actor: dict, payload: dict) -> dict:
    fields = _template_fields(payload)
    with db.write_tx() as conn:
        _gm(conn, actor)
        if conn.execute("SELECT 1 FROM vehicle_templates WHERE name=?", (fields["name"],)).fetchone():
            raise _bad("已存在同名车型模板，请修改名称", "DUPLICATE")
        now = db.utcnow()
        cur = conn.execute(
            f"INSERT INTO vehicle_templates({','.join(fields)},created_at,updated_at) "
            f"VALUES ({','.join('?' * len(fields))},?,?)",
            (*fields.values(), now, now),
        )
        _audit(conn, actor, "template.create", "vehicle_template", cur.lastrowid, fields["name"],
               {"body_type": fields["body_type"], "length_m": fields["length_m"], "rated_load_kg": fields["rated_load_kg"]})
        return {"ok": True, "id": cur.lastrowid}


def update_template(actor: dict, template_id: int, payload: dict) -> dict:
    with db.write_tx() as conn:
        _gm(conn, actor)
        existing = conn.execute("SELECT * FROM vehicle_templates WHERE id=?", (template_id,)).fetchone()
        if not existing:
            raise _not_found("车型模板不存在")
        fields = _template_fields(payload, existing)
        if conn.execute("SELECT 1 FROM vehicle_templates WHERE name=? AND id<>?", (fields["name"], template_id)).fetchone():
            raise _bad("已存在同名车型模板，请修改名称", "DUPLICATE")
        changes = {k: {"from": existing[k], "to": v} for k, v in fields.items() if existing[k] != v}
        conn.execute(
            f"UPDATE vehicle_templates SET {','.join(k + '=?' for k in fields)},updated_at=? WHERE id=?",
            (*fields.values(), db.utcnow(), template_id),
        )
        _audit(conn, actor, "template.update", "vehicle_template", template_id, fields["name"], changes or "未修改字段")
        return {"ok": True}


def _vehicle_fields(payload: dict, existing: sqlite3.Row | None, tpl: sqlite3.Row | None) -> dict:
    def pick(key: str, default: Any = None) -> Any:
        if key in payload and payload[key] is not None:
            return payload[key]
        if existing is not None:
            return existing[key]
        if tpl is not None and key in tpl.keys():
            return tpl[key]
        return default
    plate = _clean(pick("plate_no"), "车牌号", True, 20).upper().replace(" ", "")
    if len(plate) < 2:
        raise _bad("请输入有效车牌号")
    body_type = pick("body_type")
    if body_type not in db.BODY_TYPES:
        raise _bad("请选择有效的厢体类型")
    volume = _number(pick("volume_m3"), "有效容积", 0.01, 200.0, required=False, allow_none=True)
    if body_type == "box" and volume is None:
        raise _bad("厢式车辆必须维护有效容积；如车辆为开放式平板，请选择对应厢体类型")
    manual_status = pick("manual_status", "available")
    if manual_status not in ("available", "maintenance", "disabled"):
        raise _bad("车辆可用状态无效")
    template_id = pick("template_id")
    if template_id in ("", 0):
        template_id = None
    else:
        template_id = _int_id(template_id, "车型模板")
    return {
        "plate_no": plate,
        "name": _clean(pick("name", ""), "车辆名称", False, 80),
        "template_id": template_id,
        "body_type": body_type,
        "length_m": _number(pick("length_m"), "车长", 1.0, 30.0),
        "inner_length_m": _number(pick("inner_length_m"), "内部长度", 0.5, 30.0, required=False, allow_none=True),
        "inner_width_m": _number(pick("inner_width_m"), "内部宽度", 0.5, 4.0, required=False, allow_none=True),
        "inner_height_m": _number(pick("inner_height_m"), "内部高度", 0.5, 5.0, required=False, allow_none=True),
        "rated_load_kg": _number(pick("rated_load_kg"), "额定载重", 100.0, 100_000.0),
        "volume_m3": volume,
        "rain_protected": _bool(pick("rain_protected", 0)),
        "shock_protected": _bool(pick("shock_protected", 0)),
        "precision_suitable": _bool(pick("precision_suitable", 0)),
        "machinery_suitable": _bool(pick("machinery_suitable", 0)),
        "manual_status": manual_status,
        "status_note": _clean(pick("status_note", ""), "状态说明", False, 300),
        "notes": _clean(pick("notes", ""), "备注", False, 600),
    }


def _active_tasks(conn: sqlite3.Connection, column: str, row_id: int) -> list[dict]:
    if column not in ("driver_id", "vehicle_id"):
        raise ValueError(column)
    rows = conn.execute(
        f"SELECT a.id, a.shipment_id, a.status, a.reserved_from_at, a.reserved_until_at, s.shipment_no, "
        f"s.status AS shipment_status, o.origin, o.destination, s.eta_at "
        f"FROM assignments a JOIN shipments s ON s.id=a.shipment_id "
        f"JOIN customer_orders o ON o.id=s.customer_order_id "
        f"WHERE a.{column}=? AND a.active=1 ORDER BY a.reserved_from_at",
        (row_id,),
    ).fetchall()
    return [{
        "assignment_id": r["id"], "shipment_id": r["shipment_id"], "shipment_no": r["shipment_no"],
        "status": r["status"], "status_label": db.SHIPMENT_STATUS[r["status"]] if r["status"] in db.SHIPMENT_STATUS else r["status"],
        "origin": r["origin"], "destination": r["destination"], "eta_at": r["eta_at"],
        "reserved_from_at": r["reserved_from_at"], "reserved_until_at": r["reserved_until_at"],
    } for r in rows]


def _vehicle_derived_status(row: sqlite3.Row, tasks: list[dict]) -> tuple[str, str]:
    if row["manual_status"] == "disabled":
        return "disabled", "已停用"
    if row["manual_status"] == "maintenance":
        return "maintenance", "维修保养"
    if tasks:
        if any(t["status"] in ("loaded", "in_transit", "arrived", "exception") for t in tasks):
            return "busy", "执行任务中"
        return "busy", "任务占用中"
    return "available", "空闲"


def _driver_derived_status(row: sqlite3.Row, tasks: list[dict]) -> tuple[str, str]:
    if row["manual_status"] == "disabled":
        return "disabled", "已停用"
    if row["manual_status"] == "unavailable":
        return "unavailable", "暂不可接单"
    if tasks:
        if any(t["status"] in ("loaded", "in_transit", "arrived", "exception") for t in tasks):
            return "busy", "在途/执行任务"
        if any(t["status"] == "pending_confirmation" for t in tasks):
            return "busy", "有任务待确认"
        return "busy", "任务占用中"
    return "available", "空闲"


def _limit_pool_details(conn, actor, items):
    user = _actor(conn, actor)
    if user["role"] == "general_manager":
        return
    scope, args = _visible_orders_where(user)
    visible = {r[0] for r in conn.execute(
        "SELECT a.id FROM assignments a JOIN shipments s ON s.id=a.shipment_id "
        "JOIN customer_orders o ON o.id=s.customer_order_id WHERE a.active=1" + scope, args)}
    for item in items:
        item["active_tasks"] = [
            t if t["assignment_id"] in visible else
            {"shipment_no": "其他工厂", "status_label": "已占用", "reserved_until_at": t["reserved_until_at"]}
            for t in item["active_tasks"]]


def list_vehicles(actor: dict) -> dict:
    with db.read_conn() as conn:
        _actor(conn, actor)
        rows = conn.execute(
            "SELECT v.*, t.name AS template_name, b.driver_id AS bound_driver_id, d.name AS bound_driver_name, "
            "b.started_at AS bound_since FROM vehicles v LEFT JOIN vehicle_templates t ON t.id=v.template_id "
            "LEFT JOIN driver_vehicle_bindings b ON b.vehicle_id=v.id AND b.ended_at IS NULL "
            "LEFT JOIN drivers d ON d.id=b.driver_id ORDER BY v.id DESC"
        ).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            tasks = _active_tasks(conn, "vehicle_id", r["id"])
            item["active_tasks"] = tasks
            code, label = _vehicle_derived_status(r, tasks)
            item["derived_status"] = code
            item["derived_status_label"] = label
            item["body_label"] = db.BODY_TYPES[r["body_type"]]
            item["bound_driver_name"] = r["bound_driver_name"] or ""
            for k in ("rain_protected", "shock_protected", "precision_suitable", "machinery_suitable"):
                item[k] = bool(item[k])
            out.append(item)
        _limit_pool_details(conn, actor, out)
        return {"vehicles": out}


def create_vehicle(actor: dict, payload: dict) -> dict:
    with db.write_tx() as conn:
        _gm(conn, actor)
        tpl = None
        if payload.get("template_id") not in (None, "", 0):
            tpl = conn.execute("SELECT * FROM vehicle_templates WHERE id=?",
                               (_int_id(payload.get("template_id"), "车型模板"),)).fetchone()
            if not tpl:
                raise _bad("所选车型模板不存在")
        fields = _vehicle_fields(payload, None, tpl)
        if fields["template_id"] is not None and not conn.execute(
            "SELECT 1 FROM vehicle_templates WHERE id=?", (fields["template_id"],)
        ).fetchone():
            raise _bad("所选车型模板不存在")
        if fields["template_id"] is None and tpl is not None:
            fields["template_id"] = tpl["id"]
        if conn.execute("SELECT 1 FROM vehicles WHERE plate_no=?", (fields["plate_no"],)).fetchone():
            raise _bad("该车牌号已登记，请勿重复添加", "DUPLICATE")
        now = db.utcnow()
        cur = conn.execute(
            f"INSERT INTO vehicles({','.join(fields)},created_at,updated_at) VALUES ({','.join('?' * len(fields))},?,?)",
            (*fields.values(), now, now),
        )
        _audit(conn, actor, "vehicle.create", "vehicle", cur.lastrowid, fields["plate_no"],
               {k: fields[k] for k in ("body_type", "length_m", "rated_load_kg", "volume_m3", "template_id")})
        return {"ok": True, "id": cur.lastrowid}


def update_vehicle(actor: dict, vehicle_id: int, payload: dict) -> dict:
    with db.write_tx() as conn:
        _gm(conn, actor)
        existing = conn.execute("SELECT * FROM vehicles WHERE id=?", (vehicle_id,)).fetchone()
        if not existing:
            raise _not_found("车辆不存在")
        tpl = None
        fields = _vehicle_fields(payload, existing, tpl)
        if fields["template_id"] is not None and not conn.execute(
            "SELECT 1 FROM vehicle_templates WHERE id=?", (fields["template_id"],)
        ).fetchone():
            raise _bad("所选车型模板不存在")
        if conn.execute("SELECT 1 FROM vehicles WHERE plate_no=? AND id<>?", (fields["plate_no"], vehicle_id)).fetchone():
            raise _bad("该车牌号已登记给其它车辆", "DUPLICATE")
        changes = {k: {"from": existing[k], "to": v} for k, v in fields.items() if existing[k] != v}
        conn.execute(
            f"UPDATE vehicles SET {','.join(k + '=?' for k in fields)},updated_at=? WHERE id=?",
            (*fields.values(), db.utcnow(), vehicle_id),
        )
        _audit(conn, actor, "vehicle.update", "vehicle", vehicle_id, fields["plate_no"], changes or "未修改字段")
        return {"ok": True}


def _region_names(conn: sqlite3.Connection, driver_id: int) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT r.id, r.name FROM regions r JOIN driver_regions dr ON dr.region_id=r.id WHERE dr.driver_id=? ORDER BY r.name",
        (driver_id,),
    ).fetchall()]


def _set_driver_regions(conn: sqlite3.Connection, driver_id: int, region_ids: Any) -> None:
    conn.execute("DELETE FROM driver_regions WHERE driver_id=?", (driver_id,))
    if not region_ids:
        return
    if not isinstance(region_ids, list):
        raise _bad("常用服务区域格式无效")
    seen = set()
    for raw in region_ids:
        rid = _int_id(raw, "服务区域")
        if rid in seen:
            continue
        seen.add(rid)
        if not conn.execute("SELECT 1 FROM regions WHERE id=?", (rid,)).fetchone():
            raise _bad("所选服务区域不存在")
        conn.execute("INSERT INTO driver_regions(driver_id,region_id) VALUES (?,?)", (driver_id, rid))


def _driver_fields(payload: dict, existing: sqlite3.Row | None = None) -> dict:
    e = existing
    def pick(key: str, default: Any = "") -> Any:
        if key in payload:
            return payload[key]
        return e[key] if e is not None else default
    category = pick("category", "internal")
    if category not in ("internal", "partner"):
        raise _bad("司机类别只能是内部专职或合作司机")
    manual_status = pick("manual_status", "available")
    if manual_status not in ("available", "unavailable", "disabled"):
        raise _bad("司机可用状态无效")
    return {
        "employee_no": _clean(pick("employee_no"), "司机编号", True, 24),
        "name": _clean(pick("name"), "姓名", True, 40),
        "phone": _clean(pick("phone", ""), "联系电话", False, 40),
        "category": category,
        "manual_status": manual_status,
        "status_note": _clean(pick("status_note", ""), "状态说明", False, 300),
        "notes": _clean(pick("notes", ""), "备注", False, 600),
    }


def _driver_to_dict(conn: sqlite3.Connection, r: sqlite3.Row) -> dict:
    item = dict(r)
    item["category_label"] = "内部专职" if r["category"] == "internal" else "合作司机"
    item["regions"] = _region_names(conn, r["id"])
    item["region_ids"] = [x["id"] for x in item["regions"]]
    binding = conn.execute(
        "SELECT b.*, v.plate_no, v.name AS vehicle_name, v.body_type, v.length_m, v.rated_load_kg, v.volume_m3 "
        "FROM driver_vehicle_bindings b JOIN vehicles v ON v.id=b.vehicle_id WHERE b.driver_id=? AND b.ended_at IS NULL",
        (r["id"],),
    ).fetchone()
    item["binding"] = dict(binding) if binding else None
    if binding:
        item["binding"]["body_label"] = db.BODY_TYPES[binding["body_type"]]
    tasks = _active_tasks(conn, "driver_id", r["id"])
    item["active_tasks"] = tasks
    code, label = _driver_derived_status(r, tasks)
    item["derived_status"] = code
    item["derived_status_label"] = label
    stats = conn.execute(
        "SELECT COUNT(*) AS total, "
        "SUM(CASE WHEN status='completed' THEN 1 ELSE 0 END) AS completed, "
        "SUM(CASE WHEN status IN ('refused','unable') THEN 1 ELSE 0 END) AS declined, "
        "SUM(CASE WHEN status='pending_confirmation' AND active=1 THEN 1 ELSE 0 END) AS awaiting "
        "FROM assignments WHERE driver_id=?", (r["id"],)
    ).fetchone()
    item["stats"] = {"total": stats["total"], "completed": stats["completed"] or 0,
                     "declined": stats["declined"] or 0, "awaiting": stats["awaiting"] or 0}
    return item


def list_drivers(actor: dict) -> dict:
    with db.read_conn() as conn:
        _actor(conn, actor)
        rows = conn.execute("SELECT * FROM drivers ORDER BY id DESC").fetchall()
        items = [_driver_to_dict(conn, r) for r in rows]
        _limit_pool_details(conn, actor, items)
        return {"drivers": items}


def create_driver(actor: dict, payload: dict) -> dict:
    fields = _driver_fields(payload)
    with db.write_tx() as conn:
        _gm(conn, actor)
        if conn.execute("SELECT 1 FROM drivers WHERE employee_no=?", (fields["employee_no"],)).fetchone():
            raise _bad("该司机编号已存在", "DUPLICATE")
        now = db.utcnow()
        cur = conn.execute(
            f"INSERT INTO drivers({','.join(fields)},created_at,updated_at) VALUES ({','.join('?' * len(fields))},?,?)",
            (*fields.values(), now, now),
        )
        driver_id = cur.lastrowid
        _set_driver_regions(conn, driver_id, payload.get("region_ids", []))
        _audit(conn, actor, "driver.create", "driver", driver_id, fields["name"],
               {"employee_no": fields["employee_no"], "category": fields["category"]})
        if payload.get("vehicle_id") not in (None, "", 0):
            _bind_vehicle(conn, actor, driver_id, _int_id(payload["vehicle_id"], "车辆"),
                          _clean(payload.get("binding_reason") or "初始固定绑定车辆", "绑定原因", True, 300))
        row = conn.execute("SELECT * FROM drivers WHERE id=?", (driver_id,)).fetchone()
        return {"ok": True, "driver": _driver_to_dict(conn, row)}


def update_driver(actor: dict, driver_id: int, payload: dict) -> dict:
    with db.write_tx() as conn:
        _gm(conn, actor)
        existing = conn.execute("SELECT * FROM drivers WHERE id=?", (driver_id,)).fetchone()
        if not existing:
            raise _not_found("司机不存在")
        fields = _driver_fields(payload, existing)
        if conn.execute("SELECT 1 FROM drivers WHERE employee_no=? AND id<>?", (fields["employee_no"], driver_id)).fetchone():
            raise _bad("该司机编号已存在", "DUPLICATE")
        changes = {k: {"from": existing[k], "to": v} for k, v in fields.items() if existing[k] != v}
        if "region_ids" in payload:
            old = [r["id"] for r in _region_names(conn, driver_id)]
            new = sorted(set(_int_id(x, "服务区域") for x in (payload.get("region_ids") or [])))
            if new != sorted(old):
                names = [dict(id=x) for x in new]
                changes["region_ids"] = {"from": old, "to": new}
            _set_driver_regions(conn, driver_id, payload.get("region_ids") or [])
        conn.execute(
            f"UPDATE drivers SET {','.join(k + '=?' for k in fields)},updated_at=? WHERE id=?",
            (*fields.values(), db.utcnow(), driver_id),
        )
        _audit(conn, actor, "driver.update", "driver", driver_id, fields["name"], changes or "未修改字段")
        row = conn.execute("SELECT * FROM drivers WHERE id=?", (driver_id,)).fetchone()
        return {"ok": True, "driver": _driver_to_dict(conn, row)}


def _bind_vehicle(conn: sqlite3.Connection, actor: dict, driver_id: int, vehicle_id: int, reason: str) -> None:
    driver = conn.execute("SELECT * FROM drivers WHERE id=?", (driver_id,)).fetchone()
    vehicle = conn.execute("SELECT * FROM vehicles WHERE id=?", (vehicle_id,)).fetchone()
    if not driver:
        raise _not_found("司机不存在")
    if not vehicle:
        raise _not_found("车辆不存在")
    if vehicle["manual_status"] == "disabled":
        raise _bad("该车辆已停用，不能绑定")
    driver_tasks = _active_tasks(conn, "driver_id", driver_id)
    if driver_tasks:
        raise _bad("该司机仍有未结束的运输任务，请先完成或改派后再调整固定绑定车辆", "DRIVER_BUSY")
    vehicle_tasks = _active_tasks(conn, "vehicle_id", vehicle_id)
    if vehicle_tasks:
        raise _bad("该车辆仍有未结束的运输任务，不能调整固定绑定关系", "VEHICLE_BUSY")
    current = conn.execute(
        "SELECT b.*, v.plate_no FROM driver_vehicle_bindings b JOIN vehicles v ON v.id=b.vehicle_id "
        "WHERE b.driver_id=? AND b.ended_at IS NULL", (driver_id,)
    ).fetchone()
    if current and current["vehicle_id"] == vehicle_id:
        raise _bad("该司机已固定绑定此车辆")
    occupied = conn.execute(
        "SELECT b.*, d.name AS driver_name FROM driver_vehicle_bindings b JOIN drivers d ON d.id=b.driver_id "
        "WHERE b.vehicle_id=? AND b.ended_at IS NULL", (vehicle_id,)
    ).fetchone()
    if occupied:
        raise _bad(f"车辆 {vehicle['plate_no']} 已固定绑定给 {occupied['driver_name']}，请先解除其绑定", "VEHICLE_BOUND")
    now = db.utcnow()
    old_vehicle = current["plate_no"] if current else None
    if current:
        conn.execute(
            "UPDATE driver_vehicle_bindings SET ended_at=?,changed_by=?,reason=? WHERE id=?",
            (now, actor["id"], reason, current["id"]),
        )
    conn.execute(
        "INSERT INTO driver_vehicle_bindings(driver_id,vehicle_id,started_at,changed_by,reason) VALUES (?,?,?,?,?)",
        (driver_id, vehicle_id, now, actor["id"], reason),
    )
    _audit(conn, actor, "driver.binding_change", "driver", driver_id, driver["name"],
           {"from_vehicle": old_vehicle, "to_vehicle": vehicle["plate_no"], "reason": reason})


def change_driver_binding(actor: dict, driver_id: int, payload: dict) -> dict:
    reason = _clean(payload.get("reason"), "调整原因", True, 300)
    with db.write_tx() as conn:
        _gm(conn, actor)
        vehicle_id = payload.get("vehicle_id")
        driver = conn.execute("SELECT * FROM drivers WHERE id=?", (driver_id,)).fetchone()
        if not driver:
            raise _not_found("司机不存在")
        if vehicle_id in (None, "", 0, "0"):
            if _active_tasks(conn, "driver_id", driver_id):
                raise _bad("该司机仍有未结束的运输任务，不能解除绑定", "DRIVER_BUSY")
            current = conn.execute(
                "SELECT b.*, v.plate_no FROM driver_vehicle_bindings b JOIN vehicles v ON v.id=b.vehicle_id "
                "WHERE b.driver_id=? AND b.ended_at IS NULL", (driver_id,)
            ).fetchone()
            if not current:
                raise _bad("该司机当前没有固定绑定车辆")
            conn.execute(
                "UPDATE driver_vehicle_bindings SET ended_at=?,changed_by=?,reason=? WHERE id=?",
                (db.utcnow(), actor["id"], reason, current["id"]),
            )
            _audit(conn, actor, "driver.binding_end", "driver", driver_id, driver["name"],
                   {"vehicle": current["plate_no"], "reason": reason})
        else:
            _bind_vehicle(conn, actor, driver_id, _int_id(vehicle_id, "车辆"), reason)
        row = conn.execute("SELECT * FROM drivers WHERE id=?", (driver_id,)).fetchone()
        return {"ok": True, "driver": _driver_to_dict(conn, row)}


# ---------------------------------------------------------------------------
# Customer orders and transport shipments
# ---------------------------------------------------------------------------

def _leg_fields(payload: dict, driver_freight_cents: int | None = None, require_freight: bool = False,
                customer_freight_cents: int | None = None) -> dict:
    required_body = payload.get("required_body_type")
    if required_body in ("", None):
        required_body = None
    elif required_body not in db.BODY_TYPES:
        raise _bad("要求的厢体类型无效")
    if "driver_freight_yuan" in payload and payload.get("driver_freight_yuan") not in (None, ""):
        driver_cents = _money_cents(payload.get("driver_freight_yuan"), "司机运费")
    elif driver_freight_cents is not None:
        driver_cents = int(driver_freight_cents)
    elif require_freight:
        raise _bad("请填写司机运费（本车计划支付给司机的承运费用）")
    else:
        driver_cents = 0
    if payload.get("customer_freight_yuan") not in (None, ""):
        customer_cents = _money_cents(payload.get("customer_freight_yuan"), "客户运费")
    else:
        customer_cents = int(customer_freight_cents) if customer_freight_cents is not None else None
    return {
        "cargo_name": _clean(payload.get("cargo_name") or payload.get("name"), "货物名称", True, 80),
        "cargo_description": _clean(payload.get("cargo_description") or payload.get("description") or "", "货物说明", False, 500),
        "weight_kg": _number(payload.get("weight_kg"), "货物重量", 0.1, 120_000.0),
        "volume_m3": _number(payload.get("volume_m3"), "货物体积", 0.01, 600.0),
        "min_length_m": _number(payload.get("min_length_m", 0), "最小车长", 0.0, 30.0),
        "required_body_type": required_body,
        "rain_sensitive": _bool(payload.get("rain_sensitive")),
        "shock_sensitive": _bool(payload.get("shock_sensitive")),
        "precision_sensitive": _bool(payload.get("precision_sensitive")),
        "large_machinery": _bool(payload.get("large_machinery")),
        "notes": _clean(payload.get("cargo_notes", payload.get("notes", "")), "货物备注", False, 500),
        "driver_freight_cents": driver_cents,
        "customer_freight_cents": customer_cents,
    }


def _order_fields(conn: sqlite3.Connection, payload: dict, existing: sqlite3.Row | None = None) -> dict:
    e = existing
    def pick(key: str, default: Any = "") -> Any:
        if key in payload:
            return payload[key]
        return e[key] if e is not None else default
    if e is None:
        factory_id = _int_id(payload.get("factory_id"), "工厂")
        factory = conn.execute("SELECT * FROM factories WHERE id=?", (factory_id,)).fetchone()
        if not factory:
            raise _bad("请选择有效的合作工厂")
        if not factory["active"]:
            raise _bad("该工厂档案已停用，不能新建订单")
    else:
        factory_id = e["factory_id"]
        factory = conn.execute("SELECT * FROM factories WHERE id=?", (factory_id,)).fetchone()
    pickup_start_at = _to_utc(pick("pickup_start_at"), "计划装货开始时间")
    pickup_end_at = _to_utc(pick("pickup_end_at"), "计划装货结束时间")
    delivery_deadline_at = _to_utc(pick("delivery_deadline_at"), "要求送达时间")
    if pickup_end_at <= pickup_start_at:
        raise _bad("计划装货结束时间必须晚于开始时间")
    if delivery_deadline_at < pickup_end_at:
        raise _bad("要求送达时间不能早于计划装货结束时间")
    region_id = pick("destination_region_id")
    if region_id in ("", None, 0, "0"):
        region_id = None
    else:
        region_id = _int_id(region_id, "目的地常用区域")
        if not conn.execute("SELECT 1 FROM regions WHERE id=?", (region_id,)).fetchone():
            raise _bad("所选目的地常用区域不存在")
    result = {
        "factory_id": factory_id, "origin": _clean(pick("origin"), "始发地", True, 100),
        "destination": _clean(pick("destination"), "目的地", True, 100),
        "destination_region_id": region_id,
        "pickup_start_at": pickup_start_at, "pickup_end_at": pickup_end_at,
        "delivery_deadline_at": delivery_deadline_at,
        "notes": _clean(payload.get("order_notes", pick("notes", "")), "订单备注", False, 1000),
        "customer_freight_cents": (
            _money_cents(payload.get("customer_freight_yuan"), "客户运费")
            if "customer_freight_yuan" in payload else
            (int(e["customer_freight_cents"]) if e is not None else None)
        ),
    }
    if result["customer_freight_cents"] is None:
        raise _bad("请填写客户运费（向工厂收取的订单运输费用）")
    return result


def _extract_legs(payload: dict, existing_legs: list[sqlite3.Row] | None = None,
                  require_freight: bool = False) -> list[dict]:
    raw = payload.get("legs")
    if raw is None:
        raw = [payload]
    if not isinstance(raw, list) or not raw:
        raise _bad("请至少登记一车货物")
    if len(raw) > 30:
        raise _bad("一张订单最多拆分为 30 个运输任务")
    result = []
    for i, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            raise _bad(f"第 {i} 个运输任务的数据格式无效")
        try:
            fallback = int(existing_legs[i - 1]["driver_freight_cents"]) if existing_legs and i <= len(existing_legs) else None
            customer_fallback = (
                int(existing_legs[i - 1]["customer_freight_cents"])
                if existing_legs and i <= len(existing_legs) else None
            )
            result.append(_leg_fields(item, driver_freight_cents=fallback, require_freight=require_freight,
                                      customer_freight_cents=customer_fallback))
        except ApiError as exc:
            raise _bad(f"第 {i} 车：{exc.message}", exc.code)
    return result


def _generate_order_no(conn: sqlite3.Connection, factory_code: str, now: datetime) -> str:
    base = f"{factory_code}-{now.strftime('%Y%m%d-%H%M')}"
    last = conn.execute(
        "SELECT order_no FROM customer_orders WHERE order_no LIKE ? ORDER BY order_no DESC LIMIT 1",
        (base + "-%",),
    ).fetchone()
    used = set()
    for r in conn.execute("SELECT order_no FROM customer_orders WHERE order_no LIKE ?", (base + "-%",)):
        try:
            used.add(int(r["order_no"].rsplit("-", 1)[1]))
        except ValueError:
            pass
    seq = 1
    while seq in used or seq > 999:
        seq += 1
    if seq > 999:
        raise ApiError(409, "ORDER_NO_EXHAUSTED", "当前分钟订单编号已用尽，请稍后重试")
    return f"{base}-{seq:02d}"


def _insert_shipment(conn: sqlite3.Connection, order_id: int, seq_no: int, shipment_no: str,
                     order_values: dict, leg: dict, actor: dict, now: str) -> int:
    data = {
        "customer_order_id": order_id, "seq_no": seq_no, "shipment_no": shipment_no,
        **leg,
        "customer_freight_cents": int(leg.get("customer_freight_cents") or 0),
        "pickup_start_at": order_values["pickup_start_at"], "pickup_end_at": order_values["pickup_end_at"],
        "delivery_deadline_at": order_values["delivery_deadline_at"],
        "status": "pending_dispatch", "status_since_at": now, "created_by": actor["id"],
        "created_at": now, "updated_at": now,
    }
    cur = conn.execute(
        f"INSERT INTO shipments({','.join(data)}) VALUES ({','.join('?' * len(data))})", tuple(data.values())
    )
    return cur.lastrowid


def _allocate_customer_freight(legs: list[dict], total_cents: int) -> None:
    """Validate that the shipment-level receipts add up to the order contract."""
    if len(legs) == 1:
        item = legs[0].get("customer_freight_cents")
        if item is not None and int(item) != int(total_cents):
            raise _bad("单车订单的客户运费应与订单合同运费一致")
        legs[0]["customer_freight_cents"] = int(total_cents)
        return
    missing = [str(i) for i, leg in enumerate(legs, 1) if leg.get("customer_freight_cents") is None]
    if missing:
        raise _bad("一单多车时，请为每一车填写客户运费（第 " + "、".join(missing) + " 车未填写）")
    allocated = sum(int(leg["customer_freight_cents"]) for leg in legs)
    if allocated != int(total_cents):
        raise _bad(
            f"各车客户运费合计 ¥{_yuan(allocated):.2f} 必须等于订单合同运费 ¥{_yuan(total_cents):.2f}",
        )


def create_order(actor: dict, payload: dict) -> dict:
    legs = _extract_legs(payload, require_freight=True)
    with db.write_tx() as conn:
        actor_row = _actor(conn, actor)
        factory_id = _int_id(payload.get("factory_id"), "工厂")
        _require_factory_access(conn, actor, factory_id)
        key = _clean(payload.get("request_key"), "提交标识", False, 100)
        if key:
            fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
            previous = conn.execute("SELECT * FROM order_requests WHERE actor_id=? AND request_key=?",
                                    (actor_row["id"], key)).fetchone()
            if previous:
                if previous["fingerprint"] != fingerprint:
                    raise ApiError(409, "REQUEST_CHANGED", "该次提交已保存，请刷新订单后再修订")
                record = _order_for_actor(conn, actor, previous["order_id"])
                return {"ok": True, "order": _order_detail(conn, record)}
        values = _order_fields(conn, payload)
        _allocate_customer_freight(legs, values["customer_freight_cents"])
        factory = conn.execute("SELECT * FROM factories WHERE id=?", (factory_id,)).fetchone()
        now_dt = db.local_now()
        now = db.utcnow()
        order_no = _generate_order_no(conn, factory["code"], now_dt)
        cur = conn.execute(
            "INSERT INTO customer_orders(order_no,factory_id,factory_code_snapshot,factory_name_snapshot,origin,destination,"
            "destination_region_id,pickup_start_at,pickup_end_at,delivery_deadline_at,notes,customer_freight_cents,"
            "created_by,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (order_no, factory_id, factory["code"], factory["name"], values["origin"], values["destination"],
             values["destination_region_id"], values["pickup_start_at"], values["pickup_end_at"],
             values["delivery_deadline_at"], values["notes"], values["customer_freight_cents"], actor["id"], now, now),
        )
        order_id = cur.lastrowid
        if key:
            conn.execute("INSERT INTO order_requests VALUES(?,?,?,?)", (actor_row["id"], key, fingerprint, order_id))
        shipment_ids = []
        multi = len(legs) > 1
        for i, leg in enumerate(legs, 1):
            shipment_no = f"{order_no}-{i}" if multi else order_no
            shipment_ids.append(_insert_shipment(conn, order_id, i if multi else 0, shipment_no, values, leg, actor, now))
        detail = (f"客户订单 {order_no}，{factory['name']}，{values['origin']} → {values['destination']}，共 {len(legs)} 个运输任务；"
                  f"客户运费 ¥{_yuan(values['customer_freight_cents']):.2f}，司机运费合计 ¥{_yuan(sum(x['driver_freight_cents'] for x in legs)):.2f}")
        _audit(conn, actor, "order.create", "customer_order", order_id, order_no,
               {"factory": factory["name"], "legs": len(legs), "shipment_ids": shipment_ids,
                "route": f"{values['origin']}→{values['destination']}",
                "customer_freight_yuan": _yuan(values["customer_freight_cents"]),
                "driver_freight_yuan": _yuan(sum(x["driver_freight_cents"] for x in legs))})
        _timeline(conn, order_id, None, "order_created", "订单登记", detail, actor)
        if multi:
            _timeline(conn, order_id, None, "order_split", f"同一客户订单拆分为 {len(legs)} 车",
                      "对外仍为一张客户订单，只计一次客户订单量；各车分别调度、分别跟踪，运输单号为 " +
                      "、".join(f"{order_no}-{i}" for i in range(1, len(legs) + 1)), actor)
        order = conn.execute("SELECT * FROM customer_orders WHERE id=?", (order_id,)).fetchone()
        return {"ok": True, "order": _order_detail(conn, order)}


def _revision(conn, order_id):
    return conn.execute("SELECT COALESCE(MAX(id),0) FROM timeline_events WHERE customer_order_id=?", (order_id,)).fetchone()[0]


def _check_revision(conn, order_id, payload):
    if str(payload.get("revision")) != str(_revision(conn, order_id)):
        raise ApiError(409, "ORDER_CHANGED", "订单已更新或缺少版本，请重新打开核对后再提交")


def _order_detail(conn: sqlite3.Connection, order: sqlite3.Row) -> dict:
    data = dict(order)
    data["revision"] = _revision(conn, order["id"])
    data["creator_name"] = conn.execute("SELECT display_name FROM users WHERE id=?", (order["created_by"],)).fetchone()
    data["creator_name"] = data["creator_name"]["display_name"] if isinstance(data["creator_name"], sqlite3.Row) else ""
    factory = conn.execute("SELECT * FROM factories WHERE id=?", (order["factory_id"],)).fetchone()
    data["factory"] = dict(factory) if factory else None
    shipments = []
    tracking = []
    for s in conn.execute("SELECT * FROM shipments WHERE customer_order_id=? ORDER BY seq_no, id", (order["id"],)).fetchall():
        sd = dict(s)
        sd["status_label"] = db.SHIPMENT_STATUS.get(s["status"], s["status"])
        sd["customer_freight_cents"] = int(s["customer_freight_cents"] or 0)
        sd["customer_freight_yuan"] = _yuan(sd["customer_freight_cents"])
        sd["driver_freight_yuan"] = _yuan(s["driver_freight_cents"])
        assignments = []
        for a in conn.execute("SELECT * FROM assignments WHERE shipment_id=? ORDER BY seq_no", (s["id"],)).fetchall():
            ad = dict(a)
            ad["status_label"] = _assignment_status_label(a["status"])
            ad["driver_freight_yuan"] = _yuan(a["driver_freight_cents"])
            pb = conn.execute("SELECT display_name FROM users WHERE id=?", (a["proposed_by"],)).fetchone()
            ad["proposed_by_name"] = pb["display_name"] if pb else ""
            rb = conn.execute("SELECT display_name FROM users WHERE id=?", (a["response_by"],)).fetchone() if a["response_by"] else None
            ad["response_by_name"] = rb["display_name"] if rb else ""
            assignments.append(ad)
        sd["assignments"] = assignments
        sd["active_assignment"] = next((a for a in assignments if a["active"]), None)
        shipments.append(sd)
    for t in conn.execute(
        "SELECT t.*, s.shipment_no FROM tracking_updates t JOIN shipments s ON s.id=t.shipment_id "
        "WHERE s.customer_order_id=? ORDER BY t.created_at DESC, t.id DESC", (order["id"],)
    ).fetchall():
        td = dict(t)
        td["status_label"] = db.SHIPMENT_STATUS.get(t["status"], t["status"])
        tracking.append(td)
    for shipment in shipments:
        history = [t for t in tracking if t["shipment_id"] == shipment["id"]]
        shipment["started"] = any(t["status"] in ("loaded", "in_transit", "arrived") for t in history)
        active = shipment["active_assignment"]
        if active and active["status"] == "exception":
            shipment["resume_from"] = next((t["status"] for t in history
                                            if t["assignment_id"] == active["id"] and t["status"] != "exception"), "assigned")
    timeline = [dict(t) for t in conn.execute(
        "SELECT * FROM timeline_events WHERE customer_order_id=? ORDER BY created_at DESC, id DESC", (order["id"],)
    ).fetchall()]
    data["shipments"] = shipments
    data["tracking"] = tracking
    data["timeline"] = timeline
    eligible = [s for s in shipments if s["status"] not in ("cancelled", "superseded")]
    data["contract_freight_cents"] = int(order["customer_freight_cents"])
    data["contract_freight_yuan"] = _yuan(order["customer_freight_cents"])
    data["customer_freight_cents"] = sum(int(s["customer_freight_cents"] or 0) for s in eligible)
    data["customer_freight_yuan"] = _yuan(data["customer_freight_cents"])
    data["driver_freight_cents"] = sum(int(s["driver_freight_cents"]) for s in eligible)
    data["driver_freight_yuan"] = _yuan(data["driver_freight_cents"])
    data["gross_profit_cents"] = data["customer_freight_cents"] - data["driver_freight_cents"]
    data["gross_profit_yuan"] = _yuan(data["gross_profit_cents"])
    return data


def _assignment_status_label(status: str) -> str:
    labels = {
        "pending_confirmation": "待司机确认", "assigned": "已接受/已派车", "loaded": "已装货",
        "in_transit": "运输中", "arrived": "已到达卸货地", "exception": "运输异常",
        "completed": "已完成", "refused": "合作司机拒绝", "unable": "内部司机无法接单",
        "cancelled": "已取消", "reassigned": "已改派",
    }
    return labels.get(status, status)


def get_order(actor: dict, order_id: int) -> dict:
    with db.read_conn() as conn:
        order = _order_for_actor(conn, actor, order_id)
        return {"order": _order_detail(conn, order)}


def _order_summary_dict(conn: sqlite3.Connection, r: sqlite3.Row) -> dict:
    item = dict(r)
    item["creator_name"] = r["creator_name"] or ""
    stats = conn.execute(
        "SELECT COUNT(*) AS total, "
        "SUM(CASE WHEN status='pending_dispatch' THEN 1 ELSE 0 END) AS pending_dispatch, "
        "SUM(CASE WHEN status='pending_confirmation' THEN 1 ELSE 0 END) AS pending_confirmation, "
        "SUM(CASE WHEN status='assigned' THEN 1 ELSE 0 END) AS assigned, "
        "SUM(CASE WHEN status='loaded' THEN 1 ELSE 0 END) AS loaded, "
        "SUM(CASE WHEN status='in_transit' THEN 1 ELSE 0 END) AS in_transit, "
        "SUM(CASE WHEN status='arrived' THEN 1 ELSE 0 END) AS arrived, "
        "SUM(CASE WHEN status IN ('assigned','loaded','in_transit','arrived') THEN 1 ELSE 0 END) AS active_count, "
        "SUM(CASE WHEN status='completed' THEN 1 ELSE 0 END) AS completed, "
        "SUM(CASE WHEN status='cancelled' THEN 1 ELSE 0 END) AS cancelled, "
        "SUM(CASE WHEN status='exception' THEN 1 ELSE 0 END) AS exception, "
        "SUM(CASE WHEN status='superseded' THEN 1 ELSE 0 END) AS superseded, "
        "SUM(CASE WHEN status NOT IN ('cancelled','superseded') THEN 1 ELSE 0 END) AS effective_count, "
        "SUM(CASE WHEN status NOT IN ('cancelled','superseded') THEN customer_freight_cents ELSE 0 END) AS customer_freight_cents, "
        "SUM(CASE WHEN status NOT IN ('cancelled','superseded') THEN driver_freight_cents ELSE 0 END) AS driver_freight_cents "
        "FROM shipments WHERE customer_order_id=?", (r["id"],)
    ).fetchone()
    # 只向界面返回「运输任务状态 → 数量」。不要把聚合列（total、运费金额等）
    # 混入 status_counts，否则前端会把原始字段名当成状态标签展示。
    counts = {k: int(stats[k] or 0) for k in stats.keys()}
    item["status_counts"] = {k: counts[k] for k in db.SHIPMENT_STATUS if k in counts}
    item["total_shipments"] = counts["total"]
    item["has_split"] = counts["total"] > 1 and counts["superseded"] == 0
    effective = max(0, counts["total"] - counts["superseded"])
    if counts["exception"]:
        derived = "exception"
    elif counts["active_count"] or counts["pending_confirmation"]:
        derived = "in_progress"
    elif effective and counts["completed"] == effective:
        derived = "completed"
    elif counts["cancelled"] == counts["total"]:
        derived = "cancelled"
    elif counts["completed"]:
        derived = "partial"
    elif counts["pending_dispatch"]:
        derived = "pending_dispatch"
    else:
        derived = "pending_dispatch"
    item["derived_status"] = derived
    item["progress_completed"] = counts["completed"]
    item["progress_total"] = max(0, effective - counts["cancelled"])
    item["contract_freight_cents"] = int(r["customer_freight_cents"] or 0)
    item["contract_freight_yuan"] = _yuan(r["customer_freight_cents"])
    item["customer_freight_cents"] = int(counts["customer_freight_cents"] or 0)
    item["customer_freight_yuan"] = _yuan(item["customer_freight_cents"])
    item["driver_freight_yuan"] = _yuan(counts["driver_freight_cents"])
    item["gross_profit_cents"] = item["customer_freight_cents"] - int(counts["driver_freight_cents"] or 0)
    item["gross_profit_yuan"] = _yuan(item["gross_profit_cents"])
    return item


def _page(conn, sql, params, ordering, query):
    try:
        size = max(1, min(200, int(query.get("page_size", 50))))
        page = max(1, int(query.get("page", 1)))
    except (ValueError, TypeError):
        raise _bad("分页参数无效")
    total = conn.execute(f"SELECT COUNT(*) FROM ({sql})", params).fetchone()[0]
    pages = max(1, (total + size - 1) // size)
    page = min(page, pages)
    rows = conn.execute(sql + " ORDER BY " + ordering + " LIMIT ? OFFSET ?",
                        [*params, size, (page - 1) * size]).fetchall()
    return rows, {"page": page, "pages": pages, "total": total, "page_size": size}


def list_orders(actor: dict, query: dict | None = None) -> dict:
    query = query or {}
    with db.read_conn() as conn:
        row = _actor(conn, actor)
        sql = (
            "SELECT o.*, u.display_name AS creator_name, f.name AS current_factory_name "
            "FROM customer_orders o JOIN users u ON u.id=o.created_by JOIN factories f ON f.id=o.factory_id WHERE 1=1 "
        )
        params: list[Any] = []
        if row["role"] != "general_manager":
            sql += ("AND EXISTS (SELECT 1 FROM factory_assignments fa WHERE fa.factory_id=o.factory_id "
                    "AND fa.dispatcher_user_id=? AND fa.ended_at IS NULL) ")
            params.append(row["id"])
        factory_id = query.get("factory_id")
        if factory_id not in (None, "", "all"):
            sql += "AND o.factory_id=? "
            params.append(_int_id(factory_id, "工厂"))
        status = query.get("status")
        if status not in (None, "", "all"):
            sql += ("AND EXISTS (SELECT 1 FROM shipments sx WHERE sx.customer_order_id=o.id AND sx.status=?) ")
            params.append(status)
        q = (query.get("q") or "").strip()
        if q:
            like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            sql += ("AND (o.order_no LIKE ? ESCAPE '\\' OR o.origin LIKE ? ESCAPE '\\' OR o.destination LIKE ? ESCAPE '\\' "
                    "OR o.factory_name_snapshot LIKE ? ESCAPE '\\') ")
            params += [like, like, like, like]
        rows, pagination = _page(conn, sql, params, "o.created_at DESC, o.id DESC", query)
        return {**pagination, "orders": [_order_summary_dict(conn, r) for r in rows]}


def list_shipments(actor: dict, query: dict | None = None) -> dict:
    """Flat list of transport tasks in the actor's scope, with the active crew."""
    query = query or {}
    with db.read_conn() as conn:
        row = _actor(conn, actor)
        sql = (
            "SELECT s.*, o.order_no, o.factory_id, o.factory_code_snapshot, o.factory_name_snapshot, "
            "o.origin, o.destination, o.destination_region_id, o.created_at AS order_created_at, "
            "a.id AS assignment_id, a.driver_id, a.vehicle_id, a.driver_name_snapshot AS driver_name, "
            "a.driver_category_snapshot AS driver_category, a.vehicle_plate_snapshot AS vehicle_plate, "
            "a.vehicle_body_type_snapshot AS vehicle_body_type, a.vehicle_length_snapshot AS vehicle_length_m, "
            "a.is_temp_vehicle, a.proposed_at, a.responded_at, a.status AS assignment_status, "
            "d.phone AS driver_phone "
            "FROM shipments s JOIN customer_orders o ON o.id=s.customer_order_id "
            "LEFT JOIN assignments a ON a.shipment_id=s.id AND a.active=1 "
            "LEFT JOIN drivers d ON d.id=a.driver_id WHERE 1=1 "
        )
        params: list[Any] = []
        if row["role"] != "general_manager":
            sql += ("AND EXISTS (SELECT 1 FROM factory_assignments fa WHERE fa.factory_id=o.factory_id "
                    "AND fa.dispatcher_user_id=? AND fa.ended_at IS NULL) ")
            params.append(row["id"])
        status = query.get("status")
        if status not in (None, "", "all"):
            if status == "open":
                sql += "AND s.status NOT IN ('completed','cancelled','superseded') "
            elif status == "in_progress":
                sql += "AND s.status IN ('assigned','loaded','in_transit','arrived') "
            elif status == "attention":
                sql += "AND s.status IN ('pending_dispatch','pending_confirmation','exception') "
            else:
                sql += "AND s.status=? "
                params.append(status)
        q = (query.get("q") or "").strip()
        if q:
            like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            sql += ("AND (s.shipment_no LIKE ? ESCAPE '\\' OR o.order_no LIKE ? ESCAPE '\\' "
                    "OR o.origin LIKE ? ESCAPE '\\' OR o.destination LIKE ? ESCAPE '\\' "
                    "OR s.cargo_name LIKE ? ESCAPE '\\' OR a.driver_name_snapshot LIKE ? ESCAPE '\\' "
                    "OR a.vehicle_plate_snapshot LIKE ? ESCAPE '\\') ")
            params += [like] * 7
        fid = query.get("factory_id")
        if fid not in (None, "", "all"):
            sql += "AND o.factory_id=? "
            params.append(_int_id(fid, "工厂"))
        rows, pagination = _page(conn, sql, params, "s.created_at DESC, s.id DESC", query)
        items = []
        for r in rows:
            item = dict(r)
            item["status_label"] = db.SHIPMENT_STATUS.get(item["status"], item["status"])
            item["body_label"] = db.BODY_TYPES.get(item["vehicle_body_type"], "") if item["vehicle_body_type"] else ""
            item["customer_freight_cents"] = int(item.get("customer_freight_cents") or 0)
            item["customer_freight_yuan"] = _yuan(item["customer_freight_cents"])
            item["driver_freight_yuan"] = _yuan(item.get("driver_freight_cents"))
            items.append(item)
        return {**pagination, "shipments": items}


def update_order(actor: dict, order_id: int, payload: dict) -> dict:
    with db.write_tx() as conn:
        order = _order_for_actor(conn, actor, order_id)
        shipments = conn.execute("SELECT * FROM shipments WHERE customer_order_id=? ORDER BY seq_no,id", (order_id,)).fetchall()
        if not shipments:
            raise _not_found("订单没有运输任务")
        if len(shipments) != 1:
            raise _bad("一单多车订单不支持整单修订；请分别管理各车任务，避免货物、价格与历史被混淆",
                       "SPLIT_ORDER_EDIT_UNSUPPORTED")
        has_assignments = conn.execute(
            "SELECT COUNT(*) FROM assignments a JOIN shipments s ON s.id=a.shipment_id WHERE s.customer_order_id=?",
            (order_id,),
        ).fetchone()[0]
        if has_assignments or any(s["status"] != "pending_dispatch" for s in shipments):
            raise _bad("只有尚未派过车、全部为待调度的订单才能修订；已有调度记录的历史不可覆盖", "ORDER_LOCKED")
        # lock guards
        for key, label in (("factory_id", "工厂"), ("order_no", "订单号")):
            if key in payload and str(payload[key]) != str(order[key]):
                raise _bad(f"{label}由系统确定，不能修改")
        values = _order_fields(conn, payload, order)
        _check_revision(conn, order_id, payload)
        keys = {"cargo_name", "cargo_description", "weight_kg", "volume_m3", "min_length_m",
                "required_body_type", "rain_sensitive", "shock_sensitive", "precision_sensitive",
                "large_machinery", "cargo_notes", "driver_freight_yuan"}
        legs_changed = bool(keys.intersection(payload)) or "legs" in payload
        if "legs" in payload:
            legs = _extract_legs(payload, existing_legs=list(shipments))
        elif legs_changed:
            original = dict(shipments[0])
            original.update({k: payload[k] for k in keys.intersection(payload)})
            legs = _extract_legs(original, existing_legs=list(shipments))
        else:
            legs = [dict(shipments[0])]
        if len(legs) != len(shipments):
            raise _bad("修订时不能直接增减运输任务数量；单车未派车订单可使用“拆分为多车”，或取消后重新登记")
        if legs_changed:
            legs[0]["customer_freight_cents"] = values["customer_freight_cents"]
        now = db.utcnow()
        changed = []
        for k in ("origin", "destination", "destination_region_id", "pickup_start_at", "pickup_end_at",
                  "delivery_deadline_at", "notes", "customer_freight_cents"):
            if order[k] != values[k]:
                changed.append(k)
        conn.execute(
            "UPDATE customer_orders SET origin=?,destination=?,destination_region_id=?,pickup_start_at=?,pickup_end_at=?,"
            "delivery_deadline_at=?,notes=?,customer_freight_cents=?,updated_at=? WHERE id=?",
            (values["origin"], values["destination"], values["destination_region_id"], values["pickup_start_at"],
             values["pickup_end_at"], values["delivery_deadline_at"], values["notes"],
             values["customer_freight_cents"], now, order_id),
        )
        for s, leg in zip(shipments, legs):
            if legs_changed:
                leg_changed = any(s[k] != leg[k] for k in leg)
                if leg_changed:
                    changed.append(f"shipment:{s['shipment_no']}")
                conn.execute(
                    "UPDATE shipments SET cargo_name=?,cargo_description=?,weight_kg=?,volume_m3=?,min_length_m=?,"
                    "required_body_type=?,rain_sensitive=?,shock_sensitive=?,precision_sensitive=?,large_machinery=?,"
                    "notes=?,customer_freight_cents=?,driver_freight_cents=?,pickup_start_at=?,pickup_end_at=?,delivery_deadline_at=?,updated_at=? WHERE id=?",
                    (leg["cargo_name"], leg["cargo_description"], leg["weight_kg"], leg["volume_m3"], leg["min_length_m"],
                     leg["required_body_type"], leg["rain_sensitive"], leg["shock_sensitive"], leg["precision_sensitive"],
                     leg["large_machinery"], leg["notes"], leg["customer_freight_cents"], leg["driver_freight_cents"], values["pickup_start_at"], values["pickup_end_at"],
                     values["delivery_deadline_at"], now, s["id"]),
                )
            else:
                conn.execute(
                    "UPDATE shipments SET customer_freight_cents=?,pickup_start_at=?,pickup_end_at=?,delivery_deadline_at=?,updated_at=? WHERE id=?",
                    (values["customer_freight_cents"], values["pickup_start_at"], values["pickup_end_at"],
                     values["delivery_deadline_at"], now, s["id"]),
                )
        _audit(conn, actor, "order.update", "customer_order", order_id, order["order_no"],
               {"changed": sorted(set(changed)) if changed else "未修改有效字段"})
        _timeline(conn, order_id, None, "order_updated", "订单信息修订",
                  "修订内容：" + ("、".join(sorted(set(changed))) if changed else "未修改有效字段"), actor)
        refreshed = conn.execute("SELECT * FROM customer_orders WHERE id=?", (order_id,)).fetchone()
        return {"ok": True, "order": _order_detail(conn, refreshed)}


def split_order(actor: dict, order_id: int, payload: dict) -> dict:
    raw_legs = payload.get("legs")
    if not isinstance(raw_legs, list) or len(raw_legs) < 2:
        raise _bad("拆单需要至少填写两个运输任务（每车一个）")
    legs = _extract_legs({"legs": raw_legs}, require_freight=True)
    with db.write_tx() as conn:
        order = _order_for_actor(conn, actor, order_id)
        shipments = conn.execute("SELECT * FROM shipments WHERE customer_order_id=? ORDER BY seq_no,id", (order_id,)).fetchall()
        if len(shipments) != 1 or shipments[0]["seq_no"] != 0:
            raise _bad("该订单已拆分或不是单车订单", "ALREADY_SPLIT")
        if shipments[0]["status"] != "pending_dispatch" or conn.execute(
            "SELECT COUNT(*) FROM assignments WHERE shipment_id=?", (shipments[0]["id"],)
        ).fetchone()[0]:
            raise _bad("只有尚未派过车且仍为待调度的单车订单可以拆分", "ORDER_LOCKED")
        _allocate_customer_freight(legs, int(order["customer_freight_cents"]))
        first = shipments[0]
        _check_revision(conn, order_id, payload)
        before = [first["weight_kg"], first["volume_m3"]]
        after = [math.fsum(leg[k] for leg in legs) for k in ("weight_kg", "volume_m3")]
        adjusted = any(not math.isclose(x, y, abs_tol=1e-8) for x, y in zip(before, after))
        reason = _clean(payload.get("quantity_reason"), "货物总量变更原因", adjusted, 300)
        now = db.utcnow()
        leg0 = legs[0]
        conn.execute(
            "UPDATE shipments SET seq_no=1,shipment_no=?,cargo_name=?,cargo_description=?,weight_kg=?,volume_m3=?,"
            "min_length_m=?,required_body_type=?,rain_sensitive=?,shock_sensitive=?,precision_sensitive=?,"
            "large_machinery=?,notes=?,customer_freight_cents=?,driver_freight_cents=?,updated_at=? WHERE id=?",
            (f"{order['order_no']}-1", leg0["cargo_name"], leg0["cargo_description"], leg0["weight_kg"], leg0["volume_m3"],
             leg0["min_length_m"], leg0["required_body_type"], leg0["rain_sensitive"], leg0["shock_sensitive"],
             leg0["precision_sensitive"], leg0["large_machinery"], leg0["notes"], leg0["customer_freight_cents"],
             leg0["driver_freight_cents"], now, first["id"]),
        )
        vals = dict(order)
        for i, leg in enumerate(legs[1:], 2):
            _insert_shipment(conn, order_id, i, f"{order['order_no']}-{i}", vals, leg, actor, now)
        conn.execute("UPDATE customer_orders SET updated_at=? WHERE id=?", (now, order_id))
        detail = f"原单车订单拆分为 {len(legs)} 车，对外仍为同一客户订单 {order['order_no']}，只计一次客户订单量"
        if adjusted:
            detail += f"；重量 {before[0]:g}→{after[0]:g} kg，体积 {before[1]:g}→{after[1]:g} m³，原因：{reason}"
        _audit(conn, actor, "order.split", "customer_order", order_id, order["order_no"],
               {"original": before, "actual": after, "quantity_reason": reason, "legs": len(legs), "shipment_nos": [f"{order['order_no']}-{i}" for i in range(1, len(legs) + 1)],
                "customer_freight_yuan": _yuan(order["customer_freight_cents"]),
                "customer_freight_by_shipment_yuan": [_yuan(x["customer_freight_cents"]) for x in legs],
                "driver_freight_yuan": _yuan(sum(x["driver_freight_cents"] for x in legs))})
        _timeline(conn, order_id, None, "order_split", f"订单拆分为 {len(legs)} 车", detail, actor)
        refreshed = conn.execute("SELECT * FROM customer_orders WHERE id=?", (order_id,)).fetchone()
        return {"ok": True, "order": _order_detail(conn, refreshed)}


def _check_cancel(conn, shipment):
    started = conn.execute("SELECT 1 FROM tracking_updates WHERE shipment_id=? AND status IN ('loaded','in_transit','arrived') LIMIT 1",
                           (shipment["id"],)).fetchone()
    if started or shipment["status"] in ("loaded", "in_transit", "arrived"):
        raise ApiError(409, "IN_TRANSIT", "已有装货或运输记录，不能直接取消。请保留费用并登记异常，未起运车次可单独取消。")


def cancel_shipment(actor: dict, shipment_id: int, payload: dict) -> dict:
    reason = _clean(payload.get("reason"), "取消原因", True, 300)
    with db.write_tx() as conn:
        s = _shipment_for_actor(conn, actor, shipment_id)
        order = conn.execute("SELECT * FROM customer_orders WHERE id=?", (s["customer_order_id"],)).fetchone()
        if s["status"] in db.TERMINAL_STATUSES:
            raise _bad("该运输任务已结束，不能取消", "ALREADY_ENDED")
        _check_cancel(conn, s)
        now = db.utcnow()
        active = conn.execute("SELECT * FROM assignments WHERE shipment_id=? AND active=1", (shipment_id,)).fetchone()
        if active:
            conn.execute(
                "UPDATE assignments SET active=0,status='cancelled',released_at=?,release_reason=? WHERE id=?",
                (now, reason, active["id"]),
            )
        conn.execute(
            "UPDATE shipments SET status='cancelled',status_since_at=?,cancelled_at=?,cancelled_by=?,cancel_reason=?,updated_at=? WHERE id=?",
            (now, now, actor["id"], reason, now, shipment_id),
        )
        _audit(conn, actor, "shipment.cancel", "shipment", shipment_id, s["shipment_no"],
               {"order_no": order["order_no"], "reason": reason, "previous_status": s["status"]})
        _timeline(conn, order["id"], shipment_id, "shipment_cancelled", "运输任务已取消",
                  f"运输单 {s['shipment_no']}：{reason}", actor)
        return {"ok": True, "order": _order_detail(conn, order)}


def cancel_order(actor: dict, order_id: int, payload: dict) -> dict:
    reason = _clean(payload.get("reason"), "取消原因", True, 300)
    with db.write_tx() as conn:
        order = _order_for_actor(conn, actor, order_id)
        shipments = conn.execute(
            "SELECT * FROM shipments WHERE customer_order_id=? AND status NOT IN ('completed','cancelled','superseded')",
            (order_id,),
        ).fetchall()
        if not shipments:
            raise _bad("该订单已全部完成或已取消，没有可取消的运输任务", "ALREADY_ENDED")
        now = db.utcnow()
        done = 0
        for s in shipments:
            _check_cancel(conn, s)
        for s in shipments:
            active = conn.execute("SELECT * FROM assignments WHERE shipment_id=? AND active=1", (s["id"],)).fetchone()
            if active:
                conn.execute(
                    "UPDATE assignments SET active=0,status='cancelled',released_at=?,release_reason=? WHERE id=?",
                    (now, reason, active["id"]),
                )
            conn.execute(
                "UPDATE shipments SET status='cancelled',status_since_at=?,cancelled_at=?,cancelled_by=?,cancel_reason=?,updated_at=? WHERE id=?",
                (now, now, actor["id"], reason, now, s["id"]),
            )
            done += 1
            _timeline(conn, order_id, s["id"], "shipment_cancelled", "运输任务已取消",
                      f"运输单 {s['shipment_no']}：{reason}", actor)
        conn.execute("UPDATE customer_orders SET updated_at=?,cancelled_at=?,cancelled_by=?,cancel_reason=? WHERE id=?",
                     (now, now, actor["id"], reason, order_id))
        _audit(conn, actor, "order.cancel", "customer_order", order_id, order["order_no"],
               {"reason": reason, "cancelled_shipments": done})
        return {"ok": True, "order": _order_detail(conn, order)}


# ---------------------------------------------------------------------------
# Dispatch: validation, recommendation, acceptance and tracking
# ---------------------------------------------------------------------------

STARTED_ASSIGNMENT_STATUSES = ("loaded", "in_transit", "arrived", "exception")


def _display_local(value: str | None) -> str:
    if not value:
        return "未设置"
    try:
        return db.parse_utc(value).astimezone(db.APP_TZ).strftime("%m-%d %H:%M")
    except Exception:
        return value


def compatibility_issues(shipment: sqlite3.Row | dict, vehicle: sqlite3.Row | dict) -> list[str]:
    issues: list[str] = []
    if shipment["required_body_type"] and vehicle["body_type"] != shipment["required_body_type"]:
        issues.append(f"要求{db.BODY_TYPES[shipment['required_body_type']]}车型，所选车辆为{db.BODY_TYPES[vehicle['body_type']]}")
    if float(vehicle["length_m"]) + 1e-9 < float(shipment["min_length_m"]):
        issues.append(f"车长 {float(vehicle['length_m']):g} 米，小于要求的最小车长 {float(shipment['min_length_m']):g} 米")
    if float(vehicle["rated_load_kg"]) + 1e-9 < float(shipment["weight_kg"]):
        issues.append(f"额定载重 {float(vehicle['rated_load_kg']):g} kg，小于货物重量 {float(shipment['weight_kg']):g} kg")
    if shipment["volume_m3"] is not None:
        if vehicle["volume_m3"] is None:
            if vehicle["body_type"] == "box":
                issues.append("厢式车辆未维护有效容积，无法校验货物体积")
        elif float(vehicle["volume_m3"]) + 1e-9 < float(shipment["volume_m3"]):
            issues.append(f"有效容积 {float(vehicle['volume_m3']):g} m³，小于货物体积 {float(shipment['volume_m3']):g} m³（开放式车辆未维护容积的不做容积校验）")
    if shipment["rain_sensitive"] and not vehicle["rain_protected"]:
        issues.append("货物怕雨，但车辆未标记防雨能力")
    if shipment["shock_sensitive"] and not vehicle["shock_protected"]:
        issues.append("货物怕震，但车辆未标记减震/防震能力")
    if shipment["precision_sensitive"] and not vehicle["precision_suitable"]:
        issues.append("货物为精密器械，但车辆未标记适合精密货物运输")
    if shipment["large_machinery"] and not vehicle["machinery_suitable"]:
        issues.append("货物为大型机械，但车辆未标记可承运大型机械")
    return issues


def _conflict_reasons(conn: sqlite3.Connection, driver_id: int, vehicle_id: int, start: str, end: str,
                      exclude_assignment_id: int | None = None) -> list[str]:
    now = db.utcnow()
    sql = (
        "SELECT a.*, s.shipment_no, d.name AS driver_name, v.plate_no FROM assignments a "
        "JOIN shipments s ON s.id=a.shipment_id JOIN drivers d ON d.id=a.driver_id "
        "JOIN vehicles v ON v.id=a.vehicle_id WHERE a.active=1 AND (a.driver_id=? OR a.vehicle_id=?) "
    )
    params: list[Any] = [driver_id, vehicle_id]
    if exclude_assignment_id is not None:
        sql += "AND a.id<>? "
        params.append(exclude_assignment_id)
    sql += "ORDER BY a.reserved_from_at, a.id"
    reasons: list[str] = []
    for a in conn.execute(sql, params).fetchall():
        overlap = start < a["reserved_until_at"] and a["reserved_from_at"] < end
        started = a["status"] in STARTED_ASSIGNMENT_STATUSES
        # A pending confirmation is already a live reservation.  If its
        # proposed pickup window has elapsed but nobody has released it, keep
        # blocking both the driver and the vehicle until it is explicitly
        # refused/reassigned/cancelled.  Otherwise an expired pending task
        # would disappear from conflict checks while its active=1 row still
        # occupies the resources (and could later be accepted twice).
        expired_active = a["status"] in ("assigned", "pending_confirmation") and a["reserved_until_at"] <= now
        if not (overlap or started or expired_active):
            continue
        resources = []
        if a["driver_id"] == driver_id:
            resources.append(f"司机 {a['driver_name']}")
        if a["vehicle_id"] == vehicle_id:
            resources.append(f"车辆 {a['plate_no']}")
        resource_text = "、".join(resources)
        reason_text = "任务仍在执行/尚未释放" if (started or expired_active) else "预约时间重叠"
        reasons.append(
            f"{resource_text} 已被占用（"
            f"{_display_local(a['reserved_from_at'])} 至 {_display_local(a['reserved_until_at'])}，{reason_text}）"
        )
    return reasons


def _validate_candidate(conn: sqlite3.Connection, shipment: sqlite3.Row, driver_id: int, vehicle_id: int,
                        temp_reason: str, exclude_assignment_id: int | None = None) -> tuple[sqlite3.Row, sqlite3.Row, int]:
    driver = conn.execute("SELECT * FROM drivers WHERE id=?", (driver_id,)).fetchone()
    vehicle = conn.execute("SELECT * FROM vehicles WHERE id=?", (vehicle_id,)).fetchone()
    if not driver:
        raise _not_found("所选司机不存在")
    if not vehicle:
        raise _not_found("所选车辆不存在")
    if driver["manual_status"] != "available":
        status_text = {"unavailable": "暂不可接单", "disabled": "已停用"}.get(driver["manual_status"], driver["manual_status"])
        raise ApiError(409, "DRIVER_UNAVAILABLE", f"司机 {driver['name']} 当前为“{status_text}”，不能派单" +
                       (f"（{driver['status_note']}）" if driver["status_note"] else ""))
    if vehicle["manual_status"] != "available":
        status_text = {"maintenance": "维修保养", "disabled": "已停用"}.get(vehicle["manual_status"], vehicle["manual_status"])
        raise ApiError(409, "VEHICLE_UNAVAILABLE", f"车辆 {vehicle['plate_no']} 当前为“{status_text}”，不能派单" +
                       (f"（{vehicle['status_note']}）" if vehicle["status_note"] else ""))
    issues = compatibility_issues(shipment, vehicle)
    if issues:
        raise ApiError(422, "VEHICLE_INCOMPATIBLE", "所选车辆不满足货物要求：" + "；".join(issues), {"reasons": issues})
    binding = conn.execute(
        "SELECT * FROM driver_vehicle_bindings WHERE driver_id=? AND ended_at IS NULL", (driver_id,)
    ).fetchone()
    is_temp = 0
    if not binding or binding["vehicle_id"] != vehicle_id:
        if not temp_reason.strip():
            bound = conn.execute(
                "SELECT v.plate_no FROM driver_vehicle_bindings b JOIN vehicles v ON v.id=b.vehicle_id "
                "WHERE b.driver_id=? AND b.ended_at IS NULL", (driver_id,)
            ).fetchone()
            if bound:
                msg = f"司机 {driver['name']} 固定绑定车辆为 {bound['plate_no']}，所选车辆不同；临时换车必须填写原因"
            else:
                msg = f"司机 {driver['name']} 当前没有固定绑定车辆；使用所选车辆属于临时调配，必须填写原因"
            raise ApiError(400, "TEMP_VEHICLE_REASON_REQUIRED", msg)
        is_temp = 1
    conflicts = _conflict_reasons(conn, driver_id, vehicle_id, shipment["pickup_start_at"],
                                  shipment["delivery_deadline_at"], exclude_assignment_id)
    if conflicts:
        raise ApiError(409, "RESOURCE_CONFLICT", "资源占用冲突：" + "；".join(conflicts), {"reasons": conflicts})
    return driver, vehicle, is_temp


def _propose_assignment(conn: sqlite3.Connection, actor: dict, shipment: sqlite3.Row, order: sqlite3.Row,
                        driver: sqlite3.Row, vehicle: sqlite3.Row, is_temp: int, reason: str, kind: str,
                        driver_freight_cents: int) -> int:
    now = db.utcnow()
    seq = conn.execute("SELECT COALESCE(MAX(seq_no),0)+1 FROM assignments WHERE shipment_id=?", (shipment["id"],)).fetchone()[0]
    region_names = "、".join(r["name"] for r in _region_names(conn, driver["id"]))
    cur = conn.execute(
        "INSERT INTO assignments(shipment_id,seq_no,driver_id,vehicle_id,driver_name_snapshot,driver_category_snapshot,"
        "driver_regions_snapshot,vehicle_plate_snapshot,vehicle_name_snapshot,vehicle_body_type_snapshot,"
        "vehicle_length_snapshot,vehicle_rated_load_snapshot,is_temp_vehicle,vehicle_change_reason,driver_freight_cents,proposed_by,proposed_at,"
        "status,active,reserved_from_at,reserved_until_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (shipment["id"], seq, driver["id"], vehicle["id"], driver["name"], driver["category"], region_names,
         vehicle["plate_no"], vehicle["name"], vehicle["body_type"], vehicle["length_m"], vehicle["rated_load_kg"],
         is_temp, reason if is_temp else "", int(driver_freight_cents), actor["id"], now, "pending_confirmation", 1,
         shipment["pickup_start_at"], shipment["delivery_deadline_at"]),
    )
    assignment_id = cur.lastrowid
    conn.execute(
        "UPDATE shipments SET status='pending_confirmation',status_since_at=?,eta_at=NULL,driver_freight_cents=?,updated_at=? WHERE id=?",
        (now, int(driver_freight_cents), now, shipment["id"]),
    )
    category = "内部专职司机（接受后须履约，无法接单须记录原因并重派）" if driver["category"] == "internal" else "合作司机（可自主接受或拒绝）"
    detail = f"{driver['name']}（{category}）；车辆 {vehicle['plate_no']}（{db.BODY_TYPES[vehicle['body_type']]} {float(vehicle['length_m']):g} 米）"
    detail += f"；约定司机运费 ¥{_yuan(driver_freight_cents):.2f}"
    if is_temp:
        detail += f"；临时换车原因：{reason}"
    if kind == "reassign":
        detail = f"改派给 {detail}；改派原因：{reason}"
    conn.execute(
        "INSERT INTO timeline_events(customer_order_id,shipment_id,event_type,title,detail,created_by,actor_name,created_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (order["id"], shipment["id"], "assignment_proposed",
         "任务改派 · 待司机确认" if kind == "reassign" else "提交派车方案 · 待司机确认", detail, actor["id"], actor["display_name"], now),
    )
    return assignment_id


def assign_shipment(actor: dict, shipment_id: int, payload: dict) -> dict:
    driver_id = _int_id(payload.get("driver_id"), "司机")
    vehicle_id = _int_id(payload.get("vehicle_id"), "车辆")
    temp_reason = _clean(payload.get("temp_change_reason", ""), "临时换车原因", False, 300)
    with db.write_tx() as conn:
        _actor(conn, actor)
        shipment = _shipment_for_actor(conn, actor, shipment_id)
        order = conn.execute("SELECT * FROM customer_orders WHERE id=?", (shipment["customer_order_id"],)).fetchone()
        if shipment["status"] != "pending_dispatch":
            raise _bad("只有待调度的运输单才能提交派车方案", "INVALID_STATUS")
        raw_freight = payload.get("driver_freight_yuan")
        freight_cents = (_money_cents(raw_freight, "司机运费") if raw_freight not in (None, "")
                         else int(shipment["driver_freight_cents"]))
        driver, vehicle, is_temp = _validate_candidate(conn, shipment, driver_id, vehicle_id, temp_reason)
        assignment_id = _propose_assignment(conn, actor, shipment, order, driver, vehicle, is_temp, temp_reason, "assign",
                                             freight_cents)
        _audit(conn, actor, "assignment.propose", "assignment", assignment_id, shipment["shipment_no"],
               {"order_no": order["order_no"], "driver_id": driver_id, "driver_name": driver["name"],
                "driver_category": driver["category"], "vehicle_id": vehicle_id, "vehicle_plate": vehicle["plate_no"],
                "is_temp_vehicle": bool(is_temp), "temp_reason": temp_reason if is_temp else "",
                "driver_freight_yuan": _yuan(freight_cents)})
        return {"ok": True, "order": _order_detail(conn, order)}


def respond_assignment(actor: dict, assignment_id: int, payload: dict) -> dict:
    response = payload.get("response")
    if response not in ("accepted", "refused", "unable"):
        raise _bad("请选择接受、无法接单或拒绝")
    reason = _clean(payload.get("reason", ""), "原因", False, 300)
    with db.write_tx() as conn:
        _actor(conn, actor)
        assignment = conn.execute("SELECT * FROM assignments WHERE id=?", (assignment_id,)).fetchone()
        if not assignment:
            raise _not_found("派车记录不存在")
        shipment = _shipment_for_actor(conn, actor, assignment["shipment_id"])
        order = conn.execute("SELECT * FROM customer_orders WHERE id=?", (shipment["customer_order_id"],)).fetchone()
        if not assignment["active"] or assignment["status"] != "pending_confirmation":
            raise _bad("该派车方案已处理或已失效，不能重复登记响应", "ALREADY_HANDLED")
        if assignment["driver_category_snapshot"] == "internal" and response == "refused":
            raise _bad("内部专职司机无正当理由应履行任务；确实无法接单时请选择“无法接单”并记录原因，由调度员重新安排")
        if assignment["driver_category_snapshot"] == "partner" and response == "unable":
            raise _bad("合作司机请选择“接受”或“拒绝”，拒绝时记录原因")
        if response in ("refused", "unable") and not reason:
            raise _bad("拒绝或无法接单必须填写原因，以便留痕和重新调度")
        now = db.utcnow()
        if response == "accepted":
            _validate_candidate(conn, shipment, assignment["driver_id"], assignment["vehicle_id"],
                                assignment["vehicle_change_reason"], assignment_id)
            conn.execute(
                "UPDATE assignments SET status='assigned',response_by=?,responded_at=?,response_reason=? WHERE id=?",
                (actor["id"], now, reason, assignment_id),
            )
            conn.execute(
                "UPDATE shipments SET status='assigned',status_since_at=?,updated_at=? WHERE id=?",
                (now, now, shipment["id"]),
            )
            action = "assignment.accept"
            title = "司机已接受任务 · 已派车"
            detail = f"{assignment['driver_name_snapshot']} 接受任务，车辆 {assignment['vehicle_plate_snapshot']} 已派车" + (f"；备注：{reason}" if reason else "")
            audit_detail = {"driver": assignment["driver_name_snapshot"], "vehicle": assignment["vehicle_plate_snapshot"], "note": reason}
        else:
            conn.execute(
                "UPDATE assignments SET active=0,status=?,response_by=?,responded_at=?,response_reason=?,released_at=?,release_reason=? WHERE id=?",
                (response, actor["id"], now, reason, now, reason, assignment_id),
            )
            conn.execute(
                "UPDATE shipments SET status='pending_dispatch',status_since_at=?,eta_at=NULL,updated_at=? WHERE id=?",
                (now, now, shipment["id"]),
            )
            action = "assignment.refuse" if response == "refused" else "assignment.unable"
            title = "合作司机拒绝任务 · 订单退回待调度" if response == "refused" else "内部司机无法接单 · 订单退回待调度"
            detail = f"{assignment['driver_name_snapshot']}（{assignment['vehicle_plate_snapshot']}）：{reason}"
            audit_detail = {"driver": assignment["driver_name_snapshot"], "vehicle": assignment["vehicle_plate_snapshot"], "reason": reason}
        _audit(conn, actor, action, "assignment", assignment_id, shipment["shipment_no"],
               {"order_no": order["order_no"], **audit_detail})
        _timeline(conn, order["id"], shipment["id"], "driver_response", title, detail, actor)
        return {"ok": True, "order": _order_detail(conn, order)}


def reassign_shipment(actor: dict, shipment_id: int, payload: dict) -> dict:
    reason = _clean(payload.get("reason"), "改派原因", True, 300)
    driver_id = _int_id(payload.get("driver_id"), "司机")
    vehicle_id = _int_id(payload.get("vehicle_id"), "车辆")
    temp_reason = _clean(payload.get("temp_change_reason", ""), "临时换车原因", False, 300)
    with db.write_tx() as conn:
        _actor(conn, actor)
        shipment = _shipment_for_actor(conn, actor, shipment_id)
        order = conn.execute("SELECT * FROM customer_orders WHERE id=?", (shipment["customer_order_id"],)).fetchone()
        if shipment["status"] not in ("pending_confirmation", "assigned", "exception"):
            raise _bad("当前运输状态不允许改派；已装货/在途/到达的订单请先录入最新物流状态或异常，再按实际情况处理", "INVALID_STATUS")
        old = conn.execute("SELECT * FROM assignments WHERE shipment_id=? AND active=1", (shipment_id,)).fetchone()
        if not old:
            raise _bad("该运输单没有可改派的司机车辆", "INVALID_STATUS")
        if old["driver_id"] == driver_id and old["vehicle_id"] == vehicle_id:
            raise _bad("新司机和新车辆与当前任务相同，无需改派")
        effective_temp_reason = temp_reason or reason
        raw_freight = payload.get("driver_freight_yuan")
        freight_cents = (_money_cents(raw_freight, "司机运费") if raw_freight not in (None, "")
                         else int(shipment["driver_freight_cents"]))
        driver, vehicle, is_temp = _validate_candidate(
            conn, shipment, driver_id, vehicle_id, effective_temp_reason, exclude_assignment_id=old["id"]
        )
        now = db.utcnow()
        conn.execute(
            "UPDATE assignments SET active=0,status='reassigned',released_at=?,release_reason=? WHERE id=?",
            (now, reason, old["id"]),
        )
        new_id = _propose_assignment(conn, actor, shipment, order, driver, vehicle, is_temp, effective_temp_reason, "reassign",
                                      freight_cents)
        _audit(conn, actor, "assignment.reassign", "assignment", new_id, shipment["shipment_no"],
               {"order_no": order["order_no"], "old_assignment_id": old["id"],
                "old_driver": old["driver_name_snapshot"], "old_vehicle": old["vehicle_plate_snapshot"],
                "new_driver_id": driver_id, "new_driver": driver["name"],
                "new_vehicle_id": vehicle_id, "new_vehicle": vehicle["plate_no"],
                "reason": reason, "is_temp_vehicle": bool(is_temp), "temp_reason": effective_temp_reason if is_temp else "",
                "old_driver_freight_yuan": _yuan(old["driver_freight_cents"]),
                "new_driver_freight_yuan": _yuan(freight_cents)})
        return {"ok": True, "order": _order_detail(conn, order)}


TRACKING_RANK = {"assigned": 0, "loaded": 1, "in_transit": 2, "arrived": 3, "completed": 4}


def add_tracking(actor: dict, shipment_id: int, payload: dict) -> dict:
    new_status = payload.get("status")
    if new_status not in db.TRACKING_STATUSES:
        raise _bad("请选择有效的物流状态")
    location_text = _clean(payload.get("location_text"), "当前位置/位置描述", True, 200)
    province = _clean(payload.get("location_province", ""), "所在省份", False, 40)
    city = _clean(payload.get("location_city", ""), "所在城市", False, 40)
    note = _clean(payload.get("note", ""), "物流备注", False, 1000)
    eta_at = _optional_utc(payload.get("eta_at"), "预计到达时间")
    if new_status != "completed" and not eta_at:
        raise _bad("请填写预计到达时间，便于调度和超时监督")
    with db.write_tx() as conn:
        actor_row = _actor(conn, actor)
        shipment = _shipment_for_actor(conn, actor, shipment_id)
        order = conn.execute("SELECT * FROM customer_orders WHERE id=?", (shipment["customer_order_id"],)).fetchone()
        if shipment["status"] in db.TERMINAL_STATUSES:
            raise _bad("该运输单已完成/取消，不能再追加物流跟踪", "ALREADY_ENDED")
        assignment = conn.execute("SELECT * FROM assignments WHERE shipment_id=? AND active=1", (shipment_id,)).fetchone()
        if not assignment or assignment["status"] not in ("assigned", "loaded", "in_transit", "arrived", "exception"):
            raise _bad("司机尚未接受任务，或没有有效派车记录，不能录入物流跟踪", "INVALID_STATUS")
        current_status = assignment["status"]
        if current_status == "exception":
            last = conn.execute("SELECT status FROM tracking_updates WHERE assignment_id=? AND status<>'exception' ORDER BY id DESC LIMIT 1",
                                (assignment["id"],)).fetchone()
            current_status = last["status"] if last else "assigned"
        if new_status != "exception":
            if new_status not in TRACKING_RANK or current_status not in TRACKING_RANK:
                raise _bad("当前状态不允许录入常规物流更新")
            if TRACKING_RANK[new_status] < TRACKING_RANK[current_status]:
                raise _bad(f"物流状态不能从“{db.SHIPMENT_STATUS[current_status]}”回退为“{db.SHIPMENT_STATUS[new_status]}”；"
                           f"如实际发生异常，请选择“运输异常”并记录说明", "STATUS_REGRESSION")
        now = db.utcnow()
        if new_status == "completed" and not eta_at:
            eta_at = shipment["eta_at"] or now
        actor_name = actor_row["display_name"]
        cur = conn.execute(
            "INSERT INTO tracking_updates(shipment_id,assignment_id,location_text,location_province,location_city,status,eta_at,note,created_by,actor_name,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (shipment_id, assignment["id"], location_text, province, city, new_status, eta_at, note, actor["id"], actor_name, now),
        )
        tracking_id = cur.lastrowid
        status_changed = new_status != shipment["status"]
        if new_status == "completed":
            conn.execute(
                "UPDATE assignments SET status='completed',active=0,completed_at=?,released_at=?,release_reason=? WHERE id=?",
                (now, now, "运输完成，自动释放司机和车辆占用", assignment["id"]),
            )
        else:
            conn.execute("UPDATE assignments SET status=? WHERE id=?", (new_status, assignment["id"]))
        if new_status in ("assigned", "loaded", "in_transit", "arrived", "exception"):
            until = max(shipment["delivery_deadline_at"], eta_at or "")
            conn.execute("UPDATE assignments SET reserved_until_at=? WHERE id=?", (until, assignment["id"]))
        conn.execute(
            "UPDATE shipments SET status=?,status_since_at=CASE WHEN ? THEN ? ELSE status_since_at END,"
            "eta_at=?,last_tracking_at=?,last_location_text=?,latest_tracking_id=?,updated_at=?,"
            "completed_at=CASE WHEN ?='completed' THEN ? ELSE completed_at END,"
            "completed_by=CASE WHEN ?='completed' THEN ? ELSE completed_by END WHERE id=?",
            (new_status, 1 if status_changed else 0, now, eta_at, now, location_text, tracking_id, now,
             new_status, now, new_status, actor["id"], shipment_id),
        )
        eta_text = _display_local(eta_at)
        detail_parts = [f"位置：{location_text}"]
        if province or city:
            detail_parts.append(f"省市：{province}{city}")
        detail_parts.append(f"预计到达：{eta_text}")
        if note:
            detail_parts.append(f"备注：{note}")
        detail_text = "；".join(detail_parts)
        _timeline(conn, order["id"], shipment_id, "tracking_update", f"物流更新 · {db.SHIPMENT_STATUS[new_status]}", detail_text, actor)
        _audit(conn, actor, "shipment.tracking_update", "shipment", shipment_id, shipment["shipment_no"],
               {"order_no": order["order_no"], "from_status": shipment["status"], "to_status": new_status,
                "location": location_text, "province": province, "city": city, "eta_at": eta_at, "note": note,
                "tracking_id": tracking_id, "driver": assignment["driver_name_snapshot"],
                "vehicle": assignment["vehicle_plate_snapshot"], "completed": new_status == "completed"})
        return {"ok": True, "order": _order_detail(conn, order), "tracking_id": tracking_id}


def recommend_candidates(actor: dict, shipment_id: int) -> dict:
    """Return only rule-compliant driver/vehicle pairs, ranked by explainable factors.

    Recommendations never reserve or dispatch anything.  The dispatcher must
    confirm a pair through ``assign_shipment`` or ``reassign_shipment``.
    """
    with db.read_conn() as conn:
        _actor(conn, actor)
        shipment = _shipment_for_actor(conn, actor, shipment_id)
        order = conn.execute("SELECT * FROM customer_orders WHERE id=?", (shipment["customer_order_id"],)).fetchone()
        if shipment["status"] not in ("pending_dispatch", "pending_confirmation", "assigned", "exception"):
            raise ApiError(409, "SHIPMENT_NOT_DISPATCHABLE", "仅待调度、待确认、已派车或运输异常的运输任务可评估派车候选")
        current = conn.execute(
            "SELECT * FROM assignments WHERE shipment_id=? AND active=1", (shipment_id,)
        ).fetchone()
        exclude_id = current["id"] if current and shipment["status"] != "pending_dispatch" else None
        drivers = conn.execute("SELECT * FROM drivers WHERE manual_status='available' ORDER BY id").fetchall()
        vehicles = conn.execute("SELECT * FROM vehicles WHERE manual_status='available' ORDER BY id").fetchall()
        candidates: list[dict] = []
        for d in drivers:
            d_bind = conn.execute(
                "SELECT vehicle_id FROM driver_vehicle_bindings WHERE driver_id=? AND ended_at IS NULL", (d["id"],)
            ).fetchone()
            bound_vehicle_id = d_bind["vehicle_id"] if d_bind else None
            regions = _region_names(conn, d["id"])
            region_ids = {r["id"] for r in regions}
            region_match = bool(order["destination_region_id"] and order["destination_region_id"] in region_ids)
            history = conn.execute(
                "SELECT COUNT(*) FROM assignments a JOIN shipments s ON s.id=a.shipment_id "
                "JOIN customer_orders o ON o.id=s.customer_order_id WHERE a.driver_id=? AND o.factory_id=? "
                "AND a.status IN ('assigned','loaded','in_transit','arrived','exception','completed')",
                (d["id"], order["factory_id"]),
            ).fetchone()[0]
            for v in vehicles:
                issues = compatibility_issues(shipment, v)
                if issues:
                    continue
                conflicts = _conflict_reasons(conn, d["id"], v["id"], order["pickup_start_at"],
                                              order["delivery_deadline_at"], exclude_id)
                if conflicts:
                    continue
                is_temp = not bound_vehicle_id or bound_vehicle_id != v["id"]
                v_history = conn.execute(
                    "SELECT COUNT(*) FROM assignments a JOIN shipments s ON s.id=a.shipment_id "
                    "JOIN customer_orders o ON o.id=s.customer_order_id WHERE a.vehicle_id=? AND o.factory_id=? "
                    "AND a.status IN ('assigned','loaded','in_transit','arrived','exception','completed')",
                    (v["id"], order["factory_id"]),
                ).fetchone()[0]
                score = 60
                reasons = ["车型参数合规", "司机与车辆当前可用", "预约时段不冲突"]
                if not is_temp:
                    score += 5
                    reasons.append("人车固定绑定")
                if region_match:
                    score += 15
                    reasons.append("目的地匹配常跑区域")
                if history:
                    score += min(10, history * 2)
                    reasons.append(f"该厂历史合作司机 ×{history}")
                if v_history:
                    score += min(10, v_history * 2)
                    reasons.append(f"该厂历史合作车辆 ×{v_history}")
                if is_temp:
                    text = "需填写临时换车原因" if bound_vehicle_id else "司机未固定绑定车辆，需填写临时调配原因"
                    reasons.append(text)
                active_tasks = conn.execute(
                    "SELECT COUNT(*) FROM assignments WHERE driver_id=? AND active=1", (d["id"],)
                ).fetchone()[0]
                candidates.append({
                    "driver_id": d["id"], "driver_name": d["name"], "driver_phone": d["phone"],
                    "driver_category": d["category"],
                    "driver_category_label": "内部专职" if d["category"] == "internal" else "合作司机",
                    "driver_regions": [r["name"] for r in regions], "driver_active_tasks": active_tasks,
                    "vehicle_id": v["id"], "plate_no": v["plate_no"], "vehicle_name": v["name"],
                    "vehicle_body_type": v["body_type"], "vehicle_body_label": db.BODY_TYPES.get(v["body_type"], v["body_type"]),
                    "vehicle_length_m": v["length_m"], "vehicle_load_kg": v["rated_load_kg"],
                    "vehicle_volume_m3": v["volume_m3"], "score": score,
                    "level": "优先推荐" if score >= 85 else ("较匹配" if score >= 70 else "可派候选"),
                    "region_match": region_match, "is_temp": is_temp,
                    "temp_reason_required": is_temp,
                    "driver_history_count": history, "vehicle_history_count": v_history, "reasons": reasons,
                })
        candidates.sort(key=lambda c: (-c["score"], 0 if c["driver_category"] == "internal" else 1, c["driver_id"], c["vehicle_id"]))
        excluded = {"drivers_unavailable": conn.execute("SELECT COUNT(*) FROM drivers WHERE manual_status<>'available'").fetchone()[0],
                    "vehicles_unavailable": conn.execute("SELECT COUNT(*) FROM vehicles WHERE manual_status<>'available'").fetchone()[0]}
        return {
            "shipment_id": shipment["id"], "shipment": {
                "id": shipment["id"], "shipment_no": shipment["shipment_no"], "status": shipment["status"],
                "cargo_name": shipment["cargo_name"], "weight_kg": shipment["weight_kg"],
                "volume_m3": shipment["volume_m3"], "min_length_m": shipment["min_length_m"],
                "required_body_type": shipment["required_body_type"],
                "rain_sensitive": shipment["rain_sensitive"], "shock_sensitive": shipment["shock_sensitive"],
                "precision_sensitive": shipment["precision_sensitive"], "large_machinery": shipment["large_machinery"],
                "destination": order["destination"], "destination_region_id": order["destination_region_id"],
                "customer_freight_yuan": _yuan(shipment["customer_freight_cents"]),
                "driver_freight_yuan": _yuan(shipment["driver_freight_cents"]),
            },
            "candidates": candidates, "total": len(candidates), "excluded": excluded,
            "note": "仅列出通过车型适配、资源状态、时间冲突和临时换车规则校验的人车组合；常跑区域与历史合作仅用于排序推荐，不限制人工选择。",
        }


# ---------------------------------------------------------------------------
# Supervision alerts, dashboard and reports
# ---------------------------------------------------------------------------

def compute_alerts(conn: sqlite3.Connection, actor: dict, now: datetime | None = None) -> list[dict]:
    row = _actor(conn, actor)
    settings = _settings(conn)
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    sql = (
        "SELECT s.*, o.order_no, o.factory_id, o.factory_name_snapshot, o.origin, o.destination, "
        "a.id AS assignment_id, d.manual_status AS driver_state, v.manual_status AS vehicle_state, "
        "EXISTS(SELECT 1 FROM assignments b WHERE b.active=1 AND b.id<>a.id "
        "AND (b.driver_id=a.driver_id OR b.vehicle_id=a.vehicle_id) "
        "AND b.reserved_from_at<a.reserved_until_at AND a.reserved_from_at<b.reserved_until_at) AS has_overlap, "
        "a.status AS assignment_status, a.driver_id, a.vehicle_id, d.name AS driver_name, d.phone AS driver_phone, "
        "v.plate_no AS vehicle_plate FROM shipments s JOIN customer_orders o ON o.id=s.customer_order_id "
        "LEFT JOIN assignments a ON a.shipment_id=s.id AND a.active=1 "
        "LEFT JOIN drivers d ON d.id=a.driver_id LEFT JOIN vehicles v ON v.id=a.vehicle_id "
        "WHERE s.status NOT IN ('completed','cancelled','superseded') "
    )
    params: list[Any] = []
    if row["role"] != "general_manager":
        sql += ("AND EXISTS (SELECT 1 FROM factory_assignments fa WHERE fa.factory_id=o.factory_id "
                "AND fa.dispatcher_user_id=? AND fa.ended_at IS NULL) ")
        params.append(row["id"])
    sql += "ORDER BY s.eta_at IS NULL, s.eta_at, s.id"
    alerts: list[dict] = []
    for s in conn.execute(sql, params).fetchall():
        types: list[str] = []
        messages: list[str] = []
        age_hours = 0.0
        status = s["status"]
        try:
            if status == "pending_dispatch":
                ref = db.parse_utc(s["status_since_at"])
                age_hours = max(0.0, (now - ref).total_seconds() / 3600)
                if age_hours > settings["pending_hours"]:
                    types.append("unhandled")
                    messages.append(f"待调度 {age_hours:.1f} 小时未处理（超过 {settings['pending_hours']} 小时）")
            elif status == "pending_confirmation":
                ref = db.parse_utc(s["status_since_at"])
                age_hours = max(0.0, (now - ref).total_seconds() / 3600)
                if age_hours > settings["confirm_hours"]:
                    types.append("pending_confirm")
                    messages.append(f"待司机确认已 {age_hours:.1f} 小时（超过 {settings['confirm_hours']} 小时），请电话跟进并登记响应")
            elif status in ("assigned", "loaded", "in_transit", "arrived", "exception"):
                ref_text = max(s["last_tracking_at"] or s["status_since_at"], s["status_since_at"])
                ref = db.parse_utc(ref_text)
                age_hours = max(0.0, (now - ref).total_seconds() / 3600)
                if age_hours > settings["stale_hours"]:
                    types.append("stale")
                    messages.append(f"已 {age_hours:.1f} 小时未更新物流信息（监督阈值 {settings['stale_hours']} 小时）")
                if status == "exception":
                    types.append("exception")
                    messages.append("运输异常，请立即联系司机处理" + (f"：{s['last_location_text']}" if s["last_location_text"] else ""))
                if s["eta_at"] and status not in ("arrived", "completed"):
                    eta_dt = db.parse_utc(s["eta_at"])
                    if now > eta_dt:
                        late_h = (now - eta_dt).total_seconds() / 3600
                        types.append("overdue_eta")
                        messages.append(f"已超预计到达时间 {_display_local(s['eta_at'])} 约 {late_h:.1f} 小时，仍未到达")
                if s["delivery_deadline_at"] and status not in ("arrived", "completed"):
                    deadline = db.parse_utc(s["delivery_deadline_at"])
                    if now > deadline:
                        late_h = (now - deadline).total_seconds() / 3600
                        types.append("deadline_missed")
                        messages.append(f"已超过客户要求送达时间 {_display_local(s['delivery_deadline_at'])} 约 {late_h:.1f} 小时")
        except ValueError:
            continue
        if s["assignment_id"]:
            if s["driver_state"] != "available" or s["vehicle_state"] != "available":
                types.append("resource_unavailable")
                messages.append("司机或车辆当前不可用，请复核并安排改派")
            if s["has_overlap"]:
                types.append("resource_overlap")
                messages.append("同一司机或车辆与其他任务预约重叠，请协调改派或调整计划")
        if not types:
            continue
        critical = any(t in ("resource_overlap", "resource_unavailable", "exception", "overdue_eta", "deadline_missed") for t in types)
        alerts.append({
            "shipment_id": s["id"], "order_id": s["customer_order_id"], "order_no": s["order_no"],
            "shipment_no": s["shipment_no"], "factory_id": s["factory_id"], "factory_name": s["factory_name_snapshot"],
            "origin": s["origin"], "destination": s["destination"], "status": status,
            "status_label": db.SHIPMENT_STATUS.get(status, status),
            "driver_id": s["driver_id"], "driver_name": s["driver_name"] or "", "driver_phone": s["driver_phone"] or "",
            "vehicle_plate": s["vehicle_plate"] or "", "eta_at": s["eta_at"],
            "delivery_deadline_at": s["delivery_deadline_at"], "last_tracking_at": s["last_tracking_at"],
            "last_location_text": s["last_location_text"] or "", "age_hours": round(age_hours, 1),
            "types": types, "messages": messages, "severity": "critical" if critical else "warning",
            "summary": "；".join(messages),
        })
    alerts.sort(key=lambda a: (0 if a["severity"] == "critical" else 1, -a["age_hours"], -a["shipment_id"]))
    return alerts


def list_alerts(actor: dict) -> dict:
    with db.read_conn() as conn:
        _actor(conn, actor)
        return {"alerts": compute_alerts(conn, actor), "settings": _settings(conn), "generated_at": db.utcnow()}


def _visible_orders_where(actor: dict) -> tuple[str, list[Any]]:
    if actor["role"] == "general_manager":
        return "", []
    return (" AND EXISTS (SELECT 1 FROM factory_assignments fa WHERE fa.factory_id=o.factory_id "
            "AND fa.dispatcher_user_id=? AND fa.ended_at IS NULL) ", [actor["id"]])


def dashboard(actor: dict) -> dict:
    with db.read_conn() as conn:
        row = _actor(conn, actor)
        now_dt = datetime.now(timezone.utc)
        now = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        local_now = now_dt.astimezone(db.APP_TZ)
        day_start_local = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
        day_start = day_start_local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        day_end = (day_start_local + timedelta(days=1)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        scope, params = _visible_orders_where(row)
        orders_today = conn.execute(
            "SELECT COUNT(*) FROM customer_orders o WHERE o.created_at>=? AND o.created_at<?" + scope,
            [day_start, day_end, *params],
        ).fetchone()[0]
        shipments_today = conn.execute(
            "SELECT COUNT(*) FROM shipments s JOIN customer_orders o ON o.id=s.customer_order_id "
            "WHERE s.created_at>=? AND s.created_at<? AND s.status<>'superseded'" + scope,
            [day_start, day_end, *params],
        ).fetchone()[0]
        rows = conn.execute(
            "SELECT s.id,s.status,s.completed_at FROM shipments s JOIN customer_orders o ON o.id=s.customer_order_id "
            "WHERE s.status<>'superseded'" + scope, params
        ).fetchall()
        by_status: dict[str, int] = {}
        for r in rows:
            by_status[r["status"]] = by_status.get(r["status"], 0) + 1
        completed_today = conn.execute(
            "SELECT COUNT(*) FROM shipments s JOIN customer_orders o ON o.id=s.customer_order_id "
            "WHERE s.completed_at>=? AND s.completed_at<? AND s.status='completed'" + scope,
            [day_start, day_end, *params],
        ).fetchone()[0]
        alerts = compute_alerts(conn, actor, now_dt)
        counts = {
            "today_orders": orders_today, "today_shipments": shipments_today,
            "pending_dispatch": by_status.get("pending_dispatch", 0),
            "pending_confirmation": by_status.get("pending_confirmation", 0),
            "in_transit": by_status.get("loaded", 0) + by_status.get("in_transit", 0) + by_status.get("arrived", 0),
            "completed_today": completed_today, "exception": by_status.get("exception", 0),
            "stale": len([a for a in alerts if "stale" in a["types"]]),
            "overdue": len([a for a in alerts if "overdue_eta" in a["types"] or "deadline_missed" in a["types"]]),
            "pending_confirm_alert": len([a for a in alerts if "pending_confirm" in a["types"]]),
            "unhandled": len([a for a in alerts if "unhandled" in a["types"]]),
            "total_alerts": len(alerts),
        }
        if row["role"] == "general_manager":
            counts["total_factories"] = conn.execute("SELECT COUNT(*) FROM factories WHERE active=1").fetchone()[0]
            counts["unassigned_factories"] = conn.execute(
                "SELECT COUNT(*) FROM factories f WHERE f.active=1 AND NOT EXISTS "
                "(SELECT 1 FROM factory_assignments fa WHERE fa.factory_id=f.id AND fa.ended_at IS NULL)"
            ).fetchone()[0]
            counts["active_dispatchers"] = conn.execute(
                "SELECT COUNT(*) FROM users WHERE role='dispatcher' AND active=1"
            ).fetchone()[0]
            counts["all_factories"] = counts["total_factories"]
        else:
            counts["my_factories"] = conn.execute(
                "SELECT COUNT(*) FROM factory_assignments WHERE dispatcher_user_id=? AND ended_at IS NULL", (row["id"],)
            ).fetchone()[0]
            counts["unassigned_factories"] = 0
        recent = conn.execute(
            "SELECT o.*, u.display_name AS creator_name, f.name AS current_factory_name FROM customer_orders o "
            "JOIN users u ON u.id=o.created_by JOIN factories f ON f.id=o.factory_id WHERE 1=1" + scope +
            " ORDER BY o.created_at DESC, o.id DESC LIMIT 6", params
        ).fetchall()
        return {
            "counts": counts, "alerts": alerts[:8], "alert_total": len(alerts),
            "settings": _settings(conn), "recent_orders": [_order_summary_dict(conn, r) for r in recent],
            "generated_at": now, "user": _public_user(row),
        }


def _period_bounds(range_name: str, start: str | None, end: str | None, now_local: datetime) -> tuple[str, str, str]:
    today = now_local.date()
    if range_name == "today":
        start_d, end_d = today, today + timedelta(days=1)
        label = "今日"
    elif range_name == "week":
        start_d = today - timedelta(days=today.weekday())
        end_d = start_d + timedelta(days=7)
        label = "本周（周一至周日）"
    elif range_name == "month":
        start_d = today.replace(day=1)
        end_d = (start_d + timedelta(days=32)).replace(day=1)
        label = "本月"
    elif range_name == "custom":
        try:
            start_d = datetime.strptime(start or "", "%Y-%m-%d").date()
            end_d = datetime.strptime(end or "", "%Y-%m-%d").date() + timedelta(days=1)
        except ValueError:
            raise _bad("自定义统计日期格式应为 YYYY-MM-DD")
        if end_d <= start_d:
            raise _bad("统计结束日期不能早于开始日期")
        if (end_d - start_d).days > 366:
            raise _bad("自定义统计区间最长为一年")
        label = f"{start_d.isoformat()} 至 {(end_d - timedelta(days=1)).isoformat()}"
    else:
        raise _bad("统计周期无效")
    start_utc = datetime(start_d.year, start_d.month, start_d.day, tzinfo=db.APP_TZ).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    end_utc = datetime(end_d.year, end_d.month, end_d.day, tzinfo=db.APP_TZ).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return start_utc, end_utc, label


def reports(actor: dict, query: dict | None = None) -> dict:
    query = query or {}
    range_name = query.get("range") or "today"
    start, end, label = _period_bounds(range_name, query.get("start"), query.get("end"), db.local_now())
    with db.read_conn() as conn:
        row = _actor(conn, actor)
        scope, scope_params = _visible_orders_where(row)
        base = [start, end, *scope_params]
        orders_count = conn.execute(
            "SELECT COUNT(*) FROM customer_orders o WHERE o.created_at>=? AND o.created_at<?" + scope, base
        ).fetchone()[0]
        shipments = conn.execute(
            "SELECT s.status, s.weight_kg, s.volume_m3 FROM shipments s JOIN customer_orders o ON o.id=s.customer_order_id "
            "WHERE o.created_at>=? AND o.created_at<? AND s.status<>'superseded'" + scope, base
        ).fetchall()
        by_status = {key: 0 for key in db.SHIPMENT_STATUS if key != "superseded"}
        for s in shipments:
            if s["status"] in by_status:
                by_status[s["status"]] += 1
        completed_in_period = conn.execute(
            "SELECT COUNT(*) FROM shipments s JOIN customer_orders o ON o.id=s.customer_order_id "
            "WHERE s.completed_at>=? AND s.completed_at<? AND s.status='completed'" + scope, base
        ).fetchone()[0]
        revenue_cents = int(conn.execute(
            "SELECT COALESCE(SUM(s.customer_freight_cents),0) FROM shipments s JOIN customer_orders o ON o.id=s.customer_order_id "
            "WHERE o.created_at>=? AND o.created_at<? AND s.status NOT IN ('cancelled','superseded')" + scope, base
        ).fetchone()[0] or 0)
        driver_cost_cents = int(conn.execute(
            "SELECT COALESCE(SUM(s.driver_freight_cents),0) FROM shipments s JOIN customer_orders o ON o.id=s.customer_order_id "
            "WHERE o.created_at>=? AND o.created_at<? AND s.status NOT IN ('cancelled','superseded')" + scope, base
        ).fetchone()[0] or 0)
        gross_profit_cents = revenue_cents - driver_cost_cents
        dispatchers = []
        user_scope = "" if row["role"] == "general_manager" else " AND id=?"
        user_params = () if row["role"] == "general_manager" else (row["id"],)
        for u in conn.execute("SELECT * FROM users WHERE active=1" + user_scope + " ORDER BY role DESC, id", user_params).fetchall():
            d_orders = conn.execute(
                "SELECT COUNT(*) FROM customer_orders o WHERE o.created_at>=? AND o.created_at<? AND o.created_by=?" + scope,
                [start, end, u["id"], *scope_params],
            ).fetchone()[0]
            proposed = conn.execute(
                "SELECT COUNT(*) FROM assignments a JOIN shipments s ON s.id=a.shipment_id JOIN customer_orders o ON o.id=s.customer_order_id "
                "WHERE a.proposed_at>=? AND a.proposed_at<? AND a.proposed_by=?" + scope,
                [start, end, u["id"], *scope_params],
            ).fetchone()[0]
            updates = conn.execute(
                "SELECT COUNT(*) FROM tracking_updates t JOIN shipments s ON s.id=t.shipment_id JOIN customer_orders o ON o.id=s.customer_order_id "
                "WHERE t.created_at>=? AND t.created_at<? AND t.created_by=?" + scope,
                [start, end, u["id"], *scope_params],
            ).fetchone()[0]
            completed_by = conn.execute(
                "SELECT COUNT(*) FROM shipments s JOIN customer_orders o ON o.id=s.customer_order_id "
                "WHERE s.completed_at>=? AND s.completed_at<? AND s.completed_by=? AND s.status='completed'" + scope,
                [start, end, u["id"], *scope_params],
            ).fetchone()[0]
            dispatchers.append({
                "user_id": u["id"], "display_name": u["display_name"], "role": u["role"],
                "role_label": "调度总经理" if u["role"] == "general_manager" else "调度业务员",
                "factories": conn.execute(
                    "SELECT COUNT(*) FROM factory_assignments WHERE dispatcher_user_id=? AND ended_at IS NULL", (u["id"],)
                ).fetchone()[0],
                "orders_created": d_orders, "assignments_proposed": proposed,
                "tracking_updates": updates, "completed_handled": completed_by,
            })
        factories = []
        factory_rows = conn.execute(
            "SELECT f.* FROM factories f WHERE 1=1" + (
                "" if row["role"] == "general_manager" else
                " AND EXISTS (SELECT 1 FROM factory_assignments fa WHERE fa.factory_id=f.id AND fa.dispatcher_user_id=? AND fa.ended_at IS NULL)"
            ) + " ORDER BY f.id", ([] if row["role"] == "general_manager" else [row["id"]])
        ).fetchall()
        for f in factory_rows:
            o_count = conn.execute(
                "SELECT COUNT(*) FROM customer_orders WHERE factory_id=? AND created_at>=? AND created_at<?", (f["id"], start, end)
            ).fetchone()[0]
            s_rows = conn.execute(
                "SELECT s.status FROM shipments s JOIN customer_orders o ON o.id=s.customer_order_id "
                "WHERE o.factory_id=? AND o.created_at>=? AND o.created_at<? AND s.status<>'superseded'", (f["id"], start, end)
            ).fetchall()
            f_counts = {key: 0 for key in db.SHIPMENT_STATUS if key != "superseded"}
            for sr in s_rows:
                if sr["status"] in f_counts:
                    f_counts[sr["status"]] += 1
            factories.append({"factory_id": f["id"], "name": f["name"], "code": f["code"],
                              "orders_count": o_count, "shipments_count": len(s_rows), "by_status": f_counts})
        drivers = []
        for d in conn.execute("SELECT * FROM drivers ORDER BY id").fetchall():
            proposed_rows = conn.execute(
                "SELECT a.status FROM assignments a JOIN shipments s ON s.id=a.shipment_id JOIN customer_orders o ON o.id=s.customer_order_id "
                "WHERE a.driver_id=? AND a.proposed_at>=? AND a.proposed_at<?" + scope,
                [d["id"], start, end, *scope_params],
            ).fetchall()
            d_statuses: dict[str, int] = {}
            for ar in proposed_rows:
                d_statuses[ar["status"]] = d_statuses.get(ar["status"], 0) + 1
            completed_period = conn.execute(
                "SELECT COUNT(*) FROM assignments a JOIN shipments s ON s.id=a.shipment_id JOIN customer_orders o ON o.id=s.customer_order_id "
                "WHERE a.driver_id=? AND a.status='completed' AND a.completed_at>=? AND a.completed_at<?" + scope,
                [d["id"], start, end, *scope_params],
            ).fetchone()[0]
            drivers.append({
                "driver_id": d["id"], "name": d["name"], "category": d["category"],
                "category_label": "内部专职" if d["category"] == "internal" else "合作司机",
                "assignments": len(proposed_rows), "accepted": sum(d_statuses.get(k, 0) for k in ("assigned", "loaded", "in_transit", "arrived", "exception", "completed")),
                "refused": d_statuses.get("refused", 0), "unable": d_statuses.get("unable", 0),
                "completed_in_period": completed_period,
                "active_now": conn.execute("SELECT COUNT(*) FROM assignments WHERE driver_id=? AND active=1", (d["id"],)).fetchone()[0],
            })
        return {
            "period": {"range": range_name, "label": label, "start_at": start, "end_at": end, "basis": "订单指标按下单时间归属统计；完成量按完成时间统计"},
            "customer_orders_count": orders_count, "shipments_count": len(shipments),
            "status_counts": by_status, "completed_in_period": completed_in_period,
            "customer_freight_cents": revenue_cents, "driver_freight_cents": driver_cost_cents,
            "gross_profit_cents": gross_profit_cents,
            "gross_margin_pct": (round(gross_profit_cents * 100 / revenue_cents, 2) if revenue_cents > 0 else None),
            "dispatchers": dispatchers, "factories": factories, "drivers": drivers,
            "generated_at": db.utcnow(),
        }


# ---------------------------------------------------------------------------
# Audit logs and backups
# ---------------------------------------------------------------------------

AUDIT_ACTION_LABELS = {
    "system.bootstrap": "首次初始化", "auth.login": "登录成功", "auth.login_failed": "登录失败",
    "auth.logout": "退出登录", "user.create": "创建账号", "user.update": "修改账号",
    "user.password_change": "修改本人密码", "settings.update": "修改系统设置",
    "region.create": "新增区域", "template.create": "新增车型", "template.update": "修改车型",
    "vehicle.create": "新增车辆", "vehicle.update": "修改车辆", "driver.create": "新增司机",
    "driver.update": "修改司机", "driver.binding_change": "调整固定绑定车辆", "driver.binding_end": "解除固定绑定",
    "factory.create": "新增工厂", "factory.update": "修改工厂", "factory.assign": "调整工厂主责调度员",
    "order.create": "登记客户订单", "order.update": "修订订单", "order.split": "拆分运输任务",
    "order.cancel": "取消客户订单", "shipment.cancel": "取消运输任务", "assignment.propose": "提交派车方案",
    "assignment.accept": "司机接受任务", "assignment.refuse": "合作司机拒绝", "assignment.unable": "内部司机无法接单",
    "assignment.reassign": "改派运输任务", "shipment.tracking_update": "录入物流跟踪",
    "backup.create": "创建手动备份", "backup.upload": "上传备份文件", "backup.restore": "恢复数据库",
    "backup.delete": "删除备份文件", "backup.auto": "自动备份",
}


def resource_history(actor: dict, kind: str, resource_id: int, query=None) -> dict:
    """Return transport history for a driver or vehicle.

    Managers see the whole company. Dispatchers only see history for their
    currently assigned factories, so another dispatcher's customer orders are
    never disclosed. Historical rows are read-only and never deleted.
    """
    if kind not in ("driver", "vehicle"):
        raise _bad("资源类型无效")
    table = "drivers" if kind == "driver" else "vehicles"
    column = "driver_id" if kind == "driver" else "vehicle_id"
    with db.read_conn() as conn:
        row = _actor(conn, actor)
        exists = conn.execute(f"SELECT id FROM {table} WHERE id=?", (resource_id,)).fetchone()
        if not exists:
            raise _not_found("司机不存在" if kind == "driver" else "车辆不存在")
        sql = (
            "SELECT a.*, s.shipment_no, s.cargo_name, o.origin, o.destination, s.weight_kg, s.volume_m3, "
            "s.required_body_type, s.min_length_m AS required_length_m, s.pickup_start_at, s.delivery_deadline_at, s.status AS shipment_status, "
            "o.order_no, o.factory_id, o.factory_name_snapshot, u.display_name AS proposed_by_name "
            "FROM assignments a JOIN shipments s ON s.id=a.shipment_id "
            "JOIN customer_orders o ON o.id=s.customer_order_id LEFT JOIN users u ON u.id=a.proposed_by "
            f"WHERE a.{column}=? "
        )
        params: list[Any] = [resource_id]
        if row["role"] != "general_manager":
            sql += (
                "AND o.factory_id IN (SELECT factory_id FROM factory_assignments "
                "WHERE dispatcher_user_id=? AND ended_at IS NULL) "
            )
            params.append(row["id"])
        rows, pagination = _page(conn, sql, params, "a.proposed_at DESC, a.id DESC", query or {})
        items = []
        for a in rows:
            item = dict(a)
            item["status_label"] = _assignment_status_label(a["status"])
            item["shipment_status_label"] = db.SHIPMENT_STATUS.get(a["shipment_status"], a["shipment_status"])
            item["active"] = bool(a["active"])
            item["body_label"] = db.BODY_TYPES.get(a["required_body_type"], "不限厢体") if a["required_body_type"] else "不限厢体"
            items.append(item)
        return {**pagination, "resource_type": kind, "resource_id": resource_id, "history": items}


def list_audit(actor: dict, query: dict | None = None) -> dict:
    query = query or {}
    with db.read_conn() as conn:
        row = _actor(conn, actor)
        sql = "SELECT a.* FROM audit_logs a WHERE 1=1 "
        params: list[Any] = []
        if row["role"] != "general_manager":
            sql += "AND a.actor_user_id=? "
            params.append(row["id"])
        action = (query.get("action") or "").strip()
        if action and action != "all":
            sql += "AND a.action=? "
            params.append(action)
        actor_id = query.get("actor_user_id")
        if actor_id not in (None, "", "all") and row["role"] == "general_manager":
            sql += "AND a.actor_user_id=? "
            params.append(_int_id(actor_id, "操作人"))
        q = (query.get("q") or "").strip()
        if q:
            like = "%" + q + "%"
            sql += "AND (a.actor_name LIKE ? OR a.action LIKE ? OR a.target_label LIKE ? OR a.detail LIKE ?) "
            params += [like, like, like, like]
        for field, op, param_name in (("created_at", ">=", "date_from"), ("created_at", "<", "date_to")):
            val = (query.get(param_name) or "").strip()
            if val:
                try:
                    d = datetime.strptime(val, "%Y-%m-%d")
                    if param_name == "date_to":
                        d += timedelta(days=1)
                    utc = datetime(d.year, d.month, d.day, tzinfo=db.APP_TZ).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                except ValueError:
                    raise _bad("日志筛选日期格式应为 YYYY-MM-DD")
                sql += f"AND a.{field} {op} ? "
                params.append(utc)
        total = conn.execute(sql.replace("SELECT a.* FROM audit_logs a", "SELECT COUNT(*) FROM audit_logs a"), params).fetchone()[0]
        try:
            limit = max(1, min(500, int(query.get("limit") or 100)))
            offset = max(0, int(query.get("offset") or 0))
        except (TypeError, ValueError):
            raise _bad("分页参数无效")
        rows = conn.execute(sql + "ORDER BY a.id DESC LIMIT ? OFFSET ?", [*params, limit, offset]).fetchall()
        logs = []
        for r in rows:
            item = dict(r)
            item["action_label"] = AUDIT_ACTION_LABELS.get(r["action"], r["action"])
            try:
                item["detail_obj"] = json.loads(r["detail"]) if r["detail"] else None
            except (TypeError, ValueError):
                item["detail_obj"] = None
            logs.append(item)
        actions = sorted(set(AUDIT_ACTION_LABELS) | {r[0] for r in conn.execute("SELECT DISTINCT action FROM audit_logs")})
        return {"logs": logs, "total": total, "limit": limit, "offset": offset,
                "actions": [{"code": a, "label": AUDIT_ACTION_LABELS.get(a, a)} for a in actions]}


def _backup_list() -> list[dict]:
    return db.list_backup_files()


def list_backups(actor: dict) -> dict:
    with db.read_conn() as conn:
        _gm(conn, actor)
    return {"backups": _backup_list(), "backup_dir": str(db.BACKUP_DIR)}


def create_backup(actor: dict) -> dict:
    with db.read_conn() as conn:
        _gm(conn, actor)
    path = db.backup_database("manual")
    with db.write_tx() as conn:
        real_actor = _actor(conn, actor)
        _audit(conn, actor, "backup.create", "backup", path.name, path.name, "调度总经理手动创建数据库完整备份")
    return {"ok": True, "backup": path.name, "backups": _backup_list()}


def download_backup(actor: dict, name: str) -> dict:
    with db.read_conn() as conn:
        _gm(conn, actor)
    path = db.backup_path_for(name)
    if not path:
        raise _not_found("备份文件不存在")
    return {"path": str(path), "filename": path.name}


def restore_backup(actor: dict, name: str) -> dict:
    with db.read_conn() as conn:
        _gm(conn, actor)
    path = db.backup_path_for(name)
    if not path:
        raise _not_found("备份文件不存在")
    try:
        safety = db.restore_from_file(path)
    except ValueError as exc:
        raise _bad(str(exc), "INVALID_BACKUP")
    except sqlite3.DatabaseError as exc:
        raise _bad("恢复失败：备份文件损坏或无法读取", "INVALID_BACKUP")
    try:
        with db.write_tx() as conn:
            conn.execute("DELETE FROM sessions")
            _audit(conn, {"id": None, "display_name": actor["display_name"], "ip": actor.get("ip", "")},
                   "backup.restore", "backup", name, name,
                   {"restored_from": name, "safety_backup": safety, "note": "恢复前已自动创建安全备份；所有用户需重新登录"},
                   actor_name=actor["display_name"])
    except Exception:
        pass
    return {"ok": True, "restored_from": name, "safety_backup": safety, "relogin_required": True}


def delete_backup(actor: dict, name: str) -> dict:
    with db.read_conn() as conn:
        _gm(conn, actor)
    path = db.backup_path_for(name)
    if not path:
        raise _not_found("备份文件不存在")
    if path.name == name and path.parent == db.BACKUP_DIR.resolve():
        path.unlink()
    with db.write_tx() as conn:
        _audit(conn, actor, "backup.delete", "backup", name, name, "删除备份文件")
    return {"ok": True, "backups": _backup_list()}


def store_uploaded_backup(actor: dict, filename: str, data: bytes) -> dict:
    with db.read_conn() as conn:
        _gm(conn, actor)
    if not data:
        raise _bad("请选择要上传的备份文件")
    if len(data) > 200 * 1024 * 1024:
        raise _bad("备份文件不能超过 200 MB")
    if len(data) < 100:
        raise _bad("文件过小，不是有效数据库备份")
    db.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    target = db._new_backup_path("upload")
    tmp = target.with_suffix(".uploading")
    try:
        tmp.write_bytes(data)
        db.validate_backup_file(tmp)
        os.replace(tmp, target)
    except ValueError as exc:
        if tmp.exists():
            tmp.unlink()
        raise _bad(str(exc), "INVALID_BACKUP")
    finally:
        if tmp.exists():
            tmp.unlink()
    with db.write_tx() as conn:
        _audit(conn, actor, "backup.upload", "backup", target.name, filename[:120],
               {"uploaded_name": filename[:120], "size_bytes": len(data), "stored_as": target.name})
    return {"ok": True, "backup": target.name, "backups": _backup_list()}
