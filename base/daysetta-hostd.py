#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""daysetta-hostd: the Linux base's API for the macOS Configurator.

macOS cannot reach Wi-Fi, Bluetooth, the GPU or the display hardware itself (it runs on Linux's memory and CPUs, not on the
machine's devices): Linux owns them, and this service, on the private link to macOS (192.168.77.1:8700, xnu0) and on
localhost, lets the Configurator app inside macOS drive them. JSON over HTTP; the Configurator's web UI is served at /.

  GET  /api/status /api/caps /api/hardware /api/network /api/displays /api/config
  GET  /api/wifi/scan            POST /api/wifi/connect {ssid,password} /api/wifi/disconnect
  GET  /api/bluetooth            POST /api/bluetooth/{power,scan,pair,connect,disconnect,remove} {mac|on}
  GET  /api/drivers              POST /api/drivers/{load,unload,persist} {module[,enabled]}
  POST /api/config {GPU_MODE,CPUS,FB_WIDTH,FB_HEIGHT}   (effective at the next start of macOS)
  POST /api/power {action: restart|shutdown}
"""
import glob, json, os, re, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CONF = os.environ.get('DAYSETTA_CONF', '/etc/daysetta/daysetta.conf')
LIB = os.environ.get('DAYSETTA_LIB', '/usr/lib/daysetta')
WEB = os.environ.get('DAYSETTA_WEB', LIB + '/configurator-web')
MODLOAD = '/etc/modules-load.d/daysetta.conf'
EDITABLE = {'GPU_MODE': r'(full|minimal)', 'CPUS': r'(auto|[1-9][0-9]?)', 'FB_WIDTH': r'(auto|[0-9]{3,5})', 'FB_HEIGHT': r'(auto|[0-9]{3,5})'}
MODNAME = re.compile(r'^[A-Za-z0-9_\-]{1,64}$')
MAC = re.compile(r'^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$')


def run(cmd, timeout=15, inp=None):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, input=inp)
        return p.returncode, p.stdout, p.stderr
    except FileNotFoundError:
        return 127, '', cmd[0] + ': not installed'
    except subprocess.TimeoutExpired:
        return 124, '', 'timeout'


def read_conf():
    d = {}
    try:
        for line in open(CONF):
            m = re.match(r'^([A-Z_]+)=("[^"]*"|[^\t#]*)', line.strip())
            if m: d[m.group(1)] = m.group(2).strip('"').strip()
    except OSError:
        pass
    return d


def write_conf(updates):
    lines = open(CONF).read().splitlines() if os.path.exists(CONF) else []
    seen = set()
    for i, l in enumerate(lines):
        m = re.match(r'^([A-Z_]+)=', l)
        if m and m.group(1) in updates:
            comment = re.search(r'\t#.*$', l)
            lines[i] = '%s=%s%s' % (m.group(1), updates[m.group(1)], comment.group(0) if comment else '')
            seen.add(m.group(1))
    for k, v in updates.items():
        if k not in seen: lines.append('%s=%s' % (k, v))
    tmp = CONF + '.new'
    open(tmp, 'w').write('\n'.join(lines) + '\n'); os.replace(tmp, CONF)


# ---- status, hardware -------------------------------------------------------------------------------------------
def api_caps():
    rc, out, _ = run([LIB + '/hostcaps'] if os.path.exists(LIB + '/hostcaps') else ['bash', os.path.dirname(os.path.abspath(__file__)) + '/../scripts/xnulinux-hostcaps.sh'])
    rc2, env, _ = run([LIB + '/hostcaps', '--env']) if os.path.exists(LIB + '/hostcaps') else (1, '', '')
    return {'table': out, 'env': dict(kv.split('=', 1) for kv in env.split() if '=' in kv)}


def api_status():
    up = float(open('/proc/uptime').read().split()[0])
    mem = {k: int(v.split()[0]) // 1024 for k, v in (l.split(':', 1) for l in open('/proc/meminfo'))}
    macos = subprocess.run(['systemctl', 'is-active', 'daysetta-macos'], capture_output=True, text=True).stdout.strip()
    return {'uptime_s': int(up), 'macos_service': macos, 'ncpu': os.cpu_count(), 'mem_total_mb': mem.get('MemTotal'),
            'config': {k: v for k, v in read_conf().items() if k in EDITABLE}, 'kernel': os.uname().release}


def api_hardware():
    gpus, audio = [], []
    for c in sorted(glob.glob('/sys/class/drm/card[0-9]')):
        drv = os.path.basename(os.path.realpath(c + '/device/driver')) if os.path.exists(c + '/device/driver') else '?'
        gpus.append({'card': os.path.basename(c), 'driver': drv, 'render_node': os.path.exists('/dev/dri/renderD%d' % (128 + int(c[-1])))})
    for c in sorted(glob.glob('/proc/asound/card*')):
        try: audio.append({'card': os.path.basename(c), 'id': open(c + '/id').read().strip()})
        except OSError: pass
    wifi = [os.path.basename(p) for p in glob.glob('/sys/class/net/*/wireless')]
    bt = [os.path.basename(p) for p in glob.glob('/sys/class/bluetooth/hci*')]
    return {'gpus': gpus, 'audio': audio, 'wifi_interfaces': [os.path.basename(os.path.dirname(w)) if False else w for w in wifi], 'bluetooth_controllers': bt}


# ---- network ----------------------------------------------------------------------------------------------------
def api_network():
    rc, out, _ = run(['nmcli', '-t', '-f', 'DEVICE,TYPE,STATE,CONNECTION', 'device'])
    devs = [dict(zip(('device', 'type', 'state', 'connection'), l.split(':'))) for l in out.splitlines() if l]
    rc, ip, _ = run(['ip', '-j', '-4', 'addr'])
    try: addrs = {i['ifname']: [a['local'] for a in i.get('addr_info', [])] for i in json.loads(ip)}
    except ValueError: addrs = {}
    rc, conn, _ = run(['nmcli', '-t', '-f', 'CONNECTIVITY', 'general'])
    return {'devices': devs, 'addresses': addrs, 'connectivity': conn.strip()}


def api_wifi_scan():
    run(['nmcli', 'device', 'wifi', 'rescan'], 10)
    rc, out, err = run(['nmcli', '-t', '-f', 'IN-USE,SSID,SIGNAL,SECURITY', 'device', 'wifi', 'list'], 20)
    nets, seen = [], set()
    for l in out.splitlines():
        p = re.split(r'(?<!\\):', l)
        if len(p) < 4 or not p[1] or p[1] in seen: continue
        seen.add(p[1]); nets.append({'ssid': p[1].replace('\\:', ':'), 'signal': int(p[2] or 0), 'security': p[3], 'in_use': p[0] == '*'})
    return {'networks': sorted(nets, key=lambda n: -n['signal']), 'error': err.strip() if rc else ''}


def api_wifi_connect(b):
    ssid, pw = str(b.get('ssid', '')), str(b.get('password', ''))
    if not ssid or len(ssid) > 32: return {'error': 'bad ssid'}
    cmd = ['nmcli', 'device', 'wifi', 'connect', ssid] + (['password', pw] if pw else [])
    rc, out, err = run(cmd, 40)
    return {'ok': rc == 0, 'message': (out or err).strip()}


# ---- bluetooth --------------------------------------------------------------------------------------------------
def btctl(*cmds, t=15):
    return run(['bluetoothctl'] + list(cmds), t)


def api_bluetooth():
    rc, out, err = btctl('devices')
    devs = []
    for l in out.splitlines():
        m = re.match(r'Device ([0-9A-F:]{17}) (.*)', l)
        if m:
            _, info, _ = btctl('info', m.group(1))
            devs.append({'mac': m.group(1), 'name': m.group(2), 'paired': 'Paired: yes' in info, 'connected': 'Connected: yes' in info})
    _, show, _ = btctl('show')
    return {'powered': 'Powered: yes' in show, 'devices': devs, 'error': err.strip() if rc and not out else ''}


def api_bluetooth_do(action, b):
    mac = str(b.get('mac', ''))
    if action == 'power': return dict(zip(('rc', 'out'), btctl('power', 'on' if b.get('on', True) else 'off')[:2]))
    if action == 'scan':
        btctl('--timeout', '8', 'scan', 'on', t=12); return api_bluetooth()
    if not MAC.match(mac): return {'error': 'bad address'}
    if action == 'pair': rc, out, err = btctl('pair', mac, t=40); btctl('trust', mac)
    elif action in ('connect', 'disconnect', 'remove'): rc, out, err = btctl(action, mac, t=30)
    else: return {'error': 'unknown action'}
    return {'ok': rc == 0, 'message': (out or err).strip()[-300:]}


# ---- drivers ----------------------------------------------------------------------------------------------------
CATEGORIES = [('GPU', 'kernel/drivers/gpu/drm'), ('Sound', 'kernel/sound'), ('Wi-Fi', 'kernel/drivers/net/wireless'),
              ('Bluetooth', 'kernel/drivers/bluetooth'), ('Input', 'kernel/drivers/input'), ('Network', 'kernel/drivers/net/ethernet'),
              ('Storage', 'kernel/drivers/nvme'), ('Camera', 'kernel/drivers/media/usb')]


def loaded_modules():
    return {l.split()[0] for l in open('/proc/modules')}


_ALIAS = {}
_DRV_CACHE = [0, None]


def alias_index():
    """modules.alias as {literal prefix: [(pattern, module)]}: a device's modalias is looked up by its prefixes, not by trying every pattern."""
    if _ALIAS: return _ALIAS
    try:
        for l in open('/lib/modules/%s/modules.alias' % os.uname().release):
            if not l.startswith('alias '): continue
            _, pat, mod = l.split()[:3]
            lit = re.split(r'[*?\[]', pat, 1)[0]
            _ALIAS.setdefault(lit, []).append((pat, mod))
    except OSError:
        pass
    return _ALIAS


def hardware_modules():
    """Modules the present hardware asks for: every device's modalias matched against modules.alias (what udev's modprobe does)."""
    import fnmatch
    idx, wanted = alias_index(), {}
    seen = set()
    for f in glob.glob('/sys/bus/*/devices/*/modalias'):
        try: a = open(f).read().strip()
        except OSError: continue
        if not a or a in seen: continue
        seen.add(a)
        for n in range(len(a), 3, -1):
            for pat, mod in idx.get(a[:n], ()):
                if fnmatch.fnmatchcase(a, pat): wanted.setdefault(mod.replace('-', '_'), a)
    return wanted


def api_drivers():
    if time.time() - _DRV_CACHE[0] < 20 and _DRV_CACHE[1]: return _DRV_CACHE[1]
    r = _api_drivers()
    _DRV_CACHE[:] = [time.time(), r]
    return r


def _api_drivers():
    base = '/lib/modules/%s/' % os.uname().release
    loaded = loaded_modules()
    persisted = set(open(MODLOAD).read().split()) if os.path.exists(MODLOAD) else set()
    wanted = hardware_modules()
    cats = []
    for name, sub in CATEGORIES:
        mods = set()
        for root, _, files in os.walk(base + sub):
            for fn in files:
                m = re.match(r'(.+)\.ko(\.zst|\.xz|\.gz)?$', fn)
                if m: mods.add(m.group(1).replace('-', '_'))
        cats.append({'category': name, 'modules': [{'name': m, 'loaded': m in loaded, 'persist': m in persisted, 'hardware': m in wanted}
                                                   for m in sorted(mods, key=lambda m: (m not in wanted, m not in loaded, m))[:120]]})
    return {'categories': cats, 'detected': sorted(wanted)}


def api_drivers_do(action, b):
    mod = str(b.get('module', ''))
    if not MODNAME.match(mod): return {'error': 'bad module name'}
    if action == 'load': rc, out, err = run(['modprobe', mod], 30)
    elif action == 'unload': rc, out, err = run(['modprobe', '-r', mod], 30)
    elif action == 'persist':
        cur = [m for m in (open(MODLOAD).read().split() if os.path.exists(MODLOAD) else []) if m != mod]
        if b.get('enabled', True): cur.append(mod)
        os.makedirs(os.path.dirname(MODLOAD), exist_ok=True); open(MODLOAD, 'w').write('\n'.join(cur) + '\n'); rc, out, err = 0, 'saved', ''
    else: return {'error': 'unknown action'}
    return {'ok': rc == 0, 'message': (out or err).strip()[-300:]}


# ---- display, config, power -------------------------------------------------------------------------------------
def api_displays():
    outs = []
    for c in sorted(glob.glob('/sys/class/drm/card*-*')):
        st = open(c + '/status').read().strip() if os.path.exists(c + '/status') else '?'
        modes = open(c + '/modes').read().split() if os.path.exists(c + '/modes') else []
        outs.append({'connector': os.path.basename(c), 'status': st, 'modes': modes[:20]})
    fb = open('/sys/class/graphics/fb0/virtual_size').read().strip() if os.path.exists('/sys/class/graphics/fb0/virtual_size') else ''
    return {'outputs': outs, 'framebuffer': fb}


def api_config_set(b):
    up = {}
    for k, v in b.items():
        if k in EDITABLE and re.fullmatch(EDITABLE[k], str(v)): up[k] = str(v)
        else: return {'error': 'bad key or value: %s' % k}
    write_conf(up)
    return {'ok': True, 'applies': 'at the next start of macOS', 'config': up}


def api_power(b):
    a = b.get('action')
    if a not in ('restart', 'shutdown'): return {'error': 'bad action'}
    if os.environ.get('DAYSETTA_DRY'): return {'ok': True, 'dry': True}
    threading.Timer(2.0, lambda: run(['systemctl', 'reboot' if a == 'restart' else 'poweroff'])).start()
    return {'ok': True}


GET = {'/api/status': api_status, '/api/caps': api_caps, '/api/hardware': api_hardware, '/api/network': api_network,
       '/api/displays': api_displays, '/api/config': lambda: read_conf_public(), '/api/wifi/scan': api_wifi_scan,
       '/api/bluetooth': api_bluetooth, '/api/drivers': api_drivers}


def read_conf_public():
    return {k: v for k, v in read_conf().items() if k in EDITABLE or k in ('GPU_MODE',)}


def post(path, b):
    if path == '/api/wifi/connect': return api_wifi_connect(b)
    if path == '/api/wifi/disconnect':
        rc, out, err = run(['nmcli', 'device', 'disconnect', str(b.get('device', 'wlan0'))]); return {'ok': rc == 0, 'message': (out or err).strip()}
    m = re.fullmatch(r'/api/bluetooth/(power|scan|pair|connect|disconnect|remove)', path)
    if m: return api_bluetooth_do(m.group(1), b)
    m = re.fullmatch(r'/api/drivers/(load|unload|persist)', path)
    if m: return api_drivers_do(m.group(1), b)
    if path == '/api/config': return api_config_set(b)
    if path == '/api/power': return api_power(b)
    return None


class H(BaseHTTPRequestHandler):
    server_version = 'daysetta-hostd'

    def reply(self, code, body, ctype='application/json'):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code); self.send_header('Content-Type', ctype); self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store'); self.end_headers(); self.wfile.write(data)

    def do_GET(self):
        p = self.path.split('?')[0]
        if p in GET:
            try: return self.reply(200, GET[p]())
            except Exception as e: return self.reply(500, {'error': str(e)})
        f = os.path.normpath(os.path.join(WEB, 'index.html' if p == '/' else p.lstrip('/')))
        if f.startswith(WEB) and os.path.isfile(f):
            ct = {'.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml'}.get(os.path.splitext(f)[1], 'application/octet-stream')
            return self.reply(200, open(f, 'rb').read(), ct + '; charset=utf-8')
        self.reply(404, {'error': 'not found'})

    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0)
        try: b = json.loads(self.rfile.read(n) or b'{}')
        except ValueError: return self.reply(400, {'error': 'bad json'})
        try: r = post(self.path.split('?')[0], b)
        except Exception as e: return self.reply(500, {'error': str(e)})
        self.reply(200 if r is not None else 404, r if r is not None else {'error': 'not found'})

    def log_message(self, *a): pass


def serve(addr, port):
    try:
        s = ThreadingHTTPServer((addr, port), H)
    except OSError as e:
        print('hostd: cannot bind %s:%d: %s' % (addr, port, e), file=sys.stderr); return None
    threading.Thread(target=s.serve_forever, daemon=True).start(); print('hostd: %s:%d' % (addr, port), file=sys.stderr); return s


if __name__ == '__main__':
    port = int(os.environ.get('DAYSETTA_PORT', '8700'))
    servers = [serve('127.0.0.1', port)]
    while True:   # xnu0 appears when fki.ko is loaded and has its address once macOS starts: keep trying
        if not servers[-1] or len(servers) < 2:
            if os.path.exists('/sys/class/net/xnu0') and len(servers) < 2:
                s = serve(os.environ.get('DAYSETTA_BIND', '192.168.77.1'), port)
                if s: servers.append(s)
        time.sleep(3)
