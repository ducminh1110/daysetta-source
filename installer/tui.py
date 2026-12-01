#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""DaySetta installer, text mode: runs on the Linux console of the installer image (tty1), keyboard only.
Uses the same engine as the web UI (backend/dsinstall.py: stages, progress, time estimate).  DSI_DEMO=1: nothing is written."""
import curses, os, re, subprocess, sys, time, traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'backend'))
import probe, feed, stages, dsinstall

GB = 1024 ** 3
DEMO = os.environ.get('DSI_DEMO') == '1'


class Quit(Exception): pass


class UI:
    def __init__(self, scr):
        self.s = scr; curses.curs_set(0); curses.use_default_colors()
        curses.init_pair(1, curses.COLOR_BLACK, curses.COLOR_WHITE); curses.init_pair(2, curses.COLOR_GREEN, -1)
        curses.init_pair(3, curses.COLOR_RED, -1); curses.init_pair(4, curses.COLOR_YELLOW, -1); curses.init_pair(5, curses.COLOR_CYAN, -1)

    def frame(self, title, footer=''):
        s = self.s; s.erase(); h, w = s.getmaxyx()
        s.addstr(0, 0, (' DaySetta  ·  ' + title).ljust(w)[:w - 1], curses.color_pair(1) | curses.A_BOLD)
        if footer: s.addstr(h - 1, 0, (' ' + footer).ljust(w)[:w - 1], curses.color_pair(1))
        return h, w

    def text(self, y, x, t, attr=0):
        h, w = self.s.getmaxyx()
        if 0 <= y < h - 1: self.s.addstr(y, x, t[:max(0, w - x - 1)], attr)

    def key(self):
        self.s.refresh(); k = self.s.getch()
        if k == 3: raise Quit()
        return k

    def message(self, title, lines, footer='Enter: continue   Esc: back'):
        while True:
            self.frame(title, footer)
            for i, l in enumerate(lines): self.text(2 + i, 2, l[0] if isinstance(l, tuple) else l, curses.color_pair(l[1]) if isinstance(l, tuple) else 0)
            k = self.key()
            if k in (10, 13, curses.KEY_ENTER): return True
            if k == 27: return False

    def choose(self, title, items, hint='', sel=0, disabled=(), footer='Up/Down: move   Enter: select   Esc: back'):
        """items: list of (label, detail). Returns the index or None (Esc)."""
        while True:
            h, w = self.frame(title, footer)
            if hint: self.text(2, 2, hint)
            top = 4
            for i, (lab, det) in enumerate(items):
                a = curses.A_REVERSE if i == sel else 0
                if i in disabled: a |= curses.A_DIM
                self.text(top + i * 2, 2, ('> ' if i == sel else '  ') + lab, a | curses.A_BOLD)
                if det: self.text(top + i * 2 + 1, 6, det, curses.A_DIM)
            k = self.key()
            if k == curses.KEY_UP: sel = (sel - 1) % len(items)
            elif k == curses.KEY_DOWN: sel = (sel + 1) % len(items)
            elif k in (10, 13, curses.KEY_ENTER) and sel not in disabled: return sel
            elif k == 27: return None

    def ask(self, title, prompt, default='', secret=False, hint=''):
        v = default
        while True:
            self.frame(title, 'Enter: ok   Esc: back'); curses.curs_set(1)
            if hint: self.text(2, 2, hint)
            self.text(4, 2, prompt + ' ')
            self.text(4, 4 + len(prompt), ('*' * len(v)) if secret else v)
            self.s.move(4, min(4 + len(prompt) + len(v), self.s.getmaxyx()[1] - 2))
            k = self.key()
            if k in (10, 13, curses.KEY_ENTER): curses.curs_set(0); return v
            if k == 27: curses.curs_set(0); return None
            if k in (curses.KEY_BACKSPACE, 127, 8): v = v[:-1]
            elif 32 <= k < 127: v += chr(k)


def fmt_gb(b): return '%.0f GB' % (b / GB)


def fmt_t(s):
    if s is None: return ''
    return 'about a minute' if s < 90 else '%d minutes' % round(s / 60) if s < 5400 else '%.1f hours' % (s / 3600)


# ---- pages ------------------------------------------------------------------------------------------------------
def page_check(ui, S):
    p = S['probe'] = probe.probe(); pre = S['pre'] = stages.preflight(DEMO); c = p['cpu']
    L = ['%s  ·  %d cores  ·  %.1f GB memory  ·  %s' % (c['name'], c['cores'], p['memory']['total_mb'] / 1024, 'UEFI' if p['firmware']['uefi'] else 'no UEFI'), '']
    for f in c['features']:
        L.append(('  %-34s %s' % (f['label'], 'native' if f['native'] else 'covered: ' + f['cover']), 2 if f['native'] else 4))
    L += ['', 'Graphics: ' + (', '.join(g['name'] + (' (virtual)' if g['virtual'] else '') for g in p['gpus']) or 'none')]
    L += ['Network: ' + ('online' if p['network']['online'] else 'offline')]
    for x in p['problems']: L.append((x, 3))
    miss = [i for i in pre['items'] if not i['ok']]
    if miss: L += ['', ('This installer image cannot do a real installation yet. Missing:', 3)] + [('  ' + i['name'] + ' (' + i['hint'] + ')', 3) for i in miss]
    if p['problems']: ui.message('Checking this machine', L, 'Enter: quit'); raise Quit()
    return ui.message('Checking this machine', L, 'Enter: continue')


def page_network(ui, S):
    while True:
        ui.message('Network', ['Waiting for the network (up to 40 s)...'], '') if False else None
        S['probe']['network'] = probe.network(wait=40)
        if S['probe']['network']['online']: return True
        out = subprocess.run(['nmcli', '-t', '-f', 'SSID,SIGNAL,SECURITY', 'device', 'wifi', 'list'], capture_output=True, text=True).stdout
        nets = []
        for l in out.splitlines():
            p = re.split(r'(?<!\\):', l)
            if len(p) >= 3 and p[0] and p[0] not in [n[0] for n in nets]: nets.append((p[0].replace('\\:', ':'), p[1], p[2]))
        items = [('%s' % n[0], '%s%%  %s' % (n[1], n[2] or 'open')) for n in nets] + [('Check the connection again', 'plug in a network cable, or wait for DHCP'), ('Back', '')]
        k = ui.choose('Network', items, 'macOS is downloaded from Apple (about 14 GB). This machine is offline.')
        if k is None or k == len(items) - 1: return False
        if k == len(items) - 2: continue
        ssid = nets[k][0]; pw = ''
        if nets[k][2] and nets[k][2] != '--':
            pw = ui.ask('Network', 'Password for %s:' % ssid, secret=True)
            if pw is None: continue
        r = subprocess.run(['nmcli', 'device', 'wifi', 'connect', ssid] + (['password', pw] if pw else []), capture_output=True, text=True, timeout=60)
        time.sleep(3)
        if r.returncode: ui.message('Network', [(r.stderr.strip() or r.stdout.strip() or 'Failed', 3)], 'Enter: ok')


def page_disk(ui, S):
    ds = S['probe']['disks']
    if DEMO: ds = ds + [{'path': '/dev/demo0', 'size': 512 * GB, 'model': 'Demo SSD (nothing is written)', 'bus': 'nvme', 'partitions': [], 'installer_media': False}]
    items = [('%s  %s' % (d['path'], fmt_gb(d['size'])), '%s %s%s' % (d['model'] or 'disk', d['bus'] or '', '  ·  INSTALLER MEDIA' if d['installer_media'] else '  ·  %d partitions' % len(d['partitions']))) for d in ds]
    if not items: ui.message('Disk', [('No disk found.', 3)], 'Enter: back'); return False
    need = stages.need_gb() * GB
    dis = [i for i, d in enumerate(ds) if d['installer_media'] or d['size'] < need]
    k = ui.choose('Where should DaySetta be installed?', items, 'The whole disk will be erased. At least %d GB is needed.' % (need / GB), disabled=dis)
    if k is None: return False
    S['disk'] = ds[k]; return True


def page_size(ui, S):
    d = S['disk']; mx = stages.macos_range(d['size'] / GB)[1]; S.setdefault('macos_gb', min(64, mx))
    while True:
        v = ui.ask('Disk size for macOS', 'GB:', str(min(S['macos_gb'], mx)), hint='macOS lives in an image file that grows only as it is used. Between %d and %d GB.' % (stages.MIN_MACOS_GB, mx))
        if v is None: return False
        if v.isdigit() and stages.MIN_MACOS_GB <= int(v) <= mx: S['macos_gb'] = int(v); return True


def page_version(ui, S):
    try: S['feed'] = feed.supported(feed.fetch())
    except Exception as e: ui.message('macOS version', [('Could not reach Apple\'s firmware list: %s' % e, 3)], 'Enter: back'); return False
    imgs = S['feed'][:10]
    items = [('macOS %s (%s)' % (i['version'], i['build']), '%s  ·  %s' % (fmt_gb(i['size']), 'supported' if i['tested'] else 'not supported yet')) for i in imgs]
    dis = [n for n, i in enumerate(imgs) if not i['tested']]
    k = ui.choose('Which version of macOS?', items, 'DaySetta downloads macOS from Apple.', sel=next((n for n, i in enumerate(imgs) if i['tested']), 0), disabled=dis)
    if k is None: return False
    S['ipsw'] = imgs[k]; return True


def page_account(ui, S):
    while True:
        full = ui.ask('Create your account', 'Full name:', S.get('full', ''))
        if full is None: return False
        S['full'] = full
        name = ui.ask('Create your account', 'Account name:', S.get('name') or re.sub(r'[^a-z0-9]', '', full.lower())[:20], hint='Lowercase letters, digits, - and _.')
        if name is None: continue
        if not re.fullmatch(r'[a-z_][a-z0-9_-]{0,30}', name): ui.message('Create your account', [('That account name is not valid.', 3)], 'Enter: ok'); continue
        S['name'] = name
        p1 = ui.ask('Create your account', 'Password:', secret=True)
        if p1 is None: continue
        p2 = ui.ask('Create your account', 'Verify:', secret=True)
        if p2 is None: continue
        if len(p1) < 4 or p1 != p2: ui.message('Create your account', [('The passwords do not match, or are too short (4 or more).', 3)], 'Enter: ok'); continue
        S['pw'] = p1
        k = ui.choose('Create your account', [('Show the login window at start', 'you type your password to log in'), ('Log in automatically', 'macOS starts straight at the desktop')], sel=1 if S.get('auto') else 0)
        if k is None: continue
        S['auto'] = (k == 1); return True


def page_graphics(ui, S):
    rec, why = S['probe']['recommended_graphics'], S['probe']['graphics_reason']
    items = [('Full' + ('   (recommended)' if rec == 'full' else ''), 'a machine with a physical GPU: hardware graphics'),
             ('Minimal' + ('   (recommended)' if rec == 'minimal' else ''), 'a virtual machine or no usable GPU: macOS draws on the CPU')]
    k = ui.choose('Graphics type', items, why, sel=0 if rec == 'full' else 1)
    if k is None: return False
    S['graphics'] = ('full', 'minimal')[k]; return True


def page_summary(ui, S):
    d = S['disk']; i = S['ipsw']
    L = ['Disk        %s  %s  %s' % (d['path'], fmt_gb(d['size']), d['model']), ('            ALL DATA ON THIS DISK WILL BE ERASED', 3), 'macOS       %s (%s), disk image %d GB' % (i['version'], i['build'], S['macos_gb']),
         'Account     %s (%s)  ·  %s' % (S['full'], S['name'], 'automatic login' if S['auto'] else 'login window'), 'Graphics    %s' % S['graphics'], '']
    miss = [x for x in S['pre']['items'] if not x['ok']]
    if miss:
        L += [('A real installation cannot start: ' + ', '.join(x['name'] for x in miss), 3)]; ui.message('Ready to install', L, 'Esc: back'); return False
    ui.message('Ready to install', L, 'Enter: continue')
    v = ui.ask('Ready to install', 'Type ERASE to erase %s and install:' % d['path'])
    return v == 'ERASE'


def page_install(ui, S):
    cfg = {'disk': S['disk']['path'], 'macos_gb': S['macos_gb'], 'ipsw': S['ipsw'], 'graphics': S['graphics'], 'hostname': S['name'] + '-mac',
           'user': {'full_name': S['full'], 'name': S['name'], 'password': S['pw'], 'autologin': S['auto']}}
    err = stages.validate(cfg)
    if err: ui.message('Install', [(err, 3)], 'Enter: back'); return False
    inst = dsinstall.Install(DEMO, '')
    inst.start(cfg); ui.s.timeout(500)
    while True:
        with inst.lock: st = {k: (list(v) if isinstance(v, list) else v) for k, v in inst.state.items()}
        h, w = ui.frame('Installing DaySetta', 'Ctrl-C: stop the installer (the disk is left half written)' if st['phase'] == 'running' else 'Enter: continue')
        ov = st['overall']; bw = max(10, w - 12)
        ui.text(2, 2, '%3d%%  ' % round(ov * 100) + '[' + '#' * int(bw * ov) + '.' * (bw - int(bw * ov)) + ']', curses.color_pair(5))
        ui.text(3, 2, ('About %s remaining' % fmt_t(st['eta_s'])) if st['phase'] == 'running' and st['eta_s'] is not None else '')
        for n, s in enumerate(st['stages']):
            mark = {'done': '[x]', 'running': '[>]', 'pending': '[ ]'}[s['status']]
            ui.text(5 + n, 2, '%s %s%s' % (mark, s['label'], ('  — ' + s['detail']) if s['status'] == 'running' and s['detail'] else ''), curses.A_BOLD if s['status'] == 'running' else 0)
        ly = 6 + len(st['stages'])
        for n, l in enumerate(st['log'][-max(1, h - ly - 2):]): ui.text(ly + n, 2, l, curses.A_DIM)
        k = ui.s.getch()
        if k == 3: inst.cancel = True
        if st['phase'] == 'done': ui.s.timeout(-1); return True
        if st['phase'] in ('error', 'cancelled'):
            ui.s.timeout(-1); ui.message('Installation stopped', [(st['error'] or 'Cancelled', 3)] + st['log'][-8:], 'Enter: quit'); raise Quit()


def page_done(ui, S):
    ui.message('DaySetta is installed', ['Remove the installation media and restart.', '', 'The machine starts straight into macOS.'], 'Enter: restart')
    if not DEMO: subprocess.run(['systemctl', 'reboot'])


def main(scr):
    ui = UI(scr); S = {}
    pages = [page_check, page_network, page_disk, page_size, page_version, page_account, page_graphics, page_summary, page_install, page_done]
    ui.message('Welcome', ['', '   DaySetta', '', '   macOS on this machine. This installer prepares a small Linux base,', '   downloads macOS from Apple and installs it.', '', '   Everything is done with the keyboard.'], 'Enter: continue')
    i = 0
    while i < len(pages):
        ok = pages[i](ui, S)
        if pages[i] is page_install and not ok: i -= 1; continue
        i = i + 1 if ok else max(0, i - 1)


if __name__ == '__main__':
    os.environ.setdefault('TERM', 'linux')
    while True:
        try: curses.wrapper(main); break
        except Quit: break
        except Exception:
            tb = traceback.format_exc(); open('/tmp/dsi-tui-error.log', 'w').write(tb); print(tb); time.sleep(5)
