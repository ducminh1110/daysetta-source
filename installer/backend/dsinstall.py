#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""DaySetta installer engine: stages, progress and time estimate, and the HTTP API the installer UI talks to.

    dsinstall.py [--port 8600] [--demo] [--target IMAGE_OR_DISK] [--ui DIR]

Stages (each one reports 0..1 and a line of detail): partition, base (the Linux base system), download (the macOS restore
image, only the parts that are needed, resumable), extract, restore (the macOS volumes), patch (what this CPU needs),
configure (account, graphics type, Configurator), boot (UEFI boot entry), finish. --demo runs every stage as a timed
simulation without touching any disk: the UI can be tried on any machine.
Preflight checks every tool the real stages need BEFORE anything is written, so a missing piece never leaves a wiped disk.
"""
import json, os, shutil, subprocess, sys, threading, time, traceback, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe as probe_mod, feed as feed_mod, stages as stages_mod

HERE = os.path.dirname(os.path.abspath(__file__))


class Install:
    """One installation run: the stage list, the state the UI polls, and the thread that runs the stages."""

    def __init__(self, demo, ui_dir):
        self.demo, self.ui_dir = demo, ui_dir
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        self.state = {'phase': 'idle', 'stages': [dict(s, status='pending', frac=0.0, detail='') for s in stages_mod.STAGES], 'current': None,
                      'overall': 0.0, 'eta_s': None, 'elapsed_s': 0, 'log': [], 'error': None}
        self.t0 = None; self.cancel = False; self.cfg = None

    def log(self, msg):
        with self.lock:
            self.state['log'] = (self.state['log'] + [time.strftime('%H:%M:%S ') + msg])[-200:]

    # progress callback given to a stage
    def set(self, idx, frac, detail=''):
        with self.lock:
            s = self.state['stages'][idx]
            s['frac'] = max(0.0, min(1.0, frac))
            if detail: s['detail'] = detail
            self._update()

    def _update(self):
        st = self.state['stages']; total = sum(s['weight'] for s in st)
        done = sum(s['weight'] * (1.0 if s['status'] == 'done' else s['frac']) for s in st)
        self.state['overall'] = done / total
        el = time.time() - self.t0 if self.t0 else 0; self.state['elapsed_s'] = int(el)
        # remaining: a stage's own pace once it has run a while, the table's expectation for the stages not started
        rem = 0.0
        for s in st:
            if s['status'] == 'done': continue
            exp = s.get('expect_s', s['weight'] * 6)
            if s['status'] == 'running' and s['frac'] > 0.03 and s.get('started'):
                run = time.time() - s['started']; rem += max(0.0, run / s['frac'] * (1 - s['frac']))
            else: rem += exp * (1 - s['frac'])
        self.state['eta_s'] = int(rem) if self.t0 else None

    def start(self, cfg):
        with self.lock:
            if self.state['phase'] == 'running': return {'error': 'already running'}
            self.reset(); self.cfg = cfg; self.state['phase'] = 'running'; self.t0 = time.time()
        threading.Thread(target=self.run, daemon=True).start()
        return {'ok': True}

    def run(self):
        ctx = stages_mod.Context(self, self.cfg, self.demo)
        try:
            for i, s in enumerate(stages_mod.STAGES):
                if self.cancel: raise stages_mod.Cancelled()
                with self.lock:
                    self.state['current'] = i; self.state['stages'][i]['status'] = 'running'; self.state['stages'][i]['started'] = time.time()
                self.log('— ' + s['label'])
                if self.cfg.get('repair') and s['id'] in ('download', 'restore', 'account', 'patch', 'kernel'):
                    self.log('Not needed for a repair: skipped')
                elif self.cfg.get('resume') and not self.cfg.get('repair') and not self.demo and s['id'] not in ('partition', 'base', 'finish') and s['id'] in stages_mod.ledger(ctx):
                    self.log('Already done: skipped')
                else:
                    (stages_mod.demo_stage if self.demo else getattr(stages_mod, 'stage_' + s['id']))(ctx, i)
                    if not self.demo and s['id'] != 'finish': stages_mod.mark_done(ctx, s['id'])
                with self.lock:
                    self.state['stages'][i]['status'] = 'done'; self.state['stages'][i]['frac'] = 1.0; self._update()
            with self.lock: self.state['phase'] = 'done'; self.state['eta_s'] = 0
            self.log('Installation finished')
        except stages_mod.Cancelled:
            with self.lock: self.state['phase'] = 'cancelled'
            self.log('Cancelled')
        except Exception as e:
            self.log('ERROR: %s' % e); self.log(traceback.format_exc(limit=3))
            with self.lock: self.state['phase'] = 'error'; self.state['error'] = str(e)


class API(BaseHTTPRequestHandler):
    server_version = 'dsinstall'
    inst = None
    feed_cache = None

    def reply(self, code, body, ctype='application/json'):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code); self.send_header('Content-Type', ctype); self.send_header('Content-Length', str(len(data))); self.send_header('Cache-Control', 'no-store')
        self.end_headers(); self.wfile.write(data)

    def do_GET(self):
        p = self.path.split('?')[0]
        try:
            if p == '/api/probe':
                pr = probe_mod.probe()
                if self.inst.demo:	# a disk that does not exist, so the demo can pick one: nothing is ever written
                    pr['disks'].append({'path': '/dev/demo0', 'size': 512 * 1024 ** 3, 'model': 'Demo SSD (nothing is written)', 'bus': 'nvme', 'removable': False,
                                        'table': 'gpt', 'partitions': [], 'installer_media': False})
                return self.reply(200, pr)
            if p == '/api/feed':
                if not API.feed_cache:
                    try: API.feed_cache = {'images': feed_mod.supported(feed_mod.fetch()), 'error': ''}
                    except Exception as e: return self.reply(200, {'images': [], 'error': 'Could not reach the firmware list: %s' % e})
                return self.reply(200, API.feed_cache)
            if p == '/api/preflight': return self.reply(200, stages_mod.preflight(self.inst.demo))
            if p == '/api/state':
                with self.inst.lock: return self.reply(200, json.loads(json.dumps(self.inst.state, default=str)))
            if p.startswith('/api/wifi') or p.startswith('/api/network'):	# the base's own service (daysetta-hostd)
                try: return self.reply(200, urllib.request.urlopen('http://127.0.0.1:8700' + self.path, timeout=30).read())
                except Exception as e: return self.reply(200, {'networks': [], 'devices': [], 'error': str(e)})
        except Exception as e:
            return self.reply(500, {'error': str(e)})
        f = os.path.normpath(os.path.join(self.inst.ui_dir, 'index.html' if p == '/' else p.lstrip('/')))
        if f.startswith(os.path.normpath(self.inst.ui_dir)) and os.path.isfile(f):
            ct = {'.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png'}.get(os.path.splitext(f)[1], 'application/octet-stream')
            return self.reply(200, open(f, 'rb').read(), ct + '; charset=utf-8')
        self.reply(404, {'error': 'not found'})

    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0)
        try: b = json.loads(self.rfile.read(n) or b'{}')
        except ValueError: return self.reply(400, {'error': 'bad json'})
        p = self.path.split('?')[0]
        if p == '/api/install':
            err = stages_mod.validate(b)
            if err: return self.reply(400, {'error': err})
            return self.reply(200, self.inst.start(b))
        if p == '/api/cancel': self.inst.cancel = True; return self.reply(200, {'ok': True})
        if p == '/api/wifi/connect':
            try:
                rq = urllib.request.Request('http://127.0.0.1:8700/api/wifi/connect', data=json.dumps(b).encode(), method='POST')
                return self.reply(200, urllib.request.urlopen(rq, timeout=60).read())
            except Exception as e: return self.reply(200, {'ok': False, 'message': str(e)})
        if p == '/api/reboot':
            if not self.inst.demo: threading.Timer(1.5, lambda: subprocess.run(['systemctl', 'reboot'])).start()
            return self.reply(200, {'ok': True, 'demo': self.inst.demo})
        self.reply(404, {'error': 'not found'})

    def log_message(self, *a): pass


def main():
    a = sys.argv[1:]; port, demo, ui = 8600, False, os.path.join(HERE, '..', 'ui')
    while a:
        o = a.pop(0)
        if o == '--port': port = int(a.pop(0))
        elif o == '--demo': demo = True
        elif o == '--ui': ui = a.pop(0)
        elif o == '--target': os.environ['DSI_TARGET'] = a.pop(0)
    API.inst = Install(demo, os.path.abspath(ui))
    s = ThreadingHTTPServer(('0.0.0.0', port), API)
    print('dsinstall: http://0.0.0.0:%d%s' % (port, ' (demo: nothing is written)' if demo else ''), file=sys.stderr)
    s.serve_forever()


if __name__ == '__main__':
    main()
