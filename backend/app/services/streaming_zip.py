from __future__ import annotations

import json
import logging
import os
import secrets
import struct
import time
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator, Dict, Iterator, List, Optional, Sequence, Tuple

import anyio
from fastapi.responses import StreamingResponse

from backend.app.core.config import get_settings

logger = logging.getLogger(__name__)

DEFAULT_CHUNK_SIZE = 1024 * 1024  # 1 MiB chunks for maximum disk & network throughput
ZIP64_LIMIT = 0xFFFFFFFF
ZIP64_COUNT_LIMIT = 0xFFFF

# Process-local fallback ticket store (used in SQLite/test environments when Redis is absent)
_LOCAL_TICKETS: Dict[str, Tuple[float, Dict[str, Any]]] = {}


def _dos_datetime(mtime: float) -> Tuple[int, int]:
    """Convert POSIX timestamp to MS-DOS (time, date) 16-bit integers."""
    lt = time.gmtime(mtime)
    year = max(1980, min(2107, lt.tm_year))
    dos_time = (lt.tm_hour << 11) | (lt.tm_min << 5) | (lt.tm_sec // 2)
    dos_date = ((year - 1980) << 9) | (lt.tm_mon << 5) | lt.tm_mday
    return dos_time, dos_date


@dataclass(frozen=True)
class ZipStreamEntry:
    path: Path
    arcname: str
    size: int
    mtime: float


@dataclass
class _PlannedEntry:
    entry: ZipStreamEntry
    name_bytes: bytes
    dos_time: int
    dos_date: int
    local_header_offset: int
    entry_zip64: bool
    lfh_extra: bytes
    cd_extra: bytes
    version_needed: int


class StreamingZip64Builder:
    """Zero-copy, constant-RAM, exact Content-Length Streaming ZIP64 archive builder.

    - Uses ZIP_STORED (method 0): already-compressed PDFs/DOCXs stream at full disk &
      network speed with zero redundant CPU recompression.
    - Streams directly from source files in 1 MiB chunks — zero temporary ZIP file on
      disk, instant (<50ms) Time-To-First-Byte, works for 10 MB or 50+ GB corpora.
    - Computes exact total archive byte length upfront from os.stat() so browsers show
      exact size, progress percentage, speed, and ETA.
    - Automatically upgrades to ZIP64 when any entry >= 4 GiB, archive >= 4 GiB, or
      entry count >= 65,535.
    """

    def __init__(
        self,
        entries: Sequence[ZipStreamEntry],
        *,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
        zip64_limit: int = ZIP64_LIMIT,
        zip64_count_limit: int = ZIP64_COUNT_LIMIT,
    ) -> None:
        self.chunk_size = max(65536, int(chunk_size))
        self._zip64_limit = int(zip64_limit)
        self._zip64_count_limit = int(zip64_count_limit)
        self._planned: List[_PlannedEntry] = []
        self.cd_offset: int = 0
        self.cd_size: int = 0
        self.total_size: int = 0
        self._plan(entries)

    @classmethod
    def from_paths(
        cls,
        file_pairs: Sequence[Tuple[Path, str]],
        *,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
        zip64_limit: int = ZIP64_LIMIT,
        zip64_count_limit: int = ZIP64_COUNT_LIMIT,
    ) -> "StreamingZip64Builder":
        entries: List[ZipStreamEntry] = []
        for fp, arcname in file_pairs:
            st = fp.stat()
            clean_arc = arcname.replace("\\", "/").lstrip("/")
            entries.append(ZipStreamEntry(path=fp, arcname=clean_arc, size=int(st.st_size), mtime=float(st.st_mtime)))
        return cls(
            entries,
            chunk_size=chunk_size,
            zip64_limit=zip64_limit,
            zip64_count_limit=zip64_count_limit,
        )

    def _plan(self, entries: Sequence[ZipStreamEntry]) -> None:
        offset = 0
        cd_size = 0
        limit = self._zip64_limit

        for e in entries:
            name_bytes = e.arcname.encode("utf-8")
            dos_time, dos_date = _dos_datetime(e.mtime)
            entry_zip64 = e.size >= limit
            need_cd_off64 = offset >= limit

            # Local file header extra (ZIP64 only if individual file >= 4 GiB)
            lfh_extra = struct.pack("<HHQQ", 0x0001, 16, 0, 0) if entry_zip64 else b""

            # Central directory extra (PKWARE mandatory field order: uncomp, comp, offset)
            cd_z64_payload = b""
            if entry_zip64:
                cd_z64_payload += struct.pack("<QQ", e.size, e.size)
            if need_cd_off64:
                cd_z64_payload += struct.pack("<Q", offset)
            cd_extra = struct.pack("<HH", 0x0001, len(cd_z64_payload)) + cd_z64_payload if cd_z64_payload else b""

            version_needed = 45 if (entry_zip64 or cd_extra) else 20
            self._planned.append(
                _PlannedEntry(
                    entry=e,
                    name_bytes=name_bytes,
                    dos_time=dos_time,
                    dos_date=dos_date,
                    local_header_offset=offset,
                    entry_zip64=entry_zip64,
                    lfh_extra=lfh_extra,
                    cd_extra=cd_extra,
                    version_needed=version_needed,
                )
            )

            lfh_len = 30 + len(name_bytes) + len(lfh_extra)
            dd_len = 24 if entry_zip64 else 16
            offset += lfh_len + e.size + dd_len
            cd_size += 46 + len(name_bytes) + len(cd_extra)

        self.cd_offset = offset
        self.cd_size = cd_size
        count = len(self._planned)
        need_eocd64 = (
            count >= self._zip64_count_limit
            or cd_size >= limit
            or offset >= limit
        )
        eocd_total = (56 + 20 + 22) if need_eocd64 else 22
        self.total_size = offset + cd_size + eocd_total

    def _build_lfh(self, p: _PlannedEntry) -> bytes:
        # Flags: bit 3 (0x0008 = data descriptor) | bit 11 (0x0800 = UTF-8)
        flags = 0x0808
        return (
            struct.pack(
                "<IHHHHHIIIHH",
                0x04034B50,
                p.version_needed,
                flags,
                0,  # ZIP_STORED
                p.dos_time,
                p.dos_date,
                0,  # crc32 in data descriptor
                0,  # compressed size in data descriptor
                0,  # uncompressed size in data descriptor
                len(p.name_bytes),
                len(p.lfh_extra),
            )
            + p.name_bytes
            + p.lfh_extra
        )

    def _build_dd(self, p: _PlannedEntry, crc: int) -> bytes:
        if p.entry_zip64:
            return struct.pack("<IIQQ", 0x08074B50, crc, p.entry.size, p.entry.size)
        return struct.pack("<IIII", 0x08074B50, crc, p.entry.size, p.entry.size)

    def _build_central_directory(self, crcs: Sequence[int]) -> bytes:
        parts: List[bytes] = []
        limit = self._zip64_limit
        flags = 0x0808

        for p, crc in zip(self._planned, crcs):
            size_field = 0xFFFFFFFF if p.entry_zip64 else p.entry.size
            offset_field = 0xFFFFFFFF if p.local_header_offset >= limit else p.local_header_offset
            version_made_by = (3 << 8) | p.version_needed  # UNIX + version
            external_attr = 0o100644 << 16  # -rw-r--r--
            parts.append(
                struct.pack(
                    "<IHHHHHHIIIHHHHHII",
                    0x02014B50,
                    version_made_by,
                    p.version_needed,
                    flags,
                    0,  # ZIP_STORED
                    p.dos_time,
                    p.dos_date,
                    crc,
                    size_field,
                    size_field,
                    len(p.name_bytes),
                    len(p.cd_extra),
                    0,  # comment len
                    0,  # disk number start
                    0,  # internal attrs
                    external_attr,
                    offset_field,
                )
                + p.name_bytes
                + p.cd_extra
            )

        count = len(self._planned)
        need_eocd64 = (
            count >= self._zip64_count_limit
            or self.cd_size >= limit
            or self.cd_offset >= limit
        )
        if need_eocd64:
            zip64_eocd_offset = self.cd_offset + self.cd_size
            parts.append(
                struct.pack(
                    "<IQHHIIQQQQ",
                    0x06064B50,
                    44,
                    45,
                    45,
                    0,
                    0,
                    count,
                    count,
                    self.cd_size,
                    self.cd_offset,
                )
            )
            parts.append(struct.pack("<IIQI", 0x07064B50, 0, zip64_eocd_offset, 1))

        parts.append(
            struct.pack(
                "<IHHHHIIH",
                0x06054B50,
                0,
                0,
                0xFFFF if count >= self._zip64_count_limit else count,
                0xFFFF if count >= self._zip64_count_limit else count,
                0xFFFFFFFF if self.cd_size >= limit else self.cd_size,
                0xFFFFFFFF if self.cd_offset >= limit else self.cd_offset,
                0,
            )
        )
        return b"".join(parts)

    def iter_sync(self) -> Iterator[bytes]:
        """Synchronous chunk generator (useful for unit tests and CLI)."""
        crcs: List[int] = []
        for p in self._planned:
            yield self._build_lfh(p)
            crc = 0
            remaining = p.entry.size
            with p.entry.path.open("rb") as fh:
                while remaining > 0:
                    data = fh.read(min(self.chunk_size, remaining))
                    if not data:
                        # Pad with zeros only if file unexpectedly shrank mid-stream so Content-Length stays intact
                        data = b"\x00" * min(self.chunk_size, remaining)
                    crc = zlib.crc32(data, crc) & 0xFFFFFFFF
                    remaining -= len(data)
                    yield data
            crcs.append(crc)
            yield self._build_dd(p, crc)
        yield self._build_central_directory(crcs)

    async def iter_async(self) -> AsyncIterator[bytes]:
        """Non-blocking async chunk generator for FastAPI StreamingResponse."""
        crcs: List[int] = []
        for p in self._planned:
            yield self._build_lfh(p)
            crc = 0
            remaining = p.entry.size
            fh = await anyio.to_thread.run_sync(p.entry.path.open, "rb")
            try:
                while remaining > 0:
                    to_read = min(self.chunk_size, remaining)
                    data = await anyio.to_thread.run_sync(fh.read, to_read)
                    if not data:
                        data = b"\x00" * to_read
                    crc = zlib.crc32(data, crc) & 0xFFFFFFFF
                    remaining -= len(data)
                    yield data
            finally:
                await anyio.to_thread.run_sync(fh.close)
            crcs.append(crc)
            yield self._build_dd(p, crc)
        yield self._build_central_directory(crcs)


def build_streaming_zip_response(
    file_pairs: Sequence[Tuple[Path, str]],
    *,
    filename: str,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
) -> StreamingResponse:
    """Create a FastAPI StreamingResponse that streams a ZIP64 archive directly to the
    user's browser with exact Content-Length, zero temp disk, and disabled proxy buffering."""
    builder = StreamingZip64Builder.from_paths(file_pairs, chunk_size=chunk_size)
    safe_name = filename.replace('"', "").replace("\r", "").replace("\n", "")
    headers = {
        "Content-Disposition": f'attachment; filename="{safe_name}"',
        "Content-Length": str(builder.total_size),
        "Content-Encoding": "identity",
        "Cache-Control": "no-store",
        "X-Accel-Buffering": "no",
    }
    return StreamingResponse(
        builder.iter_async(),
        media_type="application/zip",
        headers=headers,
    )


# ---------------------------------------------------------------------------
# Short-Lived Signed Download Tickets (Redis-backed with in-memory fallback)
# ---------------------------------------------------------------------------

def _get_redis_client():
    try:
        import redis

        settings = get_settings()
        r = redis.Redis.from_url(settings.redis_url, socket_connect_timeout=1, socket_timeout=2, decode_responses=True)
        r.ping()
        return r
    except Exception:
        return None


def store_download_ticket(payload: Dict[str, Any], *, ttl_seconds: int = 1800) -> str:
    """Persist a short-lived download manifest ticket in Redis (or local memory fallback)."""
    ticket = secrets.token_urlsafe(32)
    raw = json.dumps(payload, separators=(",", ":"))
    r = _get_redis_client()
    if r is not None:
        try:
            r.setex(f"arh:dl_ticket:{ticket}", ttl_seconds, raw)
            return ticket
        except Exception as exc:
            logger.debug("Redis ticket store fallback: %s", exc)

    now = time.time()
    # Prune expired local tickets
    expired = [k for k, (exp, _) in _LOCAL_TICKETS.items() if exp < now]
    for k in expired:
        _LOCAL_TICKETS.pop(k, None)
    _LOCAL_TICKETS[ticket] = (now + ttl_seconds, payload)
    return ticket


def load_download_ticket(ticket: str) -> Optional[Dict[str, Any]]:
    """Retrieve an active download manifest ticket (does NOT burn on first read so browser
    retries/range/download managers still succeed during its TTL)."""
    if not ticket or len(ticket) < 16:
        return None
    r = _get_redis_client()
    if r is not None:
        try:
            raw = r.get(f"arh:dl_ticket:{ticket}")
            if raw:
                return json.loads(raw)
        except Exception as exc:
            logger.debug("Redis ticket read fallback: %s", exc)

    item = _LOCAL_TICKETS.get(ticket)
    if not item:
        return None
    exp, data = item
    if time.time() > exp:
        _LOCAL_TICKETS.pop(ticket, None)
        return None
    return data
