"""Minimal QR Code generator (byte mode, error correction L, versions 1-5).

Enough for a short URL such as http://192.168.1.20:5000/ (up to 106 bytes).
No third-party packages are needed.
"""
import re

# (version, data codewords, error-correction codewords), ECC level L, one block
_VERSIONS = ((1, 19, 7), (2, 34, 10), (3, 55, 15), (4, 80, 20), (5, 108, 26))

_MASKS = (
    lambda x, y: (x + y) % 2 == 0,
    lambda x, y: y % 2 == 0,
    lambda x, y: x % 3 == 0,
    lambda x, y: (x + y) % 3 == 0,
    lambda x, y: (x // 3 + y // 2) % 2 == 0,
    lambda x, y: x * y % 2 + x * y % 3 == 0,
    lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0,
    lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0,
)


def _gmul(a, b):
    r = 0
    while b:
        if b & 1:
            r ^= a
        a <<= 1
        if a & 0x100:
            a ^= 0x11D
        b >>= 1
    return r


def _rs_remainder(data, n):
    gen = [0] * (n - 1) + [1]
    root = 1
    for _ in range(n):
        for j in range(n):
            gen[j] = _gmul(gen[j], root)
            if j + 1 < n:
                gen[j] ^= gen[j + 1]
        root = _gmul(root, 2)
    res = [0] * n
    for b in data:
        factor = b ^ res.pop(0)
        res.append(0)
        for i in range(n):
            res[i] ^= _gmul(gen[i], factor)
    return res


def _penalty(m):
    n = len(m)
    p = 0
    lines = [''.join('1' if v else '0' for v in row) for row in m]
    lines += [''.join(lines[y][x] for y in range(n)) for x in range(n)]
    for s in lines:
        p += sum(3 + len(g.group()) - 5 for g in re.finditer(r'(.)\1{4,}', s))
        p += 40 * len(re.findall('(?=10111010000|00001011101)', s))
    for y in range(n - 1):
        for x in range(n - 1):
            if m[y][x] == m[y][x + 1] == m[y + 1][x] == m[y + 1][x + 1]:
                p += 3
    dark = sum(map(sum, m))
    total = n * n
    p += 10 * (-(-abs(dark * 20 - total * 10) // total) - 1)
    return p


def make_qr(text):
    """Return the QR code as a list of rows of booleans (True = dark)."""
    raw = text.encode('utf-8')
    for ver, dcw, ecw in _VERSIONS:
        if len(raw) <= dcw - 2:
            break
    else:
        raise ValueError('text is too long for this QR generator')

    bits = []

    def put(val, n):
        bits.extend((val >> i) & 1 for i in range(n - 1, -1, -1))

    put(0b0100, 4)
    put(len(raw), 8)
    for b in raw:
        put(b, 8)
    put(0, min(4, dcw * 8 - len(bits)))
    put(0, -len(bits) % 8)
    pad = 0xEC
    while len(bits) < dcw * 8:
        put(pad, 8)
        pad ^= 0xEC ^ 0x11
    data = [int(''.join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    codewords = data + _rs_remainder(data, ecw)
    allbits = [(c >> i) & 1 for c in codewords for i in range(7, -1, -1)]

    size = ver * 4 + 17
    base = [[False] * size for _ in range(size)]
    fn = [[False] * size for _ in range(size)]

    def setf(x, y, v):
        base[y][x] = v
        fn[y][x] = True

    for i in range(size):
        setf(6, i, i % 2 == 0)
        setf(i, 6, i % 2 == 0)
    for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                x, y = cx + dx, cy + dy
                if 0 <= x < size and 0 <= y < size:
                    setf(x, y, max(abs(dx), abs(dy)) not in (2, 4))
    if ver >= 2:
        c = size - 7
        for dy in range(-2, 3):
            for dx in range(-2, 3):
                setf(c + dx, c + dy, max(abs(dx), abs(dy)) != 1)

    def draw_format(m, mask, mark):
        d = (1 << 3) | mask  # ECC level L = 01
        rem = d
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        fb = ((d << 10) | rem) ^ 0x5412

        def s(x, y, v):
            m[y][x] = v
            if mark:
                fn[y][x] = True

        g = lambda i: (fb >> i) & 1 == 1
        for i in range(6):
            s(8, i, g(i))
        s(8, 7, g(6))
        s(8, 8, g(7))
        s(7, 8, g(8))
        for i in range(9, 15):
            s(14 - i, 8, g(i))
        for i in range(8):
            s(size - 1 - i, 8, g(i))
        for i in range(8, 15):
            s(8, size - 15 + i, g(i))
        s(8, size - 8, True)

    draw_format(base, 0, True)

    k = 0
    right = size - 1
    while right >= 1:
        if right == 6:
            right = 5
        upward = ((right + 1) & 2) == 0
        for vert in range(size):
            y = size - 1 - vert if upward else vert
            for j in range(2):
                x = right - j
                if not fn[y][x] and k < len(allbits):
                    base[y][x] = allbits[k] == 1
                    k += 1
        right -= 2

    best, best_pen = None, None
    for mask, fnc in enumerate(_MASKS):
        m = [row[:] for row in base]
        for y in range(size):
            for x in range(size):
                if not fn[y][x] and fnc(x, y):
                    m[y][x] = not m[y][x]
        draw_format(m, mask, False)
        pen = _penalty(m)
        if best is None or pen < best_pen:
            best, best_pen = m, pen
    return best


def qr_svg(text, border=4):
    """SVG markup (dark modules on white) for embedding in an HTML page."""
    m = make_qr(text)
    n = len(m)
    d = ''.join(
        'M%d,%dh1v1h-1z' % (x + border, y + border)
        for y in range(n) for x in range(n) if m[y][x]
    )
    s = n + 2 * border
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" '
        'shape-rendering="crispEdges" role="img" aria-label="QR code">'
        '<rect width="100%%" height="100%%" fill="#fff"/>'
        '<path d="%s" fill="#000"/></svg>' % (s, s, d)
    )


def qr_console(text, border=2):
    """Text rendering for a DARK terminal (light modules drawn as blocks)."""
    m = make_qr(text)
    n = len(m)
    rows = []
    for y in range(-border, n + border):
        row = ''
        for x in range(-border, n + border):
            dark = 0 <= x < n and 0 <= y < n and m[y][x]
            row += '  ' if dark else '\u2588\u2588'
        rows.append(row)
    return '\n'.join(rows)
