"""
Cầu nối MCP nội bộ cho Super Post King (transport "internal", registry _INTERNAL["super_post"]).

Cho phép Viki OS tự động phát hiện Super Post King đang chạy cục bộ, nạp toàn bộ
~215+ tool động qua /api/viki-bridge/tools (hoặc fallback /api/agent/v1/* cho bản cũ),
và thực thi trực tiếp qua HTTP loopback không cần spawn tiến trình stdio trung gian.

spec["secrets"] (từ mcp_store.resolved):
    base_url  tuỳ chọn, "auto" hoặc rỗng = tự dò loopback; hoặc URL tường minh
    api_key   tuỳ chọn, rỗng = tự đọc agent-api-key.txt của Super Post King
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlencode, urlsplit

import httpx

from config import STATE_DIR

# ── Constants ───────────────────────────────────────────────────────────────

DEFAULT_PORTS = (3000, 3004, 3001, 3002, 3003, 3005)
PROBE_TIMEOUT = 1.5
TOOLS_TIMEOUT = 15.0
CALL_TIMEOUT = 120.0
ENDPOINT_CACHE_TTL = 15.0
MAX_OUT = 24_000

TOOLS_CACHE_PATH = STATE_DIR / "super_post_tools_cache.json"
_SIBLING_DEV_ROOT = Path(__file__).resolve().parent.parent.parent / "covergemauto"

_ENDPOINT_LOCK = threading.Lock()
_CACHED_ENDPOINT: dict[str, Any] = {"ts": 0.0, "key": "", "info": None}
_CACHE_IO_LOCK = threading.Lock()


# ── Helpers ─────────────────────────────────────────────────────────────────

def _clip(text: str, max_chars: int = MAX_OUT) -> str:
    text = str(text or "")
    if len(text) <= max_chars:
        return text
    head = int(max_chars * 0.65)
    tail = max_chars - head
    return (
        text[:head]
        + f"\n… [KẾT QUẢ BỊ CẮT - bỏ {len(text) - head - tail:,} ký tự giữa] …\n"
        + text[-tail:]
    )


def _scrub(text: str, *secrets: str) -> str:
    out = str(text or "")
    for sec in secrets:
        s = str(sec or "").strip()
        if len(s) >= 8 and s in out:
            out = out.replace(s, "[hidden]")
    return out


def _safe_int(val: Any, default: int = 0) -> int:
    if isinstance(val, bool) or val is None:
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _is_loopback_url(url: str) -> bool:
    val = str(url or "").strip()
    if not val:
        return False
    try:
        p = urlsplit(val)
    except ValueError:
        return False
    if p.scheme not in ("http", "https") or not p.hostname:
        return False
    return p.hostname.lower() in ("127.0.0.1", "localhost", "::1")


def _normalize_url(raw: str, *, allow_non_loopback: bool = False) -> str:
    """Chuẩn hoá URL gốc (scheme://host[:port]). Trả "" nếu không hợp lệ."""
    val = str(raw or "").strip().rstrip("/")
    if not val or val.lower() == "auto":
        return ""
    try:
        p = urlsplit(val)
    except ValueError:
        return ""
    if p.scheme not in ("http", "https") or not p.hostname:
        return ""
    if p.username or p.password:
        return ""
    host = p.hostname.lower()
    is_loopback = host in ("127.0.0.1", "localhost", "::1")
    if not allow_non_loopback:
        if p.scheme != "http" or not is_loopback or not p.port:
            return ""
    host_fmt = f"[{host}]" if ":" in host else host
    port_fmt = f":{p.port}" if p.port else ""
    base_path = (p.path or "").rstrip("/")
    if not allow_non_loopback and base_path:
        return ""
    return f"{p.scheme}://{host_fmt}{port_fmt}{base_path}"


def _port_from_url(url: str) -> int:
    try:
        p = urlsplit(url)
        if p.port:
            return int(p.port)
        return 443 if p.scheme == "https" else 80
    except ValueError:
        return 0


def _read_json_file(path: Path) -> Optional[dict]:
    try:
        if not path.is_file():
            return None
        raw = path.read_text(encoding="utf-8", errors="replace").strip()
        if not raw:
            return None
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _read_key_file(path_str: str, *, require_standard_name: bool = False) -> str:
    if not path_str:
        return ""
    try:
        p = Path(path_str)
        if require_standard_name and p.name.lower() != "agent-api-key.txt":
            return ""
        if not p.is_file():
            return ""
        val = p.read_text(encoding="utf-8", errors="replace").strip()
        if not val:
            return ""
        first_line = val.splitlines()[0].strip()
        # Chấp nhận hex 64 ký tự chuẩn của Super Post King hoặc token không có khoảng trắng >=16 ký tự
        if re.fullmatch(r"[A-Za-z0-9._-]{16,256}", first_line):
            return first_line
        return ""
    except OSError:
        return ""


def _endpoint_file_candidates() -> list[Path]:
    out: list[Path] = []
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        sp_dir = Path(local_app) / "King Automation AI" / "Super Post King"
        out.append(sp_dir / "viki-bridge-endpoint.json")
        out.append(sp_dir / "agent-api-endpoint.json")
    if _SIBLING_DEV_ROOT.is_dir():
        out.append(_SIBLING_DEV_ROOT / "viki-bridge-endpoint.json")
        out.append(_SIBLING_DEV_ROOT / "agent-api-endpoint.json")

    env_file = os.environ.get("SUPER_POST_ENDPOINT_FILE", "").strip()
    if env_file:
        out.append(Path(env_file))
    data_dir = os.environ.get("COVERGEMAUTO_DATA_DIR", "").strip()
    if data_dir:
        dd = Path(data_dir)
        out.append(dd / "viki-bridge-endpoint.json")
        out.append(dd / "agent-api-endpoint.json")

    seen: set[str] = set()
    uniq: list[Path] = []
    for p in out:
        try:
            k = str(p.resolve()).lower()
        except OSError:
            k = str(p).lower()
        if k not in seen:
            seen.add(k)
            uniq.append(p)
    return uniq


def _key_file_candidates(key_file: str = "") -> list[str]:
    out: list[str] = []
    if key_file:
        out.append(str(key_file).strip())
    env_key_file = os.environ.get("SUPER_POST_AGENT_KEY_FILE", "").strip()
    if env_key_file:
        out.append(env_key_file)
    data_dir = os.environ.get("COVERGEMAUTO_DATA_DIR", "").strip()
    if data_dir:
        out.append(str(Path(data_dir) / "src" / "database" / "agent-api-key.txt"))
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        out.append(
            str(
                Path(local_app)
                / "King Automation AI"
                / "Super Post King"
                / "src"
                / "database"
                / "agent-api-key.txt"
            )
        )
    if _SIBLING_DEV_ROOT.is_dir():
        out.append(str(_SIBLING_DEV_ROOT / "src" / "database" / "agent-api-key.txt"))

    seen: set[str] = set()
    uniq: list[str] = []
    for item in out:
        if not item:
            continue
        k = item.lower()
        if k not in seen:
            seen.add(k)
            uniq.append(item)
    return uniq


def resolve_api_key(explicit_key: str = "", key_file: str = "", *, base_url: str = "") -> str:
    """Tìm Agent API key của Super Post King theo thứ tự ưu tiên chuẩn."""
    direct = str(explicit_key or "").strip()
    if direct:
        return direct
    if base_url and not _is_loopback_url(base_url):
        return ""
    if key_file:
        k = _read_key_file(key_file, require_standard_name=True)
        if k:
            return k
    env_key = os.environ.get("SUPER_POST_AGENT_API_KEY", "").strip()
    if env_key:
        return env_key
    for cand in _key_file_candidates():
        k = _read_key_file(cand)
        if k:
            return k
    return ""


def all_local_api_keys() -> list[str]:
    """Tất cả Agent API key cục bộ hợp lệ trên máy (dùng xác thực /register từ Super Post)."""
    keys: list[str] = []
    env_key = os.environ.get("SUPER_POST_AGENT_API_KEY", "").strip()
    if env_key:
        keys.append(env_key)
    for cand in _key_file_candidates():
        k = _read_key_file(cand)
        if k and k not in keys:
            keys.append(k)
    return keys


def resolve_bridge_token() -> str:
    """Đọc bridge_token đã giải mã từ super_post_bridge."""
    try:
        import super_post_bridge
        return super_post_bridge.get_bridge_token()
    except Exception:
        return ""


def invalidate_endpoint_cache() -> None:
    with _ENDPOINT_LOCK:
        _CACHED_ENDPOINT.update({"ts": 0.0, "key": "", "info": None})


def get_cached_endpoint() -> Optional[dict]:
    with _ENDPOINT_LOCK:
        info = _CACHED_ENDPOINT.get("info")
        return dict(info) if isinstance(info, dict) else None


def _bridge_state_url() -> str:
    try:
        import super_post_bridge
        st = super_post_bridge.load_state()
        return _normalize_url(st.get("super_post_url", ""), allow_non_loopback=False)
    except Exception:
        return ""


def _candidate_urls(explicit_url: str = "") -> list[tuple[str, bool, int]]:
    """Trả danh sách (url, is_explicit, tier) đã khử trùng theo thứ tự ưu tiên."""
    out: list[tuple[str, bool, int]] = []
    seen: set[str] = set()

    def _add(raw: str, *, allow_remote: bool, is_explicit: bool, tier: int) -> None:
        u = _normalize_url(raw, allow_non_loopback=allow_remote)
        if not u:
            return
        k = u.lower()
        if k not in seen:
            seen.add(k)
            out.append((u, is_explicit, tier))

    # 1. Explicit URL từ secret (cho phép non-loopback nếu user chủ động khai báo)
    exp = str(explicit_url or "").strip()
    if exp and exp.lower() != "auto":
        _add(exp, allow_remote=True, is_explicit=True, tier=0)

    # 2. Bridge state đã lưu
    st_url = _bridge_state_url()
    if st_url:
        _add(st_url, allow_remote=False, is_explicit=False, tier=1)

    # 3. Endpoint JSON files
    for fp in _endpoint_file_candidates():
        data = _read_json_file(fp)
        if not data:
            continue
        raw_u = str(data.get("base_url") or "").strip()
        if not raw_u and data.get("port"):
            raw_u = f"http://127.0.0.1:{data['port']}"
        _add(raw_u, allow_remote=False, is_explicit=False, tier=2)

    # 4. Env SUPER_POST_BASE_URL
    env_url = os.environ.get("SUPER_POST_BASE_URL", "").strip()
    if env_url:
        _add(env_url, allow_remote=False, is_explicit=False, tier=3)

    # 5. Default loopback ports
    for port in DEFAULT_PORTS:
        _add(f"http://127.0.0.1:{port}", allow_remote=False, is_explicit=False, tier=4)

    return out


# ── Probing & Discovery ─────────────────────────────────────────────────────

def _parse_viki_bridge_health(base_url: str, payload: Any) -> Optional[dict]:
    if not isinstance(payload, dict):
        return None
    inner = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    ok_flag = payload.get("ok") is True or payload.get("success") is True or inner.get("ok") is True
    if not ok_flag:
        return None
    svc = str(inner.get("service") or payload.get("service") or "").lower()
    app = str(inner.get("app") or payload.get("app") or "").lower()
    looks_right = (
        "super-post" in svc
        or "super_post" in svc
        or "viki-bridge" in svc
        or "super" in app
        or "bridge_version" in inner
        or "tools_count" in inner
        or "paired" in inner
        or "viki_connected" in inner
    )
    if not looks_right:
        return None
    port = _safe_int(inner.get("port"), 0) or _safe_int(payload.get("port"), 0) or _port_from_url(base_url)
    raw_key_file = str(inner.get("key_file") or payload.get("key_file") or "").strip()
    safe_key_file = (
        raw_key_file
        if (raw_key_file and _is_loopback_url(base_url) and Path(raw_key_file).name.lower() == "agent-api-key.txt")
        else ""
    )
    paired_raw = inner.get("paired")
    if paired_raw is None:
        paired_raw = payload.get("paired")
    if paired_raw is None:
        paired_raw = inner.get("viki_connected")
    if paired_raw is None:
        paired_raw = payload.get("viki_connected")
    return {
        "base_url": base_url,
        "port": port,
        "has_viki_bridge": True,
        "version": str(inner.get("version") or payload.get("version") or ""),
        "bridge_version": str(inner.get("bridge_version") or payload.get("bridge_version") or ""),
        "mode": str(inner.get("mode") or payload.get("mode") or "").lower(),
        "key_file": safe_key_file,
        "server_pid": (
            _safe_int(inner.get("server_pid"), 0)
            or _safe_int(inner.get("pid"), 0)
            or _safe_int(payload.get("server_pid"), 0)
        ),
        "tools_count": _safe_int(inner.get("tools_count"), 0) or _safe_int(payload.get("tools_count"), 0),
        "paired": bool(paired_raw),
        "viki_url": str(inner.get("viki_url") or payload.get("viki_url") or ""),
    }


def _parse_agent_v1_health(base_url: str, payload: Any) -> Optional[dict]:
    if not isinstance(payload, dict) or payload.get("success") is not True:
        return None
    data = payload.get("data")
    if not isinstance(data, dict):
        return None
    if data.get("service") != "super-post-king-agent-api":
        return None
    port = _safe_int(data.get("port"), 0) or _port_from_url(base_url)
    raw_key_file = str(data.get("key_file") or "").strip()
    safe_key_file = (
        raw_key_file
        if (raw_key_file and _is_loopback_url(base_url) and Path(raw_key_file).name.lower() == "agent-api-key.txt")
        else ""
    )
    return {
        "base_url": base_url,
        "port": port,
        "has_viki_bridge": False,
        "version": str(data.get("version") or ""),
        "bridge_version": "",
        "mode": str(data.get("mode") or "").lower(),
        "key_file": safe_key_file,
        "server_pid": _safe_int(data.get("server_pid"), 0) or _safe_int(data.get("pid"), 0),
        "tools_count": 0,
        "paired": False,
        "viki_url": "",
    }


async def _probe_one(
    client: httpx.AsyncClient,
    base_url: str,
    is_explicit: bool,
    tier: int,
    idx: int,
) -> Optional[tuple[tuple, dict]]:
    # 1) Ưu tiên /api/viki-bridge/health
    try:
        r = await client.get(f"{base_url}/api/viki-bridge/health", timeout=PROBE_TIMEOUT)
        if r.status_code == 200:
            info = _parse_viki_bridge_health(base_url, r.json())
            if info:
                prio = (
                    0 if is_explicit else 1,
                    0,  # has_viki_bridge=True
                    0 if info.get("mode") == "desktop" else 1,
                    tier,
                    idx,
                )
                return prio, info
    except Exception:
        pass

    # 2) Fallback /api/agent/v1/health cho Super Post King bản cũ
    try:
        r = await client.get(f"{base_url}/api/agent/v1/health", timeout=PROBE_TIMEOUT)
        if r.status_code == 200:
            info = _parse_agent_v1_health(base_url, r.json())
            if info:
                prio = (
                    0 if is_explicit else 1,
                    1,  # has_viki_bridge=False
                    0 if info.get("mode") == "desktop" else 1,
                    tier,
                    idx,
                )
                return prio, info
    except Exception:
        pass

    return None


async def discover_super_post(explicit_url: str = "", explicit_key: str = "") -> Optional[dict]:
    """Dò sống Super Post King song song trên các candidate URL + cổng loopback mặc định."""
    candidates = await asyncio.to_thread(_candidate_urls, explicit_url)
    if not candidates:
        return None
    async with httpx.AsyncClient(timeout=PROBE_TIMEOUT, follow_redirects=False) as client:
        results = await asyncio.gather(
            *(_probe_one(client, u, is_exp, tier, idx) for idx, (u, is_exp, tier) in enumerate(candidates)),
            return_exceptions=True,
        )
    hits = [r for r in results if isinstance(r, tuple) and len(r) == 2]
    if not hits:
        return None
    hits.sort(key=lambda item: item[0])
    best = dict(hits[0][1])
    if _is_loopback_url(best["base_url"]):
        key = await asyncio.to_thread(resolve_api_key, explicit_key, best.get("key_file", ""), base_url=best["base_url"])
    else:
        best["key_file"] = ""
        key = str(explicit_key or "").strip()
    best["has_api_key"] = bool(key)
    cache_key = f"{explicit_url}|{bool(explicit_key)}"
    with _ENDPOINT_LOCK:
        _CACHED_ENDPOINT.update({"ts": time.time(), "key": cache_key, "info": dict(best)})
    return best


async def get_live_endpoint(
    explicit_url: str = "",
    explicit_key: str = "",
    *,
    force: bool = False,
) -> Optional[dict]:
    """Lấy endpoint đang sống (dùng cache ngắn cho các lệnh gọi liên tiếp)."""
    cache_key = f"{explicit_url}|{bool(explicit_key)}"
    if not force:
        with _ENDPOINT_LOCK:
            if (
                _CACHED_ENDPOINT["info"] is not None
                and _CACHED_ENDPOINT["key"] == cache_key
                and (time.time() - float(_CACHED_ENDPOINT["ts"])) < ENDPOINT_CACHE_TTL
            ):
                return dict(_CACHED_ENDPOINT["info"])
    return await discover_super_post(explicit_url=explicit_url, explicit_key=explicit_key)


# ── Built-in & Fallback Tool Schemas ────────────────────────────────────────

def _tool_def(name: str, description: str, properties: Optional[dict] = None, required: Optional[list[str]] = None) -> dict:
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": properties or {},
            "required": required or [],
        },
    }


STATUS_TOOL = _tool_def(
    "super_post_bridge_status",
    "Kiểm tra trạng thái cầu nối trực tiếp hai chiều tới Super Post King (sống/tắt, phiên bản, cổng, số lượng tool và trạng thái ghép nối).",
)

RECENT_EVENTS_TOOL = _tool_def(
    "super_post_recent_events",
    "Đọc các sự kiện và kết quả chạy gần nhất mà Super Post King vừa đẩy realtime về Viki OS (job.completed, job.failed, runner_done, captcha_alert, link bài đăng...).",
    {
        "limit": {"type": "integer", "description": "Số sự kiện gần nhất cần lấy (mặc định 20, tối đa 100)."},
        "event_type": {"type": "string", "description": "Lọc theo loại sự kiện, vd job.completed, job.failed, runner_done, captcha_alert."},
    },
)

BUILTIN_BRIDGE_TOOLS = [STATUS_TOOL, RECENT_EVENTS_TOOL]

_PLATFORMS = ["facebook", "tiktok", "youtube", "threads", "instagram", "x", "zalovideo"]

FALLBACK_CORE_TOOLS: list[dict] = [
    _tool_def(
        "super_post_health",
        "Kiểm tra sức khoẻ Agent API của Super Post King.",
    ),
    _tool_def(
        "super_post_get_capabilities",
        "Lấy danh sách nền tảng, chế độ và tính năng mà Super Post King hỗ trợ.",
    ),
    _tool_def(
        "super_post_list_profiles",
        "Liệt kê danh sách profile trình duyệt/tài khoản trong Super Post King theo nền tảng.",
        {"platform": {"type": "string", "enum": _PLATFORMS}},
        ["platform"],
    ),
    _tool_def(
        "super_post_list_platform_data",
        "Liệt kê dữ liệu bài đăng (hàng chờ / đã đăng) trong Super Post King theo nền tảng.",
        {
            "platform": {"type": "string", "enum": _PLATFORMS},
            "status": {"type": "string"},
            "limit": {"type": "integer"},
            "offset": {"type": "integer"},
            "page": {"type": "integer"},
            "compact": {"type": "boolean"},
        },
        ["platform"],
    ),
    _tool_def(
        "super_post_create_data",
        "Tạo một hàng dữ liệu bài đăng mới (ở trạng thái chờ) trong Super Post King.",
        {
            "platform": {"type": "string", "enum": _PLATFORMS},
            "content": {"type": "string"},
            "title": {"type": "string"},
            "media_paths": {"type": "array", "items": {"type": "string"}},
            "profile_ids": {"type": "array", "items": {"type": "integer"}},
        },
        ["platform"],
    ),
    _tool_def(
        "super_post_publish",
        "Đăng bài trực tiếp lên nền tảng qua Super Post King (thao tác ghi thật).",
        {
            "platform": {"type": "string", "enum": _PLATFORMS},
            "content": {"type": "string"},
            "media_paths": {"type": "array", "items": {"type": "string"}},
            "profile_ids": {"type": "array", "items": {"type": "integer"}},
            "wait_seconds": {"type": "integer"},
        },
        ["platform"],
    ),
    _tool_def(
        "super_post_publish_data",
        "Đăng một hàng dữ liệu đã có sẵn (theo post_id) trong Super Post King.",
        {
            "platform": {"type": "string", "enum": _PLATFORMS},
            "post_id": {"type": "integer"},
            "wait_seconds": {"type": "integer"},
        },
        ["platform", "post_id"],
    ),
    _tool_def(
        "super_post_list_schedules",
        "Liệt kê các lịch đăng bài tự động trong Super Post King.",
        {
            "platform": {"type": "string", "enum": _PLATFORMS},
            "status": {"type": "string"},
            "enabled": {"type": "boolean"},
        },
    ),
    _tool_def(
        "super_post_stop_runner",
        "Dừng tiến trình runner đang chạy trong Super Post King.",
        {"platform": {"type": "string", "enum": _PLATFORMS}},
    ),
    _tool_def(
        "super_post_api_call",
        "Gọi trực tiếp một REST API cục bộ (/api/*) của Super Post King (dùng cho các bản chưa có /api/viki-bridge).",
        {
            "method": {"type": "string", "enum": ["GET", "POST", "PUT", "PATCH", "DELETE"]},
            "path": {"type": "string", "description": "Đường dẫn bắt đầu bằng /api/..."},
            "query": {"type": "object"},
            "body": {"type": "object"},
        },
        ["method", "path"],
    ),
]


# ── Tool Schema Normalization & Disk Cache ──────────────────────────────────

def _normalize_schema(raw_schema: Any) -> dict:
    if not isinstance(raw_schema, dict):
        return {"type": "object", "properties": {}}
    schema = dict(raw_schema)
    if not schema.get("type"):
        schema["type"] = "object"
    if schema.get("type") == "object" and not isinstance(schema.get("properties"), dict):
        schema["properties"] = {}
    if "required" in schema and not isinstance(schema["required"], list):
        schema.pop("required", None)
    return schema


def _normalize_tools(raw_tools: Any) -> list[dict]:
    items = raw_tools
    if isinstance(raw_tools, dict):
        if isinstance(raw_tools.get("tools"), list):
            items = raw_tools["tools"]
        elif isinstance(raw_tools.get("data"), dict) and isinstance(raw_tools["data"].get("tools"), list):
            items = raw_tools["data"]["tools"]
        elif isinstance(raw_tools.get("data"), list):
            items = raw_tools["data"]
        else:
            items = []
    if not isinstance(items, list):
        return []
    out: list[dict] = []
    seen: set[str] = {"super_post_bridge_status", "super_post_recent_events"}
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        desc = str(item.get("description") or name).strip()
        schema = _normalize_schema(item.get("inputSchema") or item.get("schema"))
        out.append({"name": name, "description": desc, "inputSchema": schema})
    return out


def _save_tools_cache(tools: list[dict]) -> None:
    try:
        with _CACHE_IO_LOCK:
            TOOLS_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
            tmp = TOOLS_CACHE_PATH.with_name(f"{TOOLS_CACHE_PATH.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            payload = {
                "updated_at": time.time(),
                "count": len(tools),
                "tools": tools,
            }
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, TOOLS_CACHE_PATH)
    except Exception as e:
        print(f"[super_post_mcp] save tools cache: {type(e).__name__}: {e}", file=sys.stderr)


def load_cached_tools() -> list[dict]:
    try:
        with _CACHE_IO_LOCK:
            if not TOOLS_CACHE_PATH.is_file():
                return []
            data = json.loads(TOOLS_CACHE_PATH.read_text(encoding="utf-8", errors="replace"))
        return _normalize_tools(data)
    except Exception:
        return []


def _auth_headers(api_key: str, bridge_token: str) -> dict[str, str]:
    headers: dict[str, str] = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if bridge_token:
        headers["X-Viki-Bridge-Token"] = bridge_token
    return headers


def _extract_secrets(spec: Optional[dict]) -> tuple[str, str]:
    sec = (spec or {}).get("secrets") or {}
    explicit_url = str(sec.get("base_url") or "").strip()
    if explicit_url.lower() == "auto":
        explicit_url = ""
    explicit_key = str(sec.get("api_key") or "").strip()
    return explicit_url, explicit_key


# ── Internal MCP Contract: list_tools ───────────────────────────────────────

async def list_tools(spec: Optional[dict]) -> list[dict]:
    """Khám phá danh sách tool Super Post King (luôn kèm super_post_bridge_status, không bao giờ crash)."""
    explicit_url, explicit_key = _extract_secrets(spec)
    try:
        info = await get_live_endpoint(explicit_url=explicit_url, explicit_key=explicit_key)
    except Exception as e:
        print(
            f"[super_post_mcp] discover in list_tools: {type(e).__name__}: {_scrub(str(e), explicit_key)}",
            file=sys.stderr,
        )
        info = None

    if info and info.get("has_viki_bridge"):
        is_local = _is_loopback_url(info["base_url"])
        api_key = (
            await asyncio.to_thread(resolve_api_key, explicit_key, info.get("key_file", ""), base_url=info["base_url"])
            if is_local
            else str(explicit_key or "").strip()
        )
        bridge_token = resolve_bridge_token() if is_local else ""
        try:
            async with httpx.AsyncClient(timeout=TOOLS_TIMEOUT, follow_redirects=False) as client:
                r = await client.get(
                    f"{info['base_url']}/api/viki-bridge/tools",
                    headers=_auth_headers(api_key, bridge_token),
                )
            if r.status_code == 200:
                tools = _normalize_tools(r.json())
                if tools:
                    await asyncio.to_thread(_save_tools_cache, tools)
                    return list(BUILTIN_BRIDGE_TOOLS) + tools
        except Exception as e:
            print(
                f"[super_post_mcp] fetch /api/viki-bridge/tools: {type(e).__name__}: {_scrub(str(e), api_key, bridge_token)}",
                file=sys.stderr,
            )

    if info and not info.get("has_viki_bridge"):
        return list(BUILTIN_BRIDGE_TOOLS) + list(FALLBACK_CORE_TOOLS)

    # Super Post đang offline hoặc /tools lỗi tạm thời → dùng cache đĩa nếu có
    cached = await asyncio.to_thread(load_cached_tools)
    if cached:
        return list(BUILTIN_BRIDGE_TOOLS) + cached
    return list(BUILTIN_BRIDGE_TOOLS) + list(FALLBACK_CORE_TOOLS)


# ── Tool Execution Helpers ──────────────────────────────────────────────────

def _format_bridge_response(payload: Any, raw_text: str, api_key: str, bridge_token: str) -> str:
    if isinstance(payload, dict):
        if payload.get("ok") is False or payload.get("success") is False or payload.get("isError") is True:
            err_msg = (
                payload.get("error")
                or payload.get("message")
                or (payload.get("result") if isinstance(payload.get("result"), str) else "")
                or raw_text[:500]
                or "Super Post King trả về lỗi"
            )
            return "ERROR: " + _scrub(str(err_msg), api_key, bridge_token)[:2000]

        # Hỗ trợ định dạng MCP chuẩn { content: [{ type: "text", text: "..." }] }
        content = payload.get("content")
        if content is None and isinstance(payload.get("result"), dict):
            content = payload["result"].get("content")
        if isinstance(content, list) and content:
            parts: list[str] = []
            for item in content:
                if isinstance(item, dict) and item.get("type") == "text":
                    parts.append(str(item.get("text") or ""))
                else:
                    parts.append(json.dumps(item, ensure_ascii=False))
            joined = "\n".join(p for p in parts if p)
            if joined:
                return _clip(_scrub(joined, api_key, bridge_token))

        body = payload.get("result") if "result" in payload else (payload.get("data") if "data" in payload else payload)
        if isinstance(body, str):
            return _clip(_scrub(body, api_key, bridge_token))
        return _clip(_scrub(json.dumps(body, ensure_ascii=False), api_key, bridge_token))

    if payload is not None:
        return _clip(_scrub(json.dumps(payload, ensure_ascii=False), api_key, bridge_token))
    return _clip(_scrub(raw_text or "(rỗng)", api_key, bridge_token))


async def _call_via_viki_bridge(
    tool: str,
    args: dict,
    info: dict,
    explicit_url: str,
    explicit_key: str,
) -> str:
    timeout = httpx.Timeout(CALL_TIMEOUT, connect=5.0, write=30.0, pool=5.0)
    cur_info = info

    for attempt in range(2):
        is_local = _is_loopback_url(cur_info["base_url"])
        api_key = (
            await asyncio.to_thread(resolve_api_key, explicit_key, cur_info.get("key_file", ""), base_url=cur_info["base_url"])
            if is_local
            else str(explicit_key or "").strip()
        )
        bridge_token = resolve_bridge_token() if is_local else ""
        headers = _auth_headers(api_key, bridge_token)
        headers["Content-Type"] = "application/json"
        url = f"{cur_info['base_url']}/api/viki-bridge/call"
        try:
            async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
                r = await client.post(url, json={"tool": tool, "arguments": args}, headers=headers)
        except (httpx.ConnectError, httpx.ConnectTimeout, ConnectionError) as e:
            if attempt == 0:
                invalidate_endpoint_cache()
                rediscovered = await get_live_endpoint(
                    explicit_url=explicit_url, explicit_key=explicit_key, force=True
                )
                if rediscovered and rediscovered.get("has_viki_bridge"):
                    cur_info = rediscovered
                    continue
            return f"ERROR: Không kết nối được tới Super Post King ({cur_info.get('base_url')}): {type(e).__name__}: {_scrub(str(e), api_key, bridge_token)}"
        except httpx.TimeoutException:
            return f"ERROR: Gọi tool '{tool}' trên Super Post King quá thời gian ({int(CALL_TIMEOUT)}s)."
        except Exception as e:
            return f"ERROR: Lỗi gọi Super Post King: {type(e).__name__}: {_scrub(str(e), api_key, bridge_token)}"

        if r.status_code == 401 and attempt == 0:
            invalidate_endpoint_cache()
            rediscovered = await get_live_endpoint(
                explicit_url=explicit_url, explicit_key=explicit_key, force=True
            )
            if rediscovered and rediscovered.get("has_viki_bridge"):
                cur_info = rediscovered
                continue

        payload: Any = None
        try:
            payload = r.json()
        except ValueError:
            payload = None

        if r.status_code >= 400:
            detail = ""
            if isinstance(payload, dict):
                detail = str(payload.get("error") or payload.get("message") or "")
            if not detail:
                detail = (r.text or "")[:400]
            return f"ERROR: Super Post King trả HTTP {r.status_code}: {_scrub(detail, api_key, bridge_token)}"

        return _format_bridge_response(payload, r.text, api_key, bridge_token)

    return "ERROR: Không thể kết nối lại tới Super Post King sau khi thử lại."


async def _call_legacy_agent_api(
    tool: str,
    args: dict,
    info: dict,
    explicit_key: str,
) -> str:
    """Fallback cho bản Super Post King cũ chưa có /api/viki-bridge."""
    base_url = info["base_url"]
    is_local = _is_loopback_url(base_url)
    api_key = (
        await asyncio.to_thread(resolve_api_key, explicit_key, info.get("key_file", ""), base_url=base_url)
        if is_local
        else str(explicit_key or "").strip()
    )
    bridge_token = resolve_bridge_token() if is_local else ""
    headers = _auth_headers(api_key, bridge_token)

    method = "GET"
    path = ""
    params: dict[str, Any] = {}
    body: Any = None

    if tool == "super_post_health":
        method, path = "GET", "/api/agent/v1/health"
    elif tool == "super_post_get_capabilities":
        method, path = "GET", "/api/agent/v1/capabilities"
    elif tool == "super_post_list_profiles":
        method, path = "GET", "/api/agent/v1/profiles"
        if args.get("platform"):
            params["platform"] = args["platform"]
    elif tool == "super_post_list_platform_data":
        method, path = "GET", "/api/agent/v1/platform-data"
        for k in ("platform", "status", "limit", "offset", "page", "compact"):
            if args.get(k) is not None:
                params[k] = str(args[k]).lower() if isinstance(args[k], bool) else args[k]
    elif tool == "super_post_create_data":
        method, path, body = "POST", "/api/agent/v1/platform-data", args
    elif tool == "super_post_publish":
        method, path, body = "POST", "/api/agent/v1/publish", args
    elif tool == "super_post_publish_data":
        method, path, body = "POST", "/api/agent/v1/publish-data", args
    elif tool == "super_post_list_schedules":
        method, path = "GET", "/api/agent/v1/schedules"
        for k in ("platform", "status", "enabled"):
            if args.get(k) is not None:
                params[k] = str(args[k]).lower() if isinstance(args[k], bool) else args[k]
    elif tool == "super_post_stop_runner":
        method, path, body = "POST", "/api/agent/v1/runner/stop", args
    elif tool == "super_post_api_call":
        method = str(args.get("method") or "GET").strip().upper()
        if method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
            return f"ERROR: HTTP method không hợp lệ: {method}"
        path = str(args.get("path") or "").strip()
        if not path.startswith("/api/") or "://" in path or ".." in path:
            return "ERROR: 'path' phải bắt đầu bằng '/api/' và thuộc cùng máy chủ Super Post King."
        q = args.get("query") or args.get("params")
        if isinstance(q, dict):
            params = {str(k): v for k, v in q.items() if v is not None}
        if method != "GET":
            body = args.get("body")
    else:
        return (
            f"ERROR: Bản Super Post King đang chạy tại {base_url} chưa hỗ trợ /api/viki-bridge "
            f"(không gọi được tool '{tool}'). Hãy cập nhật Super Post King hoặc dùng super_post_api_call."
        )

    url = f"{base_url}{path}"
    if params:
        url = f"{url}{'&' if '?' in url else '?'}{urlencode(params, doseq=True)}"
    timeout = httpx.Timeout(CALL_TIMEOUT, connect=5.0, write=30.0, pool=5.0)
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            r = await client.request(
                method,
                url,
                json=body if body is not None else None,
                headers=headers,
            )
    except Exception as e:
        return f"ERROR: Gọi Super Post King ({method} {path}) thất bại: {type(e).__name__}: {_scrub(str(e), api_key, bridge_token)}"

    payload: Any = None
    try:
        payload = r.json()
    except ValueError:
        payload = None

    if r.status_code >= 400:
        detail = ""
        if isinstance(payload, dict):
            detail = str(payload.get("error") or payload.get("message") or "")
        if not detail:
            detail = (r.text or "")[:400]
        return f"ERROR: Super Post King trả HTTP {r.status_code}: {_scrub(detail, api_key, bridge_token)}"

    return _format_bridge_response(payload, r.text, api_key, bridge_token)


# ── Internal MCP Contract: call ─────────────────────────────────────────────

async def call(tool: str, arguments: Optional[dict], spec: Optional[dict]) -> str:
    """Thực thi 1 tool trên Super Post King theo hợp đồng internal MCP của Viki OS."""
    args = arguments if isinstance(arguments, dict) else {}
    explicit_url, explicit_key = _extract_secrets(spec)

    if tool == "super_post_recent_events":
        try:
            import super_post_bridge
            lim = _safe_int(args.get("limit"), 20)
            ev_type = str(args.get("event_type") or "").strip()
            events = super_post_bridge.get_recent_events(limit=lim, event_type=ev_type)
            return _clip(json.dumps({"ok": True, "count": len(events), "events": events}, ensure_ascii=False))
        except Exception as e:
            return f"ERROR: Không đọc được sự kiện Super Post King: {type(e).__name__}: {_scrub(str(e), explicit_key)}"

    if tool == "super_post_bridge_status":
        info = await discover_super_post(explicit_url=explicit_url, explicit_key=explicit_key)
        if not info:
            return (
                "ERROR: Không tìm thấy Super Post King đang chạy trên máy này. "
                "Hãy mở ứng dụng Super Post King rồi thử lại."
            )
        paired = False
        try:
            import super_post_bridge
            paired = bool(super_post_bridge.get_bridge_token())
            st = super_post_bridge.load_state()
        except Exception:
            st = {}
        tools_count = _safe_int(info.get("tools_count"), 0)
        if not tools_count:
            cached = await asyncio.to_thread(load_cached_tools)
            tools_count = (len(cached) + len(BUILTIN_BRIDGE_TOOLS)) if cached else (
                _safe_int(st.get("tools_count"), 0) or (len(FALLBACK_CORE_TOOLS) + len(BUILTIN_BRIDGE_TOOLS))
            )
        ver = info.get("version") or ""
        port = info.get("port") or 0
        app_label = "Super Post King"
        if ver:
            app_label += f" v{ver}"
        if port:
            app_label += f" (:{port})"
        out = {
            "ok": True,
            "app_label": app_label,
            "base_url": info["base_url"],
            "port": port,
            "version": ver,
            "mode": info.get("mode") or "",
            "tools_count": tools_count,
            "paired": paired or bool(info.get("paired")),
            "has_viki_bridge": bool(info.get("has_viki_bridge")),
            "has_api_key": bool(info.get("has_api_key")),
        }
        return json.dumps(out, ensure_ascii=False)

    info = await get_live_endpoint(explicit_url=explicit_url, explicit_key=explicit_key)
    if not info:
        return (
            "ERROR: Không tìm thấy Super Post King đang chạy trên máy này. "
            "Hãy mở Super Post King trước khi gọi công cụ này."
        )

    if info.get("has_viki_bridge"):
        return await _call_via_viki_bridge(tool, args, info, explicit_url, explicit_key)
    return await _call_legacy_agent_api(tool, args, info, explicit_key)
