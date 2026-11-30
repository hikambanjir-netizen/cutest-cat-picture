#!/usr/bin/env python3
"""Cutest Cat Picture Showdown — entry program (pure Python stdlib).

Draws a tiny cream kitten wedged into a cardboard box, mid-yawn, with a
red bow and a ball of yarn, on a warm sunny background. The picture is
rasterised by hand (scanline shapes, 2x supersampling, box downsample)
and encoded as a PNG with zlib + struct — no Pillow, no numpy.

Output: /output/entry.png (or $MAKEFUN_OUTPUT_DIR/entry.png), 800x800,
well under the 1 MiB / 1024x1024 gate. Deterministic: two runs are
byte-identical.
"""

import binascii
import os
import struct
import sys
import zlib

W, H = 800, 800          # final size (gate: <= 1024x1024)
S = 2                    # supersample factor
SW, SH = W * S, H * S    # raster buffer size
MAX_BYTES = 1_048_576

# ---------------------------------------------------------------- palette
CREAM = (255, 249, 239)   # kitten fur
CREAM_D = (246, 228, 199) # fur shading
ORANGE = (246, 178, 107)  # tabby patches
ORANGE_D = (232, 150, 74)
PINK = (247, 168, 160)    # inner ear / blush
NOSE = (242, 125, 125)
BOW = (230, 57, 70)
AMBER = (201, 123, 45)    # iris
PUPIL = (43, 26, 16)
BOX = (201, 143, 95)      # cardboard front
BOX_D = (178, 120, 72)    # cardboard shading
BOX_L = (217, 168, 114)   # open flaps
BOX_IN = (94, 58, 34)     # box interior shadow
LABEL = (107, 66, 38)
YARN = (232, 140, 160)
RUG = (247, 201, 160)
RUG_IN = (249, 214, 181)
WHISKER = (120, 100, 85)

# ---------------------------------------------------------------- canvas
buf = bytearray(SW * SH * 3)


def _idx(x, y):
    return (y * SW + x) * 3


def set_px(x, y, rgb):
    if 0 <= x < SW and 0 <= y < SH:
        i = _idx(x, y)
        buf[i], buf[i + 1], buf[i + 2] = rgb


def blend_px(x, y, rgb, alpha):
    """Alpha-blend rgb over the pixel at (x, y); alpha 0..255."""
    if 0 <= x < SW and 0 <= y < SH and alpha > 0:
        i = _idx(x, y)
        inv = 255 - alpha
        buf[i] = (rgb[0] * alpha + buf[i] * inv) // 255
        buf[i + 1] = (rgb[1] * alpha + buf[i + 1] * inv) // 255
        buf[i + 2] = (rgb[2] * alpha + buf[i + 2] * inv) // 255


def hline(x0, x1, y, rgb):
    """Fast solid horizontal run (clipped)."""
    if y < 0 or y >= SH:
        return
    x0 = max(0, x0)
    x1 = min(SW - 1, x1)
    if x0 > x1:
        return
    i = _idx(x0, y)
    n = x1 - x0 + 1
    buf[i:i + n * 3] = bytes(rgb) * n


def hline_alpha(x0, x1, y, rgb, alpha):
    if y < 0 or y >= SH or alpha <= 0:
        return
    x0 = max(0, x0)
    x1 = min(SW - 1, x1)
    if alpha >= 255:
        hline(x0, x1, y, rgb)
        return
    for x in range(x0, x1 + 1):
        blend_px(x, y, rgb, alpha)


def fill_ellipse(cx, cy, rx, ry, rgb, alpha=255):
    """Filled ellipse, centre/radii in buffer pixels."""
    if rx <= 0 or ry <= 0:
        return
    for dy in range(-ry, ry + 1):
        t = 1.0 - (dy * dy) / float(ry * ry)
        if t < 0:
            continue
        dx = int((rx * (t ** 0.5)) + 0.5)
        if alpha >= 255:
            hline(cx - dx, cx + dx, cy + dy, rgb)
        else:
            hline_alpha(cx - dx, cx + dx, cy + dy, rgb, alpha)


def fill_circle(cx, cy, r, rgb, alpha=255):
    fill_ellipse(cx, cy, r, r, rgb, alpha)


def fill_rect(x0, y0, x1, y1, rgb, alpha=255):
    for y in range(max(0, y0), min(SH, y1 + 1)):
        if alpha >= 255:
            hline(x0, x1, y, rgb)
        else:
            hline_alpha(x0, x1, y, rgb, alpha)


def fill_poly(points, rgb, alpha=255):
    """Scanline polygon fill. points: list of (x, y) buffer coords."""
    if len(points) < 3:
        return
    ys = [p[1] for p in points]
    y0, y1 = max(0, min(ys)), min(SH - 1, max(ys))
    n = len(points)
    for y in range(y0, y1 + 1):
        xs = []
        for i in range(n):
            x0, y0p = points[i]
            x1, y1p = points[(i + 1) % n]
            if (y0p <= y < y1p) or (y1p <= y < y0p):
                t = (y - y0p) / float(y1p - y0p)
                xs.append(int(x0 + t * (x1 - x0)))
        xs.sort()
        for j in range(0, len(xs) - 1, 2):
            if alpha >= 255:
                hline(xs[j], xs[j + 1], y, rgb)
            else:
                hline_alpha(xs[j], xs[j + 1], y, rgb, alpha)


def thick_line(x0, y0, x1, y1, width, rgb, alpha=255):
    """A line drawn as a chain of small discs (buffer coords)."""
    steps = max(abs(x1 - x0), abs(y1 - y0), 1)
    r = max(1, width // 2)
    for k in range(steps + 1):
        t = k / float(steps)
        x = int(x0 + t * (x1 - x0))
        y = int(y0 + t * (y1 - y0))
        fill_circle(x, y, r, rgb, alpha)


def arc_line(cx, cy, r, a0, a1, rgb, width=3, alpha=255):
    """Polyline arc (angles in radians)."""
    import math
    steps = max(8, int(abs(a1 - a0) * r / 6))
    prev = None
    for k in range(steps + 1):
        a = a0 + (a1 - a0) * k / float(steps)
        x = int(cx + r * math.cos(a))
        y = int(cy + r * math.sin(a))
        if prev is not None:
            thick_line(prev[0], prev[1], x, y, width, rgb, alpha)
        prev = (x, y)


def rounded_rect(x0, y0, x1, y1, r, rgb, alpha=255):
    fill_rect(x0 + r, y0, x1 - r, y1, rgb, alpha)
    fill_rect(x0, y0 + r, x1, y1 - r, rgb, alpha)
    fill_circle(x0 + r, y0 + r, r, rgb, alpha)
    fill_circle(x1 - r, y0 + r, r, rgb, alpha)
    fill_circle(x0 + r, y1 - r, r, rgb, alpha)
    fill_circle(x1 - r, y1 - r, r, rgb, alpha)


# ---------------------------------------------------------------- tiny font
# 5x7 glyphs for the box label (rows of 5 bits, MSB left).
FONT = {
    "F": [0b11111, 0b10000, 0b10000, 0b11110, 0b10000, 0b10000, 0b10000],
    "R": [0b11110, 0b10001, 0b10001, 0b11110, 0b10100, 0b10010, 0b10001],
    "A": [0b01110, 0b10001, 0b10001, 0b11111, 0b10001, 0b10001, 0b10001],
    "G": [0b01110, 0b10001, 0b10000, 0b10111, 0b10001, 0b10001, 0b01110],
    "I": [0b11111, 0b00100, 0b00100, 0b00100, 0b00100, 0b00100, 0b11111],
    "L": [0b10000, 0b10000, 0b10000, 0b10000, 0b10000, 0b10000, 0b11111],
    "E": [0b11111, 0b10000, 0b10000, 0b11110, 0b10000, 0b10000, 0b11111],
}


def draw_text(text, x, y, scale, rgb):
    """Draw uppercase text; (x, y) is the top-left, in buffer coords."""
    cx = x
    for ch in text:
        glyph = FONT.get(ch)
        if glyph is None:
            cx += 6 * scale
            continue
        for row, bits in enumerate(glyph):
            for col in range(5):
                if bits & (1 << (4 - col)):
                    fill_rect(cx + col * scale, y + row * scale,
                              cx + col * scale + scale - 1,
                              y + row * scale + scale - 1, rgb)
        cx += 6 * scale


# ---------------------------------------------------------------- scene
def draw_background():
    """Warm sunny gradient + soft sun glow + bokeh."""
    import math
    top = (255, 233, 201)
    bot = (255, 208, 158)
    for y in range(SH):
        t = y / float(SH - 1)
        rgb = tuple(int(top[c] + (bot[c] - top[c]) * t) for c in range(3))
        hline(0, SW - 1, y, rgb)
    # sun glow, top-left: concentric translucent warm-white discs
    for k in range(46, 0, -1):
        r = k * 14
        a = int(70 * (1 - k / 46.0) ** 1.5) + 8
        fill_circle(300, 220, r, (255, 246, 220), alpha=a)
    # bokeh bubbles, top-right
    for (bx, by, br, a) in ((1380, 260, 90, 42), (1480, 480, 60, 36),
                            (1240, 140, 55, 30), (1420, 760, 70, 26)):
        fill_circle(bx, by, br, (255, 240, 210), alpha=a)
    # faint floor line + rug
    fill_ellipse(800, 1420, 660, 150, RUG)
    fill_ellipse(800, 1410, 560, 118, RUG_IN)


def draw_box():
    """Open cardboard box the kitten sits in."""
    # soft shadow under the box
    fill_ellipse(800, 1440, 430, 60, (214, 150, 96), alpha=110)
    # open flaps
    fill_poly([(470, 1090), (300, 950), (430, 900), (560, 1040)], BOX_L)
    fill_poly([(1130, 1090), (1300, 950), (1170, 900), (1040, 1040)], BOX_L)
    # front face + side shading
    fill_rect(470, 1090, 1130, 1440, BOX)
    fill_rect(470, 1090, 1130, 1130, BOX_D)          # top rim shadow
    fill_rect(1040, 1090, 1130, 1440, BOX_D)         # right side shade
    fill_rect(760, 1090, 840, 1440, (190, 132, 84))  # centre tape strip
    fill_rect(470, 1090, 1130, 1104, (150, 100, 60))
    # interior opening (dark) — kitten emerges from here
    fill_ellipse(800, 1100, 330, 84, BOX_IN)
    fill_ellipse(800, 1092, 300, 66, (74, 44, 26))
    # FRAGILE label
    rounded_rect(700, 1230, 900, 1280, 10, LABEL)
    draw_text("FRAGILE", 724, 1242, 4, (255, 240, 220))


def draw_kitten():
    """Big-headed cream kitten, mid-yawn, paws over the box edge."""
    import math
    # ---- ears (behind head): rounded triangles, left one ginger
    fill_poly([(560, 640), (520, 480), (545, 430), (580, 455), (700, 540)],
              ORANGE)
    fill_poly([(1040, 640), (1080, 480), (1055, 430), (1020, 455),
               (900, 540)], CREAM)
    fill_poly([(595, 600), (560, 500), (568, 472), (590, 486), (655, 545)],
              PINK)
    fill_poly([(1005, 600), (1040, 500), (1032, 472), (1010, 486),
               (945, 545)], PINK)
    # ---- head
    fill_circle(800, 860, 300, CREAM)
    # head shading at the bottom
    fill_ellipse(800, 1000, 250, 120, CREAM_D, alpha=90)
    # small forehead tabby patch + stripes
    fill_ellipse(690, 590, 78, 56, ORANGE)
    # tabby stripes on the forehead patch
    for (sx, sy, ex, ey) in ((655, 545, 680, 590), (700, 538, 705, 592),
                             (745, 548, 730, 595)):
        thick_line(sx, sy, ex, ey, 9, ORANGE_D, alpha=200)
    # ---- eyes: big amber eyes, looking slightly up
    for ex in (660, 940):
        fill_ellipse(ex, 830, 68, 84, (255, 255, 255))
        fill_ellipse(ex, 830, 62, 78, AMBER)
        fill_ellipse(ex, 822, 34, 52, PUPIL)
        fill_circle(ex - 22, 800, 16, (255, 255, 255))
        fill_circle(ex + 24, 850, 8, (255, 255, 255))
    # ---- blush
    fill_ellipse(560, 990, 56, 30, PINK, alpha=120)
    fill_ellipse(1040, 990, 56, 30, PINK, alpha=120)
    # ---- nose + open-mouth yawn
    fill_poly([(770, 950), (830, 950), (800, 985)], NOSE)
    thick_line(800, 985, 800, 1010, 6, (180, 90, 80))
    fill_ellipse(800, 1040, 34, 44, (120, 50, 55))       # open mouth
    fill_ellipse(800, 1058, 22, 22, (240, 120, 120))     # tongue
    # ---- whiskers (shorter, tucked closer to the cheeks)
    for side in (-1, 1):
        bx = 800 + side * 130
        for (dy, spread) in ((-30, 150), (0, 165), (30, 150)):
            thick_line(bx, 990 + dy, bx + side * spread, 950 + dy * 2,
                       4, WHISKER, alpha=170)
    # ---- paws draped over the box edge
    for px in (600, 1000):
        fill_ellipse(px, 1140, 78, 62, CREAM)
        fill_ellipse(px, 1140, 78, 62, CREAM_D, alpha=60)
        for toe in (-28, 0, 28):
            thick_line(px + toe, 1170, px + toe, 1196, 4, (200, 170, 140),
                       alpha=200)
    # ---- red bow on the right ear
    fill_poly([(1005, 545), (925, 490), (925, 600)], BOW)
    fill_poly([(1005, 545), (1085, 490), (1085, 600)], BOW)
    fill_circle(1005, 545, 24, (200, 40, 55))


def draw_yarn():
    """Ball of yarn with a loose curling string, right of the box."""
    import math
    fill_circle(1300, 1400, 62, YARN)
    fill_circle(1300, 1400, 62, (255, 255, 255), alpha=40)
    arc_line(1300, 1400, 46, 0.4, 2.6, (210, 110, 130), width=6)
    arc_line(1300, 1400, 30, 2.2, 4.6, (210, 110, 130), width=6)
    arc_line(1300, 1400, 14, 4.4, 6.0, (210, 110, 130), width=6)
    # loose string curling toward the box
    pts = [(1250, 1440), (1180, 1470), (1120, 1450), (1080, 1410)]
    for a, b in zip(pts, pts[1:]):
        thick_line(a[0], a[1], b[0], b[1], 6, (210, 110, 130))


# ---------------------------------------------------------------- png
def chunk(ctype, data):
    out = struct.pack(">I", len(data)) + ctype + data
    out += struct.pack(">I", binascii.crc32(ctype + data) & 0xFFFFFFFF)
    return out


def encode_png(rgb_rows):
    """rgb_rows: list of bytes, one per row (W*3). Filter: Up (2)."""
    raw = bytearray()
    prev = bytes(W * 3)
    for row in rgb_rows:
        raw.append(2)  # filter Up
        cur = bytearray(W * 3)
        for i in range(W * 3):
            cur[i] = (row[i] - prev[i]) & 0xFF
        raw.extend(cur)
        prev = row
    ihdr = struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
            + chunk(b"IEND", b""))


def downsample():
    """Average each SxS block of the raster buffer into one RGB row."""
    rows = []
    for y in range(H):
        row = bytearray(W * 3)
        sy = y * S
        for x in range(W):
            sx = x * S
            r = g = b = 0
            for dy in range(S):
                base = ((sy + dy) * SW + sx) * 3
                for dx in range(S):
                    i = base + dx * 3
                    r += buf[i]
                    g += buf[i + 1]
                    b += buf[i + 2]
            n = S * S
            o = x * 3
            row[o] = r // n
            row[o + 1] = g // n
            row[o + 2] = b // n
        rows.append(bytes(row))
    return rows


def main():
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "entry.png")

    draw_background()
    draw_box()
    draw_kitten()
    draw_yarn()

    png = encode_png(downsample())
    with open(path, "wb") as f:
        f.write(png)

    # ---- self-check against the gate
    assert png[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG"
    size = len(png)
    assert size <= MAX_BYTES, f"PNG {size} bytes exceeds 1 MiB"
    print(f"wrote {path}: {W}x{H} PNG, {size} bytes "
          f"({size / 1024:.1f} KiB, limit 1048576)")
    print("gate: PASS (valid PNG, <=1024x1024, <=1 MiB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
