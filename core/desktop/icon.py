"""The app icon, drawn in code (no image files, no brand): a black rounded square with three white blocks and one
outlined block. write_ico() makes a Windows .ico with PNG images from 16 to 256 pixels."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

SIZES = (16, 24, 32, 48, 64, 128, 256)


def _pixels(n: int) -> list[bytearray]:
    rows = [bytearray(4 * n) for _ in range(n)]
    r = n * 0.22                                   # corner radius
    pad = n * 0.24                                 # blocks area inset
    gap = max(1.0, n * 0.06)
    cell = (n - 2 * pad - gap) / 2
    line = max(1.0, n * 0.035)

    def inside_round(x, y):
        cx = min(max(x, r), n - r)
        cy = min(max(y, r), n - r)
        return (x - cx) ** 2 + (y - cy) ** 2 <= r * r

    blocks = []
    for i in range(2):
        for j in range(2):
            x0, y0 = pad + j * (cell + gap), pad + i * (cell + gap)
            blocks.append((x0, y0, x0 + cell, y0 + cell, (i, j) == (0, 1)))
    for y in range(n):
        for x in range(n):
            px, py = x + 0.5, y + 0.5
            if not inside_round(px, py):
                continue
            c = 0
            for x0, y0, x1, y1, hollow in blocks:
                if x0 <= px < x1 and y0 <= py < y1:
                    edge = min(px - x0, x1 - px, py - y0, y1 - py) < line
                    c = 255 if (not hollow or edge) else 0
                    break
            rows[y][4 * x:4 * x + 4] = bytes((c, c, c, 255))
    return rows


def png(n: int) -> bytes:
    raw = b"".join(b"\x00" + bytes(row) for row in _pixels(n))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def write_ico(path: Path, sizes=SIZES) -> Path:
    images = [png(n) for n in sizes]
    head = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = b""
    for n, data in zip(sizes, images):
        entries += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(head + entries + b"".join(images))
    return path
