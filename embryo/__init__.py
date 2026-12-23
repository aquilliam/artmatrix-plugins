import math
import time
import micropython
from array import array

BEAT_MS = 920
FADE_MS = 2500

# the spine from the crown of the head to the tip of the tail: distance along it, radius (px) and bend (rad/px)
SPINE = ((0, 14, 0.03), (12, 20, 0.05), (27, 15, 0.065), (38, 11.5, 0.04), (54, 14, 0.03),
         (80, 13, 0.03), (104, 9, 0.04), (128, 4.5, 0.065), (150, 1.8, 0.09))

RAD = array("f")
STEP = array("f")
BEND = array("f")
WAG = array("f")
LAG = array("f")
s = 0.0
k = 0
while s < 150:
    while SPINE[k + 1][0] <= s:
        k += 1
    a, b = SPINE[k], SPINE[k + 1]
    f = (s - a[0]) / (b[0] - a[0])
    r = a[1] + (b[1] - a[1]) * f
    # the discs that carry the eye, the heart and the limb buds
    if s <= 14:
        EYE = len(RAD)
    if s <= 46:
        HEART = len(RAD)
    if s <= 62:
        ARM = len(RAD)
    if s <= 102:
        LEG = len(RAD)
    RAD.append(r)
    STEP.append(0.45 * r)
    BEND.append(a[2] + (b[2] - a[2]) * f)
    WAG.append(0.022 * (s / 150) ** 3)
    # the pulse leaves the heart and takes a third of a beat to reach the tail
    LAG.append(abs(s - 45) / 320)
    s += 0.45 * r
N = len(RAD)

# discs, four numbers each: x, y, radius (1/16 px) and depth. The spine, then eye, heart bulge, arm bud, leg bud,
# and last the blood in the heart, which is drawn as light
D = array("i", [0] * (4 * N + 20))
T = bytearray(16384)  # how much tissue the backlight passes through at each pixel
G = bytearray(16384)  # blood glow
LUT = bytearray(768)

for k in range(256):
    u = k / 255
    # tissue passes red light and soaks up green and blue
    LUT[3 * k] = int(255 * math.exp(-1.1 * u - 2.5 * u ** 4))
    LUT[3 * k + 1] = int(150 * math.exp(-4.5 * u))
    LUT[3 * k + 2] = int(62 * math.exp(-9 * u))


@micropython.viper
def discs(buf: ptr8, D: ptr32, o: int, end: int):  # noqa: F821
    """Adds soft discs to a buffer, placed to 1/16 px."""
    while o < end:
        x = int(D[o]); y = int(D[o + 1]); r = int(D[o + 2]); w = int(D[o + 3])
        r2 = r * r
        inv = 16711680 // r2
        Y = (y - r) >> 4
        if Y < 0:
            Y = 0
        y1 = ((y + r) >> 4) + 1
        if y1 > 127:
            y1 = 127
        x0 = (x - r) >> 4
        if x0 < 0:
            x0 = 0
        x1 = ((x + r) >> 4) + 1
        if x1 > 127:
            x1 = 127
        while Y <= y1:
            ey = (Y << 4) - y
            X = x0
            while X <= x1:
                ex = (X << 4) - x
                q = r2 - ex * ex - ey * ey
                if q > 0:
                    q = (q * inv) >> 16
                    k = (Y << 7) + X
                    q = int(buf[k]) + ((q * w) >> 8)
                    buf[k] = 255 if q > 255 else q
                X += 1
            Y += 1
        o += 4


@micropython.viper
def light(pixels: ptr32, T: ptr8, G: ptr8, lut: ptr8, cx: int, cy: int, fade: int):  # noqa: F821
    """The backlight through the sac and the tissue, plus the blood. Empties both buffers for the next frame."""
    k = 0
    Y = 0
    while Y < 128:
        dy = Y - cy
        X = 0
        while X < 128:
            dx = X - cx
            d2 = dx * dx + dy * dy
            m = 256 - d2 // 28
            if m < 24:
                m = 24
            m = (m * fade) >> 8
            t = int(T[k])
            # the sac: fluid inside, and a membrane 5 px thick at 54 px
            e = 2916 - d2
            if e > 0:
                t += 10
            if e < 0:
                e = 0 - e
            if e < 270:
                t += (270 - e) >> 3
            if t > 255:
                t = 255
            t *= 3
            g = (int(G[k]) * fade) >> 8
            r = ((int(lut[t]) * m) >> 8) + g
            if r > 255:
                r = 255
            pixels[k] = -16777216 | (((int(lut[t + 2]) * m) >> 8) << 16) | ((((int(lut[t + 1]) * m) >> 8) + (g >> 3)) << 8) | r
            T[k] = 0; G[k] = 0
            k += 1
            X += 1
        Y += 1


def beat(p):
    # two bumps a beat: lub, dub
    p -= int(p)
    a = 1.0 - (p - 0.12) * (p - 0.12) * 100
    if a < 0:
        a = 0.0
    b = 1.0 - (p - 0.4) * (p - 0.4) * 60
    if b < 0:
        b = 0.0
    return a * a + 0.55 * b * b


def put(o, x, y, r, w):
    D[o] = int(x * 16); D[o + 1] = int(y * 16); D[o + 2] = int(r * 16); D[o + 3] = int(w)


@micropython.native
def pose(hp, curl, wag, th, cx, cy):
    """Walks the spine laying down discs, then moves the lot so its centre of mass sits at cx, cy."""
    x = 0.0; y = 0.0; sx = 0.0; sy = 0.0; m = 0.0
    e = 4 * N
    for i in range(N):
        r = RAD[i] * (1.0 + 0.12 * beat(hp + 1.0 - LAG[i]))
        put(4 * i, x, y, r, 3.2 * r)
        sx += x * r * r; sy += y * r * r; m += r * r
        # the belly side is the inside of the curl
        nx = -math.sin(th) * r; ny = math.cos(th) * r
        if i == EYE:
            put(e, x + 0.3 * nx, y + 0.3 * ny, 4.2, 255)
        elif i == HEART:
            b = beat(hp)
            put(e + 4, x + 0.8 * nx, y + 0.8 * ny, 9 + 2 * b, 60)
            put(e + 16, x + 0.8 * nx, y + 0.8 * ny, 7 + 4 * b, 60 + 195 * b)
        elif i == ARM:
            put(e + 8, x + 0.95 * nx, y + 0.95 * ny, 6, 70)
        elif i == LEG:
            put(e + 12, x + 0.95 * nx, y + 0.95 * ny, 5.5, 70)
        th += STEP[i] * (BEND[i] * curl + WAG[i] * wag)
        x += STEP[i] * math.cos(th); y += STEP[i] * math.sin(th)
    ox = int((cx - sx / m) * 16); oy = int((cy - sy / m) * 16)
    for o in range(0, e + 20, 4):
        D[o] += ox; D[o + 1] += oy


scr = None
buf = None
hp = 0.0
age = 0.0
shown = 0
last = time.ticks_ms()


def update():
    global scr, buf, hp, age, shown, last
    now = time.ticks_ms()
    dt = min(100, time.ticks_diff(now, last))
    last = now
    hp += dt / BEAT_MS
    if hp >= 1.0:
        hp -= 1.0
    # everything else repeats every 20 minutes
    age += dt / 1000
    if age >= 1200.0:
        age -= 1200.0
    if shown < FADE_MS:
        shown += dt
    a = age * 2 * math.pi / 1200
    pose(hp, 1.0 + 0.07 * math.sin(137 * a), math.sin(331 * a) * math.sin(53 * a),
         -0.7 + 0.25 * math.sin(41 * a), 61 + 3 * math.sin(67 * a), 62 + 3 * math.sin(89 * a))

    # a memoryview allocates, so make one only if the firmware swaps the screen
    if screen is not scr:  # noqa: F821
        scr = screen  # noqa: F821
        buf = memoryview(screen)  # noqa: F821
    e = 4 * N + 16
    discs(T, D, 0, e)
    discs(G, D, e, e + 4)
    light(buf, T, G, LUT, 64 + int(2 * math.sin(29 * a)), 64 + int(2 * math.sin(47 * a)), min(256, shown * 256 // FADE_MS))
