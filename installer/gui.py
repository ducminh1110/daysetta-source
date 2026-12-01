#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""DaySetta installer, graphical: a plain GTK 3 window on the installer image's Linux (run full screen by cage). Same engine
and the same pages as tui.py (the text-mode fallback); DSI_DEMO=1: nothing is written."""
import os, re, subprocess, sys, threading, time, traceback
import gi
gi.require_version('Gtk', '3.0')
from gi.repository import Gtk, GLib, Gdk, Pango

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'backend'))
import probe, feed, stages, dsinstall

GB = 1024 ** 3
DEMO = os.environ.get('DSI_DEMO') == '1'
CSS = b"""
window { background: #f4f5f7; }
.title { font-size: 26px; font-weight: bold; }
.lead { color: #5c6068; font-size: 15px; }
.bad { color: #c62828; } .ok { color: #2e7d32; } .warn { color: #b26a00; }
button.go { background: #0a64ff; color: white; font-weight: bold; padding: 8px 28px; border-radius: 8px; }
button.go:disabled { background: #a9c4f5; }
button.back { padding: 8px 20px; }
.card { background: white; border: 1px solid #d6d9de; border-radius: 10px; padding: 14px; }
progressbar trough, progressbar progress { min-height: 14px; border-radius: 7px; }
"""


def fmt_gb(b): return '%.0f GB' % (b / GB)


def fmt_t(s):
    if s is None: return ''
    return 'about a minute' if s < 90 else '%d minutes' % round(s / 60) if s < 5400 else '%.1f hours' % (s / 3600)


def lab(text, cls=None, wrap=True, markup=False):
    l = Gtk.Label(); l.set_xalign(0); l.set_line_wrap(wrap)
    l.set_markup(text) if markup else l.set_text(text)
    if cls: l.get_style_context().add_class(cls)
    return l


def threaded(fn, done):
    def run():
        try: r = fn(); err = None
        except Exception as e: r, err = None, e
        GLib.idle_add(done, r, err)
    threading.Thread(target=run, daemon=True).start()


class App(Gtk.Window):
    def __init__(self):
        super().__init__(title='DaySetta Setup'); self.set_default_size(1280, 800)	# cage makes the only window full screen; calling fullscreen() here crashes cage (xdg_surface not initialized)
        p = Gtk.CssProvider(); p.load_from_data(CSS); Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), p, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.S = {}; self.inst = None
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0); self.add(outer)
        self.head = Gtk.Box(); self.head.set_border_width(24); outer.pack_start(self.head, False, False, 0)
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL); self.body.set_border_width(24); outer.pack_start(self.body, True, True, 0)
        nav = Gtk.Box(spacing=12); nav.set_border_width(24); outer.pack_end(nav, False, False, 0)
        self.back = Gtk.Button(label='Back'); self.back.get_style_context().add_class('back'); self.back.connect('clicked', lambda *_: self.go(-1))
        self.next = Gtk.Button(label='Continue'); self.next.get_style_context().add_class('go'); self.next.connect('clicked', lambda *_: self.go(1))
        nav.pack_start(self.back, False, False, 0); nav.pack_end(self.next, False, False, 0)
        self.pages = [self.p_welcome, self.p_check, self.p_network, self.p_disk, self.p_version, self.p_account, self.p_graphics, self.p_summary, self.p_install, self.p_done]
        self.i = 0; self.show_page()

    # ---- navigation ----
    def go(self, d):
        if d > 0 and self.valid and not self.valid(): return
        self.i = max(0, min(len(self.pages) - 1, self.i + d)); self.show_page()

    def show_page(self):
        for w in self.head.get_children() + self.body.get_children(): w.destroy()
        self.valid = None; self.hide_back = self.hide_next = False; self.next.set_label('Continue'); self.next.set_sensitive(True); self.back.set_sensitive(self.i > 0); self.back.show(); self.next.show()
        self.pages[self.i]()
        self.show_all()
        if self.hide_back: self.back.hide()
        if self.hide_next: self.next.hide()

    def title(self, t, lead=''):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6); box.pack_start(lab(t, 'title'), False, False, 0)
        if lead: box.pack_start(lab(lead, 'lead'), False, False, 0)
        self.head.pack_start(box, True, True, 0)

    def loading(self, fn, done):
        sp = Gtk.Spinner(); sp.start(); self.body.pack_start(sp, False, False, 40); self.next.set_sensitive(False)
        def fin(r, err):
            if self.pages[self.i].__name__ != cur: return
            for w in self.body.get_children(): w.destroy()
            done(r, err); self.body.show_all(); return False
        cur = self.pages[self.i].__name__; threaded(fn, fin)

    # ---- pages ----
    def p_welcome(self):
        self.hide_back = True; self.next.set_label('Start')
        self.title('Welcome to DaySetta', 'macOS on this machine. This installer prepares a small Linux base, downloads macOS from Apple and installs it.')

    def p_check(self):
        self.title('Checking this machine', 'DaySetta adapts macOS to what the processor has.')
        def done(r, err):
            if err: self.body.pack_start(lab('Could not read the machine: %s' % err, 'bad'), False, False, 0); return
            p, pre = r; self.S['probe'], self.S['pre'] = p, pre; c = p['cpu']
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4); card.get_style_context().add_class('card')
            card.pack_start(lab('<b>%s</b>  ·  %d cores  ·  %.1f GB memory  ·  %s' % (c['name'], c['cores'], p['memory']['total_mb'] / 1024, 'UEFI' if p['firmware']['uefi'] else 'no UEFI'), markup=True), False, False, 0)
            for f in c['features']:
                card.pack_start(lab('%s: %s' % (f['label'], 'native' if f['native'] else 'covered (' + f['cover'] + ')'), 'ok' if f['native'] else 'warn'), False, False, 0)
            card.pack_start(lab('Graphics: ' + (', '.join(g['name'] + (' (virtual)' if g['virtual'] else '') for g in p['gpus']) or 'none')), False, False, 4)
            card.pack_start(lab('Network: ' + ('online' if p['network']['online'] else 'offline'), 'ok' if p['network']['online'] else 'warn'), False, False, 0)
            self.body.pack_start(card, False, False, 0)
            for x in p['problems']: self.body.pack_start(lab(x, 'bad'), False, False, 6)
            miss = [i for i in pre['items'] if not i['ok']]
            if miss: self.body.pack_start(lab('This installer image cannot do a real installation yet. Missing: ' + ', '.join('%s (%s)' % (i['name'], i['hint']) for i in miss), 'bad'), False, False, 8)
            self.next.set_sensitive(not p['problems'])
        self.loading(lambda: (probe.probe(), stages.preflight(DEMO)), done)

    def p_network(self):
        self.title('Connect to the internet', 'macOS is downloaded from Apple (about 14 GB).')
        def done(r, err):
            net, wifi = r
            self.S['probe']['network'] = net
            if net['online']:
                self.body.pack_start(lab('Connected. This machine can reach the internet.', 'ok'), False, False, 0); return
            self.next.set_sensitive(False)
            self.body.pack_start(lab('This machine is offline. Plug in a network cable, or join a Wi-Fi network.', 'warn'), False, False, 0)
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            for ssid, sig, sec in wifi:
                b = Gtk.Button(label='%s    %s%%  %s' % (ssid, sig, sec or 'open')); b.set_halign(Gtk.Align.START)
                b.connect('clicked', lambda _w, s=ssid, c=sec: self.join(s, c)); box.pack_start(b, False, False, 0)
            self.body.pack_start(box, False, False, 8)
            r = Gtk.Button(label='Check again'); r.connect('clicked', lambda *_: self.show_page()); self.body.pack_start(r, False, False, 8)
        def work():
            out = subprocess.run(['nmcli', '-t', '-f', 'SSID,SIGNAL,SECURITY', 'device', 'wifi', 'list'], capture_output=True, text=True).stdout
            nets = []
            for l in out.splitlines():
                q = re.split(r'(?<!\\):', l)
                if len(q) >= 3 and q[0] and q[0] not in [n[0] for n in nets]: nets.append((q[0].replace('\\:', ':'), q[1], q[2]))
            return probe.network(wait=40), nets
        self.loading(work, done)

    def join(self, ssid, sec):
        pw = ''
        if sec and sec != '--':
            d = Gtk.Dialog(title='Wi-Fi password', transient_for=self, modal=True); e = Gtk.Entry(); e.set_visibility(False); e.set_activates_default(True)
            d.get_content_area().pack_start(lab('Password for %s' % ssid), False, False, 8); d.get_content_area().pack_start(e, False, False, 8)
            d.add_button('Cancel', Gtk.ResponseType.CANCEL); d.add_button('Join', Gtk.ResponseType.OK); d.set_default_response(Gtk.ResponseType.OK); d.show_all()
            ok = d.run() == Gtk.ResponseType.OK; pw = e.get_text(); d.destroy()
            if not ok: return
        threaded(lambda: subprocess.run(['nmcli', 'device', 'wifi', 'connect', ssid] + (['password', pw] if pw else []), capture_output=True, text=True, timeout=60) and time.sleep(3),
                 lambda r, e: self.show_page())

    def p_disk(self):
        self.title('Where should DaySetta be installed?', 'The whole disk is erased. Everything on it is lost.')
        ds = list(self.S['probe']['disks'])
        if DEMO: ds.append({'path': '/dev/demo0', 'size': 512 * GB, 'model': 'Demo SSD (nothing is written)', 'bus': 'nvme', 'partitions': [], 'installer_media': False})
        need = stages.need_gb() * GB
        group = None; box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8); box.get_style_context().add_class('card')
        for d in ds:
            ok = not d['installer_media'] and d['size'] >= need
            rb = Gtk.RadioButton.new_with_label_from_widget(group, '%s   %s   %s %s%s' % (d['path'], fmt_gb(d['size']), d['model'] or 'disk', d['bus'] or '', '   (installer media)' if d['installer_media'] else '' if ok else '   (too small)'))
            group = group or rb; rb.set_sensitive(ok)
            rb.connect('toggled', lambda w, d=d: w.get_active() and self.pick_disk(d)); box.pack_start(rb, False, False, 0)
            if ok and self.S.get('disk', {}).get('path') == d['path']: rb.set_active(True)
        if not ds: box.pack_start(lab('No disk found.', 'bad'), False, False, 0)
        self.body.pack_start(box, False, False, 0)
        self.sz_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6); self.body.pack_start(self.sz_box, False, False, 16)
        self.valid = lambda: 'disk' in self.S
        if 'disk' in self.S: self.pick_disk(self.S['disk'])

    def pick_disk(self, d):
        self.S['disk'] = d
        mx = stages.macos_range(d['size'] / GB)[1]; self.S['macos_gb'] = max(stages.MIN_MACOS_GB, min(self.S.get('macos_gb', 64), mx))
        for w in self.sz_box.get_children(): w.destroy()
        self.sz_box.pack_start(lab('Disk size for macOS: <b>%d GB</b>  (an image file that grows only as macOS uses it)' % self.S['macos_gb'], markup=True), False, False, 0)
        sc = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, stages.MIN_MACOS_GB, mx, 1); sc.set_value(self.S['macos_gb']); sc.set_draw_value(False)
        def ch(s):
            self.S['macos_gb'] = int(s.get_value()); self.sz_box.get_children()[0].set_markup('Disk size for macOS: <b>%d GB</b>  (an image file that grows only as macOS uses it)' % self.S['macos_gb'])
        sc.connect('value-changed', ch); self.sz_box.pack_start(sc, False, False, 0); self.sz_box.show_all()

    def p_version(self):
        self.title('Which version of macOS?', 'DaySetta downloads macOS from Apple and installs it for you.')
        def done(r, err):
            if err: self.body.pack_start(lab('Could not reach Apple\'s firmware list: %s' % err, 'bad'), False, False, 0); self.next.set_sensitive(False); return
            self.S['feed'] = imgs = r[:10]; group = None; box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8); box.get_style_context().add_class('card')
            for im in imgs:
                rb = Gtk.RadioButton.new_with_label_from_widget(group, 'macOS %s (%s)   %s   %s' % (im['version'], im['build'], fmt_gb(im['size']), 'supported' if im['tested'] else 'not supported yet'))
                group = group or rb; rb.set_sensitive(im['tested'])
                rb.connect('toggled', lambda w, im=im: w.get_active() and self.S.__setitem__('ipsw', im)); box.pack_start(rb, False, False, 0)
                if im['tested'] and 'ipsw' not in self.S: rb.set_active(True); self.S['ipsw'] = im
            self.body.pack_start(box, False, False, 0)
        self.valid = lambda: 'ipsw' in self.S
        self.loading(lambda: feed.supported(feed.fetch()), done)

    def p_account(self):
        self.title('Create your account', 'This is the administrator account of macOS.')
        g = Gtk.Grid(column_spacing=14, row_spacing=10); self.body.pack_start(g, False, False, 0)
        self.ent = {}
        for n, (k, t, sec) in enumerate((('full', 'Full name', False), ('name', 'Account name', False), ('pw', 'Password', True), ('pw2', 'Verify', True))):
            g.attach(lab(t), 0, n, 1, 1); e = Gtk.Entry(); e.set_width_chars(30); e.set_visibility(not sec); e.set_text(self.S.get(k, '')); g.attach(e, 1, n, 1, 1); self.ent[k] = e
            e.connect('changed', lambda *_: self.acct_changed())
        self.auto = Gtk.CheckButton(label='Log in automatically (otherwise the login window is shown)'); self.auto.set_active(self.S.get('auto', False)); self.body.pack_start(self.auto, False, False, 12)
        self.amsg = lab('', 'bad'); self.body.pack_start(self.amsg, False, False, 0); self.touched = False
        self.ent['name'].connect('key-press-event', lambda *_: setattr(self, 'touched', True) or False); self.valid = self.acct_valid; self.acct_changed()

    def acct_changed(self):
        e = self.ent
        if not self.touched and e['full'].has_focus(): e['name'].handler_block_by_func  # noqa
        full = e['full'].get_text()
        if not self.touched and e['full'].has_focus(): e['name'].set_text(re.sub(r'[^a-z0-9]', '', full.lower())[:20])
        n, p1, p2 = e['name'].get_text(), e['pw'].get_text(), e['pw2'].get_text()
        m = '' if not n or re.fullmatch(r'[a-z_][a-z0-9_-]{0,30}', n) else 'The account name uses lowercase letters, digits, - and _.'
        if not m and p1 and p2 and p1 != p2: m = 'The passwords do not match.'
        self.amsg.set_text(m); self.next.set_sensitive(self.acct_ok())

    def acct_ok(self):
        e = self.ent; return bool(e['full'].get_text() and re.fullmatch(r'[a-z_][a-z0-9_-]{0,30}', e['name'].get_text()) and len(e['pw'].get_text()) >= 4 and e['pw'].get_text() == e['pw2'].get_text())

    def acct_valid(self):
        if not self.acct_ok(): return False
        e = self.ent; self.S.update(full=e['full'].get_text(), name=e['name'].get_text(), pw=e['pw'].get_text(), pw2=e['pw2'].get_text(), auto=self.auto.get_active()); return True

    def p_graphics(self):
        self.title('Choose the graphics type', 'You can change this later in DaySetta Configurator.')
        rec, why = self.S['probe']['recommended_graphics'], self.S['probe']['graphics_reason']; self.S.setdefault('graphics', rec)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10); box.get_style_context().add_class('card'); group = None
        for k, t, d in (('full', 'Full', 'A machine with a physical GPU: hardware graphics, the smoothest macOS.'), ('minimal', 'Minimal', 'A virtual machine or a machine without a usable GPU: macOS draws on the processor.')):
            rb = Gtk.RadioButton.new_with_label_from_widget(group, t + ('   (recommended)' if rec == k else '') + '\n' + d); group = group or rb
            rb.set_active(self.S['graphics'] == k); rb.connect('toggled', lambda w, k=k: w.get_active() and self.S.__setitem__('graphics', k)); box.pack_start(rb, False, False, 0)
        self.body.pack_start(box, False, False, 0); self.body.pack_start(lab(why, 'lead'), False, False, 12)

    def p_summary(self):
        S = self.S; d = S['disk']; im = S['ipsw']; self.title('Ready to install', 'Review your choices.')
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6); card.get_style_context().add_class('card')
        for t in ('Disk: %s  %s  %s' % (d['path'], fmt_gb(d['size']), d['model']), 'macOS: %s (%s), disk image %d GB' % (im['version'], im['build'], S['macos_gb']),
                  'Account: %s (%s), %s' % (S['full'], S['name'], 'automatic login' if S['auto'] else 'login window'), 'Graphics: %s' % S['graphics']): card.pack_start(lab(t), False, False, 0)
        self.body.pack_start(card, False, False, 0)
        miss = [i for i in S['pre']['items'] if not i['ok']]
        self.chk = Gtk.CheckButton(label='I understand that all data on %s will be erased.' % d['path']); self.body.pack_start(self.chk, False, False, 14)
        self.next.set_label('Install'); self.next.set_sensitive(False)
        if miss: self.body.pack_start(lab('A real installation cannot start: ' + ', '.join(i['name'] for i in miss), 'bad'), False, False, 0)
        else: self.chk.connect('toggled', lambda w: self.next.set_sensitive(w.get_active()))

    def p_install(self):
        S = self.S; self.hide_back = self.hide_next = True
        cfg = {'disk': S['disk']['path'], 'macos_gb': S['macos_gb'], 'ipsw': S['ipsw'], 'graphics': S['graphics'], 'hostname': S['name'] + '-mac',
               'user': {'full_name': S['full'], 'name': S['name'], 'password': S['pw'], 'autologin': S['auto']}}
        err = stages.validate(cfg)
        if err: self.title('Cannot install', err); self.back.show(); return
        self.title('Installing DaySetta'); self.pb = Gtk.ProgressBar(); self.pb.set_show_text(True); self.body.pack_start(self.pb, False, False, 8)
        self.eta = lab('', 'lead'); self.body.pack_start(self.eta, False, False, 0); self.stg = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2); self.body.pack_start(self.stg, False, False, 10)
        sw = Gtk.ScrolledWindow(); sw.set_min_content_height(160); self.tv = Gtk.TextView(); self.tv.set_editable(False); self.tv.modify_font(Pango.FontDescription('monospace 9')); sw.add(self.tv); self.body.pack_start(sw, True, True, 0)
        self.inst = dsinstall.Install(DEMO, ''); self.inst.start(cfg); GLib.timeout_add(500, self.tick)

    def tick(self):
        with self.inst.lock: st = {k: (list(v) if isinstance(v, list) else v) for k, v in self.inst.state.items()}
        self.pb.set_fraction(st['overall']); self.pb.set_text('%d%%' % round(st['overall'] * 100))
        self.eta.set_text(('About %s remaining' % fmt_t(st['eta_s'])) if st['phase'] == 'running' and st['eta_s'] is not None else '')
        for w in self.stg.get_children(): w.destroy()
        for s in st['stages']:
            mark = {'done': '✓', 'running': '●', 'pending': '○'}[s['status']]
            self.stg.pack_start(lab('%s  %s%s' % (mark, s['label'], ('  —  ' + s['detail']) if s['status'] == 'running' and s['detail'] else ''), 'ok' if s['status'] == 'done' else None), False, False, 0)
        self.stg.show_all(); self.tv.get_buffer().set_text('\n'.join(st['log'][-60:]))
        if st['phase'] == 'done': self.i = len(self.pages) - 1; self.show_page(); return False
        if st['phase'] in ('error', 'cancelled'):
            self.eta.set_text('The installation stopped: %s' % (st['error'] or 'cancelled')); self.eta.get_style_context().add_class('bad'); return False
        return True

    def p_done(self):
        self.hide_back = True; self.title('DaySetta is installed', 'Remove the installation media and restart. The machine starts straight into macOS.'); self.next.set_label('Restart')
        self.valid = lambda: (None if DEMO else subprocess.run(['systemctl', 'reboot'])) and False


if __name__ == '__main__':
    try:
        w = App(); w.connect('destroy', Gtk.main_quit); Gtk.main()
    except Exception:
        tb = traceback.format_exc(); open('/tmp/dsi-gui-error.log', 'w').write(tb); print(tb, file=sys.stderr); sys.exit(1)
