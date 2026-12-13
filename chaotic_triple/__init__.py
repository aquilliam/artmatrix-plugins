import gc
import math
import random
import time
import micropython
from array import array

from plugin_config import plugin_config

cfg = plugin_config("chaotic_triple", {
    "secs_per_year": 8.0,
    "m0": 1.25,
    "m1": 1.0,
    "m2": 0.8,
    "size": 1.0,
})
SPEED = 1 / max(0.5, cfg["secs_per_year"])
MASS = [cfg["m0"], cfg["m1"], cfg["m2"]]
SIZE = cfg["size"]

G = 4 * math.pi * math.pi
EPS2 = 1e-4
PHYS_US = 8000      # physics time per frame for the shown system
VET_US = 3000       # per frame for the next one, checked in the background
VET_YEARS = 25

# Nothing below allocates per frame: a garbage collection sweeps 8 MB and takes ~70 ms
M = MASS[0] + MASS[1] + MASS[2]
GM = [G * m for m in MASS]
# dt^2 = K2 * r^3, from dt = 0.02 * sqrt(r^3 / (G * (mi + mj)))
K2 = [0.0004 / (G * (MASS[i] + (MASS[j] if j < 3 else 0))) for i in range(3) for j in range(i + 1, 4)]
L = [m ** 4 for m in MASS]


@micropython.native
def accel(P, A):
    """Fills A with accelerations at P and returns the timestep for P."""
    for k in range(12):
        A[k] = 0.0
    t2 = 4e-6
    k = 0
    for i in range(3):
        ix = 3 * i
        for j in range(i + 1, 4):
            jx = 3 * j
            dx = P[jx] - P[ix]; dy = P[jx + 1] - P[ix + 1]; dz = P[jx + 2] - P[ix + 2]
            r2 = dx * dx + dy * dy + dz * dz + EPS2
            r3 = r2 * math.sqrt(r2)
            c = K2[k] * r3
            if c < t2:
                t2 = c
            k += 1
            f = GM[i] / r3
            A[jx] -= dx * f; A[jx + 1] -= dy * f; A[jx + 2] -= dz * f
            if j < 3:
                f = GM[j] / r3
                A[ix] += dx * f; A[ix + 1] += dy * f; A[ix + 2] += dz * f
    t = math.sqrt(t2)
    return t if t > 1e-6 else 1e-6


@micropython.native
def dist2(P, i, j):
    dx = P[3 * j] - P[3 * i]; dy = P[3 * j + 1] - P[3 * i + 1]; dz = P[3 * j + 2] - P[3 * i + 2]
    return dx * dx + dy * dy + dz * dz


def colour(m):
    C = [(1, .35, .12), (1, .55, .25), (1, .8, .5), (.55, .72, 1)]
    t = max(0, min(2.999, (m - 0.4) / 0.45)); i = int(t); f = t - i
    return [int(255 * (C[i][k] + (C[i+1][k] - C[i][k]) * f)) for k in range(3)]


CP = array("f", [0.0] * 9)
CV = array("f", [0.0] * 9)


def random_ic():
    """One candidate, or None if its energy is outside the window. Allocates only when it accepts."""
    for k in range(9):
        z = k % 3 == 2
        CP[k] = random.uniform(-1.8, 1.8) if z else random.uniform(-6, 6)
        CV[k] = random.uniform(-.5, .5) if z else random.uniform(-1.6, 1.6)
    for A in (CP, CV):
        for k in range(3):
            c = (A[k] * MASS[0] + A[3 + k] * MASS[1] + A[6 + k] * MASS[2]) / M
            for i in range(3):
                A[3 * i + k] -= c
    T = 0.0
    for i in range(3):
        T += 0.5 * MASS[i] * (CV[3 * i] ** 2 + CV[3 * i + 1] ** 2 + CV[3 * i + 2] ** 2)
    U = 0.0
    for i in range(3):
        for j in range(i + 1, 3):
            U -= G * MASS[i] * MASS[j] / math.sqrt(dist2(CP, i, j))
    if 0.15 < T / -U < 0.5:
        return (array("f", CP), array("f", CV))
    return None


def build(ic):
    P = array("f", [0.0] * 12); V = array("f", [0.0] * 12)
    for k in range(9):
        P[k] = ic[0][k]; V[k] = ic[1][k]
    P[9] = P[0] + 1; P[10] = P[1]; P[11] = P[2]
    V[9] = V[0]; V[10] = V[1] + math.sqrt(G * MASS[0]); V[11] = V[2]
    A = array("f", [0.0] * 12)
    return {"P": P, "V": V, "A": A, "h": accel(P, A), "age": 0.0, "dark": 0.0, "ic": ic}


@micropython.native
def advance(s, yr, budget_us):
    """Steps s forward up to yr years, for at most budget_us. Returns True once the system has fallen apart."""
    P = s["P"]; V = s["V"]; A = s["A"]; h = s["h"]
    age = s["age"]; a0 = age
    t0 = time.ticks_us()
    while yr > 0:
        dt = h if h < yr else yr
        hd = dt * 0.5
        for k in range(12):
            V[k] += A[k] * hd
            P[k] += V[k] * dt
        h = accel(P, A)
        for k in range(12):
            V[k] += A[k] * hd
        yr -= dt; age += dt
        if time.ticks_diff(time.ticks_us(), t0) > budget_us:
            break
    s["age"] = age; s["h"] = h
    F = 0.0
    for i in range(3):
        d = dist2(P, i, 3)
        if d < 0.0009:
            return True
        F += L[i] / (d if d > 1e-12 else 1e-12)
    s["dark"] = s["dark"] + age - a0 if F < 0.03 else 0.0
    if s["dark"] > 3 or F > 60:
        return True
    for k in range(2):
        c = (P[k] * MASS[0] + P[3 + k] * MASS[1] + P[6 + k] * MASS[2]) / M
        for i in range(3):
            if abs(P[3 * i + k] - c) > 80:
                return True
    return False


cols = [colour(m) for m in MASS]
halo = [min(255, int(110 * l ** 0.3)) for l in L]


RADII = [(5 + 7 * m) * SIZE for m in MASS]


def edge(d, r):
    # 1 inside r, 0 outside, smooth across a pixel
    u = min(max(d - r + 0.5, 0), 1)
    return 1 - u * u * (3 - 2 * u)


# per star: x, y (16ths of a px), reach, reach squared, shift, r, g, b
STARS = array("i", [0] * 24)
# per star, brightness by squared distance >> shift: the core and two halos composited as before
GLOW = bytearray(3 * 1024)
for i in range(3):
    rc = RADII[i]
    reach = int((rc * 2.4 + 1) * 16)
    shift = 0
    while (reach * reach) >> shift >= 1024:
        shift += 1
    o = 8 * i
    STARS[o + 2] = reach; STARS[o + 3] = reach * reach; STARS[o + 4] = shift
    STARS[o + 5], STARS[o + 6], STARS[o + 7] = cols[i]
    for k in range(1024):
        d = math.sqrt((k << shift) + (1 << shift) / 2) / 16
        v = 0.0
        for r, a in ((rc * 2.4, halo[i] / 1020), (rc * 1.6, halo[i] / 510), (rc, 1)):
            c = edge(d, r) * a
            v = v * (1 - c) + c
        GLOW[1024 * i + k] = int(255 * v + 0.5)


# draws straight into the screen, at 1/16 px, so stars glide instead of stepping a pixel at a time
@micropython.viper
def draw_stars(pixels: ptr32, stars: ptr32, glow: ptr8, fade: int):  # noqa: F821
    i = 0
    while i < 16384:
        pixels[i] = -16777216  # opaque black
        i += 1
    s = 0
    while s < 3:
        o = 8 * s
        sx = int(stars[o]); sy = int(stars[o + 1])
        reach = int(stars[o + 2]); reach2 = int(stars[o + 3]); shift = int(stars[o + 4])
        cr = int(stars[o + 5]) * fade; cg = int(stars[o + 6]) * fade; cb = int(stars[o + 7]) * fade
        g = 1024 * s
        y = (sy - reach) >> 4
        if y < 0:
            y = 0
        last_y = (sy + reach) >> 4
        if last_y > 127:
            last_y = 127
        x0 = (sx - reach) >> 4
        if x0 < 0:
            x0 = 0
        x1 = (sx + reach) >> 4
        if x1 > 127:
            x1 = 127
        while y <= last_y:
            down = (y << 4) + 8 - sy
            room = reach2 - down * down
            if room > 0:
                row = y << 7
                x = x0
                while x <= x1:
                    across = (x << 4) + 8 - sx
                    d2 = down * down + across * across
                    if d2 < reach2:
                        k = int(glow[g + (d2 >> shift)])
                        if k > 0:
                            p = int(pixels[row + x])
                            r = (p & 255) + ((cr * k) >> 16)
                            gg = ((p >> 8) & 255) + ((cg * k) >> 16)
                            b = ((p >> 16) & 255) + ((cb * k) >> 16)
                            if r > 255:
                                r = 255
                            if gg > 255:
                                gg = 255
                            if b > 255:
                                b = 255
                            pixels[row + x] = -16777216 | (b << 16) | (gg << 8) | r
                    x += 1
            y += 1
        s += 1


scr = None
buf = None

ic = None
while ic is None:
    ic = random_ic()
cur = build(ic)
vet = None
ready = None
fade_out = 0.0
sc = 0.0
last = time.ticks_ms()
stats = "measuring"
frames = 0
phys_total = draw_total = 0
stats_since = last
gc.collect()


def next_system():
    global cur, ready, sc, fade_out
    ic = ready
    while ic is None:
        ic = random_ic()
    cur = build(ic)
    ready = None
    sc = 0.0
    fade_out = 0.0
    # the screen is black here, so the pause can't be seen
    gc.collect()


def update():
    global last, vet, ready, fade_out, sc, scr, buf
    global stats, frames, phys_total, draw_total, stats_since
    t0 = time.ticks_us()
    now = time.ticks_ms()
    dts = min(0.1, time.ticks_diff(now, last) / 1000)
    last = now

    # checks a candidate in the background, so the next system keeps its planet
    if ready is None:
        if vet is None:
            ic = random_ic()
            if ic is not None:
                vet = build(ic)
        elif advance(vet, 0.25, VET_US):
            vet = None
        elif vet["age"] >= VET_YEARS:
            ready = vet["ic"]
            vet = None

    if advance(cur, min(0.5, dts * SPEED), PHYS_US) and not fade_out:
        fade_out = 1e-6
    if fade_out:
        fade_out += dts
        if fade_out > 1.2:
            next_system()
    fade = min(1, cur["age"] / 0.3) * (max(0, 1 - fade_out) if fade_out else 1)

    P = cur["P"]
    mx = (P[0] * MASS[0] + P[3] * MASS[1] + P[6] * MASS[2]) / M
    my = (P[1] * MASS[0] + P[4] * MASS[1] + P[7] * MASS[2]) / M
    R = 2.0
    for i in range(3):
        r = math.sqrt((P[3 * i] - mx) ** 2 + (P[3 * i + 1] - my) ** 2)
        if r > R:
            R = r
    sc = 36 / R if sc == 0.0 else sc + (36 / R - sc) * (1 - math.exp(-dts * 0.3))

    t1 = time.ticks_us()
    for i in range(3):
        STARS[8 * i] = int((64 + (P[3 * i] - mx) * sc) * 16)
        STARS[8 * i + 1] = int((64 - (P[3 * i + 1] - my) * sc) * 16)
    # a memoryview allocates, so make one only if the firmware swaps the screen
    if screen is not scr:
        scr = screen
        buf = memoryview(screen)
    draw_stars(buf, STARS, GLOW, int(256 * fade))

    t2 = time.ticks_us()
    frames += 1
    phys_total += time.ticks_diff(t1, t0)
    draw_total += time.ticks_diff(t2, t1)
    span = time.ticks_diff(now, stats_since)
    if span >= 2000:
        stats = f"{frames * 1000 // span} fps, physics {phys_total // frames // 1000} ms, drawing {draw_total // frames // 1000} ms a frame"
        frames = phys_total = draw_total = 0
        stats_since = now
