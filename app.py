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
import subprocess
import sys
import tempfile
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

URL_RE = re.compile(r"^https?://[^\s<>\"]+$", re.IGNORECASE)
MAX_URL = 2048
MAX_TEXT = 4096                         # Telegram's limit for one message
MAX_COPY_IMAGE = 50 * 1024 * 1024      # biggest image we will put on the clipboard
MEDIA = (types.MessageMediaDocument, types.MessageMediaPhoto)


def normalize_url(raw: str) -> str | None:
    """A clean http(s) URL, or None if `raw` isn't just one link."""
    u = (raw or "").strip()
    if u.lower().startswith("www."):
        u = "https://" + u
    if len(u) > MAX_URL or not URL_RE.match(u):
        return None
    try:
        return u if urlsplit(u).netloc else None
    except ValueError:
        return None


def is_image(msg) -> bool:
    return isinstance(msg.media, types.MessageMediaPhoto) or \
        (msg.file.mime_type or "").startswith("image/")


def describe(msg) -> dict | None:
    """One Saved Messages entry as the list shows it: a link, a piece of
    text, an image or a file. Anything else (polls, locations...) is not shown.

    A link that Telegram gave a preview card also carries a photo, so only
    real photo/document media counts as a file."""
    date = msg.date.isoformat() if msg.date else None
    if not isinstance(msg.media, MEDIA):
        text = (msg.raw_text or "").strip()
        if not text:
            return None
        if normalize_url(text) == text:
            return {"id": msg.id, "kind": "link", "name": text, "url": text,
                    "size": 0, "date": date}
        return {"id": msg.id, "kind": "text", "name": " ".join(text.split())[:200],
                "text": text[:MAX_TEXT], "size": 0, "date": date}
    if not msg.file:
        return None
    return {"id": msg.id, "kind": "image" if is_image(msg) else "file",
            "name": guess_name(msg), "size": msg.file.size or 0, "date": date}


def sniff_image(b: bytes) -> str | None:
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if b[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if b[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "image/webp"
    if b[:2] == b"BM":
        return "image/bmp"
    if b[4:12] in (b"ftypheic", b"ftypheix", b"ftypmif1"):
        return "image/heic"
    return None


async def api_files(req):
    client = await authorized_client()
    if client is None:
        return err("unauthorized", 401)
    limit = max(1, min(int(req.query.get("limit", 60)), 200))
    items = []
    async for msg in client.iter_messages(SAVED, limit=300):
        item = describe(msg)
        if item:
            items.append(item)
            if len(items) >= limit:
                break
    return reply({"files": items})


async def api_send_link(req):
    """Paste a link on one computer -> it shows up in the other one's list."""
    client = await authorized_client()
    if client is None:
        return err("unauthorized", 401)
    raw = (await req.json()).get("urls")
    if not isinstance(raw, list) or not 1 <= len(raw) <= 20:
        return err("Không có link nào để gửi.")
    urls = [normalize_url(str(x)) for x in raw]
    if None in urls:
        return err("Chỉ gửi được link bắt đầu bằng http:// hoặc https://.")
    ids = []
    for u in urls:
        # parse_mode=None: send the characters exactly as pasted (Telegram's
        # default markdown would eat things like __ or ` inside a URL).
        m = await client.send_message(SAVED, u, parse_mode=None, link_preview=False)
        ids.append(m.id)
    return reply({"ok": True, "ids": ids})


def utf16_len(s: str) -> int:
    """Telegram counts message length in UTF-16 units (an emoji is 2)."""
    return len(s.encode("utf-16-le")) // 2


async def api_send_text(req):
    """Paste text on one computer -> copy it from the other one's list."""
    client = await authorized_client()
    if client is None:
        return err("unauthorized", 401)
    text = (await req.json()).get("text")
    text = text.strip() if isinstance(text, str) else ""
    if not text:
        return err("Không có chữ để gửi.")
    if utf16_len(text) > MAX_TEXT:
        return err(f"Đoạn chữ dài quá {MAX_TEXT} ký tự (giới hạn của Telegram).", 413)
    m = await client.send_message(SAVED, text, parse_mode=None, link_preview=False)
    return reply({"ok": True, "id": m.id})


async def _image_message(client, req):
    try:
        if req.method == "GET":
            mid = int(req.query.get("id"))
        else:
            mid = int((await req.json()).get("id"))
    except (TypeError, ValueError, json.JSONDecodeError):
        return None
    msg = await saved_message(client, mid)
    item = describe(msg) if msg is not None else None
    return msg if item and item["kind"] == "image" else None


async def api_thumb(req):
    """Small JPEG preview (Telegram's own 320px thumbnail) for the list."""
    client = await authorized_client()
    if client is None:
        return err("unauthorized", 401)
    msg = await _image_message(client, req)
    if msg is None:
        return err("not found", 404)
    data = None
    # Only *thumbnails* are requested here: thumb=None would download the
    # whole file. -1 = the biggest thumbnail, used if "m" doesn't exist.
    for size in ("m", -1):
        try:
            data = await client.download_media(msg, file=bytes, thumb=size)
        except Exception:
            data = None
        if data:
            break
    if not data:
        return err("no thumbnail", 404)
    return 200, bytes(data), sniff_image(bytes(data)) or "image/jpeg"


async def fetch_image(client, msg) -> tuple[bytes, str]:
    """The ORIGINAL bytes of an image message, plus its real type."""
    if (msg.file.size or 0) > MAX_COPY_IMAGE:
        raise ValueError("Ảnh quá lớn để copy (tối đa 50 MB). Hãy dùng nút tải về.")
    data = None
    if msg.document is not None and (msg.file.size or 0) > 2 * 1024 * 1024:
        fd, tmp = tempfile.mkstemp(prefix="kd_", suffix=".img")
        os.close(fd)
        try:
            await transfer.download_document(client, msg.document, tmp)
            data = Path(tmp).read_bytes()
        except Exception:
            data = None
        finally:
            for f in (tmp, tmp + ".part"):
                try:
                    os.remove(f)
                except OSError:
                    pass
    if data is None:
        data = await client.download_media(msg, file=bytes)
    mime = sniff_image(data or b"")
    if mime is None:
        raise ValueError("Định dạng ảnh này chưa hỗ trợ copy. Hãy dùng nút tải về.")
    return bytes(data), mime


async def api_image(req):
    """Full-quality image bytes, exactly as stored (for the copy button)."""
    client = await authorized_client()
    if client is None:
        return err("unauthorized", 401)
    msg = await _image_message(client, req)
    if msg is None:
        return err("not found", 404)
    try:
        data, mime = await fetch_image(client, msg)
    except ValueError as e:
        return err(str(e), 413)
    return 200, data, mime


_IMG_EXT = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif",
            "image/webp": ".webp", "image/bmp": ".bmp", "image/heic": ".heic"}


def native_copy_image(path: str, mime: str) -> None:
    """Put an image file on the OS clipboard (fallback when the web view
    refuses to). Pixels are never re-sampled: Windows keeps the PNG with its
    transparency, macOS gets the PNG bytes (other formats are converted
    losslessly with the built-in `sips`)."""
    if sys.platform == "win32":
        ps = ("Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
              "$i=[System.Drawing.Image]::FromFile($env:KD_IMG);"
              "$m=New-Object System.IO.MemoryStream;"
              "$i.Save($m,[System.Drawing.Imaging.ImageFormat]::Png);"
              "$d=New-Object System.Windows.Forms.DataObject;"
              "$d.SetData('PNG',$m);$d.SetImage($i);"
              "[System.Windows.Forms.Clipboard]::SetDataObject($d,$true);$i.Dispose()")
        subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", ps],
                       env={**os.environ, "KD_IMG": path}, check=True,
                       capture_output=True, timeout=30,
                       creationflags=0x08000000)       # no console window
    elif sys.platform == "darwin":
        if mime != "image/png":
            out = path + ".png"
            subprocess.run(["sips", "-s", "format", "png", path, "--out", out],
                           check=True, capture_output=True, timeout=30)
            path = out
        script = ('set the clipboard to (read (POSIX file "%s") as '
                  '«class PNGf»)' % path)
        subprocess.run(["osascript", "-e", script], check=True,
                       capture_output=True, timeout=30)
    else:
        raise RuntimeError("Chưa hỗ trợ copy ảnh trên hệ điều hành này.")


async def api_copy_image(req):
    client = await authorized_client()
    if client is None:
        return err("unauthorized", 401)
    msg = await _image_message(client, req)
    if msg is None:
        return err("not found", 404)
    try:
        data, mime = await fetch_image(client, msg)
    except ValueError as e:
        return err(str(e), 413)
    tmpdir = tempfile.mkdtemp(prefix="kd_")
    path = os.path.join(tmpdir, "image" + _IMG_EXT.get(mime, ".img"))
    try:
        Path(path).write_bytes(data)
        await asyncio.to_thread(native_copy_image, path, mime)
    except Exception as e:
        return err(f"Không copy được ảnh: {e}", 500)
    finally:
        for f in Path(tmpdir).glob("*"):
            try:
                f.unlink()
            except OSError:
                pass
        try:
            os.rmdir(tmpdir)
        except OSError:
            pass
    return reply({"ok": True})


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
    ("POST", "/api/send_link"): api_send_link,
    ("POST", "/api/send_text"): api_send_text,
    ("GET", "/api/thumb"): api_thumb,
    ("GET", "/api/image"): api_image,
    ("POST", "/api/copy_image"): api_copy_image,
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
