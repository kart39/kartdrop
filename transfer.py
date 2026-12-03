"""
Fast parallel upload / download for Telethon.

Telethon's built-in transfer sends one 512 KB part at a time, waiting a full
round trip for each. Here we open several extra MTProto connections to the
right data center and keep many parts in flight at once, which is usually
several times faster on big files.

Everything degrades gracefully: if extra connections can't be opened, parts
are pipelined over the main connection; if a part keeps failing on an extra
connection, it is retried on the main one.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import math
import os
from typing import Awaitable, Callable, Optional

from telethon import TelegramClient, errors, functions, helpers, types
from telethon.network import MTProtoSender
from telethon.tl.alltlobjects import LAYER

UP_PART = 512 * 1024            # max part size Telegram accepts for uploads
DOWN_PART = 1024 * 1024         # max chunk size for downloads
BIG_FILE = 10 * 1024 * 1024     # files above this must use the "big file" API
RETRIES = 3

Progress = Optional[Callable[[int, int], None]]


def plan_connections(size: int) -> int:
    """How many extra connections a transfer of `size` bytes deserves."""
    if size <= BIG_FILE:
        return 0                 # small: pipeline on the main connection
    if size <= 100 * 1024 * 1024:
        return 4
    return 8


# --------------------------------------------------------------------------
# Connection pool
# --------------------------------------------------------------------------

class Pool:
    """A set of 'callers', each able to send one request on its own
    connection. Falls back to the client's main connection."""

    def __init__(self, client: TelegramClient):
        self.client = client
        self.senders: list[MTProtoSender] = []
        self.home_call = None  # set in create()

    def callers(self) -> list:
        if self.senders:
            return [lambda r, s=s: self.client._call(s, r) for s in self.senders]
        return [self.home_call]

    @classmethod
    async def create(cls, client: TelegramClient, dc_id: int, n: int) -> "Pool":
        pool = cls(client)
        home_dc = client.session.dc_id
        if dc_id == home_dc:
            pool.home_call = client.__call__
        else:
            # Telethon's own borrowed sender for a foreign DC.
            borrowed = await client._borrow_exported_sender(dc_id)
            pool.home_call = lambda r: client._call(borrowed, r)
            pool._borrowed = (dc_id, borrowed)
        if n <= 0:
            return pool
        try:
            await pool._open(dc_id, n)
        except Exception:
            await pool.close_extra()   # partial failure -> main path only
        return pool

    async def _open(self, dc_id: int, n: int):
        client = self.client
        dc = await client._get_dc(dc_id)
        same_dc = dc_id == client.session.dc_id
        auth_key = client.session.auth_key if same_dc else None

        async def connect(key, init_session=True):
            s = MTProtoSender(key, loggers=client._log)
            await s.connect(client._connection(
                dc.ip_address, dc.port, dc.id,
                loggers=client._log, proxy=client._proxy,
                local_addr=client._local_addr,
            ))
            if init_session:
                # A new MTProto session should start with initConnection.
                init = copy.copy(client._init_request)
                init.query = functions.help.GetNearestDcRequest()
                await s.send(functions.InvokeWithLayerRequest(LAYER, init))
            return s

        if auth_key is None:
            # First connection to a foreign DC: export/import our login once,
            # then the remaining connections reuse that key.
            first = await connect(None, init_session=False)
            auth = await client(functions.auth.ExportAuthorizationRequest(dc_id))
            init = copy.copy(client._init_request)
            init.query = functions.auth.ImportAuthorizationRequest(
                id=auth.id, bytes=auth.bytes)
            await first.send(functions.InvokeWithLayerRequest(LAYER, init))
            self.senders.append(first)
            auth_key = first.auth_key
            n -= 1

        rest = await asyncio.gather(*(connect(auth_key) for _ in range(n)),
                                    return_exceptions=True)
        for r in rest:
            if isinstance(r, MTProtoSender):
                self.senders.append(r)
            # failed extra connections are simply skipped

    async def close_extra(self):
        senders, self.senders = self.senders, []
        await asyncio.gather(*(s.disconnect() for s in senders),
                             return_exceptions=True)

    async def close(self):
        await self.close_extra()
        borrowed = getattr(self, "_borrowed", None)
        if borrowed:
            try:
                await self.client._return_exported_sender(borrowed[1])
            except Exception:
                pass


async def _call_with_retry(call, fallback, request):
    """Send `request` on `call`; retry, then fall back to the main path."""
    last = None
    for attempt in range(RETRIES):
        try:
            return await call(request)
        except errors.FloodWaitError as e:
            await asyncio.sleep(e.seconds + 1)
            last = e
        except Exception as e:  # connection hiccup, timeout, ...
            last = e
            await asyncio.sleep(0.5 * (attempt + 1))
    if fallback is not None and fallback is not call:
        return await fallback(request)
    raise last


# --------------------------------------------------------------------------
# Upload (streamed: parts are read from `read` as they are sent)
# --------------------------------------------------------------------------

async def upload_stream(
    client: TelegramClient,
    read: Callable[[int], Awaitable[bytes]],
    size: int,
    name: str,
    progress: Progress = None,
    connections: Optional[int] = None,
):
    """Upload `size` bytes obtained from `read(n)` and return an InputFile
    handle usable with `client.send_file`. Reads happen in order; at most a
    few MB are held in memory at any time."""
    if size <= 0:
        raise ValueError("File rỗng, không thể gửi.")
    is_big = size > BIG_FILE
    parts = math.ceil(size / UP_PART)
    file_id = helpers.generate_random_long()
    n = plan_connections(size) if connections is None else connections

    pool = await Pool.create(client, client.session.dc_id, n)
    callers = pool.callers()
    workers = max(4, len(callers) * 2)
    queue: asyncio.Queue = asyncio.Queue(maxsize=workers)
    md5 = None if is_big else hashlib.md5()
    done = 0

    async def reader():
        for idx in range(parts):
            want = min(UP_PART, size - idx * UP_PART)
            data = await read(want)
            if len(data) != want:
                raise IOError("Kết nối bị ngắt khi đang nhận file.")
            if md5 is not None:
                md5.update(data)
            await queue.put((idx, data))
        for _ in range(workers):
            await queue.put(None)

    async def worker(i: int):
        nonlocal done
        call = callers[i % len(callers)]
        while True:
            item = await queue.get()
            if item is None:
                return
            idx, data = item
            if is_big:
                req = functions.upload.SaveBigFilePartRequest(
                    file_id, idx, parts, data)
            else:
                req = functions.upload.SaveFilePartRequest(file_id, idx, data)
            ok = await _call_with_retry(call, pool.home_call, req)
            if not ok:
                raise IOError(f"Telegram từ chối mảnh {idx}.")
            done += len(data)
            if progress:
                progress(done, size)

    try:
        tasks = [asyncio.create_task(worker(i)) for i in range(workers)]
        read_task = asyncio.create_task(reader())
        try:
            await asyncio.gather(read_task, *tasks)
        except BaseException:
            for t in tasks + [read_task]:
                t.cancel()
            raise
    finally:
        await pool.close()

    if is_big:
        return types.InputFileBig(file_id, parts, name)
    return types.InputFile(file_id, parts, name, md5.hexdigest())


# --------------------------------------------------------------------------
# Download (parallel ranged reads written straight to their offsets)
# --------------------------------------------------------------------------

async def download_document(
    client: TelegramClient,
    document: types.Document,
    dest: str,
    progress: Progress = None,
    connections: Optional[int] = None,
):
    size = document.size
    location = types.InputDocumentFileLocation(
        id=document.id,
        access_hash=document.access_hash,
        file_reference=document.file_reference,
        thumb_size="",
    )
    n = plan_connections(size) if connections is None else connections
    pool = await Pool.create(client, document.dc_id, n)
    callers = pool.callers()
    workers = max(4, len(callers) * 2)
    chunks = max(1, math.ceil(size / DOWN_PART))
    next_idx = 0
    done = 0

    tmp = dest + ".part"
    f = open(tmp, "wb")
    try:
        f.truncate(size)

        async def worker(i: int):
            nonlocal next_idx, done
            call = callers[i % len(callers)]
            while True:
                if next_idx >= chunks:
                    return
                idx = next_idx
                next_idx += 1
                offset = idx * DOWN_PART
                req = functions.upload.GetFileRequest(
                    location, offset=offset, limit=DOWN_PART)
                res = await _call_with_retry(call, pool.home_call, req)
                if not isinstance(res, types.upload.File):
                    raise IOError("Telegram trả về dạng không hỗ trợ (CDN).")
                expected = min(DOWN_PART, size - offset)
                if len(res.bytes) != expected:
                    raise IOError(f"Mảnh {idx} thiếu dữ liệu.")
                # seek+write with no await in between -> safe in asyncio
                f.seek(offset)
                f.write(res.bytes)
                done += len(res.bytes)
                if progress:
                    progress(done, size)

        tasks = [asyncio.create_task(worker(i)) for i in range(workers)]
        try:
            await asyncio.gather(*tasks)
        except BaseException:
            for t in tasks:
                t.cancel()
            raise
    except BaseException:
        f.close()
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    finally:
        await pool.close()

    f.close()
    if os.path.getsize(tmp) != size:
        os.remove(tmp)
        raise IOError("Kích thước file tải về không khớp.")
    os.replace(tmp, dest)
    return dest
