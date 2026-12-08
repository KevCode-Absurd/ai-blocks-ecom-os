"""The app icon, drawn in code (no image files, no brand): the AI Blocks dot mark in white on a bright purple
rounded square. Purple marks AI Blocks D2C OS, the premium app; AI Blocks Media Buyer keeps black.

write_ico() makes a Windows .ico with PNG images from 16 to 256 pixels. `python -m core.desktop.icon` redraws the
phone app icons in core/console/ui/ (icon-192, icon-512, icon-maskable-512, apple-touch-icon). The browser tab icon,
core/sim/static/favicon.svg, is the same mark at scale 1 with the same colours.
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

SIZES = (16, 24, 32, 48, 64, 128, 256)
PURPLE = (124, 58, 237)          # #7C3AED
GREEN = (36, 138, 84)            # #248A54, AI Blocks D2C Town (the town's grass)
try:
    from core.desktop import TOWN as _TOWN
except Exception:   # icon.py run on its own
    _TOWN = False
BG = GREEN if _TOWN else PURPLE
WHITE = (255, 255, 255)
DIM = 0.35                       # the half-lit dots: white at 35% over the purple

# The mark on the favicon's 32-unit grid: 7 x 7 dots, pitch 3.6, dot 3.1, first dot at 3.6. F full, d dim.
MARK = ("..FFF..",
        ".FdFdF.",
        "FdFdFdF",
        "FFdFdFF",
        "FdFdFdF",
        ".FdFdF.",
        "..FFF..")
UNIT, PITCH, DOT, START, RADIUS = 32.0, 3.6, 3.1, 3.6, 7.0


def _colour(kind: str) -> tuple[int, int, int]:
    if kind == "F":
        return WHITE
    return tuple(round(w * DIM + p * (1 - DIM)) for w, p in zip(WHITE, BG))


def _sample(u: float, v: float, scale: float, rounded: bool) -> tuple[tuple[int, int, int], float]:
    """Colour and cover of one point (u, v in grid units) of the icon."""
    if rounded:
        cx, cy = min(max(u, RADIUS), UNIT - RADIUS), min(max(v, RADIUS), UNIT - RADIUS)
        if (u - cx) ** 2 + (v - cy) ** 2 > RADIUS * RADIUS:
            return BG, 0.0
    mu, mv = (u - UNIT / 2) / scale + UNIT / 2, (v - UNIT / 2) / scale + UNIT / 2   # back onto the scale-1 mark
    col, row = int((mu - START) // PITCH), int((mv - START) // PITCH)
    if 0 <= col < 7 and 0 <= row < 7 and mu >= START and mv >= START:
        if (mu - START) - col * PITCH < DOT and (mv - START) - row * PITCH < DOT and MARK[row][col] != ".":
            return _colour(MARK[row][col]), 1.0
    return BG, 1.0


def _pixels(n: int, scale: float = 1.0, rounded: bool = True, ss: int = 3) -> list[bytearray]:
    """RGBA rows, 3 x 3 samples a pixel so the dots stay crisp at small sizes."""
    rows = []
    k = UNIT / n
    for y in range(n):
        row = bytearray(4 * n)
        for x in range(n):
            r = g = b = a = 0.0
            for sy in range(ss):
                for sx in range(ss):
                    (cr, cg, cb), cov = _sample((x + (sx + 0.5) / ss) * k, (y + (sy + 0.5) / ss) * k, scale, rounded)
                    r, g, b, a = r + cr * cov, g + cg * cov, b + cb * cov, a + cov
            m = ss * ss
            if a:
                row[4 * x:4 * x + 4] = bytes((round(r / a), round(g / a), round(b / a), round(255 * a / m)))
        rows.append(row)
    return rows


def png(n: int, scale: float | None = None, rounded: bool = True) -> bytes:
    """One square PNG. scale shrinks the mark inside the square (1 = the favicon's size)."""
    if scale is None:
        scale = 1.0 if n <= 32 else 0.85
    raw = b"".join(b"\x00" + bytes(row) for row in _pixels(n, scale, rounded))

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



def cached_ico(folder: Path) -> Path:
    """The app's .ico in `folder`, drawn once: drawing it in pure Python takes about 1.6 s, which would delay the first
    window on every start. The file name carries a hash of this module, so a new icon design draws a new file."""
    import hashlib
    folder = Path(folder)
    tag = hashlib.sha1(Path(__file__).read_bytes()).hexdigest()[:10]
    kind = "app-town" if _TOWN else "app"
    path = folder / f"{kind}-{tag}.ico"
    if path.is_file() and path.stat().st_size > 0:
        return path
    for old in folder.glob(f"{kind}-*.ico"):   # an older design of this app's icon
        if kind == "app" and old.name.startswith("app-town-"):
            continue
        try:
            old.unlink()
        except OSError:
            pass
    tmp = folder / f"{kind}-{tag}.ico.tmp"
    write_ico(tmp)
    tmp.replace(path)
    return path

# The phone app icons: (file, size, mark scale, rounded corners). Maskable and Apple icons are full squares (the
# phone cuts the shape); the maskable mark sits inside the middle 66% so no mask clips it.
WEB_ICONS = (("icon-192.png", 192, 0.8, True), ("icon-512.png", 512, 0.8, True),
             ("icon-maskable-512.png", 512, 0.66, False), ("apple-touch-icon.png", 180, 0.8, False))


def write_web_icons(folder: Path) -> list[Path]:
    out = []
    for name, n, scale, rounded in WEB_ICONS:
        p = Path(folder) / name
        p.write_bytes(png(n, scale, rounded))
        out.append(p)
    return out


if __name__ == "__main__":
    for p in write_web_icons(Path(__file__).resolve().parents[1] / "console" / "ui"):
        print("wrote", p)
