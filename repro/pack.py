#!/usr/bin/env python3
"""Packs a directory into an archive whose bytes depend only on the files' paths, contents and executable bits.

    pack.py DIR OUT.tar.gz|OUT.zip     writes the archive, OUT.sha256 and OUT.tree.txt
    pack.py --tree DIR                 prints the tree hash only

Entries are sorted; owners, groups and times are fixed (SOURCE_DATE_EPOCH, 0 if unset); modes are 0755 for
directories and executables and 0644 otherwise. The tree hash is the SHA-256 of the sorted lines
"<mode> <sha256 or link target> <path>": it does not depend on the archive format or on this script's Python, so it
is the figure to compare when two archives differ only in compression.
"""
import gzip
import hashlib
import io
import os
import stat
import sys
import tarfile
import zipfile

EPOCH = int(os.environ.get('SOURCE_DATE_EPOCH', '0'))


def entries(root):
    """[(relative path with /, kind, mode, absolute path)] sorted by path; kind is 'd', 'f' or 'l'."""
    out = []
    for base, dirs, files in os.walk(root):
        dirs.sort()
        for d in list(dirs):
            p = os.path.join(base, d)
            if os.path.islink(p): files.append(d); dirs.remove(d)
            else: out.append((os.path.relpath(p, root).replace(os.sep, '/'), 'd', 0o755, p))
        for f in files:
            p = os.path.join(base, f)
            rel = os.path.relpath(p, root).replace(os.sep, '/')
            if os.path.islink(p): out.append((rel, 'l', 0o777, p))
            else: out.append((rel, 'f', 0o755 if os.stat(p).st_mode & stat.S_IXUSR or rel.endswith(('.exe', '.dll')) else 0o644, p))
    return sorted(out)


def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''): h.update(block)
    return h.hexdigest()


def tree(root):
    lines = []
    for rel, kind, mode, p in entries(root):
        what = 'dir' if kind == 'd' else ('-> ' + os.readlink(p)) if kind == 'l' else sha(p)
        lines.append(f'{mode:04o} {what} {rel}')
    text = '\n'.join(lines) + '\n'
    return hashlib.sha256(text.encode()).hexdigest(), text


def pack_tar(root, out, top):
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode='w', format=tarfile.PAX_FORMAT) as t:
        for rel, kind, mode, p in [(top, 'd', 0o755, root)] + [(f'{top}/{r}', k, m, p) for r, k, m, p in entries(root)]:
            i = tarfile.TarInfo(rel)
            i.mtime, i.uid, i.gid, i.uname, i.gname, i.mode = EPOCH, 0, 0, '', '', mode
            if kind == 'd': i.type = tarfile.DIRTYPE; t.addfile(i)
            elif kind == 'l': i.type = tarfile.SYMTYPE; i.linkname = os.readlink(p); t.addfile(i)
            else:
                i.size = os.path.getsize(p)
                with open(p, 'rb') as f: t.addfile(i, f)
    with open(out, 'wb') as f:
        with gzip.GzipFile(filename='', mode='wb', fileobj=f, compresslevel=9, mtime=0) as g: g.write(raw.getvalue())


def pack_zip(root, out, top):
    when = (1980, 1, 1, 0, 0, 0)
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for rel, kind, mode, p in entries(root):
            if kind == 'l': sys.exit(f'{rel}: a link cannot go in the zip')
            i = zipfile.ZipInfo(f'{top}/{rel}' + ('/' if kind == 'd' else ''), when)
            i.create_system = 3
            i.external_attr = ((stat.S_IFDIR if kind == 'd' else stat.S_IFREG) | mode) << 16
            if kind == 'd': z.writestr(i, b'')
            else:
                i.compress_type = zipfile.ZIP_DEFLATED
                with open(p, 'rb') as f: z.writestr(i, f.read(), compresslevel=9)


def main():
    a = sys.argv[1:]
    if len(a) == 2 and a[0] == '--tree':
        print(tree(a[1])[0]); return
    if len(a) != 2: sys.exit(__doc__)
    root, out = os.path.abspath(a[0]), os.path.abspath(a[1])
    top = os.path.basename(root)
    (pack_zip if out.endswith('.zip') else pack_tar)(root, out, top)
    digest, text = tree(root)
    with open(out + '.tree.txt', 'w') as f: f.write(text)
    with open(out + '.sha256', 'w') as f: f.write(f'{sha(out)}  {os.path.basename(out)}\n')
    print(f'{os.path.basename(out)}\n  sha256  {sha(out)}\n  tree    {digest}')


if __name__ == '__main__':
    main()
