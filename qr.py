"""Small QR Code encoder (byte mode, error correction level M, versions 1-13). Standard library only.

    m = qr.encode("https://example.com/")   # list of rows of bools, True = dark
    qr.svg_path(m)  /  qr.png(m, scale=10)
"""
import struct
import zlib

# level M block layout per version: (blocks, total codewords per block, data codewords per block[, ...second group])
_RS = {1: (1, 26, 16), 2: (1, 44, 28), 3: (1, 70, 44), 4: (2, 50, 32), 5: (2, 67, 43), 6: (4, 43, 27), 7: (4, 49, 31),
       8: (2, 60, 38, 2, 61, 39), 9: (3, 58, 36, 2, 59, 37), 10: (4, 69, 43, 1, 70, 44), 11: (1, 80, 50, 4, 81, 51),
       12: (6, 58, 36, 2, 59, 37), 13: (8, 59, 37, 1, 60, 38), 14: (4, 64, 40, 5, 65, 41), 15: (5, 65, 41, 5, 66, 42)}

_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x; _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100: _x ^= 0x11D
for _i in range(255, 512): _EXP[_i] = _EXP[_i - 255]


def _mul(a, b):
    return 0 if a == 0 or b == 0 else _EXP[_LOG[a] + _LOG[b]]


def _rs_remainder(data, degree):
    gen = [1]
    for i in range(degree):
        nxt = [0] * (len(gen) + 1)
        for j, g in enumerate(gen):
            nxt[j] ^= g
            nxt[j + 1] ^= _mul(g, _EXP[i])
        gen = nxt
    rem = [0] * degree
    for b in data:
        f = b ^ rem[0]
        rem = rem[1:] + [0]
        for i in range(degree): rem[i] ^= _mul(gen[i + 1], f)
    return rem


def _layout(v):
    r = _RS[v]; groups = [(r[0], r[1], r[2])]
    if len(r) > 3: groups.append((r[3], r[4], r[5]))
    return groups


def _data_capacity(v):
    return sum(n * d for n, _t, d in _layout(v))


def _align_pos(v):
    if v == 1: return []
    size = v * 4 + 17; num = v // 7 + 2
    step = 26 if v == 32 else (v * 8 + num * 3 + 5) // (num * 4 - 4) * 2
    return [6] + [size - 7 - i * step for i in range(num - 2, -1, -1)]


def _bch(value, poly, bits_total, top):
    v = value << (bits_total - top)
    for i in range(top - 1, -1, -1):
        if (v >> (i + bits_total - top)) & 1: v ^= poly << i
    return (value << (bits_total - top)) | v


def _format_bits(mask):
    data = (0 << 3) | mask  # level M = 00
    rem = data << 10
    for i in range(14, 9, -1):
        if (rem >> i) & 1: rem ^= 0x537 << (i - 10)
    return ((data << 10) | rem) ^ 0x5412


def _version_bits(v):
    rem = v << 12
    for i in range(17, 11, -1):
        if (rem >> i) & 1: rem ^= 0x1F25 << (i - 12)
    return (v << 12) | rem


def _penalty(m):
    n = len(m); score = 0
    for grid in (m, [list(col) for col in zip(*m)]):
        for row in grid:
            run = 1
            for i in range(1, n):
                if row[i] == row[i - 1]:
                    run += 1
                    if i == n - 1 and run >= 5: score += run - 2
                else:
                    if run >= 5: score += run - 2
                    run = 1
            s = "".join("1" if x else "0" for x in row)
            score += 40 * (s.count("10111010000") + s.count("00001011101"))
    for y in range(n - 1):
        for x in range(n - 1):
            if m[y][x] == m[y][x + 1] == m[y + 1][x] == m[y + 1][x + 1]: score += 3
    dark = sum(sum(r) for r in m)
    score += 10 * (abs(dark * 20 - n * n * 10) // (n * n))
    return score


def encode(text):
    data = text.encode("utf-8")
    for v in range(1, 14):
        cc = 8 if v < 10 else 16
        if 4 + cc + 8 * len(data) <= _data_capacity(v) * 8: break
    else:
        raise ValueError("text too long for the QR encoder")
    bits = []
    def put(val, n): bits.extend((val >> i) & 1 for i in range(n - 1, -1, -1))
    put(0b0100, 4); put(len(data), cc)
    for b in data: put(b, 8)
    cap = _data_capacity(v) * 8
    put(0, min(4, cap - len(bits)))
    while len(bits) % 8: bits.append(0)
    cw = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = (0xEC, 0x11); i = 0
    while len(cw) < cap // 8: cw.append(pad[i % 2]); i += 1
    blocks = []; pos = 0; ecl = 0
    for n, total, d in _layout(v):
        ecl = total - d
        for _ in range(n):
            blocks.append(cw[pos:pos + d]); pos += d
    eccs = [_rs_remainder(b, ecl) for b in blocks]
    out = []
    for i in range(max(len(b) for b in blocks)):
        for b in blocks:
            if i < len(b): out.append(b[i])
    for i in range(ecl):
        for e in eccs: out.append(e[i])
    final = []
    for b in out: final.extend((b >> k) & 1 for k in range(7, -1, -1))

    size = v * 4 + 17
    mod = [[False] * size for _ in range(size)]; fn = [[False] * size for _ in range(size)]
    def setf(x, y, dark):
        if 0 <= x < size and 0 <= y < size: mod[y][x] = dark; fn[y][x] = True
    for i in range(size):
        setf(6, i, i % 2 == 0); setf(i, 6, i % 2 == 0)
    for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                d = max(abs(dx), abs(dy)); setf(cx + dx, cy + dy, d not in (2, 4))
    ap = _align_pos(v)
    for i, ay in enumerate(ap):
        for j, ax in enumerate(ap):
            if (i == 0 and j == 0) or (i == 0 and j == len(ap) - 1) or (i == len(ap) - 1 and j == 0): continue
            for dy in range(-2, 3):
                for dx in range(-2, 3): setf(ax + dx, ay + dy, max(abs(dx), abs(dy)) != 1)
    def draw_format(mask):
        fb = _format_bits(mask)
        for i in range(6): setf(8, i, bool((fb >> i) & 1))
        setf(8, 7, bool((fb >> 6) & 1)); setf(8, 8, bool((fb >> 7) & 1)); setf(7, 8, bool((fb >> 8) & 1))
        for i in range(9, 15): setf(14 - i, 8, bool((fb >> i) & 1))
        for i in range(8): setf(size - 1 - i, 8, bool((fb >> i) & 1))
        for i in range(8, 15): setf(8, size - 15 + i, bool((fb >> i) & 1))
        setf(8, size - 8, True)
    draw_format(0)
    if v >= 7:
        vb = _version_bits(v)
        for i in range(18):
            a, b = size - 11 + i % 3, i // 3; bit = bool((vb >> i) & 1)
            setf(a, b, bit); setf(b, a, bit)
    # data
    idx = 0; up = True; x = size - 1
    while x > 0:
        if x == 6: x -= 1
        for k in range(size):
            y = size - 1 - k if up else k
            for dx in (0, 1):
                xx = x - dx
                if not fn[y][xx]:
                    mod[y][xx] = bool(final[idx]) if idx < len(final) else False; idx += 1
        up = not up; x -= 2
    masks = [lambda x, y: (x + y) % 2 == 0, lambda x, y: y % 2 == 0, lambda x, y: x % 3 == 0, lambda x, y: (x + y) % 3 == 0,
             lambda x, y: (x // 3 + y // 2) % 2 == 0, lambda x, y: x * y % 2 + x * y % 3 == 0,
             lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0, lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0]
    best = None
    for mk, fnm in enumerate(masks):
        m = [[mod[y][x] ^ (not fn[y][x] and fnm(x, y)) for x in range(size)] for y in range(size)]
        # format bits depend on the mask: draw on a copy
        mod_tmp = [r[:] for r in m]
        fb = _format_bits(mk)
        def sf(x, y, d): mod_tmp[y][x] = d
        for i in range(6): sf(8, i, bool((fb >> i) & 1))
        sf(8, 7, bool((fb >> 6) & 1)); sf(8, 8, bool((fb >> 7) & 1)); sf(7, 8, bool((fb >> 8) & 1))
        for i in range(9, 15): sf(14 - i, 8, bool((fb >> i) & 1))
        for i in range(8): sf(size - 1 - i, 8, bool((fb >> i) & 1))
        for i in range(8, 15): sf(8, size - 15 + i, bool((fb >> i) & 1))
        sf(8, size - 8, True)
        sc = _penalty(mod_tmp)
        if best is None or sc < best[0]: best = (sc, mod_tmp)
    return best[1]


def svg_path(m, border=4):
    """One SVG path covering every dark module, as horizontal runs. Returns (path, size_with_border)."""
    n = len(m); parts = []
    for y, row in enumerate(m):
        x = 0
        while x < n:
            if row[x]:
                s = x
                while x < n and row[x]: x += 1
                parts.append("M%d %dh%dv1h-%dz" % (s + border, y + border, x - s, x - s))
            else: x += 1
    return "".join(parts), n + 2 * border


def svg_file(m, border=4, title=""):
    d, n = svg_path(m, border)
    return ('<?xml version="1.0" encoding="UTF-8"?><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" width="%d" height="%d" shape-rendering="crispEdges">'
            '<rect width="100%%" height="100%%" fill="#fff"/><path d="%s" fill="#000"/></svg>' % (n, n, n * 10, n * 10, d)).encode()


def png(m, scale=10, border=4):
    n = len(m); size = (n + 2 * border) * scale
    rows = []
    for py in range(size):
        y = py // scale - border
        line = bytearray([255]) * size
        if 0 <= y < n:
            row = m[y]
            for x in range(n):
                if row[x]:
                    a = (x + border) * scale
                    line[a:a + scale] = bytes(scale)
        rows.append(b"\x00" + bytes(line))
    raw = zlib.compress(b"".join(rows), 9)
    def chunk(t, d): return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 0, 0, 0, 0)) + chunk(b"IDAT", raw) + chunk(b"IEND", b"")
