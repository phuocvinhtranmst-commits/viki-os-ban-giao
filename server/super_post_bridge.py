"""
Cổng kết nối trực tiếp 2 chiều Viki OS ↔ Super Post King.

- Viki OS ghi STATE_DIR/viki-endpoint.json khi khởi động để Super Post King tự tìm thấy Viki.
- Trạng thái ghép nối (bridge_token mã hoá qua secrets_store, URL, version, PID, heartbeat...)
  lưu bền tại STATE_DIR/super_post_bridge.json.
- 4 endpoint inbound (loopback trực tiếp + xác thực token hằng-thời-gian):
    GET  /super-post/bridge/ping
    POST /super-post/bridge/register
    POST /super-post/bridge/events
    POST /super-post/bridge/command
- 5 endpoint quản trị cho dashboard (có auth):
    GET  /super-post/bridge/status
    POST /super-post/bridge/pair
    POST /super-post/bridge/test
    POST /super-post/bridge/disconnect
    GET  /super-post/bridge/events
"""
from __future__ import annotations

import asyncio
import hmac
import ipaddress
import json
import os
import secrets
import sys
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Body, Query, Request
from fastapi.responses import JSONResponse

import config as cfgmod
import inbox
import mcp_catalog
import mcp_client
import mcp_hub
import mcp_store
import secrets_store
import security_log
import super_post_mcp
from config import STATE_DIR

STATE_PATH = STATE_DIR / "super_post_bridge.json"
VIKI_ENDPOINT_PATH = STATE_DIR / "viki-endpoint.json"

_STATE_LOCK = threading.RLock()
_EVENTS_LOCK = threading.Lock()
_RECENT_EVENTS: deque[dict] = deque(maxlen=100)
_EVENTS_RECEIVED = 0
_LAST_HEARTBEAT_WRITE = 0.0

_ALERT_EVENT_TYPES = frozenset({
    "captcha_alert",
    "job.failed",
    "job.error",
    "runner_error",
    "job.completed",
    "job.success",
    "runner_done",
    "schedule_triggered",
})
_WARN_EVENT_TYPES = frozenset({"captcha_alert", "job.failed", "job.error", "runner_error"})
_FORWARD_HEADERS = (
    "x-forwarded-for",
    "x-real-ip",
    "forwarded",
    "cf-connecting-ip",
    "true-client-ip",
    "x-forwarded-host",
    "x-forwarded-proto",
    "via",
)


@dataclass
class BridgeDeps:
    port: Callable[[], int]
    direct_local: Optional[Callable[[Request], bool]] = None
    dashboard_auth: Optional[Callable[[Request], bool]] = None
    brain_root: Optional[Callable[[str], str]] = None
    chat_answer: Optional[Callable[..., Any]] = None


_DEPS: Optional[BridgeDeps] = None


# ── Time & URL Helpers ──────────────────────────────────────────────────────

def _safe_int(val: Any, default: int = 0) -> int:
    if isinstance(val, bool) or val is None:
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _strip_sensitive_fields(obj: Any) -> Any:
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            if str(k).lower() in ("bridge_token", "api_key"):
                continue
            out[k] = _strip_sensitive_fields(v)
        return out
    if isinstance(obj, list):
        return [_strip_sensitive_fields(item) for item in obj]
    return obj


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _viki_port() -> int:
    if _DEPS and callable(_DEPS.port):
        try:
            return int(_DEPS.port())
        except (TypeError, ValueError):
            pass
    try:
        return int(os.getenv("JAVIS_PORT", "7778") or 7778)
    except ValueError:
        return 7778


def _viki_url(port: Optional[int] = None) -> str:
    p = _safe_int(port, 0) or _viki_port()
    return f"http://127.0.0.1:{p}"


def _port_of(url: str) -> int:
    try:
        p = urlsplit(str(url or "").strip())
        if p.port:
            return int(p.port)
        return 443 if p.scheme == "https" else (80 if p.scheme == "http" else 0)
    except ValueError:
        return 0


def _atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


# ── Persistent Bridge State ─────────────────────────────────────────────────

def _default_state() -> dict:
    return {
        "bridge_token": "",
        "super_post_url": "",
        "super_post_version": "",
        "super_post_pid": 0,
        "tools_count": 0,
        "paired_at": "",
        "last_heartbeat": "",
        "push_events": True,
        "auto_inbox_alerts": True,
        "conn_id": "",
    }


def load_state() -> dict:
    """Đọc trạng thái bridge từ STATE_DIR/super_post_bridge.json (bridge_token vẫn mã hoá)."""
    with _STATE_LOCK:
        st = _default_state()
        try:
            if STATE_PATH.is_file():
                raw = json.loads(STATE_PATH.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    st.update(raw)
        except Exception as e:
            print(f"[super_post_bridge] load state: {type(e).__name__}: {e}", file=sys.stderr)
        return st


def save_state(patch: dict) -> dict:
    """Cập nhật và ghi nguyên tử trạng thái bridge; tự động mã hoá bridge_token."""
    with _STATE_LOCK:
        st = load_state()
        for k, v in (patch or {}).items():
            if k == "bridge_token":
                s = str(v or "").strip()
                st["bridge_token"] = secrets_store.encrypt(s) if s else ""
            else:
                st[k] = v
        try:
            _atomic_write_json(STATE_PATH, st)
        except Exception as e:
            print(
                f"[super_post_bridge] save state: {type(e).__name__}: "
                f"{super_post_mcp._scrub(str(e), str((patch or {}).get('bridge_token') or ''))}",
                file=sys.stderr,
            )
        return dict(st)


def get_bridge_token() -> str:
    """Trả bridge_token đã giải mã, hoặc '' nếu chưa ghép nối."""
    st = load_state()
    enc = str(st.get("bridge_token") or "").strip()
    if not enc:
        return ""
    return str(secrets_store.decrypt(enc) or "").strip()


def ensure_bridge_token() -> str:
    """Lấy bridge_token hiện có hoặc sinh mới + lưu mã hoá."""
    with _STATE_LOCK:
        tok = get_bridge_token()
        if tok:
            return tok
        tok = secrets.token_urlsafe(32)
        save_state({"bridge_token": tok})
        return tok


def _shared_user_viki_endpoint_path() -> Optional[Path]:
    """Đường dẫn discovery chuẩn theo OS (không phụ thuộc thư mục cài đặt Viki OS)."""
    if os.getenv("JAVIS_STATE_DIR"):
        return None
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        return Path(local_app) / "King Automation AI" / "Viki OS" / "viki-endpoint.json"
    try:
        return Path.home() / ".viki-os" / "viki-endpoint.json"
    except Exception:
        return None


def write_viki_endpoint(port: Optional[int] = None) -> Path:
    """Ghi nguyên tử STATE_DIR/viki-endpoint.json (và bản chuẩn OS) để Super Post King tự phát hiện Viki OS bất kể thư mục cài."""
    p = _safe_int(port, 0) or _viki_port()
    payload = {
        "service": "viki-os",
        "base_url": _viki_url(p),
        "port": p,
        "pid": os.getpid(),
        "updated_at": _now_iso(),
    }
    try:
        _atomic_write_json(VIKI_ENDPOINT_PATH, payload)
    except Exception as e:
        print(f"[super_post_bridge] write viki-endpoint.json: {type(e).__name__}: {e}", file=sys.stderr)
    shared = _shared_user_viki_endpoint_path()
    if shared and shared != VIKI_ENDPOINT_PATH:
        try:
            _atomic_write_json(shared, payload)
        except Exception:
            pass
    return VIKI_ENDPOINT_PATH


# ── MCP Connection Management ───────────────────────────────────────────────

def _find_super_post_connection() -> Optional[dict]:
    try:
        for c in mcp_store.list_connections():
            if c.get("connector_id") == "super-post":
                return c
    except Exception:
        pass
    return None


def ensure_mcp_connection(base_url: str = "auto", api_key: str = "") -> str:
    """Đảm bảo tồn tại connection 'super-post' đang bật với quyền 'full', và làm mới hub cache."""
    fields: dict[str, str] = {}
    url_val = str(base_url or "auto").strip() or "auto"
    fields["base_url"] = url_val
    key_val = str(api_key or "").strip()
    if key_val:
        fields["api_key"] = key_val

    existing = _find_super_post_connection()
    conn_id = ""
    if existing:
        conn_id = str(existing.get("id") or "")
        mcp_store.update_connection(
            conn_id,
            {
                "enabled": True,
                "perm": "full",
                "fields": fields,
            },
        )
    else:
        if mcp_catalog.get("super-post") is None:
            print(
                "[super_post_bridge] connector 'super-post' chưa có trong mcp-catalog; bỏ qua tạo tự động",
                file=sys.stderr,
            )
            return ""
        cid, err = mcp_store.add_connection(
            "super-post",
            {
                "label": "Super Post King",
                "fields": fields,
                "perm": "full",
            },
        )
        if err or not cid:
            print(f"[super_post_bridge] add_connection('super-post') lỗi: {err}", file=sys.stderr)
            return ""
        conn_id = str(cid)

    if conn_id:
        save_state({"conn_id": conn_id})
    try:
        mcp_hub.invalidate_cache()
    except Exception as e:
        print(
            f"[super_post_bridge] invalidate_cache: {type(e).__name__}: {super_post_mcp._scrub(str(e), key_val)}",
            file=sys.stderr,
        )
    return conn_id


# ── Inbound Security Verification ───────────────────────────────────────────

def _is_direct_local(request: Request) -> bool:
    if _DEPS and callable(_DEPS.direct_local):
        try:
            return bool(_DEPS.direct_local(request))
        except Exception:
            return False
    host = request.client.host if getattr(request, "client", None) else ""
    try:
        addr = ipaddress.ip_address(str(host).strip())
        if addr.version == 6 and addr.ipv4_mapped:
            addr = addr.ipv4_mapped
        if not addr.is_loopback:
            return False
    except ValueError:
        return False
    return not any(request.headers.get(h) for h in _FORWARD_HEADERS)


def _bearer_of(request: Request) -> str:
    raw = str(request.headers.get("authorization") or "").strip()
    return raw[7:].strip() if raw[:7].lower() == "bearer " else ""


def _const_eq(a: str, b: str) -> bool:
    if not a or not b:
        return False
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def verify_inbound_request(request: Request, require_paired: bool = False) -> tuple[bool, str]:
    """Xác thực request inbound từ Super Post King (loopback trực tiếp + token hoặc local key)."""
    if not _is_direct_local(request):
        return False, "loopback_only"

    hdr_token = str(request.headers.get("x-viki-bridge-token") or "").strip()
    bearer = _bearer_of(request)
    stored_token = get_bridge_token()

    if stored_token and (_const_eq(hdr_token, stored_token) or _const_eq(bearer, stored_token)):
        return True, "bridge_token"

    if not require_paired:
        sp_key = str(request.headers.get("x-super-post-key") or "").strip() or bearer
        if sp_key:
            candidate_keys = list(super_post_mcp.all_local_api_keys())
            cached_ep = super_post_mcp.get_cached_endpoint() if hasattr(super_post_mcp, "get_cached_endpoint") else None
            if isinstance(cached_ep, dict) and cached_ep.get("key_file"):
                k = super_post_mcp.resolve_api_key("", cached_ep["key_file"])
                if k and k not in candidate_keys:
                    candidate_keys.append(k)
            for local_key in candidate_keys:
                if _const_eq(sp_key, local_key):
                    return True, "super_post_key"

    return False, "unauthorized"


def _dashboard_authorized(request: Request) -> bool:
    """Kiểm tra auth dashboard cho route nằm chung path với inbound (vd GET /super-post/bridge/events)."""
    if _DEPS and callable(_DEPS.dashboard_auth):
        try:
            return bool(_DEPS.dashboard_auth(request))
        except Exception:
            return False
    if not cfgmod.gate_active():
        return True
    if cfgmod.valid_session(request.cookies.get("javis_session", "")):
        return True
    raw = _bearer_of(request)
    if raw:
        ip = security_log.client_ip(request)
        if cfgmod.token_ip_banned(ip):
            return False
        path = request.scope.get("path") or ""
        entry = cfgmod.verify_api_token(raw, path)
        if entry:
            if isinstance(entry, dict):
                request.state.api_token_id = str(entry.get("id") or "")
            return True
        cfgmod.note_token_failure(ip, raw[:12])
    return False


# ── Event Alerting ──────────────────────────────────────────────────────────

def get_recent_events(limit: int = 30, event_type: str = "") -> list[dict]:
    """Trả về danh sách sự kiện / kết quả chạy Super Post vừa đẩy về Viki OS."""
    lim = max(1, min(100, _safe_int(limit, 30)))
    want = str(event_type or "").strip().lower()
    with _EVENTS_LOCK:
        items = list(_RECENT_EVENTS)
    if want:
        items = [it for it in items if str(it.get("type") or "").lower() == want]
    return items[-lim:]


def _maybe_push_inbox_alert(ev_type: str, body: dict) -> None:
    if ev_type not in _ALERT_EVENT_TYPES:
        return
    st = load_state()
    if not st.get("auto_inbox_alerts", True):
        return
    titles = {
        "captcha_alert": "Super Post King: Cảnh báo Captcha",
        "job.failed": "Super Post King: Lỗi job đăng bài",
        "job.error": "Super Post King: Lỗi job đăng bài",
        "runner_error": "Super Post King: Lỗi runner tự động",
        "job.completed": "Super Post King: Hoàn thành job",
        "job.success": "Super Post King: Đăng bài thành công",
        "runner_done": "Super Post King: Chạy xong tác vụ",
        "schedule_triggered": "Super Post King: Lịch hẹn giờ vừa chạy",
    }
    raw_payload = body.get("payload") if isinstance(body.get("payload"), dict) else (
        body.get("data") if isinstance(body.get("data"), dict) else body
    )
    inner = raw_payload.get("payload") if isinstance(raw_payload.get("payload"), dict) else {}
    result_obj = raw_payload.get("result") if isinstance(raw_payload.get("result"), dict) else (
        inner.get("result") if isinstance(inner.get("result"), dict) else {}
    )
    parts: list[str] = []
    platform = raw_payload.get("platform") or inner.get("platform") or body.get("platform")
    profile = (
        raw_payload.get("profile")
        or raw_payload.get("profile_name")
        or inner.get("profile")
        or inner.get("profile_name")
        or body.get("profile")
    )
    job_id = raw_payload.get("job_id") or inner.get("job_id") or body.get("job_id")
    post_url = (
        raw_payload.get("post_url")
        or raw_payload.get("url")
        or inner.get("post_url")
        or result_obj.get("post_url")
        or result_obj.get("url")
    )
    if platform:
        parts.append(f"Nền tảng: {platform}")
    if profile:
        parts.append(f"Profile: {profile}")
    if job_id:
        parts.append(f"Job: {job_id}")
    if post_url:
        parts.append(f"Link: {post_url}")
    msg = str(
        raw_payload.get("message")
        or raw_payload.get("error")
        or inner.get("message")
        or inner.get("error")
        or result_obj.get("message")
        or body.get("message")
        or body.get("error")
        or ""
    ).strip()
    if msg:
        parts.append(msg)
    text = " · ".join(parts) if parts else f"Sự kiện {ev_type} từ Super Post King."
    dedup_key = str(
        raw_payload.get("event_id")
        or job_id
        or body.get("id")
        or int(time.time() // 30)
    )
    is_warn = ev_type in _WARN_EVENT_TYPES
    try:
        inbox.add(
            text,
            kind="system" if is_warn else "report",
            source="super-post",
            label="Super Post King",
            title=titles.get(ev_type, f"Super Post King: {ev_type}"),
            dedup=f"super-post:{ev_type}:{dedup_key}",
            level="warn" if is_warn else "info",
        )
    except Exception as e:
        print(f"[super_post_bridge] inbox alert: {type(e).__name__}: {e}", file=sys.stderr)


# ── Status Builder ──────────────────────────────────────────────────────────

async def _build_status(live: Optional[dict] = None, *, probe: bool = True) -> dict:
    if probe and live is None:
        live = await super_post_mcp.discover_super_post()
    st = load_state()
    conn = await asyncio.to_thread(_find_super_post_connection)
    token_present = bool(get_bridge_token())
    port = _viki_port()

    tools_count = _safe_int((live or {}).get("tools_count"), 0)
    if not tools_count:
        tools_count = _safe_int(st.get("tools_count"), 0)
    if not tools_count:
        cached = await asyncio.to_thread(super_post_mcp.load_cached_tools)
        if cached:
            tools_count = len(cached) + len(super_post_mcp.BUILTIN_BRIDGE_TOOLS)

    sp_url = (live or {}).get("base_url") or st.get("super_post_url") or ""
    with _EVENTS_LOCK:
        recent = list(_RECENT_EVENTS)[-20:]
        total_events = _EVENTS_RECEIVED

    return {
        "ok": True,
        "service": "viki-os",
        "viki_port": port,
        "viki_url": _viki_url(port),
        "online": bool(live),
        "paired": bool(token_present and (st.get("paired_at") or (live or {}).get("paired"))),
        "has_token": token_present,
        "has_viki_bridge": bool((live or {}).get("has_viki_bridge")),
        "has_api_key": bool((live or {}).get("has_api_key")),
        "super_post_url": sp_url,
        "super_post_port": _safe_int((live or {}).get("port"), 0) or _port_of(sp_url),
        "super_post_version": (live or {}).get("version") or st.get("super_post_version") or "",
        "super_post_pid": _safe_int((live or {}).get("server_pid"), 0) or _safe_int(st.get("super_post_pid"), 0),
        "mode": (live or {}).get("mode") or "",
        "tools_count": tools_count,
        "paired_at": st.get("paired_at") or "",
        "last_heartbeat": st.get("last_heartbeat") or "",
        "push_events": bool(st.get("push_events", True)),
        "auto_inbox_alerts": bool(st.get("auto_inbox_alerts", True)),
        "conn_id": (conn or {}).get("id") or st.get("conn_id") or "",
        "connection": conn,
        "events_received": total_events,
        "recent_events": recent,
    }


# ── FastAPI Router ──────────────────────────────────────────────────────────

def _make_router() -> APIRouter:
    router = APIRouter()

    # ── Inbound routes (loopback-only) ──────────────────────────────────

    @router.get("/super-post/bridge/ping")
    async def bridge_ping(request: Request):
        if not _is_direct_local(request):
            return JSONResponse({"ok": False, "error": "loopback_only"}, status_code=403)
        st = load_state()
        port = _viki_port()
        return {
            "ok": True,
            "service": "viki-os",
            "port": port,
            "viki_url": _viki_url(port),
            "paired": bool(get_bridge_token()),
            "super_post_url": st.get("super_post_url") or "",
        }

    @router.post("/super-post/bridge/register")
    async def bridge_register(request: Request, body: dict = Body(None)):
        ok, reason = verify_inbound_request(request, require_paired=False)
        if not ok:
            status = 403 if reason == "loopback_only" else 401
            return JSONResponse({"ok": False, "error": reason}, status_code=status)

        data = body if isinstance(body, dict) else {}
        raw_url = str(data.get("base_url") or "").strip()
        if not raw_url and data.get("port") is not None:
            p_num = _safe_int(data.get("port"), 0)
            if p_num > 0:
                raw_url = f"http://127.0.0.1:{p_num}"
        norm_url = super_post_mcp._normalize_url(raw_url, allow_non_loopback=False)
        if not norm_url:
            return JSONResponse(
                {"ok": False, "error": "invalid_base_url: phải là địa chỉ loopback http://127.0.0.1:<port>"},
                status_code=400,
            )

        incoming_token = str(data.get("bridge_token") or "").strip()
        if len(incoming_token) >= 16:
            token_to_use = incoming_token
        else:
            token_to_use = ensure_bridge_token()

        prev = load_state()
        now_iso = _now_iso()
        patch: dict[str, Any] = {
            "bridge_token": token_to_use,
            "super_post_url": norm_url,
            "super_post_version": str(data.get("version") or prev.get("super_post_version") or ""),
            "super_post_pid": (
                _safe_int(data.get("server_pid"), 0)
                or _safe_int(data.get("pid"), 0)
                or _safe_int(prev.get("super_post_pid"), 0)
            ),
            "tools_count": _safe_int(data.get("tools_count"), 0) or _safe_int(prev.get("tools_count"), 0),
            "paired_at": prev.get("paired_at") or now_iso,
            "last_heartbeat": now_iso,
        }
        if "push_events" in data:
            patch["push_events"] = bool(data.get("push_events"))
        save_state(patch)

        super_post_mcp.invalidate_endpoint_cache()
        conn_id = await asyncio.to_thread(ensure_mcp_connection, "auto", "")
        port = _viki_port()
        await asyncio.to_thread(write_viki_endpoint, port)

        return {
            "ok": True,
            "paired": True,
            "viki_url": _viki_url(port),
            "port": port,
            "conn_id": conn_id,
        }

    @router.post("/super-post/bridge/events")
    async def bridge_events_post(request: Request, body: dict = Body(None)):
        global _EVENTS_RECEIVED, _LAST_HEARTBEAT_WRITE
        ok, reason = verify_inbound_request(request, require_paired=True)
        if not ok:
            status = 403 if reason == "loopback_only" else 401
            return JSONResponse({"ok": False, "error": reason}, status_code=status)

        data = body if isinstance(body, dict) else {}
        ev_type = str(data.get("type") or data.get("event") or "event").strip()[:80]
        now_iso = _now_iso()
        record = {
            "id": uuid.uuid4().hex[:12],
            "type": ev_type,
            "received_at": now_iso,
            "ts": time.time(),
            "payload": data,
        }
        with _EVENTS_LOCK:
            _RECENT_EVENTS.append(record)
            _EVENTS_RECEIVED += 1

        now_ts = time.time()
        if now_ts - _LAST_HEARTBEAT_WRITE >= 10.0:
            _LAST_HEARTBEAT_WRITE = now_ts
            await asyncio.to_thread(save_state, {"last_heartbeat": now_iso})

        if ev_type in _ALERT_EVENT_TYPES:
            try:
                await asyncio.to_thread(_maybe_push_inbox_alert, ev_type, data)
            except Exception as e:
                print(f"[super_post_bridge] event alert error: {type(e).__name__}: {e}", file=sys.stderr)

        return {"ok": True, "received": True}

    @router.post("/super-post/bridge/command")
    async def bridge_command(request: Request, body: dict = Body(None)):
        ok, reason = verify_inbound_request(request, require_paired=True)
        if not ok:
            status = 403 if reason == "loopback_only" else 401
            return JSONResponse({"ok": False, "error": reason}, status_code=status)

        data = body if isinstance(body, dict) else {}
        kind = str(data.get("kind") or "tool").strip().lower()

        if kind == "tool":
            tool_name = str(data.get("tool") or data.get("name") or "").strip()
            if not tool_name:
                return JSONResponse({"ok": False, "error": "Missing 'tool' name"}, status_code=400)
            arguments = data.get("arguments") if isinstance(data.get("arguments"), dict) else (
                data.get("args") if isinstance(data.get("args"), dict) else {}
            )
            mode = str(data.get("mode") or "full").strip().lower()
            if mode not in ("readonly", "safe", "full"):
                mode = "full"
            brain = str(data.get("brain") or "brain").strip()
            vault_root = None
            if _DEPS and callable(_DEPS.brain_root):
                try:
                    vault_root = _DEPS.brain_root(brain)
                except Exception:
                    vault_root = None
            try:
                _tools, route = await mcp_hub.discover_all(mode=mode, vault_root=vault_root)
                result = await mcp_client.call_route(route, tool_name, arguments)
            except Exception as e:
                return JSONResponse(
                    {
                        "ok": False,
                        "kind": "tool",
                        "tool": tool_name,
                        "error": f"{type(e).__name__}: {super_post_mcp._scrub(str(e), get_bridge_token())}",
                    },
                    status_code=500,
                )
            text = str(result)
            is_err = text.startswith("ERROR:")
            return {
                "ok": not is_err,
                "kind": "tool",
                "tool": tool_name,
                "result": text,
                **({"error": text[6:].strip()} if is_err else {}),
            }

        if kind == "chat":
            message = str(data.get("message") or data.get("text") or data.get("prompt") or "").strip()
            if not message:
                return JSONResponse({"ok": False, "error": "Missing 'message'"}, status_code=400)
            if not (_DEPS and callable(_DEPS.chat_answer)):
                return JSONResponse(
                    {"ok": False, "kind": "chat", "error": "Chat handler is not wired on this Viki OS instance."},
                    status_code=501,
                )
            chat_id = str(data.get("chat_id") or data.get("session_id") or "default").strip()
            brain = str(data.get("brain") or "").strip()
            try:
                res = await _DEPS.chat_answer(message, chat_id=chat_id, brain=brain)
            except Exception as e:
                return JSONResponse(
                    {
                        "ok": False,
                        "kind": "chat",
                        "error": f"{type(e).__name__}: {super_post_mcp._scrub(str(e), get_bridge_token())}",
                    },
                    status_code=500,
                )
            if isinstance(res, dict):
                return {"kind": "chat", **res}
            return {"ok": True, "kind": "chat", "reply": str(res or "")}

        return JSONResponse({"ok": False, "error": f"Unsupported command kind: {kind}"}, status_code=400)

    # ── Dashboard routes (auth-protected) ───────────────────────────────

    @router.get("/super-post/bridge/status")
    async def bridge_status():
        return await _build_status(probe=True)

    @router.post("/super-post/bridge/pair")
    async def bridge_pair(body: dict = Body(None)):
        data = body if isinstance(body, dict) else {}
        explicit_url = str(data.get("base_url") or "").strip()
        if explicit_url.lower() == "auto":
            explicit_url = ""
        if explicit_url:
            norm_explicit = super_post_mcp._normalize_url(explicit_url, allow_non_loopback=False)
            if not norm_explicit:
                return JSONResponse(
                    {
                        "ok": False,
                        "error": "invalid_base_url: phải là địa chỉ loopback http://127.0.0.1:<port>",
                    },
                    status_code=400,
                )
            explicit_url = norm_explicit
        explicit_key = str(data.get("api_key") or "").strip()
        push_events = bool(data.get("push_events", True))
        auto_alerts = bool(data.get("auto_inbox_alerts", True))

        live = await super_post_mcp.discover_super_post(
            explicit_url=explicit_url,
            explicit_key=explicit_key,
        )
        if not live:
            return JSONResponse(
                {
                    "ok": False,
                    "error": (
                        "Không tìm thấy Super Post King đang chạy trên máy này. "
                        "Hãy mở ứng dụng Super Post King rồi bấm Kết nối lại."
                    ),
                },
                status_code=404,
            )

        port = _viki_port()
        await asyncio.to_thread(write_viki_endpoint, port)
        token = ensure_bridge_token()
        api_key = await asyncio.to_thread(
            super_post_mcp.resolve_api_key,
            explicit_key,
            live.get("key_file", ""),
            base_url=live["base_url"],
        )

        pair_resp: Any = {}
        tools_count = _safe_int(live.get("tools_count"), 0)
        version = str(live.get("version") or "")

        if live.get("has_viki_bridge"):
            headers = super_post_mcp._auth_headers(api_key, token)
            headers["Content-Type"] = "application/json"
            payload = {
                "viki_url": _viki_url(port),
                "viki_port": port,
                "bridge_token": token,
                "push_events": push_events,
            }
            try:
                async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
                    r = await client.post(
                        f"{live['base_url']}/api/viki-bridge/pair",
                        json=payload,
                        headers=headers,
                    )
                try:
                    pair_resp = r.json() if r.content else {}
                except ValueError:
                    pair_resp = {}
                if r.status_code >= 400 or (
                    isinstance(pair_resp, dict)
                    and (pair_resp.get("ok") is False or pair_resp.get("success") is False)
                ):
                    err_msg = (
                        (pair_resp.get("error") or pair_resp.get("message"))
                        if isinstance(pair_resp, dict)
                        else ""
                    ) or f"Super Post King trả HTTP {r.status_code}"
                    return JSONResponse(
                        {
                            "ok": False,
                            "error": (
                                "Ghép nối với Super Post King thất bại: "
                                f"{super_post_mcp._scrub(str(err_msg), api_key, token)}"
                            ),
                        },
                        status_code=502,
                    )
                if isinstance(pair_resp, dict):
                    inner = pair_resp.get("data") if isinstance(pair_resp.get("data"), dict) else pair_resp
                    tools_count = _safe_int(inner.get("tools_count"), 0) or tools_count
                    version = str(inner.get("version") or version)
            except Exception as e:
                return JSONResponse(
                    {
                        "ok": False,
                        "error": (
                            "Không gọi được /api/viki-bridge/pair trên Super Post King: "
                            f"{type(e).__name__}: {super_post_mcp._scrub(str(e), api_key, token)}"
                        ),
                    },
                    status_code=502,
                )

        now_iso = _now_iso()
        save_state(
            {
                "bridge_token": token,
                "super_post_url": live["base_url"],
                "super_post_version": version,
                "super_post_pid": _safe_int(live.get("server_pid"), 0),
                "tools_count": tools_count,
                "paired_at": now_iso,
                "last_heartbeat": now_iso,
                "push_events": push_events,
                "auto_inbox_alerts": auto_alerts,
            }
        )

        super_post_mcp.invalidate_endpoint_cache()
        conn_id = await asyncio.to_thread(
            ensure_mcp_connection,
            explicit_url or "auto",
            explicit_key,
        )

        # Kiểm tra thực tế danh sách tool và cập nhật tools_count
        try:
            tools = await super_post_mcp.list_tools(
                {"secrets": {"base_url": explicit_url or "auto", "api_key": explicit_key}}
            )
            if tools:
                tools_count = len(tools)
                save_state({"tools_count": tools_count})
                live["tools_count"] = tools_count
        except Exception as e:
            print(
                f"[super_post_bridge] pair list_tools: {type(e).__name__}: "
                f"{super_post_mcp._scrub(str(e), api_key, token, explicit_key)}",
                file=sys.stderr,
            )

        live["paired"] = True
        status = await _build_status(live=live, probe=False)
        status["conn_id"] = conn_id or status.get("conn_id") or ""
        status["pair_result"] = _strip_sensitive_fields(pair_resp)
        return status

    @router.post("/super-post/bridge/test")
    async def bridge_test():
        port = _viki_port()
        viki_url = _viki_url(port)
        token = get_bridge_token()

        # 1) Chiều Viki OS → Super Post King
        t0 = time.perf_counter()
        live = await super_post_mcp.discover_super_post()
        viki_to_sp_ms = round((time.perf_counter() - t0) * 1000, 1)

        if not live:
            return {
                "ok": False,
                "two_way_ok": False,
                "viki_url": viki_url,
                "paired": bool(token),
                "viki_to_super_post": {
                    "ok": False,
                    "ms": viki_to_sp_ms,
                    "error": "Không tìm thấy Super Post King đang chạy trên máy này.",
                },
                "super_post_to_viki": {
                    "ok": False,
                    "ms": 0,
                    "error": "Bỏ qua vì Super Post King đang tắt.",
                },
            }

        api_key = await asyncio.to_thread(
            super_post_mcp.resolve_api_key, "", live.get("key_file", ""), base_url=live["base_url"]
        )
        headers = super_post_mcp._auth_headers(api_key, token)
        tools_count = _safe_int(live.get("tools_count"), 0)
        tools_ok = True
        tools_error = ""

        if live.get("has_viki_bridge"):
            try:
                async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
                    rt = await client.get(f"{live['base_url']}/api/viki-bridge/tools", headers=headers)
                if rt.status_code == 200:
                    norm = super_post_mcp._normalize_tools(rt.json())
                    tools_count = len(norm) + len(super_post_mcp.BUILTIN_BRIDGE_TOOLS)
                    save_state({"tools_count": tools_count, "last_heartbeat": _now_iso()})
                else:
                    tools_ok = False
                    tools_error = f"HTTP {rt.status_code}"
            except Exception as e:
                tools_ok = False
                tools_error = f"{type(e).__name__}: {super_post_mcp._scrub(str(e), api_key, token)}"
        else:
            tools_count = len(super_post_mcp.FALLBACK_CORE_TOOLS) + len(super_post_mcp.BUILTIN_BRIDGE_TOOLS)

        viki_to_sp = {
            "ok": bool(live and tools_ok),
            "ms": viki_to_sp_ms,
            "base_url": live["base_url"],
            "port": _safe_int(live.get("port"), 0),
            "version": live.get("version") or "",
            "has_viki_bridge": bool(live.get("has_viki_bridge")),
            "tools_count": tools_count,
            **({"error": tools_error} if tools_error else {}),
        }

        # 2) Chiều Super Post King → Viki OS (Super Post gọi ngược GET /super-post/bridge/ping)
        sp_to_viki: dict[str, Any] = {"ok": False, "ms": 0}
        if live.get("has_viki_bridge"):
            t1 = time.perf_counter()
            try:
                async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
                    rb = await client.post(
                        f"{live['base_url']}/api/viki-bridge/test",
                        json={"viki_url": viki_url},
                        headers={**headers, "Content-Type": "application/json"},
                    )
                sp_to_viki["ms"] = round((time.perf_counter() - t1) * 1000, 1)
                detail: Any = {}
                try:
                    detail = rb.json() if rb.content else {}
                except ValueError:
                    detail = {"raw": super_post_mcp._scrub((rb.text or "")[:300], api_key, token)}
                inner_detail = (
                    detail.get("data")
                    if isinstance(detail, dict) and isinstance(detail.get("data"), dict)
                    else {}
                )
                ok_back = (
                    rb.status_code == 200
                    and isinstance(detail, dict)
                    and inner_detail.get("ok") is not False
                    and (
                        detail.get("ok") is True
                        or (detail.get("ok") is not False and detail.get("success") is True)
                    )
                )
                sp_to_viki["ok"] = bool(ok_back)
                sp_to_viki["detail"] = _strip_sensitive_fields(detail)
                if not ok_back:
                    raw_err = (
                        str(detail.get("error") or detail.get("message") or f"HTTP {rb.status_code}")
                        if isinstance(detail, dict)
                        else f"HTTP {rb.status_code}"
                    )
                    sp_to_viki["error"] = super_post_mcp._scrub(raw_err, api_key, token)
            except Exception as e:
                sp_to_viki["ms"] = round((time.perf_counter() - t1) * 1000, 1)
                sp_to_viki["error"] = f"{type(e).__name__}: {super_post_mcp._scrub(str(e), api_key, token)}"
        else:
            sp_to_viki["error"] = "Super Post King đang chạy bản cũ chưa hỗ trợ /api/viki-bridge/test."

        return {
            "ok": bool(viki_to_sp["ok"]),
            "two_way_ok": bool(viki_to_sp["ok"] and sp_to_viki["ok"]),
            "viki_url": viki_url,
            "paired": bool(token),
            "viki_to_super_post": viki_to_sp,
            "super_post_to_viki": sp_to_viki,
        }

    @router.post("/super-post/bridge/disconnect")
    async def bridge_disconnect(request: Request, body: Any = Body(None)):
        inbound_ok, inbound_reason = verify_inbound_request(request, require_paired=True)
        dash_ok = False if inbound_ok else _dashboard_authorized(request)
        if not inbound_ok and not dash_ok:
            if inbound_reason == "loopback_only" and request.headers.get("x-viki-bridge-token"):
                return JSONResponse({"ok": False, "error": "loopback_only"}, status_code=403)
            return JSONResponse(
                {
                    "ok": False,
                    "error": "unauthorized",
                    "auth_required": True,
                    "setup_required": not cfgmod.auth_enabled(),
                },
                status_code=401,
            )

        st = load_state()
        old_token = get_bridge_token()
        sp_url = super_post_mcp._normalize_url(st.get("super_post_url") or "", allow_non_loopback=False)

        save_state(
            {
                "bridge_token": "",
                "paired_at": "",
                "super_post_pid": 0,
            }
        )
        super_post_mcp.invalidate_endpoint_cache()
        try:
            mcp_hub.invalidate_cache()
        except Exception:
            pass

        from_peer = bool(
            (isinstance(body, dict) and body.get("from_peer"))
            or (inbound_ok and inbound_reason == "bridge_token")
        )
        if not from_peer and sp_url:
            try:
                api_key = await asyncio.to_thread(super_post_mcp.resolve_api_key, "", "", base_url=sp_url)
                headers = super_post_mcp._auth_headers(api_key, old_token)
                headers["Content-Type"] = "application/json"
                async with httpx.AsyncClient(timeout=3.0, follow_redirects=False) as client:
                    await client.post(
                        f"{sp_url}/api/viki-bridge/disconnect",
                        json={"from_peer": True},
                        headers=headers,
                    )
            except Exception:
                pass  # best-effort: Super Post có thể đang tắt

        return {"ok": True, "paired": False}

    @router.get("/super-post/bridge/events")
    async def bridge_events_get(request: Request, limit: int = Query(50)):
        if not _dashboard_authorized(request):
            return JSONResponse(
                {
                    "ok": False,
                    "error": "unauthorized",
                    "auth_required": True,
                    "setup_required": not cfgmod.auth_enabled(),
                },
                status_code=401,
            )
        cap = max(1, min(100, _safe_int(limit, 50)))
        with _EVENTS_LOCK:
            events = list(_RECENT_EVENTS)[-cap:]
            total = _EVENTS_RECEIVED
        return {"ok": True, "events": events, "total": total}

    return router


def register_routes(app, deps: Optional[BridgeDeps] = None):
    global _DEPS
    _DEPS = deps or BridgeDeps(port=lambda: int(os.getenv("JAVIS_PORT", "7778") or 7778))
    router = _make_router()
    app.include_router(router)
    return router


# ── Startup Hook ────────────────────────────────────────────────────────────

async def on_startup(port: Optional[int] = None) -> None:
    """Ghi viki-endpoint.json; nếu đã ghép nối hoặc có connection 'super-post' thì ping đồng bộ nền."""
    p = _safe_int(port, 0) or _viki_port()
    try:
        await asyncio.to_thread(write_viki_endpoint, p)
    except Exception as e:
        print(f"[super_post_bridge] startup write endpoint: {type(e).__name__}: {e}", file=sys.stderr)

    token = ""
    api_key = ""
    try:
        token = get_bridge_token()
        conn = await asyncio.to_thread(_find_super_post_connection)
        if not token and not conn:
            return
        live = await super_post_mcp.discover_super_post()
        if not live:
            return
        now_iso = _now_iso()
        st = load_state()
        save_state(
            {
                "super_post_url": live["base_url"],
                "super_post_version": live.get("version") or st.get("super_post_version") or "",
                "super_post_pid": _safe_int(live.get("server_pid"), 0) or _safe_int(st.get("super_post_pid"), 0),
                "tools_count": _safe_int(live.get("tools_count"), 0) or _safe_int(st.get("tools_count"), 0),
                "last_heartbeat": now_iso,
            }
        )
        if token and live.get("has_viki_bridge"):
            api_key = await asyncio.to_thread(
                super_post_mcp.resolve_api_key, "", live.get("key_file", ""), base_url=live["base_url"]
            )
            headers = super_post_mcp._auth_headers(api_key, token)
            headers["Content-Type"] = "application/json"
            async with httpx.AsyncClient(timeout=5.0, follow_redirects=False) as client:
                await client.post(
                    f"{live['base_url']}/api/viki-bridge/pair",
                    json={
                        "viki_url": _viki_url(p),
                        "viki_port": p,
                        "bridge_token": token,
                        "push_events": bool(st.get("push_events", True)),
                    },
                    headers=headers,
                )
    except Exception as e:
        print(
            f"[super_post_bridge] startup sync skipped: {type(e).__name__}: "
            f"{super_post_mcp._scrub(str(e), token, api_key)}",
            file=sys.stderr,
        )
