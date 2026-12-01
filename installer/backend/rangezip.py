# SPDX-License-Identifier: GPL-2.0-only
"""A zip file read over HTTP with Range requests: list an IPSW's members and pull single files (or a byte range of one)
without downloading the whole 25 GB archive."""
import io, urllib.request, zipfile


class RangeFile(io.RawIOBase):
    def __init__(self, url, timeout=60):
        self.url, self.timeout, self.pos = url, timeout, 0
        req = urllib.request.Request(url, method='HEAD')
        with urllib.request.urlopen(req, timeout=timeout) as r:
            self.size = int(r.headers['Content-Length'])
            self.ranges = 'bytes' in r.headers.get('Accept-Ranges', '')
        self.reads = 0

    def seekable(self): return True
    def readable(self): return True
    def tell(self): return self.pos

    def seek(self, off, whence=0):
        self.pos = off if whence == 0 else self.pos + off if whence == 1 else self.size + off
        return self.pos

    def read(self, n=-1):
        if n < 0 or self.pos + n > self.size: n = self.size - self.pos
        if n <= 0: return b''
        req = urllib.request.Request(self.url, headers={'Range': 'bytes=%d-%d' % (self.pos, self.pos + n - 1)})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            data = r.read()
        self.pos += len(data); self.reads += 1
        return data

    def readinto(self, b):
        d = self.read(len(b)); b[:len(d)] = d; return len(d)


def open_ipsw(url):
    f = RangeFile(url)
    return zipfile.ZipFile(f), f
