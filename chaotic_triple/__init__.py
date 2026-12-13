import gc
import math
import random
import time
import micropython
from array import array

from plugin_config import plugin_config

cfg = plugin_config("chaotic_triple", {
    "secs_per_year": 8.0,
    "trail": 6.0,
    "m0": 1.25,
    "m1": 1.0,
    "m2": 0.8,
    "size": 1.0,
    "show_planet": True,
})
SPEED = 1 / max(0.5, cfg["secs_per_year"])
TRAIL = cfg["trail"]
MASS = [cfg["m0"], cfg["m1"], cfg["m2"]]
SIZE = cfg["size"]
SHOW_PLANET = cfg["show_planet"]

G = 4 * math.pi * math.pi
EPS2 = 1e-4
PHYS_US = 8000      # physics time per frame for the shown system
VET_US = 3000       # per frame for the next one, checked in the background
VET_YEARS = 25
TRAIL_EVERY = 0.1   # seconds between trail points
LEVELS = 16         # trail fade steps

# Nothing below allocates per frame: a garbage collection sweeps 8 MB and takes ~70 ms
M = MASS[0] + MASS[1] + MASS[2]
GM = [G * m for m in MASS]
GMS = [G * (MASS[i] + (MASS[j] if j < 3 else 0)) for i in range(3) for j in range(i + 1, 4)]
L = [m ** 4 for m in MASS]

screen.antialias = image.OFF


@micropython.native
def kick(P, V, dt):
    for i in range(4):
        ix = 3 * i
        px = P[ix]; py = P[ix + 1]; pz = P[ix + 2]
        ax = 0.0; ay = 0.0; az = 0.0
        for j in range(3):
            if j == i:
                continue
            jx = 3 * j
            dx = P[jx] - px; dy = P[jx + 1] - py; dz = P[jx + 2] - pz
            r2 = dx * dx + dy * dy + dz * dz + EPS2
            f = GM[j] * dt / (r2 * math.sqrt(r2))
            ax += dx * f; ay += dy * f; az += dz * f
        V[ix] += ax; V[ix + 1] += ay; V[ix + 2] += az


@micropython.native
def dt_for(P):
    t = 0.002
    k = 0
    for i in range(3):
        for j in range(i + 1, 4):
            dx = P[3 * j] - P[3 * i]; dy = P[3 * j + 1] - P[3 * i + 1]; dz = P[3 * j + 2] - P[3 * i + 2]
            r2 = dx * dx + dy * dy + dz * dz
            c = 0.02 * math.sqrt(r2 * math.sqrt(r2) / GMS[k])
            if c < t:
                t = c
            k += 1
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
    return {"P": P, "V": V, "age": 0.0, "dark": 0.0, "ic": ic}


@micropython.native
def advance(s, yr, budget_us):
    """Steps s forward up to yr years, for at most budget_us. Returns True once the system has fallen apart."""
    P = s["P"]; V = s["V"]
    age = s["age"]; a0 = age
    t0 = time.ticks_us()
    while yr > 0:
        dt = dt_for(P)
        if dt > yr:
            dt = yr
        kick(P, V, dt * 0.5)
        for k in range(12):
            P[k] += V[k] * dt
        kick(P, V, dt * 0.5)
        yr -= dt; age += dt
        if time.ticks_diff(time.ticks_us(), t0) > budget_us:
            break
    s["age"] = age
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


cols = [colour(m) for m in MASS] + [[115, 166, 255]]
halo = [min(255, int(110 * l ** 0.3)) for l in L]


def brush(r, g, b, a=255):
    # assigning a colour to screen.pen allocates a brush each time; a kept brush doesn't
    screen.pen = color.rgb(r, g, b, a)
    return screen.pen


HALO_PENS = [[brush(c[0], c[1], c[2], a) for a in (halo[i] // 4, halo[i] // 2, 255)] for i, c in enumerate(cols[:3])]
TRAIL_PENS = [[brush(c[0], c[1], c[2], 140 * (l + 1) // LEVELS) for l in range(LEVELS)] for c in cols]
PLANET_PEN = brush(*cols[3])
BLACK = brush(0, 0, 0)
RADII = [(5 + 7 * m) * SIZE for m in MASS]

KEEP = max(2, int(TRAIL / TRAIL_EVERY))
trail = [array("f", [0.0] * (2 * KEEP)) for _ in range(4)]
trail_n = 0
trail_head = 0
trail_t = 0.0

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
    global cur, ready, sc, fade_out, trail_n
    ic = ready
    while ic is None:
        ic = random_ic()
    cur = build(ic)
    ready = None
    sc = 0.0
    fade_out = 0.0
    trail_n = 0
    # the screen is black here, so the pause can't be seen
    gc.collect()


def update():
    global last, vet, ready, fade_out, sc, trail_t, trail_n, trail_head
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
    screen.alpha = 255
    screen.pen = BLACK
    screen.clear()
    screen.alpha = int(255 * fade)

    if TRAIL > 0:
        trail_t += dts
        if trail_t >= TRAIL_EVERY:
            trail_t = 0.0
            for i in range(4):
                trail[i][2 * trail_head] = P[3 * i]
                trail[i][2 * trail_head + 1] = P[3 * i + 1]
            trail_head = (trail_head + 1) % KEEP
            if trail_n < KEEP:
                trail_n += 1
        n = trail_n
        start = (trail_head - n) % KEEP
        for i in range(4 if SHOW_PLANET else 3):
            T = trail[i]; pens = TRAIL_PENS[i]
            q = 2 * start
            x0 = 64 + (T[q] - mx) * sc; y0 = 64 - (T[q + 1] - my) * sc
            for k in range(1, n):
                q = 2 * ((start + k) % KEEP)
                x1 = 64 + (T[q] - mx) * sc; y1 = 64 - (T[q + 1] - my) * sc
                screen.pen = pens[k * LEVELS // n]
                screen.line(x0, y0, x1, y1)
                x0 = x1; y0 = y1

    for i in range(3):
        x = 64 + (P[3 * i] - mx) * sc; y = 64 - (P[3 * i + 1] - my) * sc
        pens = HALO_PENS[i]; rc = RADII[i]
        screen.pen = pens[0]; screen.circle(x, y, rc * 2.4)
        screen.pen = pens[1]; screen.circle(x, y, rc * 1.6)
        screen.pen = pens[2]; screen.circle(x, y, rc)

    if SHOW_PLANET:
        screen.pen = PLANET_PEN
        screen.circle(64 + (P[9] - mx) * sc, 64 - (P[10] - my) * sc, 1.5)

    t2 = time.ticks_us()
    frames += 1
    phys_total += time.ticks_diff(t1, t0)
    draw_total += time.ticks_diff(t2, t1)
    span = time.ticks_diff(now, stats_since)
    if span >= 2000:
        stats = f"{frames * 1000 // span} fps, physics {phys_total // frames // 1000} ms, drawing {draw_total // frames // 1000} ms a frame"
        frames = phys_total = draw_total = 0
        stats_since = now
