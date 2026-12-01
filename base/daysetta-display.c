// SPDX-License-Identifier: GPL-2.0-only
/*
 * daysetta-display: the Linux base's only user interface. Shows the hosted macOS's framebuffer on the machine's own
 * display and sends the machine's keyboard and pointer to it.
 *
 *   daysetta-display [-f FB_DUMP] [-i INPUT_IN] [-d /dev/fb0] [-r FPS]
 *
 *  - display: xnu.ko dumps the macOS framebuffer (raw 32-bit BGRA, W x H) to FB_DUMP (a tmpfs file) every few ms; this
 *    copies the rows that changed to the display's framebuffer (fbdev: efifb, simpledrm, virtio-gpu, any KMS driver
 *    through its fbdev emulation), centred when the sizes differ.
 *  - input: every evdev keyboard, mouse, touchpad and tablet is grabbed (Linux's console gets nothing) and its events
 *    go to INPUT_IN in the 8-byte records XnuInput reads (type u16, code u16, value s32). Relative pointers are
 *    integrated here into an absolute position (XnuInput takes absolute coordinates 0..32767), absolute devices
 *    (tablets, VM pointers) are scaled by their reported range.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/fb.h>
#include <linux/input.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include <dirent.h>

#define MAXDEV 32
struct dev { int fd; int abs; int minx, maxx, miny, maxy; int active; char path[300]; };
static struct dev devs[MAXDEV];
static int out = -1;
static int sw = 1280, sh = 800;		/* the macOS framebuffer size */
static int px = 16384, py = 16384;		/* pointer position, 0..32767 */
static volatile sig_atomic_t stop;

static void emit(uint16_t t, uint16_t c, int32_t v)
{
	uint8_t rec[8];
	memcpy(rec, &t, 2); memcpy(rec + 2, &c, 2); memcpy(rec + 4, &v, 4);
	if (write(out, rec, 8) < 0 && errno != EINTR) { /* the queue is a plain file: nothing to do */ }
}

static int clampi(int v, int lo, int hi) { return v < lo ? lo : v > hi ? hi : v; }

#define BITS(n) ((n) / 8 + 1)
static int test_bit(int b, const unsigned char *a) { return a[b / 8] & (1 << (b % 8)); }

static void open_dev(const char *path)
{
	for (int i = 0; i < MAXDEV; i++) if (devs[i].active && !strcmp(devs[i].path, path)) return;
	int fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
	if (fd < 0) return;
	unsigned char ev[BITS(EV_MAX)] = {0}, key[BITS(KEY_MAX)] = {0}, rel[BITS(REL_MAX)] = {0}, abs_[BITS(ABS_MAX)] = {0};
	ioctl(fd, EVIOCGBIT(0, sizeof ev), ev);
	ioctl(fd, EVIOCGBIT(EV_KEY, sizeof key), key);
	ioctl(fd, EVIOCGBIT(EV_REL, sizeof rel), rel);
	ioctl(fd, EVIOCGBIT(EV_ABS, sizeof abs_), abs_);
	int is_kbd = test_bit(EV_KEY, ev) && test_bit(KEY_A, key) && test_bit(KEY_ENTER, key);
	int is_rel = test_bit(EV_REL, ev) && test_bit(REL_X, rel) && test_bit(REL_Y, rel);
	int is_abs = test_bit(EV_ABS, ev) && test_bit(ABS_X, abs_) && test_bit(ABS_Y, abs_) && test_bit(BTN_LEFT, key) | test_bit(BTN_TOUCH, key);
	if (!is_kbd && !is_rel && !is_abs) { close(fd); return; }
	struct dev *d = NULL;
	for (int i = 0; i < MAXDEV; i++) if (!devs[i].active) { d = &devs[i]; break; }
	if (!d) { close(fd); return; }
	memset(d, 0, sizeof *d);
	d->fd = fd; d->active = 1; snprintf(d->path, sizeof d->path, "%s", path);
	if (is_abs && !is_rel) {
		struct input_absinfo ax, ay;
		if (ioctl(fd, EVIOCGABS(ABS_X), &ax) == 0 && ioctl(fd, EVIOCGABS(ABS_Y), &ay) == 0 && ax.maximum > ax.minimum && ay.maximum > ay.minimum) {
			d->abs = 1; d->minx = ax.minimum; d->maxx = ax.maximum; d->miny = ay.minimum; d->maxy = ay.maximum;
		}
	}
	if (ioctl(fd, EVIOCGRAB, 1) < 0) fprintf(stderr, "daysetta-display: cannot grab %s\n", path);
	char name[80] = ""; ioctl(fd, EVIOCGNAME(sizeof name), name);
	fprintf(stderr, "daysetta-display: input %s (%s)%s%s%s\n", path, name, is_kbd ? " keyboard" : "", is_rel ? " pointer" : "", d->abs ? " absolute" : "");
}

static void scan_devs(void)
{
	DIR *dir = opendir("/dev/input");
	if (!dir) return;
	struct dirent *e;
	while ((e = readdir(dir))) {
		if (strncmp(e->d_name, "event", 5)) continue;
		char p[300]; snprintf(p, sizeof p, "/dev/input/%s", e->d_name);
		open_dev(p);
	}
	closedir(dir);
}

static void handle(struct dev *d)
{
	struct input_event ie[64];
	ssize_t n = read(d->fd, ie, sizeof ie);
	if (n < 0) { if (errno != EAGAIN) { close(d->fd); d->active = 0; } return; }
	int moved = 0;
	for (int i = 0; i < n / (ssize_t)sizeof *ie; i++) {
		struct input_event *e = &ie[i];
		if (e->type == EV_KEY) { emit(EV_KEY, e->code, e->value); }
		else if (e->type == EV_REL) {
			if (e->code == REL_X) { px = clampi(px + e->value * 20, 0, 32767); moved = 1; }
			else if (e->code == REL_Y) { py = clampi(py + e->value * 20, 0, 32767); moved = 1; }
			else if (e->code == REL_WHEEL) emit(EV_REL, 8, e->value);
		} else if (e->type == EV_ABS && d->abs) {
			if (e->code == ABS_X) { px = (int)((int64_t)(e->value - d->minx) * 32767 / (d->maxx - d->minx)); moved = 1; }
			else if (e->code == ABS_Y) { py = (int)((int64_t)(e->value - d->miny) * 32767 / (d->maxy - d->miny)); moved = 1; }
		} else if (e->type == EV_SYN && e->code == SYN_REPORT) {
			if (moved) { emit(EV_ABS, 0, px); emit(EV_ABS, 1, py); moved = 0; }
			emit(EV_SYN, 0, 0);
		}
	}
}


/* ---- boot splash: black, a ring mark and a progress bar until macOS has something real to show -------------------- */
static int splash_on = 1;
static double splash_t0;
static double now_s(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec / 1e9; }
static void put(uint8_t *fbmem, const struct fb_fix_screeninfo *fi, const struct fb_var_screeninfo *vi, int x, int y, uint8_t v)
{
	if (x < 0 || y < 0 || x >= (int)vi->xres || y >= (int)vi->yres) return;
	uint8_t *p = fbmem + (size_t)y * fi->line_length + (size_t)x * 4; p[0] = p[1] = p[2] = v; p[3] = 0xff;
}
static void splash_draw(uint8_t *fbmem, const struct fb_fix_screeninfo *fi, const struct fb_var_screeninfo *vi, int first)
{
	int cx = vi->xres / 2, cy = vi->yres / 2 - vi->yres / 14, R = vi->yres / 9, T = R / 8 + 1;
	if (first) {
		for (int y = 0; y < (int)vi->yres; y++) memset(fbmem + (size_t)y * fi->line_length, 0, (size_t)vi->xres * 4);
		/* the mark: a planet and its tilted orbit */
		double ca = 0.9397, sa = -0.3420, ea = R * 1.15, eb = R * 0.42, pr = R * 0.62, th = 0.085;
		for (int y = cy - R - 2; y <= cy + R + 2; y++)
			for (int x = cx - R - 2 - R / 6; x <= cx + R + 2 + R / 6; x++) {
				double dx = x - cx, dy = y - cy, u = dx * ca + dy * sa, w = -dx * sa + dy * ca;
				double e = (u / ea) * (u / ea) + (w / eb) * (w / eb), d2 = dx * dx + dy * dy;
				int v = 0;
				if (d2 <= pr * pr) v = 238;
				else if (e <= 1.0 && e >= (1 - th * 2) * (1 - th * 2) && !(w < 0 && d2 <= (pr + T) * (pr + T))) v = 238;	/* the orbit passes behind the planet */
				if (v) put(fbmem, fi, vi, x, y, v);
			}
	}
	/* the bar: 12% of the width, below the mark; progress eases towards 92% (macOS boots in ~30-40 s) */
	int bw = vi->xres / 8, bh = 4, bx = cx - bw / 2, by = cy + R + vi->yres / 10;
	double tt = now_s() - splash_t0, p = 0.92 * tt / (tt + 14.0);	/* saturating, no libm */ int fill = (int)(bw * p);
	for (int y = by; y < by + bh; y++) for (int x = bx; x < bx + bw; x++) put(fbmem, fi, vi, x, y, x - bx < fill ? 235 : 60);
}
/* macOS has something real when a sample of its frame has many distinct colours (a wallpaper, a login window) */
static int frame_is_real(const uint8_t *src, size_t n)
{
	uint32_t seen[64] = {0}; int distinct = 0;
	for (size_t i = 0; i + 4 <= n; i += 4 * 4099) {
		uint32_t v; memcpy(&v, src + i, 4); v &= 0x00ffffff; unsigned h = (v * 2654435761u) >> 26;
		for (int k = 0; k < 64; k++) { unsigned j = (h + k) & 63; if (seen[j] == v + 1) break; if (!seen[j]) { seen[j] = v + 1; distinct++; break; } }
	}
	return distinct > 24;
}

/* ---- the pointer: macOS draws its cursor on a hardware plane that is not in the frame we blit, so this draws one over it, at the
   position the pointer devices report (the same position macOS is given) ------------------------------------------------- */
static const char *arrow[] = {
	"#          ", "##         ", "#.#        ", "#..#       ", "#...#      ", "#....#     ", "#.....#    ", "#......#   ", "#.......#  ",
	"#........# ", "#.....#####", "#..#..#    ", "#.# #..#   ", "##  #..#   ", "#    #..#  ", "     #..#  ", "      ##   " };
#define ARROW_W 11
#define ARROW_H 17
static int cur_drawn, cur_x, cur_y, cur_s = 1, ptr_seen;
static uint32_t cur_save[ARROW_W * 3 * ARROW_H * 3];
static uint8_t rowdirty[8192];

static void cursor_update(uint8_t *fbmem, const struct fb_fix_screeninfo *fi, const struct fb_var_screeninfo *vi, int ox, int oy)
{
	int S = vi->yres > 1000 ? 2 : 1, W = ARROW_W * S, H = ARROW_H * S;
	if (!ptr_seen && (px != 16384 || py != 16384)) ptr_seen = 1;
	int nx = ox + (int)((int64_t)px * sw / 32768), ny = oy + (int)((int64_t)py * sh / 32768);
	int stale = 0;
	if (cur_drawn)
		for (int r = 0; r < cur_s * ARROW_H && !stale; r++) { int y = cur_y + r; if (y >= 0 && y < 8192 && rowdirty[y]) stale = 1; }
	if (cur_drawn && !stale && nx == cur_x && ny == cur_y && S == cur_s) { memset(rowdirty, 0, sizeof rowdirty); return; }
	if (cur_drawn) {	/* put back what was under the old one, except in rows a new frame has since replaced */
		int Wo = ARROW_W * cur_s;
		for (int r = 0; r < ARROW_H * cur_s; r++) {
			int y = cur_y + r; if (y < 0 || y >= (int)vi->yres || (y < 8192 && rowdirty[y])) continue;
			for (int c = 0; c < Wo; c++) { int x = cur_x + c; if (x < 0 || x >= (int)vi->xres) continue;
				memcpy(fbmem + (size_t)y * fi->line_length + (size_t)x * 4, &cur_save[r * Wo + c], 4); }
		}
		cur_drawn = 0;
	}
	memset(rowdirty, 0, sizeof rowdirty);
	if (!ptr_seen) return;
	if (nx < 0) nx = 0; if (ny < 0) ny = 0;
	for (int r = 0; r < H; r++) for (int c = 0; c < W; c++) {
		int x = nx + c, y = ny + r; uint32_t keep = 0;
		if (x < (int)vi->xres && y < (int)vi->yres) {
			uint8_t *d = fbmem + (size_t)y * fi->line_length + (size_t)x * 4; memcpy(&keep, d, 4);
			char ch = arrow[r / S][c / S];
			if (ch == '#') { d[0] = d[1] = d[2] = 0; d[3] = 0xff; } else if (ch == '.') { d[0] = d[1] = d[2] = 0xff; d[3] = 0xff; }
		}
		cur_save[r * W + c] = keep;
	}
	cur_x = nx; cur_y = ny; cur_s = S; cur_drawn = 1;
}

static void on_signal(int s) { (void)s; stop = 1; }

int main(int argc, char **argv)
{
	const char *dump = "/dev/shm/xnu-fb.raw", *inq = "/var/tmp/xnu-input", *fbdev = "/dev/fb0";
	int fps = 30, o;
	while ((o = getopt(argc, argv, "f:i:d:r:s:S")) != -1) {
		if (o == 'f') dump = optarg; else if (o == 'i') inq = optarg; else if (o == 'd') fbdev = optarg;
		else if (o == 'r') fps = atoi(optarg);
		else if (o == 's') sscanf(optarg, "%dx%d", &sw, &sh);
		else if (o == 'S') splash_on = 0;
	}
	signal(SIGTERM, on_signal); signal(SIGINT, on_signal);
	out = open(inq, O_WRONLY | O_APPEND | O_CREAT | O_CLOEXEC, 0666);
	if (out < 0) { perror(inq); return 1; }
	int fb = -1; uint8_t *fbmem = NULL; size_t fbsize = 0; struct fb_var_screeninfo vi; struct fb_fix_screeninfo fi;
	int dumpfd = -1; uint8_t *prev = NULL;
	time_t last_scan = 0; long frame_ns = 1000000000L / fps; int splash_first = 1; splash_t0 = now_s();
	while (!stop) {
		struct timespec t0; clock_gettime(CLOCK_MONOTONIC, &t0);
		if (time(NULL) - last_scan >= 2) { scan_devs(); last_scan = time(NULL); if (fb >= 0) ioctl(fb, FBIOBLANK, FB_BLANK_UNBLANK); }
		if (fb >= 0) {	/* the display driver can be replaced while we run (the firmware's framebuffer by the GPU's driver): the old fb0 is gone */
			struct fb_fix_screeninfo f2; struct fb_var_screeninfo v2;
			if (ioctl(fb, FBIOGET_FSCREENINFO, &f2) != 0 || ioctl(fb, FBIOGET_VSCREENINFO, &v2) != 0 || memcmp(f2.id, fi.id, sizeof f2.id) ||
			    v2.xres != vi.xres || v2.yres != vi.yres || f2.line_length != fi.line_length) {
				munmap(fbmem, fbsize); close(fb); fb = -1; fbmem = NULL; splash_first = 1; cur_drawn = 0;
				if (prev) memset(prev, 0, (size_t)sw * sh * 4);	/* everything is drawn again on the new framebuffer */
			}
		}
		if (fb < 0) {
			fb = open(fbdev, O_RDWR | O_CLOEXEC);
			if (fb >= 0 && ioctl(fb, FBIOGET_VSCREENINFO, &vi) == 0 && ioctl(fb, FBIOGET_FSCREENINFO, &fi) == 0 && vi.bits_per_pixel == 32) {
				fbsize = (size_t)fi.line_length * vi.yres_virtual;
				fbmem = mmap(NULL, fbsize, PROT_READ | PROT_WRITE, MAP_SHARED, fb, 0);
				if (fbmem == MAP_FAILED) { fbmem = NULL; close(fb); fb = -1; }
				else {
					/* a DRM framebuffer's scanout is switched on by a mode set (fbcon does it when it takes the console over, which the base's
					   quiet console never does): without it the host's display says "output is not active" however much is drawn */
					vi.activate = FB_ACTIVATE_NOW | FB_ACTIVATE_FORCE; ioctl(fb, FBIOPUT_VSCREENINFO, &vi);
					ioctl(fb, FBIOBLANK, FB_BLANK_UNBLANK); ioctl(fb, FBIOGET_VSCREENINFO, &vi); ioctl(fb, FBIOGET_FSCREENINFO, &fi);
					fprintf(stderr, "daysetta-display: %s %ux%u, macOS %dx%d\n", fbdev, vi.xres, vi.yres, sw, sh);
				}
			} else if (fb >= 0) { close(fb); fb = -1; }
		}
		if (dumpfd < 0) dumpfd = open(dump, O_RDONLY | O_CLOEXEC);
		if (splash_on && fbmem) {
			size_t need = (size_t)sw * sh * 4; int real = 0;
			if (dumpfd >= 0) {
				uint8_t *src = mmap(NULL, need, PROT_READ, MAP_SHARED, dumpfd, 0); struct stat st;
				if (src != MAP_FAILED) { if (fstat(dumpfd, &st) == 0 && (size_t)st.st_size >= need) real = frame_is_real(src, need); munmap(src, need); }
			}
			if (real || now_s() - splash_t0 > 240) { splash_on = 0; if (prev) memset(prev, 0, (size_t)sw * sh * 4); }	/* show macOS (or the dump, if it never came) */
			else { splash_draw(fbmem, &fi, &vi, splash_first); splash_first = 0; }
		}
		if (!splash_on && dumpfd >= 0 && fbmem) {
			size_t need = (size_t)sw * sh * 4;
			if (!prev) { prev = calloc(1, need); }
			uint8_t *src = mmap(NULL, need, PROT_READ, MAP_SHARED, dumpfd, 0);
			struct stat st;
			if (src != MAP_FAILED && fstat(dumpfd, &st) == 0 && (size_t)st.st_size >= need) {
				int ox = ((int)vi.xres - sw) / 2, oy = ((int)vi.yres - sh) / 2; if (ox < 0) ox = 0; if (oy < 0) oy = 0;
				int w = sw < (int)vi.xres ? sw : (int)vi.xres, h = sh < (int)vi.yres ? sh : (int)vi.yres;
				for (int y = 0; y < h; y++) {
					uint8_t *s = src + (size_t)y * sw * 4, *p = prev + (size_t)y * sw * 4;
					if (memcmp(s, p, (size_t)w * 4)) {
						memcpy(fbmem + (size_t)(y + oy) * fi.line_length + (size_t)ox * 4, s, (size_t)w * 4);
						memcpy(p, s, (size_t)w * 4);
						if (y + oy < 8192) rowdirty[y + oy] = 1;
					}
				}
			}
			if (src != MAP_FAILED) { int cox = ((int)vi.xres - sw) / 2, coy = ((int)vi.yres - sh) / 2; cursor_update(fbmem, &fi, &vi, cox < 0 ? 0 : cox, coy < 0 ? 0 : coy); munmap(src, need); }
		}
		struct pollfd pf[MAXDEV]; struct dev *map[MAXDEV]; int np = 0;
		for (int i = 0; i < MAXDEV; i++) if (devs[i].active) { pf[np].fd = devs[i].fd; pf[np].events = POLLIN; map[np++] = &devs[i]; }
		struct timespec t1; clock_gettime(CLOCK_MONOTONIC, &t1);
		long spent = (t1.tv_sec - t0.tv_sec) * 1000000000L + (t1.tv_nsec - t0.tv_nsec);
		int wait_ms = (int)((frame_ns - spent) / 1000000); if (wait_ms < 1) wait_ms = 1;
		if (np) {
			if (poll(pf, np, wait_ms) > 0) for (int i = 0; i < np; i++) if (pf[i].revents & (POLLIN | POLLERR | POLLHUP)) handle(map[i]);
		} else usleep(wait_ms * 1000);
	}
	for (int i = 0; i < MAXDEV; i++) if (devs[i].active) { ioctl(devs[i].fd, EVIOCGRAB, 0); close(devs[i].fd); }
	return 0;
}
