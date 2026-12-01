# SPDX-License-Identifier: GPL-2.0-only
"""Which macOS restore images (IPSW) exist: Apple's own CDN URLs, as listed by the public firmware database for the
virtual Apple silicon Mac (VirtualMac2,1) that xnulinux presents."""
import json, urllib.request

API = 'https://api.ipsw.me/v4/device/VirtualMac2,1?type=ipsw'


def fetch(timeout=20):
    req = urllib.request.Request(API, headers={'User-Agent': 'daysetta-installer'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        fw = json.load(r).get('firmwares', [])
    out = []
    for f in fw:
        if not f.get('url', '').startswith('https://updates.cdn-apple.com/'): continue
        out.append({'version': f['version'], 'build': f['buildid'], 'size': f.get('filesize') or 0, 'url': f['url'], 'sha1': f.get('sha1sum') or '',
                    'signed': bool(f.get('signed')), 'date': (f.get('releasedate') or '')[:10]})
    return out


def supported(fw):
    """Only macOS 27.2 (26B123) can be built: that is the version the image builder's configuration (Droid-VM) and the kernel
    patches are made for. The rest of Apple's list is shown, but not selectable."""
    for f in fw: f['tested'] = f['build'] == '26B123'
    return fw


if __name__ == '__main__':
    for f in supported(fetch())[:6]: print(f['version'], f['build'], f['size'], f['tested'], f['url'][:80])
