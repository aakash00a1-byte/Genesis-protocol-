"""Render the Genesis mark to PNG with stdlib only (no PIL/cairo)."""
import math
import struct
import zlib

BG_TOP, BG_BOT = (10, 8, 18), (36, 16, 70)
PURPLE, CYAN, WHITE, GOLD = (168, 85, 247), (34, 211, 238), (245, 243, 255), (255, 225, 101)

def rounded_rect_alpha(x, y, size, radius):
    r = radius
    cx = min(max(x, r), size - r)
    cy = min(max(y, r), size - r)
    d = math.hypot(x - cx, y - cy)
    return 1.0 if d <= r else 0.0

def ring(x, y, cx, cy, radius, width):
    d = abs(math.hypot(x - cx, y - cy) - radius)
    return 1.0 if d <= width / 2 else 0.0

def arc(x, y, cx, cy, radius, width, gap_deg=95.0):
    """Ring with a gap centred on angle 0 (right side)."""
    if ring(x, y, cx, cy, radius, width) == 0:
        return 0.0
    ang = math.degrees(math.atan2(y - cy, x - cx))
    return 0.0 if abs(ang) <= gap_deg / 2 else 1.0

def lerp(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))

def sample(x, y, size):
    u = size / 108.0
    bg = lerp(BG_TOP, BG_BOT, min(1.0, (x + y) / (2 * size)))
    col = bg
    glow = max(0.0, 1 - math.hypot(x - 54 * u, y - 54 * u) / (44 * u))
    if glow:
        col = lerp(col, lerp(PURPLE, CYAN, 0.35), 0.45 * glow)
    if rounded_rect_alpha(x, y, size, 24 * u) == 0:
        return (0, 0, 0, 0)

    t = (x + y) / (2 * size)
    if ring(x, y, 54 * u, 54 * u, 31 * u, 1.8 * u):
        col = lerp(PURPLE, CYAN, t)
    if arc(x, y, 54 * u, 54 * u, 20 * u, 5.4 * u):
        col = WHITE
    if abs(y - 54 * u) <= 2.7 * u and 60 * u <= x <= 74 * u:
        col = WHITE
    for (dx, dy, r, c) in ((54, 23, 3.2, GOLD), (80.8, 38.5, 2.4, CYAN), (27.2, 69.5, 2.4, PURPLE)):
        if math.hypot(x - dx * u, y - dy * u) <= r * u:
            col = c
    return (col[0], col[1], col[2], 255)

def render(size, pad_ratio=0.0, ss=3):
    step = 1.0 / ss
    rows = []
    for py in range(size):
        row = bytearray()
        for px in range(size):
            acc = [0.0, 0.0, 0.0, 0.0]
            for sy in range(ss):
                for sx in range(ss):
                    c = sample(px + (sx + 0.5) * step, py + (sy + 0.5) * step, size)
                    for i in range(3):
                        acc[i] += c[i] * c[3] / 255.0
                    acc[3] += c[3] / 255.0
            n = ss * ss
            a = acc[3] / n
            if a <= 0:
                row += b"\x00\x00\x00\x00"
                continue
            row += bytes((
                int(round(acc[0] / acc[3])), int(round(acc[1] / acc[3])),
                int(round(acc[2] / acc[3])), int(round(a * 255))))
        rows.append(bytes(row))
    return rows

def png(path, size, rows):
    raw = b"".join(b"\x00" + r for r in rows)
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    hdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    open(path, "wb").write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", hdr) +
                           chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))

for size in (192, 512):
    png(f"/tmp/icon-{size}.png", size, render(size))
print("rendered 192 and 512")
