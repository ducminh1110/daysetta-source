#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Rewrite the PAC instructions of the arm64e Mach-O files under a mounted volume (outside the dyld shared cache).

    pacdisk_macho.py ROOT [--apply] [--skip PATH ...] [--limit N]

Per file: the arm64e slice's sections marked as instructions, through pacdisk_cache.rewrite_all (the same one-for-one
rewrite as pacnull.h, plus LDRAA/LDRAB). Without --apply only counts. A file whose data the host driver cannot write in
place (APFS-compressed: decmpfs) is replaced by an uncompressed copy of the same name, mode, owner and times
(written beside it, then renamed). The code signature covers the old bytes; its CDHash does not change (xnu-patches/0009
makes the kernel skip page-hash verdicts).
"""
import os, struct, sys, time
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pacdisk_cache as pc

SEC_INSN = 0x80000000 | 0x400
CPU_ARM64 = 0x0100000C


def slices(buf):
    magic = struct.unpack_from('>I', buf, 0)[0]
    if magic == 0xCAFEBABE:
        n = struct.unpack_from('>I', buf, 4)[0]
        for i in range(min(n, 8)):
            cpu, sub, off, size, _al = struct.unpack_from('>iiIII', buf, 8 + i * 20)
            yield cpu & 0xFFFFFFFF, sub & 0xFFFFFFFF, off, size
    elif struct.unpack_from('<I', buf, 0)[0] == 0xFEEDFACF:
        cpu, sub = struct.unpack_from('<ii', buf, 4)
        yield cpu & 0xFFFFFFFF, sub & 0xFFFFFFFF, 0, None


def code_ranges(fd, base):
    """(file offset, size) of the instruction sections of the Mach-O at file offset base."""
    h = os.pread(fd, 32, base)
    if len(h) < 32 or struct.unpack_from('<I', h, 0)[0] != 0xFEEDFACF:
        return []
    ncmds, sizeofcmds = struct.unpack_from('<II', h, 16)
    lc = os.pread(fd, sizeofcmds, base + 32)
    out, at = [], 0
    for _ in range(ncmds):
        cmd, size = struct.unpack_from('<II', lc, at)
        if cmd == 0x19:
            n, = struct.unpack_from('<I', lc, at + 64)
            for s in range(n):
                sn, sg, sa, ss, so, al, ro, nr, fl, r1, r2, r3 = struct.unpack_from('<16s16sQQ8I', lc, at + 72 + s * 80)
                if fl & SEC_INSN and ss and so:
                    out.append((base + so, ss))
        at += size
    return out


def is_arm64e(cpu, sub):
    return cpu == CPU_ARM64 and (sub & 0xFF) == 2


def main():
    args = sys.argv[1:]
    apply = '--apply' in args
    limit = int(args[args.index('--limit') + 1]) if '--limit' in args else None
    skips = [args[i + 1] for i, a in enumerate(args) if a == '--skip']
    root = [a for a in args if not a.startswith('--') and not a.isdigit() and a not in skips][0]
    jobs = int(args[args.index('--jobs') + 1]) if '--jobs' in args else min(8, os.cpu_count() or 1)
    root = [a for a in args if not a.startswith('--') and not a.isdigit() and a not in skips and a != str(jobs)][0]
    nfiles = nmacho = nchanged = ncompressed = nreplaced = nerr = 0
    words = changed = 0
    big = []
    t0 = time.time()
    paths = []
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if os.path.join(dp, d) not in skips]
        for fn in fns:
            paths.append(os.path.join(dp, fn))
    # The rewrite itself (reading, finding the code, numpy) runs in `jobs` processes; the writes stay in this one, in order: the
    # Linux APFS driver's writes are experimental and are not made from several processes at once.
    def handle(r):
        nonlocal nfiles, nmacho, nchanged, nreplaced, nerr, words, changed
        if r is None: return
        kind, p, st, fchg, w, data = r
        if kind == 'err':
            nerr += 1
            if nerr <= 5: print('error', p, fchg)
            return
        nfiles += 1
        if kind == 'skip': return
        nmacho += 1; words += w
        if fchg:
            changed += fchg; nchanged += 1
            if apply: nreplaced += write_file(p, st, data)
            big.append((fchg, p))
    if limit or jobs <= 1:
        for p in paths:
            handle(analyze(p, apply))
            if limit and nmacho >= limit: break
    else:
        import multiprocessing, functools
        job = functools.partial(analyze, apply=apply)	# state is passed, not inherited: Python 3.14 starts workers with forkserver
        with multiprocessing.Pool(jobs) as pool:
            for i in range(0, len(paths), 96):      # a batch at a time: bounds the memory of results waiting to be written
                for r in pool.map(job, paths[i:i + 96], chunksize=4):
                    handle(r)
    big.sort(reverse=True)
    print(f'{nfiles} files, {nmacho} arm64e Mach-O, {nchanged} with PAC words ({nreplaced} replaced by an uncompressed copy), '
          f'{changed} words rewritten of {words} instruction words, {nerr} errors, {"APPLIED" if apply else "dry run"}, {time.time() - t0:.0f} s ({jobs} processes)')
    for n, p in big[:12]:
        print(f'  {n:8d} {p}')


def analyze(p, apply):
    """One file: ('skip'|'macho'|'err', path, stat, changed words, instruction words, new bytes or None)."""
    try:
        st = os.lstat(p)
        if not os.path.isfile(p) or os.path.islink(p) or st.st_size < 4096:
            return None
        fd = os.open(p, os.O_RDONLY)
        head = os.pread(fd, 4096, 0)
        sl = [s for s in slices(head) if is_arm64e(s[0], s[1])]
        if not sl:
            os.close(fd)
            return ('skip', p, st, 0, 0, None)
        cpu, sub, off, size = sl[0]
        rngs = code_ranges(fd, off)
        data = bytearray(os.pread(fd, st.st_size, 0)) if apply else None
        fchg = words = 0
        for o, s in rngs:
            s -= s % 4
            buf = os.pread(fd, s, o)
            w = np.frombuffer(buf, dtype='<u4')
            new, n = pc.rewrite_all(w)
            words += len(w)
            if n:
                fchg += n
                if apply:
                    data[o:o + s] = new.astype('<u4').tobytes()
        os.close(fd)
        return ('macho', p, st, fchg, words, bytes(data) if (apply and fchg) else None)
    except Exception as e:
        return ('err', p, None, e, 0, None)


def write_file(p, st, data):
    """In place when the host driver can write the file; else (APFS-compressed files: EOPNOTSUPP) an uncompressed copy of the
    same name, mode, owner and times, written beside it and renamed over it. Returns 1 when the file was replaced."""
    try:
        fd = os.open(p, os.O_WRONLY)
    except OSError as e:
        if e.errno != 95:
            raise
        fd = -1
    if fd >= 0:
        rfd = os.open(p, os.O_RDONLY)
        old = os.pread(rfd, len(data), 0)
        os.close(rfd)
        for s in range(0, len(data), 4096):
            if data[s:s + 4096] != old[s:s + 4096]:
                os.pwrite(fd, data[s:s + 4096], s)
        os.fsync(fd)
        os.close(fd)
        return 0
    tmp = p + '.pacdisk.tmp'
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, st.st_mode & 0o7777)
    os.write(fd, data)
    os.fsync(fd)
    os.close(fd)
    os.chown(tmp, st.st_uid, st.st_gid)
    os.chmod(tmp, st.st_mode & 0o7777)
    os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns))
    for x in os.listxattr(p):
        if x != 'com.apple.decmpfs':
            try:
                os.setxattr(tmp, x, os.getxattr(p, x))
            except OSError:
                pass
    os.replace(tmp, p)
    return 1


if __name__ == '__main__':
    main()
