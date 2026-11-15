"""Draws the program's icon (icon.ico) - no picture files and no extra packages: a camera's lens in the two teams'
colours on a dark tile.

    python make_icon.py [icon.ico]

The .ico holds 16, 24, 32, 48 and 64 pixel pictures as plain bitmaps and a 256 pixel one as PNG, which is how
Windows wants them.
"""
import math
import os
import struct
import sys
import zlib

BLUE, ORANGE, WHITE, TILE = (58, 160, 255), (255, 138, 42), (245, 247, 250), (16, 21, 31)
SAMPLES = 4   # each pixel is the average of SAMPLES x SAMPLES points: smooth edges


def colour_at(x, y):
    """(r, g, b, a) of the picture at a point; the picture is 1 x 1, its middle at (0.5, 0.5)."""
    dx, dy = x - 0.5, y - 0.5
    # the tile: a square with rounded corners
    half, corner = 0.46, 0.13
    qx, qy = abs(dx) - (half - corner), abs(dy) - (half - corner)
    outside = math.hypot(max(qx, 0.0), max(qy, 0.0)) + min(max(qx, qy), 0.0) - corner
    if outside > 0:
        return (0, 0, 0, 0)
    r = math.hypot(dx, dy)
    if r < 0.075:                                   # the middle of the lens
        return (*WHITE, 255)
    if 0.20 <= r <= 0.31:                           # the ring: blue on the left, orange on the right
        if abs(dx) < 0.022:
            return (*TILE, 255)                     # (a gap between the two halves)
        return (*(BLUE if dx < 0 else ORANGE), 255)
    # a viewfinder's corners
    ax, ay = abs(dx), abs(dy)
    if 0.345 <= max(ax, ay) <= 0.385 and min(ax, ay) >= 0.235 and max(ax, ay) <= 0.385:
        return (*WHITE, 255)
    return (*TILE, 255)


def picture(size):
    """size x size pixels as rows of (r, g, b, a)"""
    rows = []
    for py in range(size):
        row = []
        for px in range(size):
            acc = [0.0, 0.0, 0.0, 0.0]
            for sy in range(SAMPLES):
                for sx in range(SAMPLES):
                    r, g, b, a = colour_at((px + (sx + 0.5) / SAMPLES) / size, (py + (sy + 0.5) / SAMPLES) / size)
                    acc[0] += r * a
                    acc[1] += g * a
                    acc[2] += b * a
                    acc[3] += a
            n = SAMPLES * SAMPLES
            if acc[3] == 0:
                row.append((0, 0, 0, 0))
            else:
                row.append((round(acc[0] / acc[3]), round(acc[1] / acc[3]), round(acc[2] / acc[3]), round(acc[3] / n)))
        rows.append(row)
    return rows


def as_png(rows):
    size = len(rows)
    raw = b"".join(b"\0" + bytes(v for px in row for v in px) for row in rows)

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def as_bitmap(rows):
    """An icon's bitmap: a header that counts the picture twice as high (the picture and its mask), the pixels
    from the bottom row up as blue, green, red, alpha, then a mask of one bit a pixel (all clear: alpha decides)."""
    size = len(rows)
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, 0, 0, 0, 0, 0)
    pixels = b"".join(bytes(v for (r, g, b, a) in row for v in (b, g, r, a)) for row in reversed(rows))
    mask = b"\0" * (((size + 31) // 32) * 4) * size
    return header + pixels + mask


def main(path):
    images = []
    for size in (16, 24, 32, 48, 64, 256):
        rows = picture(size)
        images.append((size, as_png(rows) if size == 256 else as_bitmap(rows)))
    out = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    for size, data in images:
        out += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    with open(path, "wb") as f:
        f.write(out + b"".join(data for _size, data in images))
    print(f"wrote {path} ({os.path.getsize(path)} bytes)")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.ico"))
