"""HTTP server for the logistics dispatch system (Python standard library only).

Run directly for development:
    python server.py --host 127.0.0.1 --port 8765
For LAN hosting bind 0.0.0.0; all clients share this one SQLite database.
"""
from __future__ import annotations

import argparse
import json
import logging
import mimetypes
import os
import re
import socket
import sqlite3
import sys
import threading
import time
import traceback
from datetime import datetime, timezone
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlsplit


def _early_data_dir(argv: list[str]) -> None:
    for i, arg in enumerate(argv):
        if arg == "--data-dir" and i + 1 < len(argv):
            os.environ["LOGISTICS_DATA_DIR"] = argv[i + 1]
        elif arg.startswith("--data-dir="):
            os.environ["LOGISTICS_DATA_DIR"] = arg.split("=", 1)[1]


_early_data_dir(sys.argv[1:])
# Windows 嵌入式 Python 带 ._pth 时以隔离模式运行，不会自动把脚本所在目录加入
# sys.path。这里显式加入，保证源码运行与安装包 resources\server 中都能导入同目录模块。
_APP_DIR = os.path.dirname(os.path.abspath(__file__))
if _APP_DIR not in sys.path:
    sys.path.insert(0, _APP_DIR)
import database as db  # noqa: E402
import services  # noqa: E402

ROOT = Path(__file__).resolve().parent
STATIC_DIR = ROOT / "static"
COOKIE_NAME = "logistics_session"
MAX_JSON_BYTES = 3 * 1024 * 1024
MAX_UPLOAD_BYTES = 200 * 1024 * 1024
log = logging.getLogger("logistics.server")


class AppServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, server_address, handler, auto_backup: bool = True):
        super().__init__(server_address, handler)
        self.auto_backup = auto_backup
        self.stop_event = threading.Event()
        self.backup_thread: threading.Thread | None = None


class Handler(BaseHTTPRequestHandler):
    server_version = "LogisticsDispatch/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # keep console logs compact and UTF-8 safe
        log.info("%s %s", self.address_string(), fmt % args)

    # ------------------------------------------------------------------ utils
    def _send(self, status: int, body: bytes, content_type: str, extra_headers: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD" and body:
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

    def _json(self, status: int, data: Any, extra_headers: dict | None = None) -> None:
        raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
        headers.update(extra_headers or {})
        self._send(status, raw, "application/json; charset=utf-8", headers)

    def _error(self, status: int, code: str, message: str, details: Any = None, extra_headers: dict | None = None) -> None:
        err: dict[str, Any] = {"code": code, "message": message}
        if details is not None:
            err["details"] = details
        self._json(status, {"ok": False, "error": err}, extra_headers)

    def _read_body(self, limit: int) -> bytes:
        length_raw = self.headers.get("Content-Length", "0")
        try:
            length = int(length_raw)
        except ValueError:
            raise services.ApiError(400, "BAD_REQUEST", "Content-Length 无效")
        if length < 0:
            raise services.ApiError(400, "BAD_REQUEST", "Content-Length 无效")
        if length > limit:
            # Drain only a modest amount; closing the connection is safer for huge bodies.
            self.close_connection = True
            raise services.ApiError(413, "PAYLOAD_TOO_LARGE", f"请求内容过大，最大允许 {limit // (1024 * 1024)} MB")
        return self.rfile.read(length) if length else b""

    def _json_body(self) -> dict:
        raw = self._read_body(MAX_JSON_BYTES)
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise services.ApiError(400, "INVALID_JSON", "请求内容不是有效的 JSON")
        if not isinstance(data, dict):
            raise services.ApiError(400, "INVALID_JSON", "请求内容格式应为 JSON 对象")
        return data

    def _url(self):
        parts = urlsplit(self.path)
        path = unquote(parts.path)
        query = {k: v[-1] for k, v in parse_qs(parts.query, keep_blank_values=True).items()}
        return path, query

    def _client_ip(self) -> str:
        return self.client_address[0] if self.client_address else ""

    def _token(self) -> str | None:
        raw = self.headers.get("Cookie")
        if not raw:
            return None
        try:
            jar = SimpleCookie()
            jar.load(raw)
            morsel = jar.get(COOKIE_NAME)
            return morsel.value if morsel else None
        except Exception:
            return None

    def _require_actor(self) -> tuple[dict, str]:
        token = self._token()
        actor = services.authenticate(token) if token else None
        if not actor:
            raise services.ApiError(401, "UNAUTHENTICATED", "请先登录；会话可能已过期，请重新登录")
        actor["token"] = token
        actor["ip"] = self._client_ip()
        return actor, token

    def _require_csrf(self, actor: dict) -> None:
        supplied = self.headers.get("X-CSRF-Token", "")
        if not supplied or not services.hmac.compare_digest(str(supplied), str(actor.get("csrf_token", ""))):
            raise services.ApiError(403, "CSRF_FAILED", "安全校验失败，请刷新页面后重试")

    def _cookie_header(self, token: str, max_age: int) -> str:
        return f"{COOKIE_NAME}={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age={max_age}"

    def _clear_cookie(self) -> str:
        return f"{COOKIE_NAME}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"

    # --------------------------------------------------------------- dispatch
    def do_GET(self):
        self.command = "GET"
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_PUT(self):
        self._handle("PUT")

    def do_DELETE(self):
        self._handle("DELETE")

    def _handle(self, method: str):
        try:
            path, query = self._url()
            if path.startswith("/api/"):
                self._api(method, path, query)
            elif method == "GET":
                self._static(path)
            else:
                self._error(405, "METHOD_NOT_ALLOWED", "不支持的请求方式")
        except services.ApiError as exc:
            extra = None
            if exc.status == 401:
                extra = {"Set-Cookie": self._clear_cookie()}
            self._error(exc.status, exc.code, exc.message, exc.details, extra_headers=extra)
        except sqlite3.IntegrityError as exc:
            log.warning("integrity error: %s", exc)
            self._error(409, "CONFLICT", "数据冲突：记录可能已存在或正在被使用，请刷新后重试")
        except sqlite3.OperationalError as exc:
            log.error("sqlite operational error: %s\n%s", exc, traceback.format_exc())
            self._error(503, "DATABASE_BUSY", "数据库暂时繁忙或不可用，请稍后重试")
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception:
            log.error("unhandled error on %s %s\n%s", method, self.path, traceback.format_exc())
            try:
                self._error(500, "INTERNAL_ERROR", "服务器处理请求时出现内部错误，请稍后重试")
            except Exception:
                pass

    def _api(self, method: str, path: str, query: dict):
        # ---- public endpoints
        if method == "GET" and path == "/api/health":
            return self._json(200, {"status": "ok", "app": db.APP_NAME, "version": db.APP_VERSION})
        if method == "GET" and path == "/api/bootstrap/status":
            return self._json(200, {"ok": True, **services.bootstrap_status()})
        if method == "POST" and path == "/api/bootstrap":
            # 首次初始化会创建最高权限账号，只允许在保存数据库的主机本机完成，
            # 避免同一局域网内尚未初始化的主机被其他电脑抢先创建管理员。
            if self._client_ip() not in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
                raise services.ApiError(403, "LOCAL_SETUP_ONLY", "首次初始化请在运行主机的电脑上完成，客户端请等待管理员创建账号后登录")
            data = self._json_body()
            result = services.bootstrap_gm(data, self._client_ip())
            return self._json(200, {"ok": True, **result})
        if method == "POST" and path == "/api/auth/login":
            data = self._json_body()
            result = services.login(str(data.get("username") or ""), str(data.get("password") or ""), self._client_ip())
            token = result.pop("token")
            return self._json(200, {"ok": True, **result}, {
                "Set-Cookie": self._cookie_header(token, int(result.get("max_age", 43200)))
            })

        actor, token = self._require_actor()
        if method not in ("GET",):
            self._require_csrf(actor)
        body = self._json_body() if method in ("POST", "PUT") and not path.startswith("/api/backups/upload") else {}

        def sid(pattern: str):
            m = re.fullmatch(pattern, path)
            return int(m.group(1)) if m else None

        # ---- auth / meta / settings
        if method == "GET" and path == "/api/auth/me":
            me = services.authenticate(token)
            return self._json(200, {"ok": True, "user": me, "csrf_token": actor.get("csrf_token")})
        if method == "POST" and path == "/api/auth/logout":
            services.logout(actor, token)
            return self._json(200, {"ok": True}, {"Set-Cookie": self._clear_cookie()})
        if method == "POST" and path == "/api/auth/change-password":
            return self._json(200, {"ok": True, **services.change_password(actor, body)})
        if method == "GET" and path == "/api/meta":
            return self._json(200, {"ok": True, "meta": {
                "body_types": db.BODY_TYPES, "shipment_status": db.SHIPMENT_STATUS,
                "tracking_statuses": db.TRACKING_STATUSES,
                "forward_statuses": [s for s in db.TRACKING_STATUSES if s != "exception"],
                "audit_actions": services.AUDIT_ACTION_LABELS,
                "app_version": db.APP_VERSION, "app_name": db.APP_NAME,
                "backup_reason_labels": db.BACKUP_REASON_LABELS,
            }})
        if path == "/api/settings":
            if method == "GET":
                return self._json(200, {"ok": True, **services.get_settings(actor)})
            if method == "PUT":
                return self._json(200, {"ok": True, **services.update_settings(actor, body)})

        # ---- dashboard / alerts / reports / audit / backups
        if method == "GET" and path == "/api/dashboard":
            return self._json(200, {"ok": True, **services.dashboard(actor)})
        if method == "GET" and path == "/api/alerts":
            return self._json(200, {"ok": True, **services.list_alerts(actor)})
        if method == "GET" and path == "/api/reports":
            return self._json(200, {"ok": True, **services.reports(actor, query)})
        if method == "GET" and path == "/api/audit":
            return self._json(200, {"ok": True, **services.list_audit(actor, query)})
        if path == "/api/backups":
            if method == "GET":
                return self._json(200, {"ok": True, **services.list_backups(actor)})
            if method == "POST":
                return self._json(200, {"ok": True, **services.create_backup(actor)})
        if method == "GET" and path == "/api/backups/download":
            info = services.download_backup(actor, query.get("name", ""))
            p = Path(info["path"])
            data = p.read_bytes()
            return self._send(200, data, "application/octet-stream", {
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(info['filename'])}",
                "Cache-Control": "no-store",
            })
        if method == "POST" and path == "/api/backups/upload":
            data = self._read_body(MAX_UPLOAD_BYTES)
            filename = (query.get("filename") or "upload.db").replace("\\", "/").split("/")[-1]
            return self._json(200, {"ok": True, **services.store_uploaded_backup(actor, filename, data)})
        if method == "POST" and path == "/api/backups/restore":
            return self._json(200, {"ok": True, **services.restore_backup(actor, str(body.get("name") or ""))}, {
                "Set-Cookie": self._clear_cookie()
            })
        if method == "POST" and path == "/api/backups/delete":
            return self._json(200, {"ok": True, **services.delete_backup(actor, str(body.get("name") or ""))})

        # ---- users, regions, factories, templates, vehicles, drivers
        if path == "/api/users":
            if method == "GET":
                return self._json(200, {"ok": True, **services.list_users(actor)})
            if method == "POST":
                return self._json(200, {"ok": True, **services.create_user(actor, body)})
        uid = sid(r"/api/users/(\d+)")
        if uid is not None and method == "PUT":
            return self._json(200, {"ok": True, **services.update_user(actor, uid, body)})
        if path == "/api/regions":
            if method == "GET":
                return self._json(200, {"ok": True, **services.list_regions(actor)})
            if method == "POST":
                return self._json(200, {"ok": True, **services.create_region(actor, body)})
        if path == "/api/factories":
            if method == "GET":
                return self._json(200, {"ok": True, **services.list_factories(actor)})
            if method == "POST":
                return self._json(200, {"ok": True, **services.create_factory(actor, body)})
        fid = sid(r"/api/factories/(\d+)")
        if fid is not None and method == "PUT":
            return self._json(200, {"ok": True, **services.update_factory(actor, fid, body)})
        fid = sid(r"/api/factories/(\d+)/assign")
        if fid is not None and method == "POST":
            return self._json(200, {"ok": True, **services.assign_factory(actor, fid, body)})
        fid = sid(r"/api/factories/(\d+)/history")
        if fid is not None and method == "GET":
            return self._json(200, {"ok": True, **services.factory_assignment_history(actor, fid)})
        if path == "/api/templates":
            if method == "GET":
                return self._json(200, {"ok": True, **services.list_templates(actor)})
            if method == "POST":
                return self._json(200, {"ok": True, **services.create_template(actor, body)})
        tid = sid(r"/api/templates/(\d+)")
        if tid is not None and method == "PUT":
            return self._json(200, {"ok": True, **services.update_template(actor, tid, body)})
        if path == "/api/vehicles":
            if method == "GET":
                return self._json(200, {"ok": True, **services.list_vehicles(actor)})
            if method == "POST":
                return self._json(200, {"ok": True, **services.create_vehicle(actor, body)})
        vid = sid(r"/api/vehicles/(\d+)")
        if vid is not None and method == "PUT":
            return self._json(200, {"ok": True, **services.update_vehicle(actor, vid, body)})
        if path == "/api/drivers":
            if method == "GET":
                return self._json(200, {"ok": True, **services.list_drivers(actor)})
            if method == "POST":
                return self._json(200, {"ok": True, **services.create_driver(actor, body)})
        did = sid(r"/api/drivers/(\d+)")
        if did is not None and method == "PUT":
            return self._json(200, {"ok": True, **services.update_driver(actor, did, body)})
        did = sid(r"/api/drivers/(\d+)/binding")
        if did is not None and method == "POST":
            return self._json(200, {"ok": True, **services.change_driver_binding(actor, did, body)})
        did = sid(r"/api/drivers/(\d+)/history")
        if did is not None and method == "GET":
            return self._json(200, {"ok": True, **services.resource_history(actor, "driver", did, query)})
        vid = sid(r"/api/vehicles/(\d+)/history")
        if vid is not None and method == "GET":
            return self._json(200, {"ok": True, **services.resource_history(actor, "vehicle", vid, query)})

        # ---- orders / shipments / dispatch / tracking
        if path == "/api/orders":
            if method == "GET":
                return self._json(200, {"ok": True, **services.list_orders(actor, query)})
            if method == "POST":
                return self._json(200, {"ok": True, **services.create_order(actor, body)})
        if path == "/api/shipments" and method == "GET":
            return self._json(200, {"ok": True, **services.list_shipments(actor, query)})
        oid = sid(r"/api/orders/(\d+)")
        if oid is not None:
            if method == "GET":
                return self._json(200, {"ok": True, **services.get_order(actor, oid)})
            if method == "PUT":
                return self._json(200, {"ok": True, **services.update_order(actor, oid, body)})
        oid = sid(r"/api/orders/(\d+)/split")
        if oid is not None and method == "POST":
            return self._json(200, {"ok": True, **services.split_order(actor, oid, body)})
        oid = sid(r"/api/orders/(\d+)/cancel")
        if oid is not None and method == "POST":
            return self._json(200, {"ok": True, **services.cancel_order(actor, oid, body)})
        sidv = sid(r"/api/shipments/(\d+)/assign")
        if sidv is not None and method == "POST":
            return self._json(200, {"ok": True, **services.assign_shipment(actor, sidv, body)})
        sidv = sid(r"/api/shipments/(\d+)/reassign")
        if sidv is not None and method == "POST":
            return self._json(200, {"ok": True, **services.reassign_shipment(actor, sidv, body)})
        sidv = sid(r"/api/shipments/(\d+)/cancel")
        if sidv is not None and method == "POST":
            return self._json(200, {"ok": True, **services.cancel_shipment(actor, sidv, body)})
        sidv = sid(r"/api/shipments/(\d+)/tracking")
        if sidv is not None and method == "POST":
            return self._json(200, {"ok": True, **services.add_tracking(actor, sidv, body)})
        sidv = sid(r"/api/shipments/(\d+)/candidates")
        if sidv is not None and method == "GET":
            return self._json(200, {"ok": True, **services.recommend_candidates(actor, sidv)})
        aid = sid(r"/api/assignments/(\d+)/respond")
        if aid is not None and method == "POST":
            return self._json(200, {"ok": True, **services.respond_assignment(actor, aid, body)})
        raise services.ApiError(404, "NOT_FOUND", "请求的接口不存在")

    def _static(self, path: str):
        if path in ("/favicon.ico",):
            return self._send(204, b"", "image/x-icon")
        if path == "/":
            rel = "index.html"
        elif path.startswith("/static/"):
            rel = path[len("/static/"):]
        else:
            raise services.ApiError(404, "NOT_FOUND", "页面不存在")
        if ".." in rel or rel.startswith("/") or "\\" in rel:
            raise services.ApiError(404, "NOT_FOUND", "页面不存在")
        p = (STATIC_DIR / rel).resolve()
        if p.parent != STATIC_DIR.resolve() and STATIC_DIR.resolve() not in p.parents:
            raise services.ApiError(404, "NOT_FOUND", "页面不存在")
        if not p.is_file():
            raise services.ApiError(404, "NOT_FOUND", "页面不存在")
        ctype = mimetypes.guess_type(str(p))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        extra = {"Cache-Control": "no-cache"}
        if rel == "index.html":
            extra["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data:; font-src 'self' data:; connect-src 'self'; "
                "object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'"
            )
        return self._send(200, p.read_bytes(), ctype, extra)


def _automatic_backup_loop(server: AppServer) -> None:
    last_check = 0.0
    while not server.stop_event.is_set():
        now = time.time()
        if now - last_check >= 60:
            last_check = now
            try:
                with db.read_conn() as conn:
                    settings = {r["key"]: r["value"] for r in conn.execute("SELECT key,value FROM settings")}
                interval = max(1, int(settings.get("backup_interval_hours", "24"))) * 3600
                backups = [b for b in db.list_backup_files() if b["reason"] in ("startup", "scheduled")]
                latest = max((db.parse_utc(b["created_at"]).timestamp() for b in backups), default=0)
                if now - latest >= interval:
                    path = db.backup_database("scheduled")
                    with db.write_tx() as conn:
                        services._audit(conn, None, "backup.auto", "backup", path.name, path.name,
                                        f"定时自动备份（间隔 {settings.get('backup_interval_hours', '24')} 小时）",
                                        actor_name="系统定时任务")
                    log.info("scheduled backup created: %s", path.name)
            except Exception:
                log.error("automatic backup failed\n%s", traceback.format_exc())
        server.stop_event.wait(5)


def create_server(host: str = "127.0.0.1", port: int = 8765, auto_backup: bool = True) -> AppServer:
    db.init_schema()
    auto_enabled = auto_backup and os.environ.get("LOGISTICS_DISABLE_AUTO_BACKUP", "") != "1"
    try:
        srv = AppServer((host, port), Handler, auto_backup=auto_enabled)
    except OSError as exc:
        raise RuntimeError(f"无法监听 {host}:{port}：{exc}") from exc
    if auto_enabled:
        srv.backup_thread = threading.Thread(target=_automatic_backup_loop, args=(srv,),
                                             name="logistics-auto-backup", daemon=True)
        srv.backup_thread.start()
    return srv


def _startup_backup() -> None:
    try:
        with db.read_conn() as conn:
            has_users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] > 0
        if has_users:
            path = db.backup_database("startup")
            log.info("startup backup created: %s", path.name)
    except Exception:
        log.error("startup backup failed\n%s", traceback.format_exc())


def _lan_addresses() -> list[str]:
    addresses: set[str] = set()
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127."):
                addresses.add(ip)
    except OSError:
        pass
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.settimeout(0.2)
        probe.connect(("10.255.255.255", 1))
        ip = probe.getsockname()[0]
        if ip and not ip.startswith("127."):
            addresses.add(ip)
    except OSError:
        pass
    finally:
        try:
            probe.close()
        except Exception:
            pass
    return sorted(addresses)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="物流调度管理系统服务端")
    parser.add_argument("--host", default=os.environ.get("LOGISTICS_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("LOGISTICS_PORT", "8765")))
    parser.add_argument("--data-dir", default=os.environ.get("LOGISTICS_DATA_DIR", ""))
    parser.add_argument("--no-auto-backup", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    if args.data_dir:
        os.environ["LOGISTICS_DATA_DIR"] = args.data_dir
        # database was imported with the environment resolved at import time
        if Path(db.DATA_DIR) != Path(args.data_dir).resolve():
            db.DATA_DIR = Path(args.data_dir).resolve()
            db.DB_PATH = db.DATA_DIR / "logistics.db"
            db.BACKUP_DIR = db.DATA_DIR / "backups"
    logging.basicConfig(level=logging.WARNING if args.quiet else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    srv = create_server(args.host, args.port, auto_backup=not args.no_auto_backup)
    if not args.no_auto_backup:
        _startup_backup()
    scheme = "http"
    local_url = f"{scheme}://127.0.0.1:{args.port}"
    print(f"[logistics] data: {db.DATA_DIR}")
    print(f"[logistics] local: {local_url}", flush=True)
    if args.host in ("0.0.0.0", "::"):
        for ip in _lan_addresses():
            print(f"[logistics] LAN: http://{ip}:{args.port}", flush=True)
    try:
        srv.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        pass
    finally:
        srv.stop_event.set()
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
