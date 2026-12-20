#!/usr/bin/env python3
"""Caught Red-Handed: The Guilty Cat.

A deterministic, standard-library-only cartoon renderer.  The scene is drawn
with layered vector-like shapes on a 2x supersampled canvas, downsampled for
smooth edges, and encoded as a PNG with zlib/struct.  No network, no external
assets, no fonts: the caption uses a small stroke font defined below.
"""

import math
import os
import struct
import sys
import zlib

W = H = 1024
SS = 2                      # supersampling factor
SW, SH = W * SS, H * SS

# ---------------------------------------------------------------- palette
INK      = (74, 42, 28)     # warm dark-brown outline
WALL_TOP = (250, 231, 193)
WALL_BOT = (238, 198, 145)
TABLE    = (158, 94, 52)
TABLE_D  = (128, 72, 38)
TABLE_L  = (186, 120, 70)
FUR      = (242, 148, 60)   # orange tabby
FUR_D    = (214, 112, 38)
FUR_DD   = (176, 82, 30)
CREAM    = (255, 240, 214)
PINK     = (244, 130, 140)
PINK_D   = (222, 96, 112)
COFFEE   = (92, 48, 24)
COFFEE_D = (62, 30, 14)
COFFEE_L = (140, 84, 44)
MUG      = (38, 140, 150)   # teal, pops against the orange cat
MUG_D    = (24, 104, 116)
MUG_L    = (92, 188, 196)
WHITE    = (255, 252, 244)
SWEAT    = (120, 196, 232)


class Canvas:
    def __init__(self):
        self.buf = bytearray(SW * SH * 3)

    # -- low level ------------------------------------------------------
    def _blend_row_span(self, y, x0, x1, color, alpha):
        """Fill horizontal span [x0, x1) on supersampled row y."""
        if y < 0 or y >= SH:
            return
        x0 = max(0, x0)
        x1 = min(SW, x1)
        if x1 <= x0:
            return
        base = (y * SW + x0) * 3
        n = x1 - x0
        if alpha >= 0.999:
            self.buf[base:base + n * 3] = bytes(color) * n
        else:
            ia = 1.0 - alpha
            r, g, b = color
            buf = self.buf
            for i in range(base, base + n * 3, 3):
                buf[i]     = int(buf[i] * ia + r * alpha)
                buf[i + 1] = int(buf[i + 1] * ia + g * alpha)
                buf[i + 2] = int(buf[i + 2] * ia + b * alpha)

    # -- shapes (coordinates in final 1024 space) -----------------------
    def rect(self, x0, y0, x1, y1, color, alpha=1.0):
        for y in range(int(y0 * SS), int(y1 * SS)):
            self._blend_row_span(y, int(x0 * SS), int(x1 * SS), color, alpha)

    def vgradient(self, x0, y0, x1, y1, top, bottom):
        rows = max(1, int((y1 - y0) * SS))
        for i in range(rows):
            t = i / rows
            c = tuple(int(top[k] + (bottom[k] - top[k]) * t) for k in range(3))
            self._blend_row_span(int(y0 * SS) + i,
                                 int(x0 * SS), int(x1 * SS), c, 1.0)

    def ellipse(self, cx, cy, rx, ry, color, alpha=1.0, rot=0.0):
        if rot == 0.0:
            for sy in range(int((cy - ry) * SS), int((cy + ry) * SS) + 1):
                dy = (sy / SS - cy) / ry
                if abs(dy) >= 1.0:
                    continue
                dx = rx * math.sqrt(1.0 - dy * dy)
                self._blend_row_span(sy, int((cx - dx) * SS),
                                     int((cx + dx) * SS), color, alpha)
        else:
            ca, sa = math.cos(rot), math.sin(rot)
            ext = math.hypot(rx, ry)
            for sy in range(int((cy - ext) * SS), int((cy + ext) * SS) + 1):
                py = sy / SS - cy
                # scan a generous span; test each pixel
                x_lo, x_hi = int((cx - ext) * SS), int((cx + ext) * SS)
                run = None
                for sx in range(x_lo, x_hi + 1):
                    px = sx / SS - cx
                    u = (px * ca + py * sa) / rx
                    v = (-px * sa + py * ca) / ry
                    inside = u * u + v * v <= 1.0
                    if inside and run is None:
                        run = sx
                    elif not inside and run is not None:
                        self._blend_row_span(sy, run, sx, color, alpha)
                        run = None
                if run is not None:
                    self._blend_row_span(sy, run, x_hi + 1, color, alpha)

    def polygon(self, pts, color, alpha=1.0):
        """Scanline polygon fill."""
        ys = [p[1] for p in pts]
        y_lo, y_hi = int(min(ys) * SS), int(max(ys) * SS)
        n = len(pts)
        for sy in range(y_lo, y_hi + 1):
            y = sy / SS
            nodes = []
            for i in range(n):
                x1, y1 = pts[i]
                x2, y2 = pts[(i + 1) % n]
                if (y1 <= y < y2) or (y2 <= y < y1):
                    nodes.append(x1 + (y - y1) * (x2 - x1) / (y2 - y1))
            nodes.sort()
            for i in range(0, len(nodes) - 1, 2):
                self._blend_row_span(sy, int(nodes[i] * SS),
                                     int(nodes[i + 1] * SS), color, alpha)

    def line(self, p1, p2, width, color, alpha=1.0):
        """Thick round-capped segment."""
        r = width / 2.0
        x_lo = int((min(p1[0], p2[0]) - r) * SS)
        x_hi = int((max(p1[0], p2[0]) + r) * SS)
        y_lo = int((min(p1[1], p2[1]) - r) * SS)
        y_hi = int((max(p1[1], p2[1]) + r) * SS)
        dx, dy = p2[0] - p1[0], p2[1] - p1[1]
        length2 = dx * dx + dy * dy or 1.0
        for sy in range(y_lo, y_hi + 1):
            py = sy / SS
            run = None
            for sx in range(x_lo, x_hi + 1):
                px = sx / SS
                t = ((px - p1[0]) * dx + (py - p1[1]) * dy) / length2
                t = 0.0 if t < 0 else (1.0 if t > 1 else t)
                qx, qy = p1[0] + t * dx, p1[1] + t * dy
                inside = (px - qx) ** 2 + (py - qy) ** 2 <= r * r
                if inside and run is None:
                    run = sx
                elif not inside and run is not None:
                    self._blend_row_span(sy, run, sx, color, alpha)
                    run = None
            if run is not None:
                self._blend_row_span(sy, run, x_hi + 1, color, alpha)

    def polyline(self, pts, width, color, alpha=1.0):
        for a, b in zip(pts, pts[1:]):
            self.line(a, b, width, color, alpha)

    def bezier(self, p0, p1, p2, p3, width, color, alpha=1.0, steps=40):
        pts = []
        for i in range(steps + 1):
            t = i / steps
            mt = 1 - t
            x = (mt**3 * p0[0] + 3 * mt*mt * t * p1[0]
                 + 3 * mt * t*t * p2[0] + t**3 * p3[0])
            y = (mt**3 * p0[1] + 3 * mt*mt * t * p1[1]
                 + 3 * mt * t*t * p2[1] + t**3 * p3[1])
            pts.append((x, y))
        self.polyline(pts, width, color, alpha)

    def outlined_ellipse(self, cx, cy, rx, ry, fill, ow=7, alpha=1.0):
        self.ellipse(cx, cy, rx + ow, ry + ow, INK, alpha)
        self.ellipse(cx, cy, rx, ry, fill, alpha)

    def outlined_polygon(self, pts, fill, ow=7, alpha=1.0):
        self.polygon(pts, fill, alpha)
        closed = pts + [pts[0]]
        self.polyline(closed, ow, INK, alpha)

    def rounded_rect_pts(self, x0, y0, x1, y1, r):
        pts = []
        for cx, cy, a0 in ((x1 - r, y0 + r, -90), (x1 - r, y1 - r, 0),
                           (x0 + r, y1 - r, 90), (x0 + r, y0 + r, 180)):
            for i in range(9):
                a = math.radians(a0 + i * 11.25)
                pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
        return pts

    # -- output ---------------------------------------------------------
    def downsample(self):
        out = bytearray(W * H * 3)
        buf = self.buf
        for y in range(H):
            r0 = (2 * y) * SW * 3
            r1 = (2 * y + 1) * SW * 3
            o = y * W * 3
            for x in range(W):
                i0 = r0 + 6 * x
                i1 = r1 + 6 * x
                out[o]     = (buf[i0] + buf[i0 + 3] + buf[i1] + buf[i1 + 3]) >> 2
                out[o + 1] = (buf[i0 + 1] + buf[i0 + 4] + buf[i1 + 1] + buf[i1 + 4]) >> 2
                out[o + 2] = (buf[i0 + 2] + buf[i0 + 5] + buf[i1 + 2] + buf[i1 + 5]) >> 2
                o += 3
        return bytes(out)


def write_png(path, rgb):
    raw = bytearray()
    stride = W * 3
    for y in range(H):
        raw.append(0)
        raw += rgb[y * stride:(y + 1) * stride]

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
           + chunk(b"IEND", b""))
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    with open(path, "wb") as f:
        f.write(png)


# ------------------------------------------------------------- stroke font
# Each glyph: list of polylines in a unit box (x right, y down).
GLYPHS = {
    "A": [[(0, 1), (0.5, 0), (1, 1)], [(0.24, 0.66), (0.76, 0.66)]],
    "D": [[(0.05, 1), (0.05, 0), (0.55, 0), (0.9, 0.18), (0.98, 0.5),
           (0.9, 0.82), (0.55, 1), (0.05, 1)]],
    "E": [[(0.95, 0), (0.05, 0), (0.05, 1), (0.95, 1)],
          [(0.05, 0.5), (0.78, 0.5)]],
    "H": [[(0.05, 0), (0.05, 1)], [(0.95, 0), (0.95, 1)],
          [(0.05, 0.5), (0.95, 0.5)]],
    "I": [[(0.15, 0), (0.85, 0)], [(0.5, 0), (0.5, 1)],
          [(0.15, 1), (0.85, 1)]],
    "J": [[(0.15, 0), (0.9, 0)],
          [(0.68, 0), (0.68, 0.74), (0.5, 0.96), (0.18, 0.96),
           (0.04, 0.78)]],
    "M": [[(0.05, 1), (0.05, 0), (0.5, 0.55), (0.95, 0), (0.95, 1)]],
    "N": [[(0.05, 1), (0.05, 0), (0.95, 1), (0.95, 0)]],
    "P": [[(0.05, 1), (0.05, 0), (0.68, 0), (0.95, 0.14), (0.95, 0.38),
           (0.68, 0.52), (0.05, 0.52)]],
    "U": [[(0.05, 0), (0.05, 0.7), (0.24, 0.94), (0.5, 1), (0.76, 0.94),
           (0.95, 0.7), (0.95, 0)]],
    "O": [[(0.5, 0), (0.85, 0.08), (1, 0.35), (1, 0.65), (0.85, 0.92),
           (0.5, 1), (0.15, 0.92), (0, 0.65), (0, 0.35), (0.15, 0.08),
           (0.5, 0)]],
    "R": [[(0.05, 1), (0.05, 0), (0.68, 0), (0.95, 0.16), (0.95, 0.38),
           (0.68, 0.54), (0.05, 0.54)], [(0.52, 0.54), (0.98, 1)]],
    "S": [[(0.92, 0.16), (0.66, 0.0), (0.3, 0.02), (0.08, 0.2), (0.12, 0.42),
           (0.5, 0.52), (0.88, 0.6), (0.92, 0.82), (0.66, 1.0),
           (0.28, 0.98), (0.06, 0.84)]],
    "T": [[(0.02, 0), (0.98, 0)], [(0.5, 0), (0.5, 1)]],
    "W": [[(0, 0), (0.22, 1), (0.5, 0.28), (0.78, 1), (1, 0)]],
    ".": [[(0.14, 0.94), (0.16, 0.96)]],
    "!": [[(0.5, 0.0), (0.5, 0.68)], [(0.5, 0.92), (0.52, 0.95)]],
    " ": [],
}


def draw_text(cv, text, cx, y, char_w=27, char_h=38, spacing=33, width=7):
    total = spacing * (len(text) - 1) + char_w
    x = cx - total / 2.0
    for ch in text:
        for stroke in GLYPHS[ch]:
            pts = [(x + px * char_w, y + py * char_h) for px, py in stroke]
            if len(pts) == 1:
                pts = pts + pts
            cv.polyline(pts, width, INK)
        x += spacing


# ------------------------------------------------------------------- scene
def draw(cv):
    # ---- kitchen backdrop -------------------------------------------
    cv.vgradient(0, 0, W, 706, WALL_TOP, WALL_BOT)
    # subtle wall tiles
    for x in range(0, W + 1, 128):
        cv.line((x, 0), (x, 706), 3, (232, 190, 138), 0.55)
    for y in range(118, 706, 118):
        cv.line((0, y), (W, y), 3, (232, 190, 138), 0.45)
    # crooked fish picture, knocked askew (someone has been up here...)
    pic = [(716, 96), (950, 132), (922, 318), (688, 282)]
    cv.outlined_polygon(pic, (150, 196, 205), 10)
    inner = [(738, 122), (926, 150), (904, 292), (714, 264)]
    cv.polygon(inner, (214, 238, 238))
    # little fish, tilted with the frame
    cv.ellipse(818, 210, 62, 30, (240, 170, 80), rot=0.16)
    cv.polygon([(872, 198), (908, 172), (904, 228)], (240, 170, 80))
    cv.ellipse(782, 200, 7, 7, INK)
    cv.line((758, 222), (780, 216), 5, INK)
    # baseboard + tabletop
    cv.rect(0, 684, W, 712, (214, 168, 116))
    cv.vgradient(0, 712, W, H, TABLE_L, TABLE_D)
    for i, y in enumerate((782, 862, 950)):
        cv.line((0, y), (W, y - 14), 5, TABLE_D, 0.8)
    for x, y in ((140, 830), (430, 910), (90, 960), (560, 800)):
        cv.ellipse(x, y, 46, 7, TABLE_D, 0.35)          # wood grain
    cv.line((0, 712), (W, 712), 8, INK, 0.85)

    # ---- coffee puddle (under everything on the table) ---------------
    puddle = [(512, 902), (596, 856), (716, 838), (846, 850), (948, 896),
              (972, 952), (884, 1002), (720, 1018), (566, 1004), (492, 956)]
    cv.polygon(puddle, (116, 64, 32))
    cv.ellipse(742, 930, 218, 66, COFFEE_L, 0.7)
    cv.ellipse(700, 916, 150, 42, COFFEE, 0.8)
    # glossy streaks + drips running toward the viewer
    cv.line((596, 902), (742, 884), 13, (255, 226, 190), 0.5)
    cv.line((812, 956), (902, 940), 10, (255, 226, 190), 0.4)
    cv.line((640, 986), (632, 1024), 26, COFFEE)
    cv.line((856, 992), (862, 1024), 20, COFFEE)
    for x, y, r in ((486, 884, 13), (520, 940, 9), (968, 872, 11),
                    (922, 828, 8), (660, 826, 8)):
        cv.ellipse(x, y, r, r * 0.72, COFFEE)

    # ---- guilty pawprint trail: mug -> cat ---------------------------
    def pawprint(x, y, s, rot):
        ca, sa = math.cos(rot), math.sin(rot)
        def place(dx, dy):
            return x + dx * ca - dy * sa, y + dx * sa + dy * ca
        px, py = place(0, 6 * s)
        cv.ellipse(px, py, 17 * s, 13 * s, (196, 138, 88), 0.85, rot=rot)
        for dx, dy in ((-19, -8), (-7, -15), (7, -15), (19, -8)):
            px, py = place(dx * s, dy * s)
            cv.ellipse(px, py, 6.5 * s, 8.5 * s, (196, 138, 88), 0.85, rot=rot)

    pawprint(852, 918, 1.0, -0.5)
    pawprint(756, 962, 0.92, 0.35)

    # ---- cat shadow ---------------------------------------------------
    cv.ellipse(378, 946, 268, 52, (90, 48, 22), 0.45)

    # ---- puffed tail curling up behind -------------------------------
    tail = [(540, 872), (652, 830), (706, 726), (700, 600), (646, 492),
            (586, 442)]
    cv.polyline(tail, 104, INK)
    cv.polyline(tail, 86, FUR)
    cv.polyline(tail, 86, FUR_D, 0.0)  # (kept for clarity; no-op alpha)
    for a, b in (((676, 692), (730, 660)), ((678, 596), (732, 576)),
                 ((640, 506), (688, 472))):
        cv.line(a, b, 17, FUR_DD, 0.85)
    

    # ---- body ---------------------------------------------------------
    cv.outlined_ellipse(372, 700, 226, 252, FUR, 8)
    # right-side shading crescent
    cv.ellipse(408, 706, 196, 240, FUR_D, 0.55)
    cv.ellipse(352, 694, 204, 242, FUR)
    # haunches + feet
    cv.outlined_ellipse(196, 856, 96, 104, FUR, 7)
    cv.outlined_ellipse(548, 856, 92, 100, FUR, 7)
    cv.ellipse(214, 862, 74, 84, FUR_D, 0.35)
    cv.outlined_ellipse(238, 946, 92, 42, FUR, 7)
    cv.outlined_ellipse(516, 946, 92, 42, FUR, 7)
    for fx in (238, 516):
        for dx in (-34, 0, 34):
            cv.line((fx + dx, 922), (fx + dx, 946), 6, INK, 0.75)
    # coffee on the right foot -- damning evidence
    cv.ellipse(548, 958, 42, 20, COFFEE, 0.9)
    cv.ellipse(520, 944, 16, 10, COFFEE_D, 0.9)
    # belly + chest fluff
    cv.ellipse(366, 736, 132, 186, CREAM)
    cv.polygon([(300, 560), (338, 612), (366, 566), (396, 614), (432, 560),
                (420, 516), (312, 516)], CREAM)
    # body stripes
    for a, b in (((176, 640), (232, 662)), ((168, 716), (226, 730)),
                 ((560, 636), (508, 660)), ((570, 714), (514, 728))):
        cv.line(a, b, 16, FUR_DD, 0.8)

    # ---- planted left arm --------------------------------------------
    cv.line((264, 636), (248, 838), 86, INK)
    cv.line((264, 636), (248, 838), 68, FUR)
    cv.line((232, 706), (278, 716), 14, FUR_DD, 0.75)
    cv.outlined_ellipse(248, 862, 52, 40, FUR, 7)
    for dx in (-24, 0, 24):
        cv.line((248 + dx, 840), (248 + dx, 862), 6, INK, 0.75)

    # ---- ears, flattened sideways in shame ---------------------------
    left_ear = [(232, 286), (84, 392), (128, 452), (238, 420)]
    right_ear = [(502, 286), (652, 388), (608, 450), (498, 420)]
    cv.outlined_polygon(left_ear, FUR, 8)
    cv.outlined_polygon(right_ear, FUR, 8)
    cv.polygon([(216, 322), (130, 392), (158, 424), (222, 396)], PINK)
    cv.polygon([(520, 322), (608, 390), (580, 422), (514, 396)], PINK)
    cv.line((120, 366), (196, 352), 13, FUR_DD, 0.8)
    cv.line((618, 364), (542, 350), 13, FUR_DD, 0.8)

    # ---- head ---------------------------------------------------------
    cv.outlined_ellipse(368, 392, 208, 182, FUR, 8)
    cv.ellipse(402, 400, 182, 168, FUR_D, 0.45)          # shading crescent
    cv.ellipse(352, 388, 192, 172, FUR)
    # cheek fluff
    cv.polygon([(176, 420), (128, 470), (182, 486), (150, 536), (216, 540),
                (206, 452)], FUR)
    cv.polygon([(560, 420), (608, 470), (554, 486), (586, 536), (520, 540),
                (530, 452)], FUR)
    # forehead stripes
    for a, b in (((312, 238), (318, 292)), ((368, 228), (368, 286)),
                 ((424, 238), (418, 292))):
        cv.line(a, b, 15, FUR_DD, 0.85)
    # muzzle
    cv.ellipse(368, 482, 128, 84, CREAM)
    cv.ellipse(368, 520, 84, 48, CREAM)

    # ---- the face: maximum guilt -------------------------------------
    # raised, slanted worried brows
    cv.bezier((228, 300), (268, 272), (322, 272), (348, 296), 13, INK)
    cv.bezier((508, 300), (468, 272), (414, 272), (388, 296), 13, INK)
    # huge eyes, pupils slid hard LEFT, away from the mug
    for ex in (288, 448):
        cv.outlined_ellipse(ex, 378, 56, 66, WHITE, 7)
        cv.ellipse(ex - 34, 384, 20, 27, (52, 34, 24))   # pupil, far left
        cv.ellipse(ex - 41, 372, 8, 10, WHITE)           # highlight
        cv.ellipse(ex - 24, 396, 4.5, 6, WHITE)
        # heavy guilty upper lid line
        cv.bezier((ex - 54, 356), (ex - 20, 322), (ex + 30, 322),
                  (ex + 54, 356), 9, INK)
    # nose + tight wobbly mouth
    cv.outlined_polygon([(340, 452), (396, 452), (368, 484)], PINK_D, 6)
    cv.ellipse(356, 460, 10, 6, (255, 196, 200))
    cv.line((368, 484), (368, 500), 7, INK)
    wobble = [(316, 512), (336, 500), (354, 514), (372, 502), (390, 514),
              (408, 502), (424, 512)]
    cv.polyline(wobble, 8, INK)
    # drooping whiskers
    for a, b in (((252, 468), (128, 448)), ((248, 496), (132, 506)),
                 ((256, 522), (158, 562)), ((484, 468), (608, 448)),
                 ((488, 496), (604, 506)), ((480, 522), (578, 562))):
        cv.line(a, b, 6, (255, 248, 230), 0.95)
    # blush of shame + sweat drops flying off
    cv.ellipse(224, 470, 34, 18, PINK, 0.55)
    cv.ellipse(512, 470, 34, 18, PINK, 0.55)
    for x, y, s, lean in ((150, 268, 1.0, -0.5), (596, 256, 0.85, 0.5),
                          (116, 356, 0.7, -0.7)):
        drop = [(x, y - 30 * s), (x + 17 * s, y + 6 * s),
                (x + 8 * s, y + 24 * s), (x - 12 * s, y + 24 * s),
                (x - 19 * s, y + 4 * s)]
        cv.polygon(drop, SWEAT, 0.95)
        cv.ellipse(x - 5 * s, y + 8 * s, 5 * s, 8 * s, WHITE, 0.8)

    # ---- knocked-over mug --------------------------------------------
    # handle loop sticking up behind the body
    cv.bezier((856, 706), (946, 640), (1002, 716), (946, 806), 34, INK)
    cv.bezier((856, 706), (946, 640), (1002, 716), (946, 806), 20, MUG)
    # body lying on its side, mouth toward the cat
    mug_body = [(700, 690), (918, 716), (932, 856), (706, 884)]
    cv.outlined_polygon(mug_body, MUG, 8)
    cv.polygon([(700, 690), (918, 716), (924, 782), (702, 762)], MUG_L, 0.75)
    cv.polygon([(704, 830), (928, 812), (932, 856), (706, 884)], MUG_D, 0.8)
    # cream stripe + paw-print logo on the mug
    cv.polygon([(782, 700), (826, 704), (832, 872), (786, 878)], CREAM, 0.95)
    cv.ellipse(806, 800, 17, 13, MUG_D)
    for dx, dy in ((-20, -16), (-7, -22), (7, -22), (20, -16)):
        cv.ellipse(806 + dx, 800 + dy, 6, 8, MUG_D)
    # open mouth of the mug: rim + dark coffee inside
    cv.outlined_ellipse(702, 788, 56, 98, MUG_L, 8)
    cv.ellipse(702, 788, 40, 80, COFFEE_D)
    cv.ellipse(690, 752, 18, 34, COFFEE_L, 0.8)
    # coffee pouring out onto the table
    cv.line((694, 842), (668, 912), 36, COFFEE)
    cv.line((686, 852), (668, 900), 10, COFFEE_L, 0.85)
    # impact starburst where it landed
    for a, b in (((648, 668), (622, 626)), ((712, 652), (712, 604)),
                 ((776, 664), (806, 626))):
        cv.line(a, b, 11, (232, 160, 60))
    # steam wisps still rising from the spill
    for x0, sway in ((742, -30), (862, 26)):
        cv.bezier((x0, 800), (x0 + sway, 752), (x0 - sway, 716),
                  (x0 + sway // 2, 676), 24, WHITE, 0.20)
        cv.bezier((x0, 800), (x0 + sway, 752), (x0 - sway, 716),
                  (x0 + sway // 2, 676), 11, WHITE, 0.28)

    # ---- raised paw, still hovering over the scene of the crime ------
    cv.line((488, 638), (618, 720), 90, INK)
    cv.line((488, 638), (618, 720), 72, FUR)
    cv.ellipse(488, 638, 40, 40, FUR)
    cv.line((522, 664), (552, 700), 15, FUR_DD, 0.8)     # arm stripe
    cv.outlined_ellipse(640, 738, 58, 48, FUR, 7)
    # toe beans + coffee-soaked underside
    cv.ellipse(640, 758, 34, 20, COFFEE, 0.92)
    for dx, dy in ((-38, -6), (-14, -20), (14, -20), (38, -6)):
        cv.ellipse(640 + dx, 738 + dy, 11, 13, PINK)
    cv.ellipse(640, 732, 20, 15, PINK)
    for dx in (-30, 0, 30):
        cv.line((640 + dx, 702), (640 + dx, 722), 6, INK, 0.7)
    # one incriminating drip falling from the paw
    cv.line((640, 786), (640, 808), 7, COFFEE)
    cv.polygon([(640, 810), (652, 834), (640, 848), (628, 834)], COFFEE)

    # ---- speech bubble: the alibi ------------------------------------
    bubble = cv.rounded_rect_pts(38, 36, 512, 196, 46)
    cv.polygon(bubble, WHITE)
    cv.polyline(bubble + [bubble[0]], 8, INK)
    tail_pts = [(330, 188), (392, 188), (368, 252)]
    cv.polygon(tail_pts, WHITE)
    cv.line((330, 188), (368, 252), 8, INK)
    cv.line((392, 188), (368, 252), 8, INK)
    draw_text(cv, "IT JUMPED.", 275, 58,
              char_w=33, char_h=48, spacing=40, width=8)
    draw_text(cv, "I SAW IT.", 275, 126,
              char_w=33, char_h=48, spacing=40, width=8)


def main():
    out = (sys.argv[1] if len(sys.argv) > 1
           else os.environ.get("OUTPUT", "/output/entry.png"))
    cv = Canvas()
    draw(cv)
    write_png(out, cv.downsample())


if __name__ == "__main__":
    main()
