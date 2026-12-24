# SIFA Electron - Pydroid 3 app for PI_Detector_V5 (needs: pip install pygame)
# Page 1: control panel.  Page 2: live 3D decay-curve graph.
import math, queue, random, socket, threading, time
from collections import deque
import pygame

HOST, PORT = "192.168.4.1", 3333
W, H = 720, 1280
N_PTS, N_ROWS = 16, 36
MODES = ["SEARCH", "MENU (LCD)", "EDIT (LCD)", "ZEROING...", "CAL DELAY...", "CAL FREQ..."]


class Link(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.rx = queue.Queue(maxsize=300)
        self.tx = queue.Queue(maxsize=50)
        self.sock = None
        self.online = False
        self.running = True

    def send(self, text):
        if self.online:
            try:
                self.tx.put_nowait(text)
            except queue.Full:
                pass

    def run(self):
        while self.running:
            try:
                with socket.create_connection((HOST, PORT), timeout=3) as s:
                    s.settimeout(0.05)
                    while not self.tx.empty():      # drop stale commands
                        self.tx.get_nowait()
                    self.online = True
                    s.sendall(b"GET\n")
                    buf, last = b"", time.time()
                    while self.running:
                        while not self.tx.empty():
                            s.sendall((self.tx.get_nowait() + "\n").encode())
                        try:
                            chunk = s.recv(1024)
                            if not chunk:
                                break
                            buf += chunk
                            last = time.time()
                        except socket.timeout:
                            if time.time() - last > 4:
                                break
                        *lines, buf = buf.split(b"\n")
                        buf = buf[-256:]
                        for ln in lines:
                            try:
                                self.rx.put_nowait(ln.decode("ascii", "ignore").strip())
                            except queue.Full:
                                pass
            except OSError:
                pass
            self.online = False
            time.sleep(1)


class App:
    def __init__(self):
        pygame.init()
        self.screen = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
        self.canvas = pygame.Surface((W, H))
        self.fonts = {}
        self.link = Link()
        self.link.start()
        self.page, self.menu, self.demo = 0, False, False
        self.d = dict(mv=0, base=0, dev=0, thr=1, metal=0, mode=0)
        self.s = dict(FREQ=500, PW=150, DLY=70, SENS=10, BAL=1, POL=1)
        self.hist = deque([0.0] * 180, maxlen=180)
        self.rows = deque(maxlen=N_ROWS)
        self.curve = [0] * N_PTS
        self.ref = None
        self.want_ref = True
        self.diff, self.paused = True, False
        self.yaw, self.pitch, self.zoom = -0.6, 0.55, 1.0
        self.drag = None
        self.buttons = []
        self.demo_t = 0

    # ---------- data ----------
    def parse(self, line):
        p = line.split(",")
        try:
            v = [int(x) for x in p[1:]]
        except ValueError:
            return
        if p[0] == "D" and len(v) == 6:
            old = self.d["mode"]
            self.d = dict(zip(("mv", "base", "dev", "thr", "metal", "mode"), v))
            self.hist.append(self.d["dev"] / max(1, self.d["thr"]))
            if old == 3 and self.d["mode"] == 0:     # zero finished -> new reference
                self.want_ref = True
        elif p[0] == "S" and len(v) == 6:
            self.s = dict(zip(("FREQ", "PW", "DLY", "SENS", "BAL", "POL"), v))
        elif p[0] == "C" and len(v) == N_PTS:
            self.curve = v
            if self.want_ref and self.d["mode"] == 0:
                self.ref, self.want_ref = v[:], False
                self.rows.clear()
            if not self.paused:
                self.rows.appendleft(v[:])

    def fake(self):
        if time.time() - self.demo_t < 0.08:
            return
        self.demo_t = t = time.time()
        hit = max(0.0, math.sin(t * 1.1)) ** 6
        c = [int(4500 * math.exp(-i / 9) + 300 - hit * 900 * math.exp(-((i - 5) / 4) ** 2)
                 + random.uniform(-25, 25)) for i in range(N_PTS)]
        dev = int(hit * 250 + random.uniform(-8, 8))
        self.parse("D,%d,4000,%d,33,%d,0" % (4000 - dev, dev, dev > 33))
        self.parse("C," + ",".join(map(str, c)))

    def set(self, key, step):
        limits = dict(SENS=(1, 20), FREQ=(300, 800), PW=(50, 250), DLY=(20, 200), BAL=(0, 2))
        if key == "POL":
            val = -self.s["POL"]
        else:
            lo, hi = limits[key]
            val = min(hi, max(lo, self.s[key] + step))
        self.s[key] = val
        self.link.send("SET %s %d" % (key, val))
        if key in ("FREQ", "PW", "DLY", "POL"):
            self.want_ref = True

    def cmd(self, name):
        self.link.send("CMD " + name)
        if name in ("ZERO", "CAL", "RESET"):
            self.want_ref = True

    # ---------- drawing helpers ----------
    def text(self, s, size, color, pos, anchor="center"):
        f = self.fonts.get(size) or self.fonts.setdefault(size, pygame.font.Font(None, size))
        img = f.render(str(s), True, color)
        r = img.get_rect(**{anchor: pos})
        self.canvas.blit(img, r)

    def button(self, rect, label, action, color=(58, 64, 72), size=36):
        r = pygame.Rect(rect)
        pygame.draw.rect(self.canvas, (10, 10, 12), r.move(0, 5), border_radius=16)
        pygame.draw.rect(self.canvas, color, r, border_radius=16)
        pygame.draw.rect(self.canvas, (140, 148, 160), r, 2, border_radius=16)
        self.text(label, size, (240, 240, 240), r.center)
        self.buttons.append((r, action))

    def knob(self, center, label, color, action):
        pygame.draw.circle(self.canvas, (15, 15, 17), (center[0], center[1] + 6), 82)
        pygame.draw.circle(self.canvas, (150, 155, 162), center, 80)
        pygame.draw.circle(self.canvas, color, center, 68)
        self.text(label, 40, (255, 255, 255), center)
        self.buttons.append((pygame.Rect(center[0] - 82, center[1] - 82, 164, 164), action))

    # ---------- page 1 ----------
    def panel(self):
        c, d, s = self.canvas, self.d, self.s
        pygame.draw.rect(c, (46, 50, 56), (16, 150, W - 32, H - 166), border_radius=34)
        pygame.draw.rect(c, (120, 126, 136), (16, 150, W - 32, H - 166), 3, border_radius=34)
        self.text("SIFA  ELECTRON", 58, (230, 200, 90), (W // 2, 200))
        ink, lcd = (20, 40, 18), (165, 196, 92)
        pygame.draw.rect(c, (12, 14, 12), (44, 240, 632, 600), border_radius=18)
        pygame.draw.rect(c, lcd, (60, 256, 600, 568), border_radius=8)
        if self.menu:
            self.draw_menu(ink)
        else:
            level = max(0, min(99, int(d["dev"] / max(1, d["thr"]) * 50)))
            state = "METAL!" if d["metal"] and d["mode"] == 0 else MODES[min(d["mode"], 5)]
            self.text(state, 62, ink, (W // 2, 300))
            self.text("%02d" % level, 220, ink, (W // 2, 430))
            for i in range(30):
                on = i < level * 30 // 99
                pygame.draw.rect(c, ink, (84 + i * 18.5, 525, 14, 56), 0 if on else 1)
            self.text("V %.2f    Dev %+d mV    Thr %d" % (d["mv"] / 1000, d["dev"], d["thr"]),
                      36, ink, (W // 2, 615))
            pts = [(80 + i * 560 / 179, 750 - max(-1, min(3, v)) * 30)
                   for i, v in enumerate(self.hist)]
            for x in range(80, 640, 14):
                pygame.draw.line(c, ink, (x, 720), (x + 6, 720))
            pygame.draw.lines(c, ink, False, pts, 3)
            self.text("F %dHz   PW %dus   DLY %dus   S %d" %
                      (s["FREQ"], s["PW"], s["DLY"], s["SENS"]), 34, ink, (W // 2, 795))
        if d["mode"] in (4, 5):
            self.button((210, 865, 300, 90), "CANCEL CAL", lambda: self.cmd("ABORT"), (150, 50, 40))
        else:
            self.button((60, 865, 180, 90), "SENS -", lambda: self.set("SENS", -1))
            self.text("SENS %d" % s["SENS"], 46, (240, 240, 240), (W // 2, 910))
            self.button((480, 865, 180, 90), "SENS +", lambda: self.set("SENS", 1))
        self.knob((140, 1085), "ZERO", (170, 50, 45), lambda: self.cmd("ZERO"))
        self.knob((360, 1085), "MENU", (45, 85, 150), self.toggle_menu)
        self.knob((580, 1085), "SAVE", (50, 120, 70), lambda: self.cmd("SAVE"))

    def toggle_menu(self):
        self.menu = not self.menu

    def draw_menu(self, ink):
        rows = [("Sensitivity", "SENS", 1, str(self.s["SENS"])),
                ("Frequency", "FREQ", 10, "%dHz" % self.s["FREQ"]),
                ("Pulse width", "PW", 5, "%dus" % self.s["PW"]),
                ("Sample delay", "DLY", 2, "%dus" % self.s["DLY"]),
                ("Auto balance", "BAL", 1, ["OFF", "SLOW", "FAST"][self.s["BAL"] % 3]),
                ("Polarity", "POL", 1, "DROP" if self.s["POL"] > 0 else "RISE")]
        for i, (name, key, step, val) in enumerate(rows):
            y = 272 + i * 76
            self.text(name, 38, ink, (78, y + 33), "midleft")
            self.button((340, y, 80, 64), "-", lambda k=key, n=step: self.set(k, -n), ink, 56)
            self.text(val, 40, ink, (500, y + 33))
            self.button((564, y, 80, 64), "+", lambda k=key, n=step: self.set(k, n), ink, 56)
        self.button((76, 736, 270, 70), "AUTO CALIBRATE", self.start_cal, ink, 34)
        self.button((374, 736, 270, 70), "RESET DEFAULT", lambda: self.cmd("RESET"), ink, 34)

    def start_cal(self):
        self.menu = False
        self.cmd("CAL")

    # ---------- page 2 ----------
    def project(self, x, y, z):
        cy, sy = math.cos(self.yaw), math.sin(self.yaw)
        cp, sp = math.cos(self.pitch), math.sin(self.pitch)
        x, z = x * cy - z * sy, x * sy + z * cy
        y, z = y * cp + z * sp, z * cp - y * sp
        k = 3.2 / (3.2 + z) * 290 * self.zoom
        return (W / 2 + x * k, 540 - y * k), z

    def height(self, row, i):
        if self.diff and self.ref:
            return max(-0.4, min(1.2, (self.ref[i] - row[i]) * self.s["POL"] / 200))
        return row[i] / 5000 * 1.1 - 0.4

    @staticmethod
    def color(h):
        stops = [(-0.4, (40, 40, 160)), (0.0, (0, 140, 190)), (0.25, (40, 200, 90)),
                 (0.6, (240, 210, 40)), (1.2, (240, 50, 40))]
        for (a, ca), (b, cb) in zip(stops, stops[1:]):
            if h <= b:
                t = max(0, (h - a) / (b - a))
                return tuple(int(p + (q - p) * t) for p, q in zip(ca, cb))
        return stops[-1][1]

    def line3(self, a, b, color=(80, 100, 130)):
        pygame.draw.line(self.canvas, color, self.project(*a)[0], self.project(*b)[0], 2)

    def graph(self):
        c = self.canvas
        pygame.draw.rect(c, (8, 12, 22), (0, 150, W, 800))
        c.set_clip((0, 150, W, 800))
        for i in range(6):
            u = -1 + i * 0.4
            self.line3((u, -0.4, -1), (u, -0.4, 1), (35, 50, 75))
            self.line3((-1, -0.4, u), (1, -0.4, u), (35, 50, 75))
        quads = []
        grid = []
        for r, row in enumerate(self.rows):
            z = -1 + 2 * r / (N_ROWS - 1)
            hs = [self.height(row, i) for i in range(N_PTS)]
            grid.append([(self.project(-1 + 2 * i / (N_PTS - 1), h, z), h)
                         for i, h in enumerate(hs)])
        for a, b in zip(grid, grid[1:]):
            for i in range(N_PTS - 1):
                q = (a[i], a[i + 1], b[i + 1], b[i])
                depth = sum(p[0][1] for p in q)
                quads.append((depth, [p[0][0] for p in q], sum(p[1] for p in q) / 4))
        for _, pts, h in sorted(quads, key=lambda q: q[0], reverse=True):
            pygame.draw.polygon(c, self.color(h), pts)
            pygame.draw.polygon(c, (15, 20, 35), pts, 1)
        for label, pos in (("20us", (-1, -0.4, -1.2)), ("delay >", (0, -0.4, -1.3)),
                           ("170us", (1, -0.4, -1.2)), ("older", (1.2, -0.4, 1))):
            self.text(label, 30, (170, 190, 220), self.project(*pos)[0])
        c.set_clip(None)
        self.text("METAL!" if self.d["metal"] else MODES[min(self.d["mode"], 5)], 56,
                  (255, 80, 60) if self.d["metal"] else (120, 220, 160), (W // 2, 185))

        pygame.draw.rect(c, (18, 24, 38), (20, 965, 680, 180), border_radius=12)
        for data, col in ((self.ref, (110, 120, 140)), (self.curve, (255, 210, 60))):
            if data:
                pts = [(40 + i * 640 / (N_PTS - 1), 1135 - data[i] * 160 / 5000)
                       for i in range(N_PTS)]
                pygame.draw.lines(c, col, False, pts, 4)
        self.text("decay (yellow) / reference (grey)", 28, (170, 180, 200), (40, 985), "midleft")
        labels = [("DIFF" if self.diff else "RAW", self.flip_diff),
                  ("PLAY" if self.paused else "PAUSE", self.flip_pause),
                  ("SET REF", self.set_ref),
                  ("ZOOM -", lambda: self.set_zoom(0.85)),
                  ("ZOOM +", lambda: self.set_zoom(1.18))]
        for i, (label, fn) in enumerate(labels):
            self.button((20 + i * 138, 1165, 128, 90), label, fn, size=34)

    def flip_diff(self):
        self.diff = not self.diff

    def flip_pause(self):
        self.paused = not self.paused

    def set_ref(self):
        self.ref = self.curve[:]

    def set_zoom(self, k):
        self.zoom = max(0.5, min(2.0, self.zoom * k))

    # ---------- main loop ----------
    def set_page(self, p):
        self.page = p

    def toggle_demo(self):
        self.demo = not self.demo
        self.rows.clear()
        self.ref, self.want_ref = None, True

    def draw(self):
        self.canvas.fill((22, 24, 28))
        self.buttons = []
        if self.link.online:
            status, col = "ONLINE", (80, 230, 110)
        elif self.demo:
            status, col = "DEMO (fake data)", (240, 190, 60)
        else:
            status, col = "OFFLINE - join Wi-Fi SIFA-Z1", (240, 90, 80)
        self.text(status, 32, col, (20, 28), "midleft")
        self.button((590, 8, 115, 46), "DEMO", self.toggle_demo, size=30)
        for i, name in enumerate(("PANEL", "3D SIGNAL")):
            self.button((20 + i * 345, 68, 335, 68), name, lambda p=i: self.set_page(p),
                        (150, 110, 30) if self.page == i else (50, 54, 62))
        (self.panel, self.graph)[self.page]()

    def run(self):
        clock = pygame.time.Clock()
        running = True
        while running:
            sw, sh = self.screen.get_size()
            k = min(sw / W, sh / H)
            ox, oy = (sw - W * k) / 2, (sh - H * k) / 2
            for e in pygame.event.get():
                if e.type == pygame.QUIT or (e.type == pygame.KEYDOWN and
                                             e.key in (pygame.K_ESCAPE, pygame.K_AC_BACK)):
                    running = False
                elif e.type == pygame.MOUSEBUTTONDOWN and e.button == 1:
                    pos = ((e.pos[0] - ox) / k, (e.pos[1] - oy) / k)
                    for r, action in reversed(self.buttons):
                        if r.collidepoint(pos):
                            action()
                            break
                    else:
                        if self.page == 1 and 150 < pos[1] < 950:
                            self.drag = pos
                elif e.type == pygame.MOUSEMOTION and self.drag:
                    pos = ((e.pos[0] - ox) / k, (e.pos[1] - oy) / k)
                    self.yaw += (pos[0] - self.drag[0]) * 0.008
                    self.pitch = max(0.05, min(1.4, self.pitch + (pos[1] - self.drag[1]) * 0.006))
                    self.drag = pos
                elif e.type == pygame.MOUSEBUTTONUP:
                    self.drag = None
            while not self.link.rx.empty():
                line = self.link.rx.get_nowait()
                if not self.demo or self.link.online:
                    self.parse(line)
            if self.link.online:
                self.demo = False
            elif self.demo:
                self.fake()
            self.draw()
            self.screen.fill((0, 0, 0))
            self.screen.blit(pygame.transform.smoothscale(
                self.canvas, (int(W * k), int(H * k))), (ox, oy))
            pygame.display.flip()
            clock.tick(30)
        self.link.running = False
        pygame.quit()


if __name__ == "__main__":
    App().run()
