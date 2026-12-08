#!/usr/bin/env python3
"""Fetches the pinned python-build-standalone runtime for a target and unpacks it.

    fetch_python.py TARGET DEST [--cache DIR]

TARGET is a Rust-style triple (aarch64-apple-darwin, x86_64-unknown-linux-gnu, x86_64-pc-windows-msvc). The archive's
SHA-256 must equal the one in repro/pins.env, or nothing is unpacked. DEST becomes the runtime's root (bin/python3 on
Unix, python.exe on Windows). Parts the app never uses (tests, Tk, IDLE, pip, headers) are left out.
"""
import hashlib
import os
import shutil
import sys
import tarfile
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
SKIP_DIRS = ('test', 'tests', 'idlelib', 'tkinter', 'turtledemo', 'ensurepip', 'site-packages', '__pycache__',
             'lib2to3', 'idle_test')
SKIP_TOP = ('include', 'share', 'tcl', 'Scripts', 'libs')


def pins():
    out = {}
    with open(os.path.join(HERE, 'pins.env')) as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                k, v = line.split('=', 1)
                out[k] = v.strip('"')
    return out


def wanted(name):
    """Whether a member of the archive (python/...) is kept."""
    parts = name.split('/')[1:]
    if not parts: return False
    if parts[0] in SKIP_TOP: return False
    if any(p in SKIP_DIRS for p in parts): return False
    base = parts[-1]
    if base.endswith(('.pyc', '.a', '.lib', '.pdb')): return False
    if parts[0] == 'bin' and not base.startswith('python'): return False       # pip, idle, pydoc, 2to3
    if base.startswith(('libtcl', 'libtk', 'tcl', 'tk')) or '_tkinter' in base: return False
    return True


def main():
    if len(sys.argv) < 3: sys.exit(__doc__)
    target, dest = sys.argv[1], os.path.abspath(sys.argv[2])
    cache = os.path.abspath(sys.argv[sys.argv.index('--cache') + 1]) if '--cache' in sys.argv else os.path.join(HERE, '.cache')
    p = pins()
    want = p.get('PYTHON_SHA256_' + target.replace('-', '_'))
    if not want: sys.exit(f'no pinned Python for {target}')
    name = f'cpython-{p["PYTHON_VERSION"]}+{p["PYTHON_RELEASE"]}-{target}-install_only_stripped.tar.gz'
    url = f'https://github.com/astral-sh/python-build-standalone/releases/download/{p["PYTHON_RELEASE"]}/{name.replace("+", "%2B")}'
    os.makedirs(cache, exist_ok=True)
    path = os.path.join(cache, name)
    if not os.path.exists(path):
        tmp = path + '.part'
        with urllib.request.urlopen(url) as r, open(tmp, 'wb') as f: shutil.copyfileobj(r, f)
        os.replace(tmp, path)
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''): h.update(block)
    if h.hexdigest() != want:
        os.remove(path)
        sys.exit(f'{name}: SHA-256 {h.hexdigest()} is not the pinned {want}')
    if os.path.exists(dest): shutil.rmtree(dest)
    os.makedirs(dest)
    with tarfile.open(path) as t:
        for m in t:
            if not (m.isfile() or m.issym() or m.isdir()) or not wanted(m.name): continue
            rel = m.name.split('/', 1)[1]
            if rel.startswith(('/', '..')) or '/../' in rel: sys.exit(f'unsafe path in archive: {m.name}')
            out = os.path.join(dest, rel)
            if m.isdir():
                os.makedirs(out, exist_ok=True)
            elif m.issym():
                os.makedirs(os.path.dirname(out), exist_ok=True)
                if os.path.isabs(m.linkname) or '..' in m.linkname.split('/'): sys.exit(f'unsafe link in archive: {m.name}')
                os.symlink(m.linkname, out)
            else:
                os.makedirs(os.path.dirname(out), exist_ok=True)
                with t.extractfile(m) as src, open(out, 'wb') as dst: shutil.copyfileobj(src, dst)
                os.chmod(out, 0o755 if m.mode & 0o100 else 0o644)
    print(f'{name}: verified, unpacked to {dest}')


if __name__ == '__main__':
    main()
