# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Deterministic raw MoCap packet capture (``.amcap``) recorder and replayer (stdlib-only).

Every live take can tee raw UDP/WS packets + monotonic timestamps into an ``.amcap`` file so any
capture can be re-solved later with improved calibration or replayed deterministically in headless
E2E tests across macOS, Windows, and Linux.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import struct
import threading

AMCAP_MAGIC = b"AMCAP001"
_MAX_RECORD_PAYLOAD = 2 * 1024 * 1024


@dataclass(frozen=True)
class CapPacket:
    """One recorded raw packet with nanosecond timestamp and protocol tag."""

    t_ns: int
    protocol: str
    sender: str
    payload: bytes


class CapFileWriter:
    """Thread-safe streaming writer for ``.amcap`` raw packet capture files."""

    def __init__(self, filepath: str | Path, *, metadata: dict | None = None):
        self.path = Path(filepath)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._fh = self.path.open("wb")
        self._count = 0
        self._bytes = 0
        meta_bytes = json.dumps(metadata or {}, separators=(",", ":"), sort_keys=True).encode("utf-8")
        self._fh.write(AMCAP_MAGIC)
        self._fh.write(struct.pack("<I", len(meta_bytes)))
        self._fh.write(meta_bytes)
        self._fh.flush()

    @property
    def packet_count(self) -> int:
        return self._count

    def write(self, t_ns: int, protocol: str, payload: bytes | bytearray, sender: str = "") -> None:
        raw = bytes(payload)
        if len(raw) > _MAX_RECORD_PAYLOAD:
            raise ValueError(f"Packet payload {len(raw)} exceeds capfile limit {_MAX_RECORD_PAYLOAD}")
        proto_b = str(protocol or "unknown")[:32].encode("utf-8")
        sender_b = str(sender or "")[:64].encode("utf-8")
        hdr = struct.pack("<QBBHI", int(t_ns), len(proto_b), len(sender_b), 0, len(raw))
        with self._lock:
            if self._fh is None:
                return
            self._fh.write(hdr)
            self._fh.write(proto_b)
            self._fh.write(sender_b)
            self._fh.write(raw)
            self._count += 1
            self._bytes += len(raw)

    def close(self) -> dict:
        with self._lock:
            if self._fh is not None:
                self._fh.flush()
                self._fh.close()
                self._fh = None
        return {
            "path": str(self.path),
            "packets": self._count,
            "payload_bytes": self._bytes,
            "sha256": sha256_file(self.path),
        }

    def __enter__(self) -> "CapFileWriter":
        return self

    def __exit__(self, *_exc) -> bool:
        self.close()
        return False


def sha256_file(filepath: str | Path) -> str:
    h = hashlib.sha256()
    with Path(filepath).open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def read_capfile(filepath: str | Path) -> tuple[dict, list[CapPacket]]:
    """Read metadata and all ``CapPacket`` records from an ``.amcap`` file."""
    raw = Path(filepath).read_bytes()
    if len(raw) < len(AMCAP_MAGIC) + 4 or raw[:len(AMCAP_MAGIC)] != AMCAP_MAGIC:
        raise ValueError("Invalid .amcap file header")
    pos = len(AMCAP_MAGIC)
    (meta_len,) = struct.unpack_from("<I", raw, pos)
    pos += 4
    if pos + meta_len > len(raw):
        raise ValueError("Truncated .amcap metadata header")
    meta = json.loads(raw[pos:pos + meta_len].decode("utf-8")) if meta_len else {}
    pos += meta_len

    packets: list[CapPacket] = []
    while pos + 16 <= len(raw):
        t_ns, proto_len, sender_len, _flags, pay_len = struct.unpack_from("<QBBHI", raw, pos)
        pos += 16
        if pay_len > _MAX_RECORD_PAYLOAD or pos + proto_len + sender_len + pay_len > len(raw):
            raise ValueError("Truncated or oversized .amcap packet record")
        proto = raw[pos:pos + proto_len].decode("utf-8", errors="replace")
        pos += proto_len
        sender = raw[pos:pos + sender_len].decode("utf-8", errors="replace")
        pos += sender_len
        payload = raw[pos:pos + pay_len]
        pos += pay_len
        packets.append(CapPacket(t_ns=int(t_ns), protocol=proto, sender=sender, payload=payload))
    return meta, packets
