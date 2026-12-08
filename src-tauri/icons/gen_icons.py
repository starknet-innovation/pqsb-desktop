#!/usr/bin/env python3
"""Writes the app's icons. Deterministic: the same bytes on every run and machine (zlib level 9, no timestamps).

    python3 src-tauri/icons/gen_icons.py      # writes beside itself
"""
import os
import struct
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))


def pixel(x, y, n):
    """A rounded dark tile with a keyhole: body circle and a tapered slot."""
    u, v = (x + 0.5) / n, (y + 0.5) / n
    r = 0.22                                             # corner radius
    dx, dy = max(r - u, 0, u - (1 - r)), max(r - v, 0, v - (1 - r))
    if dx * dx + dy * dy > r * r: return (0, 0, 0, 0)
    bg = (22, 27, 34, 255)
    ring = (u - 0.5) ** 2 + (v - 0.5) ** 2
    if 0.34 ** 2 < ring <= 0.40 ** 2: return (247, 147, 26, 255)
    if (u - 0.5) ** 2 + (v - 0.42) ** 2 <= 0.105 ** 2: return (240, 242, 245, 255)
    if 0.42 <= v <= 0.70 and abs(u - 0.5) <= 0.035 + 0.045 * (v - 0.42) / 0.28: return (240, 242, 245, 255)
    return bg


def png(n):
    raw = bytearray()
    for y in range(n):
        raw.append(0)
        for x in range(n): raw.extend(pixel(x, y, n))

    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xFFFFFFFF)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', n, n, 8, 6, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(bytes(raw), 9)) + chunk(b'IEND', b''))


def write(name, data):
    with open(os.path.join(HERE, name), 'wb') as f: f.write(data)


def main():
    p = {n: png(n) for n in (16, 32, 48, 128, 256, 512)}
    write('32x32.png', p[32]); write('128x128.png', p[128]); write('128x128@2x.png', p[256]); write('icon.png', p[512])
    sizes = (16, 32, 48, 256)                            # .ico with PNG entries
    head, body, at = struct.pack('<HHH', 0, 1, len(sizes)), b'', 6 + 16 * len(sizes)
    for n in sizes:
        head += struct.pack('<BBBBHHII', n % 256, n % 256, 0, 0, 1, 32, len(p[n]), at)
        body += p[n]; at += len(p[n])
    write('icon.ico', head + body)
    parts = b''.join(k + struct.pack('>I', 8 + len(p[n])) + p[n] for k, n in ((b'ic07', 128), (b'ic08', 256), (b'ic09', 512)))
    write('icon.icns', b'icns' + struct.pack('>I', 8 + len(parts)) + parts)


if __name__ == '__main__':
    main()
