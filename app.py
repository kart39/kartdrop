"""
kart drop — move files and screenshots between your computers through your
own Telegram "Saved Messages".

- Only Saved Messages is ever read or written (see SAVED below). The client
  is created with receive_updates=False, so Telegram doesn't even push
  messages from your other chats to this app.
- Parallel multi-connection transfers (transfer.py), files up to ~2 GB.
- Tiny local web server built on the standard library, bound to 127.0.0.1.
  Only dependencies: telethon (+ cryptg for fast encryption).

Run:  python app.py      ->  http://127.0.0.1:8765
"""

from __future__ import annotations

import asyncio
import json
import mimetypes
import os
import platform
import re
import sys
import time
import webbrowser
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from telethon import TelegramClient, types
from telethon.crypto import aes as _aes, libssl as _libssl
from telethon.errors import (
    ApiIdInvalidError,
    PasswordHashInvalidError,
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    PhoneNumberInvalidError,
    SessionPasswordNeededError,
)

import transfer

# --------------------------------------------------------------------------
# Paths & config
# --------------------------------------------------------------------------

# Inside a PyInstaller bundle the data files live in sys._MEIPASS.
HERE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
STATIC_DIR = HERE / "static"
CONFIG_DIR = Path.home() / ".kartdrop"
CONFIG_FILE = CONFIG_DIR / "config.json"
SESSION_PATH = CONFIG_DIR / "user"  # Telethon appends ".session"
DEFAULT_DOWNLOAD_DIR = str(Path.home() / "Downloads" / "kartdrop" / "files")

# Renamed from "Tele Drop": carry the login and settings over once.
_LEGACY_DIR = Path.home() / ".tgdrop"
if not CONFIG_DIR.exists() and _LEGACY_DIR.is_dir():
    try:
        _LEGACY_DIR.rename(CONFIG_DIR)
        _cfg_path = CONFIG_DIR / "config.json"
        _cfg = json.loads(_cfg_path.read_text(encoding="utf-8"))
        old_default = str(Path.home() / "Downloads" / "TeleDrop" / "Files")
        if _cfg.get("download_dir") == old_default:
            _cfg.pop("download_dir")         # follow the new default folder
            _cfg_path.write_text(json.dumps(_cfg, indent=2), encoding="utf-8")
    except Exception:
        pass
CONFIG_DIR.mkdir(exist_ok=True)
PORT = 8765

# The ONLY chat this app touches. "me" == Saved Messages. Every Telegram
# call below uses this constant; nothing accepts a chat from the browser.
SAVED = "me"

FAST_CRYPTO = _aes.cryptg is not None or bool(
    _libssl.encrypt_ige and _libssl.decrypt_ige)


def load_config() -> dict:
    try:
        return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_config(cfg: dict) -> None:
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def get_download_dir() -> Path:
    d = Path(load_config().get("download_dir", DEFAULT_DOWNLOAD_DIR))
    d.mkdir(parents=True, exist_ok=True)
    return d


# --------------------------------------------------------------------------
# Telegram client
# --------------------------------------------------------------------------

_client: TelegramClient | None = None
_login = {"phone": None, "phone_code_hash": None}


class NotConfigured(Exception):
    pass


async def get_client() -> TelegramClient:
    global _client
    cfg = load_config()
    if not cfg.get("api_id") or not cfg.get("api_hash"):
        raise NotConfigured()
    if _client is None:
        _client = TelegramClient(
            str(SESSION_PATH), int(cfg["api_id"]), str(cfg["api_hash"]),
            receive_updates=False,          # don't receive other chats' traffic
            device_model="kart drop",       # how it shows in Telegram > Devices
            system_version=platform.system(),
            app_version="1.1",
        )
    if not _client.is_connected():
        await _client.connect()
    return _client


async def reset_client() -> None:
    global _client
    if _client is not None:
        try:
            await _client.disconnect()
        except Exception:
            pass
    _client = None


async def saved_message(client: TelegramClient, mid: int):
    """Return message `mid` only if it lives in Saved Messages, else None.
    (Telethon drops IDs that belong to other chats.)"""
    msg = await client.get_messages(SAVED, ids=mid)
    if isinstance(msg, list):
        msg = msg[0] if msg else None
    return msg


# --------------------------------------------------------------------------
# Jobs (progress for uploads / downloads)
# --------------------------------------------------------------------------

JOBS: dict[str, dict] = {}
_seq = 0


def new_job(kind: str, name: str, jid: str | None = None, total: int = 0) -> str:
    global _seq
    if jid is None:
        _seq += 1
        jid = f"d{_seq}"
    JOBS[jid] = {"id": jid, "kind": kind, "name": name, "current": 0,
                 "total": total, "status": "running", "error": None,
                 "started": time.time(), "ended": None}
    return jid


def finish_job(jid: str, error: str | None = None) -> None:
    j = JOBS.get(jid)
    if j:
        j["status"] = "error" if error else "done"
        j["error"] = error
        j["ended"] = time.time()


def progress_cb(jid: str):
    def cb(current, total):
        j = JOBS.get(jid)
        if j:
            j["current"], j["total"] = current, total or j["total"]
    return cb


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

_BAD_NAME_CHARS = '<>:"/\\|?*\0'
_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} \
    | {f"LPT{i}" for i in range(1, 10)}


def safe_filename(name: str) -> str:
    name = os.path.basename((name or "").replace("\\", "/"))
    name = "".join("_" if c in _BAD_NAME_CHARS or ord(c) < 32 else c
                   for c in name).strip().rstrip(". ")
    if not name:
        name = "file-" + time.strftime("%Y%m%d-%H%M%S")
    if name.split(".")[0].upper() in _RESERVED:
        name = "_" + name
    return name[:200]


def guess_name(msg) -> str:
    if msg.file and msg.file.name:
        return msg.file.name
    ext = (msg.file.ext if msg.file else "") or ""
    ts = msg.date.strftime("%Y%m%d-%H%M%S") if msg.date else "file"
    return f"{'photo' if msg.photo else 'file'}-{ts}{ext}"


def unique_dest(folder: Path, name: str) -> Path:
    dest = folder / name
    i = 1
    while dest.exists() or Path(str(dest) + ".part").exists():
        dest = folder / f"{Path(name).stem} ({i}){Path(name).suffix}"
        i += 1
    return dest


# --------------------------------------------------------------------------
# Minimal HTTP layer (stdlib asyncio)
# --------------------------------------------------------------------------

REASONS = {200: "OK", 400: "Bad Request", 401: "Unauthorized", 403: "Forbidden",
           404: "Not Found", 405: "Method Not Allowed", 411: "Length Required",
           413: "Payload Too Large", 500: "Internal Server Error"}
CSP = ("default-src 'self'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data: blob:; connect-src 'self'; frame-ancestors 'none'")
STATIC = {"/": ("index.html", "text/html; charset=utf-8"),
          "/static/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/static/style.css": ("style.css", "text/css; charset=utf-8")}


class BadRequest(Exception):
    pass


class Request:
    def __init__(self, method, path, query, headers, reader, length):
        self.method, self.path, self.query = method, path, query
        self.headers, self.reader, self.remaining = headers, reader, length

    async def read(self, n: int) -> bytes:
        if n > self.remaining:
            raise BadRequest("read past body")
        data = await self.reader.readexactly(n)
        self.remaining -= n
        return data

    async def json(self) -> dict:
        if self.remaining > 1 << 20:
            raise BadRequest("body too large")
        raw = await self.read(self.remaining) if self.remaining else b""
        data = json.loads(raw or b"{}")
        if not isinstance(data, dict):
            raise BadRequest("expected an object")
        return data


def reply(obj, status=200):
    return status, json.dumps(obj).encode(), "application/json; charset=utf-8"


def err(msg, status=400):
    return reply({"error": msg}, status)


async def read_request(reader: asyncio.StreamReader) -> Request | None:
    line = await reader.readline()
    if not line:
        return None
    try:
        method, target, _ = line.decode("latin-1").rstrip("\r\n").split(" ", 2)
    except ValueError:
        raise BadRequest("bad request line")
    headers = {}
    for _ in range(100):
        h = await reader.readline()
        if h in (b"\r\n", b"\n"):
            break
        if not h:
            raise BadRequest("truncated headers")
        k, sep, v = h.decode("latin-1").partition(":")
        if not sep:
            raise BadRequest("bad header")
        headers[k.strip().lower()] = v.strip()
    else:
        raise BadRequest("too many headers")
    if "transfer-encoding" in headers:
        raise BadRequest("chunked bodies are not supported")
    try:
        length = int(headers.get("content-length") or 0)
    except ValueError:
        raise BadRequest("bad content-length")
    if length < 0:
        raise BadRequest("bad content-length")
    u = urlsplit(target)
    return Request(method.upper(), u.path, dict(parse_qsl(u.query)),
                   headers, reader, length)


async def handle_conn(reader, writer):
    resp = None
    try:
        req = await read_request(reader)
        if req is None:
            return
        resp = await dispatch(req)
    except (asyncio.IncompleteReadError, ConnectionError):
        return
    except (BadRequest, ValueError, json.JSONDecodeError) as e:
        resp = err(f"bad request: {e}")
    except Exception as e:  # never let one request kill the server
        resp = err(str(e), 500)
    finally:
        if resp is not None:
            status, body, ctype = resp
            head = (f"HTTP/1.1 {status} {REASONS.get(status, 'OK')}\r\n"
                    f"Content-Type: {ctype}\r\n"
                    f"Content-Length: {len(body)}\r\n"
                    "Cache-Control: no-store\r\n"
                    "X-Content-Type-Options: nosniff\r\n"
                    "Referrer-Policy: no-referrer\r\n"
                    f"Content-Security-Policy: {CSP}\r\n"
                    "Connection: close\r\n\r\n")
            try:
                writer.write(head.encode("latin-1") + body)
                await writer.drain()
            except Exception:
                pass
        try:
            writer.close()
        except Exception:
            pass


async def dispatch(req: Request):
    # Only answer requests addressed to us (blocks DNS-rebinding tricks).
    if req.headers.get("host") not in (f"127.0.0.1:{PORT}", f"localhost:{PORT}"):
        return err("forbidden host", 403)

    if req.method == "GET" and req.path in STATIC:
        fname, ctype = STATIC[req.path]
        body = (STATIC_DIR / fname).read_bytes()
        theme = get_theme()
        if req.path == "/" and theme != "auto":
            # paint the saved theme from the very first frame
            body = body.replace(b'<html lang="vi">',
                                f'<html lang="vi" data-theme="{theme}">'.encode(), 1)
        return 200, body, ctype

    if not req.path.startswith("/api/"):
        return err("not found", 404)
    # Custom header => browsers won't let other websites send these calls.
    if req.headers.get("x-kartdrop") != "1":
        return err("forbidden", 403)

    handler = ROUTES.get((req.method, req.path))
    if handler is None:
        return err("not found", 404)
    try:
        return await handler(req)
    except NotConfigured:
        return err("unconfigured", 400)


# --------------------------------------------------------------------------
# API: status, setup, login
# --------------------------------------------------------------------------

async def api_status(req):
    cfg = load_config()
    out = {"configured": bool(cfg.get("api_id") and cfg.get("api_hash")),
           "authorized": False, "me": None, "chat": "Saved Messages",
           "download_dir": str(get_download_dir()),
           "fast_crypto": FAST_CRYPTO,
           "theme": get_theme(),
           "autostart": {"supported": autostart_supported(),
                         "enabled": autostart_supported() and autostart_enabled()}}
    if not out["configured"]:
        return reply(out)
    try:
        client = await get_client()
        if await client.is_user_authorized():
            me = await client.get_me()
            name = " ".join(x for x in (me.first_name, me.last_name) if x)
            out["authorized"] = True
            out["me"] = {"name": name or me.username or "me"}
    except Exception as e:
        out["error"] = str(e)
    return reply(out)


async def api_config(req):
    body = await req.json()
    api_id = str(body.get("api_id", "")).strip()
    api_hash = str(body.get("api_hash", "")).strip()
    if not api_id.isdigit() or not re.fullmatch(r"[0-9a-fA-F]{32}", api_hash):
        return err("api_id phải là số, api_hash là chuỗi 32 ký tự (0-9, a-f).")
    cfg = load_config()
    cfg.update(api_id=int(api_id), api_hash=api_hash)
    save_config(cfg)
    await reset_client()
    return reply({"ok": True})


async def api_send_code(req):
    phone = str((await req.json()).get("phone", "")).strip()
    if not phone:
        return err("Thiếu số điện thoại.")
    client = await get_client()
    try:
        sent = await client.send_code_request(phone)
    except ApiIdInvalidError:
        return err("api_id / api_hash không hợp lệ. Kiểm tra lại ở my.telegram.org.")
    except PhoneNumberInvalidError:
        return err("Số điện thoại không hợp lệ (nhớ kèm mã quốc gia, ví dụ +84...).")
    except Exception as e:
        return err(f"Không gửi được mã: {e}")
    _login.update(phone=phone, phone_code_hash=sent.phone_code_hash)
    return reply({"ok": True})


async def api_sign_in(req):
    code = str((await req.json()).get("code", "")).strip()
    if not _login["phone"]:
        return err("Chưa gửi mã. Nhập số điện thoại trước.")
    if not code:
        return err("Thiếu mã xác thực.")
    client = await get_client()
    try:
        await client.sign_in(phone=_login["phone"], code=code,
                             phone_code_hash=_login["phone_code_hash"])
    except SessionPasswordNeededError:
        return reply({"ok": True, "need_password": True})
    except PhoneCodeInvalidError:
        return err("Mã không đúng.")
    except PhoneCodeExpiredError:
        return err("Mã đã hết hạn. Gửi lại mã mới.")
    except Exception as e:
        return err(f"Đăng nhập lỗi: {e}")
    return reply({"ok": True, "authorized": True})


async def api_password(req):
    password = str((await req.json()).get("password", ""))
    if not password:
        return err("Thiếu mật khẩu 2 bước.")
    client = await get_client()
    try:
        await client.sign_in(password=password)
    except PasswordHashInvalidError:
        return err("Mật khẩu 2 bước không đúng.")
    except Exception as e:
        return err(f"Xác thực lỗi: {e}")
    return reply({"ok": True, "authorized": True})


async def api_logout(req):
    try:
        await (await get_client()).log_out()
    except Exception:
        pass
    await reset_client()
    for p in CONFIG_DIR.glob("user.session*"):
        try:
            p.unlink()
        except OSError:
            pass
    _login.update(phone=None, phone_code_hash=None)
    return reply({"ok": True})


async def authorized_client() -> TelegramClient | None:
    client = await get_client()
    return client if await client.is_user_authorized() else None


# --------------------------------------------------------------------------
# API: files in Saved Messages
# --------------------------------------------------------------------------

async def api_files(req):
    client = await authorized_client()
    if client is None:
        return err("unauthorized", 401)
    limit = max(1, min(int(req.query.get("limit", 60)), 200))
    items = []
    async for msg in client.iter_messages(SAVED, limit=300):
        if not msg.file:
            continue
        items.append({"id": msg.id, "name": guess_name(msg),
                      "size": msg.file.size or 0,
                      "date": msg.date.isoformat() if msg.date else None,
                      "is_photo": bool(msg.photo)})
        if len(items) >= limit:
            break
    return reply({"files": items})


async def api_upload(req):
    """Raw body upload, streamed straight to Telegram (no temp file).
    Query: job=<client id>&name=<file name>&size=<bytes>"""
    jid = req.query.get("job", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", jid) or jid in JOBS:
        return err("job id không hợp lệ")
    try:
        size = int(req.query.get("size", "-1"))
    except ValueError:
        return err("size không hợp lệ")
    if size <= 0:
        return err("File rỗng, không thể gửi.")
    if size != req.remaining:
        return err("Kích thước không khớp với dữ liệu gửi lên.")
    client = await authorized_client()
    if client is None:
        return err("unauthorized", 401)
    me = await client.get_me()
    max_parts = 8000 if getattr(me, "premium", False) else 4000
    if size > max_parts * transfer.UP_PART:
        return err(f"File vượt giới hạn {max_parts // 2000} GB của Telegram.", 413)

    name = safe_filename(req.query.get("name", ""))
    new_job("upload", name, jid=jid, total=size)
    try:
        handle = await transfer.upload_stream(
            client, req.read, size, name, progress_cb(jid))
        msg = await client.send_file(
            SAVED, handle, force_document=True,
            mime_type=mimetypes.guess_type(name)[0] or "application/octet-stream",
            attributes=[types.DocumentAttributeFilename(name)],
        )
        if msg.file and msg.file.size != size:
            await client.delete_messages(SAVED, [msg.id])
            raise IOError("Telegram nhận sai kích thước, đã huỷ.")
    except Exception as e:
        finish_job(jid, str(e) or type(e).__name__)
        return err(str(e) or "Gửi thất bại", 500)
    finish_job(jid)
    return reply({"ok": True, "id": msg.id})


async def _do_download(mid: int, jid: str):
    try:
        client = await get_client()
        msg = await saved_message(client, mid)
        if msg is None or not msg.file:
            raise RuntimeError("Không tìm thấy file trong Saved Messages.")
        name = safe_filename(guess_name(msg))
        JOBS[jid].update(name=name, total=msg.file.size or 0)
        dest = unique_dest(get_download_dir(), name)
        cb = progress_cb(jid)
        if msg.document is not None:
            try:
                await transfer.download_document(client, msg.document, str(dest), cb)
            except Exception:
                JOBS[jid]["current"] = 0      # fall back to the plain path
                await client.download_media(msg, file=str(dest), progress_callback=cb)
        else:  # photos
            await client.download_media(msg, file=str(dest), progress_callback=cb)
        JOBS[jid]["path"] = str(dest)
        finish_job(jid)
    except Exception as e:
        finish_job(jid, str(e) or type(e).__name__)


async def api_download(req):
    if await authorized_client() is None:
        return err("unauthorized", 401)
    mid = int((await req.json()).get("id"))
    jid = new_job("download", f"#{mid}")
    asyncio.create_task(_do_download(mid, jid))
    return reply({"job_id": jid})


async def api_delete(req):
    client = await authorized_client()
    if client is None:
        return err("unauthorized", 401)
    mid = int((await req.json()).get("id"))
    # Message IDs of private chats are account-wide, so make sure this one
    # really is in Saved Messages before deleting anything.
    if await saved_message(client, mid) is None:
        return err("Không tìm thấy tin này trong Saved Messages.", 404)
    await client.delete_messages(SAVED, [mid])
    return reply({"ok": True})


# --------------------------------------------------------------------------
# API: jobs & settings
# --------------------------------------------------------------------------

async def api_jobs(req):
    now = time.time()
    for k in [k for k, j in JOBS.items() if j["ended"] and now - j["ended"] > 600]:
        del JOBS[k]
    return reply({"jobs": list(JOBS.values())})


async def api_jobs_clear(req):
    jid = (await req.json()).get("id")
    if jid in JOBS and JOBS[jid]["status"] != "running":
        del JOBS[jid]
    return reply({"ok": True})


THEMES = ("auto", "light", "dark")


def get_theme() -> str:
    t = load_config().get("theme", "auto")
    return t if t in THEMES else "auto"


async def api_settings(req):
    body = await req.json()
    d = body.get("download_dir")
    cfg = load_config()
    theme = body.get("theme")
    if theme is not None:
        if theme not in THEMES:
            return err("Giao diện không hợp lệ.")
        cfg["theme"] = theme
        save_config(cfg)
    if d:
        p = Path(str(d)).expanduser()
        try:
            p.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            return err(f"Thư mục không hợp lệ: {e}")
        cfg["download_dir"] = str(p)
        save_config(cfg)
    return reply({"ok": True, "download_dir": cfg.get("download_dir", DEFAULT_DOWNLOAD_DIR)})


# --------------------------------------------------------------------------
# Start with the computer (only for the packaged desktop app)
# --------------------------------------------------------------------------

AUTOSTART_NAME = "kartdrop"
_WIN_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_MAC_PLIST = Path.home() / "Library" / "LaunchAgents" / "app.kartdrop.desktop.plist"


def autostart_supported() -> bool:
    return bool(getattr(sys, "frozen", False)) and sys.platform in ("win32", "darwin")


def _mac_bundle() -> Path:
    # .../kart drop.app/Contents/MacOS/kart drop -> .../kart drop.app
    return Path(sys.executable).resolve().parents[2]


def migrate_legacy_autostart() -> None:
    """Renamed from "Tele Drop": move an old start-with-computer entry
    over to the new name instead of leaving a dead one behind."""
    if not autostart_supported():
        return
    try:
        had_old = False
        if sys.platform == "win32":
            import winreg
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _WIN_RUN_KEY) as k:
                try:
                    winreg.QueryValueEx(k, "TeleDrop")
                    winreg.DeleteValue(k, "TeleDrop")
                    had_old = True
                except OSError:
                    pass
        else:
            old = Path.home() / "Library" / "LaunchAgents" / "app.teledrop.desktop.plist"
            if old.exists():
                old.unlink()
                had_old = True
        if had_old:
            set_autostart(True)
    except Exception:
        pass


def autostart_enabled() -> bool:
    if sys.platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _WIN_RUN_KEY) as k:
                winreg.QueryValueEx(k, AUTOSTART_NAME)
            return True
        except OSError:
            return False
    if sys.platform == "darwin":
        return _MAC_PLIST.exists()
    return False


def set_autostart(enabled: bool) -> None:
    if not autostart_supported():
        raise RuntimeError("Chỉ bật được khi chạy bằng app đã đóng gói.")
    if sys.platform == "win32":
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _WIN_RUN_KEY) as k:
            if enabled:
                winreg.SetValueEx(k, AUTOSTART_NAME, 0, winreg.REG_SZ,
                                  f'"{sys.executable}" --autostart')
            else:
                try:
                    winreg.DeleteValue(k, AUTOSTART_NAME)
                except FileNotFoundError:
                    pass
    else:
        import plistlib
        if enabled:
            _MAC_PLIST.parent.mkdir(parents=True, exist_ok=True)
            with open(_MAC_PLIST, "wb") as f:
                plistlib.dump({
                    "Label": "app.kartdrop.desktop",
                    "ProgramArguments": ["/usr/bin/open", "-a", str(_mac_bundle()),
                                         "--args", "--autostart"],
                    "RunAtLoad": True,
                }, f)
        elif _MAC_PLIST.exists():
            _MAC_PLIST.unlink()


def refresh_autostart_path() -> None:
    """If start-with-computer is on, point it at this copy of the app
    (keeps working after the user moves the app somewhere else)."""
    try:
        if autostart_supported() and autostart_enabled():
            set_autostart(True)
    except Exception:
        pass


async def api_autostart(req):
    enabled = bool((await req.json()).get("enabled"))
    try:
        set_autostart(enabled)
    except Exception as e:
        return err(str(e))
    return reply({"ok": True, "enabled": autostart_enabled()})


async def api_open_folder(req):
    folder = str(get_download_dir())
    if sys.platform.startswith("win"):
        os.startfile(folder)  # noqa
    else:
        import subprocess
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", folder])
    return reply({"ok": True})


ROUTES = {
    ("GET", "/api/status"): api_status,
    ("POST", "/api/config"): api_config,
    ("POST", "/api/login/send_code"): api_send_code,
    ("POST", "/api/login/sign_in"): api_sign_in,
    ("POST", "/api/login/password"): api_password,
    ("POST", "/api/logout"): api_logout,
    ("GET", "/api/files"): api_files,
    ("POST", "/api/upload"): api_upload,
    ("POST", "/api/download"): api_download,
    ("POST", "/api/delete"): api_delete,
    ("GET", "/api/jobs"): api_jobs,
    ("POST", "/api/jobs/clear"): api_jobs_clear,
    ("POST", "/api/settings"): api_settings,
    ("POST", "/api/open_folder"): api_open_folder,
    ("POST", "/api/autostart"): api_autostart,
}


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------

async def _is_ours(port: int) -> bool:
    """Is a kart drop server already answering on this port?"""
    try:
        r, w = await asyncio.wait_for(
            asyncio.open_connection("127.0.0.1", port), 1.5)
        w.write((f"GET /api/status HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
                 "x-kartdrop: 1\r\n\r\n").encode())
        data = await asyncio.wait_for(r.read(), 3)
        w.close()
        return b'"chat": "Saved Messages"' in data
    except Exception:
        return False


async def main(open_browser: bool = True, on_ready=None):
    """Serve the UI. `on_ready(url)` is called once it can be opened."""
    global PORT
    # Never crash on a console that can't print Vietnamese.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    try:
        server = await asyncio.start_server(handle_conn, "127.0.0.1", PORT)
    except OSError:
        url = f"http://127.0.0.1:{PORT}"
        if await _is_ours(PORT):
            # Already running (e.g. opened twice): reuse it, so two copies
            # never fight over the same login session file.
            print(f"  kart drop đã chạy sẵn — mở {url}")
            if on_ready:
                on_ready(url)
            elif open_browser:
                webbrowser.open(url)
            return
        # Port taken by some other program: use any free one.
        server = await asyncio.start_server(handle_conn, "127.0.0.1", 0)
        PORT = server.sockets[0].getsockname()[1]
    url = f"http://127.0.0.1:{PORT}"
    print(f"\n  kart drop đang chạy tại  {url}")
    if not FAST_CRYPTO:
        print("  ! Chưa có cryptg: tốc độ sẽ chậm. Cài:  pip install cryptg")
    print("  (Đóng cửa sổ này để tắt app.)\n")
    if on_ready:
        on_ready(url)
    elif open_browser:
        asyncio.get_running_loop().call_later(0.8, webbrowser.open, url)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    try:
        asyncio.run(main(open_browser="--no-browser" not in sys.argv))
    except KeyboardInterrupt:
        pass
