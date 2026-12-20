"""
_generate_visuals.py - Regenerates the documentation artwork for the Gate
firmware docs. Pure Pillow, no external image services required.

Run:  python "on board software/docs/assets/_generate_visuals.py"
"""

import math
import os
from PIL import Image, ImageDraw, ImageFilter, ImageChops, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------------------
# Palette
# ---------------------------------------------------------------------------
BG_TOP = (7, 11, 20)
BG_BOT = (13, 24, 40)
CYAN = (34, 224, 214)
CYAN_DIM = (16, 120, 122)
AMBER = (255, 180, 84)
BLUE = (76, 141, 255)
WHITE = (232, 244, 255)
MUTED = (98, 130, 158)
PANEL = (14, 26, 42)


def font(size, bold=False, mono=False):
    candidates = []
    if mono:
        candidates = [
            "C:\\Windows\\Fonts\\consolab.ttf" if bold else "C:\\Windows\\Fonts\\consola.ttf",
            "C:\\Windows\\Fonts\\courbd.ttf" if bold else "C:\\Windows\\Fonts\\cour.ttf",
        ]
    else:
        candidates = [
            "C:\\Windows\\Fonts\\segoeuib.ttf" if bold else "C:\\Windows\\Fonts\\segoeui.ttf",
            "C:\\Windows\\Fonts\\arialbd.ttf" if bold else "C:\\Windows\\Fonts\\arial.ttf",
        ]
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                pass
    return ImageFont.load_default()


class Pencil:
    """Thin scaling wrapper so all drawing uses final-resolution coordinates."""

    def __init__(self, draw, scale):
        self.d = draw
        self.S = scale

    def _pts(self, pts):
        return [(int(x * self.S), int(y * self.S)) for x, y in pts]

    def line(self, pts, fill, width=2, joint="curve"):
        self.d.line(self._pts(pts), fill=fill, width=max(1, int(width * self.S)), joint=joint)

    def rect(self, box, fill=None, outline=None, width=1, radius=0):
        x0, y0, x1, y1 = [int(v * self.S) for v in box]
        if radius:
            self.d.rounded_rectangle(
                [x0, y0, x1, y1], radius=int(radius * self.S),
                fill=fill, outline=outline, width=max(1, int(width * self.S)),
            )
        else:
            self.d.rectangle([x0, y0, x1, y1], fill=fill, outline=outline,
                             width=max(1, int(width * self.S)))

    def ellipse(self, box, fill=None, outline=None, width=1):
        self.d.ellipse([int(v * self.S) for v in box], fill=fill,
                       outline=outline, width=max(1, int(width * self.S)))

    def polygon(self, pts, fill=None, outline=None):
        self.d.polygon(self._pts(pts), fill=fill, outline=outline)

    def text(self, xy, text, fnt, fill, anchor=None):
        self.d.text((int(xy[0] * self.S), int(xy[1] * self.S)), text,
                    font=fnt, fill=fill, anchor=anchor)


def gradient(w, h, top=BG_TOP, bottom=BG_BOT):
    strip = Image.new("RGB", (1, h))
    px = strip.load()
    for y in range(h):
        t = y / max(1, h - 1)
        px[0, y] = tuple(int(top[i] * (1 - t) + bottom[i] * t) for i in range(3))
    return strip.resize((w, h))


def grid_overlay(w, h, S, step=40, color=(18, 48, 66, 120)):
    layer = Image.new("RGBA", (w * S, h * S), (0, 0, 0, 0))
    d = Pencil(ImageDraw.Draw(layer), S)
    for x in range(0, w + step, step):
        d.line([(x, 0), (x, h)], color, 1)
    for y in range(0, h + step, step):
        d.line([(0, y), (w, y)], color, 1)
    return layer


def glow_merge(base_rgba, glow_rgba, radius=14):
    """Screen-blend a blurred copy of the glow layer onto the base."""
    blurred = glow_rgba.filter(ImageFilter.GaussianBlur(radius))
    rgb = ImageChops.screen(base_rgba.convert("RGB"), blurred.convert("RGB"))
    return rgb.convert("RGBA")


def circuit_traces(p, w, h, seed=0):
    """Decorative PCB traces with glowing solder pads."""
    rnd = [(0.14, 0.22), (0.10, 0.55), (0.16, 0.82), (0.86, 0.18), (0.91, 0.60), (0.83, 0.88)]
    for idx, (fx, fy) in enumerate(seed and rnd[seed:] or rnd):
        x, y = fx * w, fy * h
        pts = [(x, y), (x + (60 if fx < 0.5 else -60), y),
               (x + (60 if fx < 0.5 else -60), y + (-70 if idx % 2 else 70))]
        p.line(pts, CYAN_DIM, 2)
        p.ellipse((x - 5, y - 5, x + 5, y + 5), fill=CYAN)
        p.ellipse((pts[-1][0] - 4, pts[-1][1] - 4, pts[-1][0] + 4, pts[-1][1] + 4),
                  fill=BLUE)


def draw_arm(p, origin, deltas, lengths, cup_color=CYAN, scale_len=1.0):
    """Draw a 4-joint arm from cumulative segment angles (degrees)."""
    x, y = origin
    ang = 0.0
    pts = [(x, y)]
    for delta, length in zip(deltas, lengths):
        ang += math.radians(delta)
        x += length * scale_len * math.cos(ang)
        y -= length * scale_len * math.sin(ang)
        pts.append((x, y))

    # Links (dark casing + luminous inner line)
    for i in range(len(pts) - 1):
        p.line([pts[i], pts[i + 1]], (10, 30, 46), 18)
        p.line([pts[i], pts[i + 1]], (26, 60, 78), 12)
        p.line([pts[i], pts[i + 1]], CYAN_DIM, 3)

    # Joints
    for jx, jy in pts:
        p.ellipse((jx - 11, jy - 11, jx + 11, jy + 11), fill=(9, 26, 40), outline=CYAN_DIM, width=3)
        p.ellipse((jx - 4, jy - 4, jx + 4, jy + 4), fill=CYAN)

    # Wrist + suction cup
    ex, ey = pts[-1]
    p.rect((ex - 13, ey - 10, ex + 13, ey + 6), fill=(12, 34, 50), outline=CYAN_DIM, radius=4)
    p.ellipse((ex - 26, ey + 2, ex + 26, ey + 24), fill=(8, 22, 34), outline=cup_color, width=3)
    p.line([(ex - 16, ey + 12), (ex + 16, ey + 12)], cup_color, 2)
    return (ex, ey + 18)


def bracket_box(p, box, color, thickness=4, length=26):
    x0, y0, x1, y1 = box
    p.line([(x0, y0 + length), (x0, y0), (x0 + length, y0)], color, thickness)
    p.line([(x1 - length, y0), (x1, y0), (x1, y0 + length)], color, thickness)
    p.line([(x1, y1 - length), (x1, y1), (x1 - length, y1)], color, thickness)
    p.line([(x0 + length, y1), (x0, y1), (x0, y1 - length)], color, thickness)


# ---------------------------------------------------------------------------
# Hero banner
# ---------------------------------------------------------------------------
def make_banner():
    W, H, S = 1600, 900, 2
    base = gradient(W * S, H * S, BG_TOP, BG_BOT).convert("RGBA")
    base = Image.alpha_composite(base, grid_overlay(W, H, S, step=48))

    p = Pencil(ImageDraw.Draw(base), S)
    circuit_traces(p, W, H)

    # Big soft radial halo behind the arm.
    halo = Image.new("RGBA", (W * S, H * S), (0, 0, 0, 0))
    hp = Pencil(ImageDraw.Draw(halo), S)
    hp.ellipse((820, 120, 1500, 800), fill=(10, 70, 80, 90))
    base = glow_merge(base, halo, radius=90)
    p = Pencil(ImageDraw.Draw(base), S)

    # Floor line + pedestal
    p.line([(120, 760), (1480, 760)], CYAN_DIM, 2)
    p.ellipse((980, 700, 1160, 748), fill=(10, 30, 46), outline=CYAN_DIM, width=2)

    # Arm: reach toward the glowing target object
    cup = draw_arm(p, (420, 720), [72, -46, -34, 16], [250, 210, 160, 90], scale_len=1.0)

    # Target object + AI vision bracket
    obj = (1070, 676)
    p.rect((obj[0] - 38, obj[1] - 62, obj[0] + 38, obj[1] + 2),
           fill=(30, 70, 92), outline=AMBER, width=3, radius=6)
    p.line([(obj[0] - 38, obj[1] - 30), (obj[0] + 38, obj[1] - 30)], AMBER, 2)
    bracket_box(p, (obj[0] - 88, obj[1] - 118, obj[0] + 88, obj[1] + 42), CYAN, 3, 30)
    p.text((obj[0] - 60, obj[1] - 140), "TARGET 98.7%", font(22, mono=True), AMBER)
    p.line([(cup[0] + 20, cup[1] - 10), (obj[0] - 74, obj[1] - 60)], CYAN, 2)
    for i in range(1, 5):
        t = i / 5
        px = cup[0] + 20 + (obj[0] - 74 - cup[0] - 20) * t
        py = cup[1] - 10 + (obj[1] - 60 - cup[1] + 10) * t
        p.ellipse((px - 3, py - 3, px + 3, py + 3), fill=CYAN)

    # Title block
    p.rect((96, 96, 720, 330), fill=(6, 14, 26), outline=CYAN_DIM, width=2, radius=14)
    p.rect((96, 96, 104, 330), fill=CYAN)
    p.text((132, 128), "GATE", font(104, bold=True), WHITE)
    p.text((138, 244), "AI PNEUMATIC GRIPPER", font(38, bold=True), CYAN)
    p.text((140, 296), "MICROPYTHON FIRMWARE  //  RP2350 + ESP32-S3", font(22, mono=True), MUTED)

    # HUD chips
    chips = [("50 Hz", "CONTROL LOOP"), ("47801", "TCP NDJSON"), ("47800", "UDP DISCOVERY"),
             ("38 kPa", "HARD CUTOFF")]
    cx = 96
    for label, sub in chips:
        p.rect((cx, 372, cx + 210, 438), fill=(10, 22, 36), outline=CYAN_DIM, width=2, radius=10)
        p.text((cx + 14, 384), label, font(26, bold=True, mono=True), AMBER)
        p.text((cx + 14, 414), sub, font(15, mono=True), MUTED)
        cx += 226

    p.text((1180, 812), "SAFETY FIRST  /  OFFLINE AUTONOMY  /  LIVE TELEMETRY",
           font(18, mono=True), MUTED)

    out = base.resize((W, H), Image.LANCZOS).convert("RGB")
    path = os.path.join(HERE, "hero-banner.png")
    out.save(path, "PNG", optimize=True)
    return path


# ---------------------------------------------------------------------------
# Emblem
# ---------------------------------------------------------------------------
def make_emblem():
    Z, S = 512, 3
    img = Image.new("RGBA", (Z * S, Z * S), (0, 0, 0, 0))
    p = Pencil(ImageDraw.Draw(img), S)
    c = Z / 2

    p.ellipse((16, 16, Z - 16, Z - 16), fill=(7, 14, 24), outline=CYAN, width=5)
    p.ellipse((34, 34, Z - 34, Z - 34), outline=CYAN_DIM, width=2)
    for a in range(0, 360, 30):
        r = math.radians(a)
        x1, y1 = c + 40 * math.cos(r), c + 40 * math.sin(r)
        x2, y2 = c + 52 * math.cos(r), c + 52 * math.sin(r)
        p.line([(x1, y1), (x2, y2)], CYAN_DIM, 3)

    # Suction cup + tube
    p.line([(c, 128), (c, 236)], CYAN, 8)
    p.ellipse((c - 30, 218, c + 30, 276), fill=(10, 30, 46), outline=CYAN, width=5)
    p.polygon([(c - 78, 300), (c + 78, 300), (c + 46, 372), (c - 46, 372)],
              fill=(12, 38, 54), outline=CYAN)
    p.line([(c - 56, 330), (c + 56, 330)], CYAN, 4)
    p.line([(c - 44, 352), (c + 44, 352)], CYAN_DIM, 3)

    # AI chip above
    p.rect((c - 52, 74, c + 52, 140), fill=(10, 26, 42), outline=AMBER, width=4, radius=6)
    for i in range(3):
        p.line([(c - 34, 94 + i * 16), (c + 34, 94 + i * 16)], AMBER, 3)
    for sx in (-52, 52):
        for dy in (92, 110, 128):
            p.line([(c + sx, dy), (c + sx + (14 if sx > 0 else -14), dy)], AMBER, 3)

    out = img.resize((Z, Z), Image.LANCZOS).convert("RGB")
    path = os.path.join(HERE, "emblem.png")
    out.save(path, "PNG", optimize=True)
    return path


# ---------------------------------------------------------------------------
# Animated: command / telemetry flow
# ---------------------------------------------------------------------------
def data_flow_frame(t, W=900, H=380, S=2):
    img = gradient(W * S, H * S).convert("RGBA")
    img = Image.alpha_composite(img, grid_overlay(W, H, S, step=30))
    p = Pencil(ImageDraw.Draw(img), S)

    nodes = [
        (150, 190, "GATE APP", "desktop / AI"),
        (450, 190, "PICO 2 W", "50 Hz control"),
        (750, 190, "ARM + PUMP", "sensors"),
    ]
    for nx, ny, title, sub in nodes:
        pulse = 0.5 + 0.5 * math.sin(t * 2.0 + nx / 100.0)
        p.rect((nx - 108, ny - 70, nx + 108, ny + 70), fill=(8, 20, 34),
               outline=(30 + int(70 * pulse), 120 + int(100 * pulse), 140), width=3, radius=14)
        p.text((nx, ny - 34), title, font(26, bold=True), WHITE, anchor="mm")
        p.text((nx, ny + 4), sub, font(17, mono=True), CYAN, anchor="mm")
        p.ellipse((nx - 6, ny + 40, nx + 6, ny + 52), fill=AMBER if pulse > 0.5 else CYAN_DIM)

    # Two lanes
    p.line([(258, 150), (342, 150)], CYAN_DIM, 4)
    p.line([(342, 150), (330, 142), (330, 158)], CYAN_DIM, 3)
    p.line([(558, 150), (642, 150)], CYAN_DIM, 4)
    p.line([(642, 150), (630, 142), (630, 158)], CYAN_DIM, 3)
    p.line([(342, 232), (258, 232)], (90, 60, 30), 4)
    p.line([(258, 232), (270, 224), (270, 240)], (90, 60, 30), 3)
    p.line([(642, 232), (558, 232)], (90, 60, 30), 4)
    p.line([(558, 232), (570, 224), (570, 240)], (90, 60, 30), 3)

    # Moving packets
    phase = (t % 1.0)
    for start, end in ((258, 642),):
        px = start + (end - start) * phase
        p.ellipse((px - 7, 143, px + 7, 157), fill=CYAN)
        p.ellipse((px - 3, 147, px + 3, 153), fill=WHITE)
        rx = end - (end - start) * phase
        p.ellipse((rx - 7, 225, rx + 7, 239), fill=AMBER)
        p.ellipse((rx - 3, 229, rx + 3, 235), fill=WHITE)

    p.text((450, 48), "COMMANDS  >>>", font(20, bold=True, mono=True), CYAN, anchor="mm")
    p.text((450, 340), "<<<  TELEMETRY 15 Hz", font(20, bold=True, mono=True), AMBER, anchor="mm")
    p.text((450, 300), "auth  /  jog  /  move_multi  /  grip  /  release  /  offline_event",
           font(14, mono=True), MUTED, anchor="mm")
    return img.resize((W, H), Image.LANCZOS).convert("RGB")


# ---------------------------------------------------------------------------
# Animated: pick-and-place sequence
# ---------------------------------------------------------------------------
POSES = [
    [72, -46, -34, 16],   # home
    [48, -30, -30, 12],   # approach
    [34, -18, -24, 8],    # contact
    [34, -18, -24, 8],    # seal
    [62, -34, -22, 10],   # lift
    [96, -50, -18, 6],    # place
    [96, -50, -18, 6],    # release
    [72, -46, -34, 16],   # return
]


def lerp_pose(t):
    idx = min(int(t * len(POSES)), len(POSES) - 1)
    frac = (t * len(POSES)) - idx
    a = POSES[idx]
    b = POSES[(idx + 1) % len(POSES)]
    return [a[i] + (b[i] - a[i]) * frac for i in range(4)]


def arm_sequence_frame(t, W=900, H=460, S=2):
    img = gradient(W * S, H * S).convert("RGBA")
    img = Image.alpha_composite(img, grid_overlay(W, H, S, step=30))
    p = Pencil(ImageDraw.Draw(img), S)

    p.line([(60, 390), (840, 390)], CYAN_DIM, 2)
    p.rect((120, 372, 260, 392), fill=(10, 30, 46), outline=CYAN_DIM, radius=4)
    p.rect((640, 372, 780, 392), fill=(10, 30, 46), outline=CYAN_DIM, radius=4)

    pose = lerp_pose(t)
    cup = draw_arm(p, (210, 372), pose, [170, 140, 105, 62], scale_len=0.92)

    phase = t * len(POSES)
    grabbed = 2.0 <= phase < 5.6
    placed = 5.6 <= phase < 7.0

    ox, oy = (cup[0], cup[1] + 6) if grabbed else ((700, 344) if placed else (300, 344))
    color = AMBER if grabbed or placed else MUTED
    p.rect((ox - 26, oy - 44, ox + 26, oy), fill=(24, 58, 78), outline=color, width=3, radius=5)
    p.line([(ox - 26, oy - 22), (ox + 26, oy - 22)], color, 2)

    if grabbed:
        for k in range(3):
            r = 14 + k * 12 + int((t * 10) % 12)
            p.ellipse((cup[0] - r, cup[1] - r, cup[0] + r, cup[1] + r),
                      outline=(30, 120, 120), width=2)

    stage = ["HOME", "APPROACH", "CONTACT", "SEALING", "LIFT", "TRANSFER", "PLACE", "RELEASE"][
        min(int(phase), 7)]
    p.text((42, 34), "AUTO SEQUENCE // " + stage, font(24, bold=True, mono=True), CYAN)
    p.text((42, 68), "move_multi  >  grip  >  move_multi  >  release", font(16, mono=True), MUTED)
    p.text((858, 430), "50 Hz fixed timestep", font(14, mono=True), MUTED, anchor="ra")
    return img.resize((W, H), Image.LANCZOS).convert("RGB")


# ---------------------------------------------------------------------------
# Badge strip (self-contained, no external image host)
# ---------------------------------------------------------------------------
def make_badges():
    W, H, S = 1200, 68, 2
    img = Image.new("RGBA", (W * S, H * S), (0, 0, 0, 0))
    p = Pencil(ImageDraw.Draw(img), S)

    badges = [
        ("MICROPYTHON", "v1.24+", CYAN),
        ("CONTROL", "50 Hz", AMBER),
        ("BOARDS", "RP2350 / ESP32-S3", BLUE),
        ("DISCOVERY", "UDP 47800", CYAN),
        ("TELEMETRY", "TCP 47801", AMBER),
        ("PROTOCOL", "v1 NDJSON", BLUE),
    ]
    x = 6
    f_label = font(16, bold=True)
    f_value = font(19, bold=True, mono=True)
    # Measure with a scratch draw at final scale.
    scratch = ImageDraw.Draw(img)
    for label, value, color in badges:
        lw = scratch.textlength(label, font=f_label) / S
        vw = scratch.textlength(value, font=f_value) / S
        total = int(lw + vw + 46)
        p.rect((x, 10, x + total, 58), fill=(9, 20, 34), outline=(24, 70, 90), width=2, radius=9)
        p.rect((x, 10, x + 16, 58), fill=color)
        p.text((x + 26, 23), label, f_label, MUTED)
        p.text((x + 30 + lw, 20), value, f_value, color)
        x += total + 12

    out = img.resize((W, H), Image.LANCZOS).convert("RGBA")
    path = os.path.join(HERE, "badges.png")
    out.save(path, "PNG", optimize=True)
    return path


def save_gif(name, frames, duration=110):
    palette_frames = [f.quantize(colors=96, method=Image.MEDIANCUT) for f in frames]
    path = os.path.join(HERE, name)
    palette_frames[0].save(
        path, save_all=True, append_images=palette_frames[1:],
        duration=duration, loop=0, optimize=True, disposal=2,
    )
    return path


def main():
    outputs = []
    outputs.append(make_banner())
    outputs.append(make_badges())
    outputs.append(make_emblem())
    n = 22
    outputs.append(save_gif("data-flow.gif", [data_flow_frame(i / n) for i in range(n)]))
    outputs.append(save_gif("arm-sequence.gif", [arm_sequence_frame(i / n) for i in range(n)]))
    for path in outputs:
        print("wrote", path, os.path.getsize(path), "bytes")


if __name__ == "__main__":
    main()
