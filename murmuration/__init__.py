import gc
import random
import time
import micropython
from array import array

STEP_MS = 33
# the cycle, in steps: the flock gathers, the falcon hunts, the flock drops to roost and the screen fades
WAKE = 300
ROOST = 4700
REST = 4850

# 600 birds, five numbers each from 0: x, y, velocity x, y (1/256 px; the screen starts at 8192) and alarm.
# A bird's alarm counts down from 78: waiting above 76, flashing down to 67, then deaf to alarms until 0.
# 24x24 grid of 8 px cells: bird count at 3000, velocity x at 3576, y at 4152, alarm at 4728, push x at 5304, y at 5880.
# From 6456: random seed, falcon x, y, velocity x, y, mode (0 away, 1 hunting, 2 leaving), timer,
# the point the flock circles x, y, spare, 1 while the falcon may hunt
F = array("i", [0] * 6472)


@micropython.viper
def seed(F: ptr32, s: int):  # noqa: F821
    """Two loose clouds of birds, one beyond each side of the screen, heading in."""
    i = 0
    while i < 6472:
        F[i] = 0
        i += 1
    o = 0
    while o < 3000:
        s = (s * 69069 + 12345) & 1073741823
        x = (0 if o & 1 else 38912) + (s >> 17)
        s = (s * 69069 + 12345) & 1073741823
        y = 8192 + (s >> 15)
        F[o] = x; F[o + 1] = y
        s = (s * 69069 + 12345) & 1073741823
        F[o + 2] = ((24576 - x) >> 7) + ((s >> 15) & 63) - 32
        s = (s * 69069 + 12345) & 1073741823
        F[o + 3] = ((24576 - y) >> 7) + ((s >> 15) & 63) - 32
        o += 5
    F[6456] = s
    F[6462] = 200


@micropython.viper
def step(F: ptr32):  # noqa: F821
    """One time step. Birds find their neighbours through the grid, which costs the same however they bunch."""
    i = 3000
    while i < 6456:
        F[i] = 0
        i += 1
    # every bird adds itself, its velocity and its alarm to the four grid points around it
    o = 0
    while o < 3000:
        x = int(F[o]); y = int(F[o + 1])
        if x >= 0 and x < 47104 and y >= 0 and y < 47104:
            fx = (x >> 3) & 255; fy = (y >> 3) & 255
            j = 3000 + (x >> 11) + (y >> 11) * 24
            a = int(F[o + 4])
            k = 0
            while k < 4:
                w = ((fx if k & 1 else 256 - fx) * (fy if k & 2 else 256 - fy)) >> 8
                c = j + (k & 1) + (k >> 1) * 24
                F[c] = int(F[c]) + w
                F[c + 576] = int(F[c + 576]) + ((w * int(F[o + 2])) >> 4)
                F[c + 1152] = int(F[c + 1152]) + ((w * int(F[o + 3])) >> 4)
                if a > 66 and a <= 76:
                    F[c + 1728] = int(F[c + 1728]) + w
                k += 1
        o += 5

    # at each grid point: a push towards the flock where it is thin and apart where it is crowded
    m = 0; c = 300
    i = 25
    while i < 551:
        d = int(F[3000 + i])
        if d > m:
            m = d; c = i
        p = 2000 - d
        if p > 0:
            p = p * 20 // (d + 512)
        elif p < -8192:
            p = -8192
        F[5304 + i] = ((int(F[3001 + i]) - int(F[2999 + i])) * p) >> 17
        F[5880 + i] = ((int(F[3024 + i]) - int(F[2976 + i])) * p) >> 17
        i += 1

    # the falcon goes for the densest part of the flock, at grid point c
    s = int(F[6456])
    px = int(F[6457]); py = int(F[6458]); pvx = int(F[6459]); pvy = int(F[6460]); mode = int(F[6461])
    if mode == 0:
        t = int(F[6462]) - 1
        F[6462] = t
        if t <= 0 and int(F[6466]) != 0:
            s = (s * 69069 + 12345) & 1073741823
            r = s >> 15
            s = (s * 69069 + 12345) & 1073741823
            t = 8192 + (s >> 15)
            if r & 1:
                px = 0 if r & 2 else 49152; py = t
            else:
                py = 0 if r & 2 else 49152; px = t
            pvx = (24576 - px) >> 6; pvy = (24576 - py) >> 6
            mode = 1
            s = (s * 69069 + 12345) & 1073741823
            F[6462] = 120 + ((s >> 15) & 255)
    else:
        if mode == 1:
            dx = (c % 24) * 2048 - px; dy = (c // 24) * 2048 - py
            # it turns towards them only from a distance, so each pass is a straight stoop through the flock
            if (dx if dx > 0 else -dx) + (dy if dy > 0 else -dy) > 11520:
                t = ((pvx >> 2) * (dy >> 6) - (pvy >> 2) * (dx >> 6)) >> 7
                if t > 32 or (t >= 0 and pvx * (dx >> 6) + pvy * (dy >> 6) < 0):
                    t = 32
                if t < -32:
                    t = -32
                u = pvx
                pvx -= (pvy * t) >> 8; pvy += (u * t) >> 8
            t = int(F[6462]) - 1
            F[6462] = t
            if t <= 0 or int(F[6466]) == 0:
                mode = 2
        elif px < -4096 or px > 53248 or py < -4096 or py > 53248:
            mode = 0; pvx = 0; pvy = 0
            s = (s * 69069 + 12345) & 1073741823
            F[6462] = 240 + ((s >> 15) & 511)
        t = 1240 - ((pvx * pvx + pvy * pvy) >> 8)
        if t < -1024:
            t = -1024
        pvx += (pvx * t) >> 11; pvy += (pvy * t) >> 11
        px += pvx; py += pvy
    F[6457] = px; F[6458] = py; F[6459] = pvx; F[6460] = pvy; F[6461] = mode

    tx = int(F[6463]); ty = int(F[6464])
    o = 0
    while o < 3000:
        x = int(F[o]); y = int(F[o + 1]); vx = int(F[o + 2]); vy = int(F[o + 3]); a = int(F[o + 4])
        # a spring to the point the flock circles; with the fixed flying speed below it makes an orbit
        ax = ((tx - x) * 110 + 32768) >> 16; ay = ((ty - y) * 110 + 32768) >> 16
        d = 0; e = 0
        if x >= 0 and x < 47104 and y >= 0 and y < 47104:
            fx = (x >> 3) & 255; fy = (y >> 3) & 255
            j = 3000 + (x >> 11) + (y >> 11) * 24
            w0 = ((256 - fx) * (256 - fy)) >> 8; w1 = (fx * (256 - fy)) >> 8
            w2 = ((256 - fx) * fy) >> 8; w3 = (fx * fy) >> 8
            d = (w0 * int(F[j]) + w1 * int(F[j + 1]) + w2 * int(F[j + 24]) + w3 * int(F[j + 25])) >> 8
            if d > 64:
                e = (w0 * int(F[j + 1728]) + w1 * int(F[j + 1729]) + w2 * int(F[j + 1752]) + w3 * int(F[j + 1753])) >> 8
                # fly the way the neighbours fly
                ax += (((w0 * int(F[j + 576]) + w1 * int(F[j + 577]) + w2 * int(F[j + 600]) + w3 * int(F[j + 601])) >> 4) // d - vx) >> 4
                ay += (((w0 * int(F[j + 1152]) + w1 * int(F[j + 1153]) + w2 * int(F[j + 1176]) + w3 * int(F[j + 1177])) >> 4) // d - vy) >> 4
                ax += (w0 * int(F[j + 2304]) + w1 * int(F[j + 2305]) + w2 * int(F[j + 2328]) + w3 * int(F[j + 2329])) >> 8
                ay += (w0 * int(F[j + 2880]) + w1 * int(F[j + 2881]) + w2 * int(F[j + 2904]) + w3 * int(F[j + 2905])) >> 8
        dx = x - px; dy = y - py
        if mode != 0 and dx > -5632 and dx < 5632 and dy > -5632 and dy < 5632:
            d2 = (dx >> 4) * (dx >> 4) + (dy >> 4) * (dy >> 4)
            if d2 < 123904:
                # within 22 px the falcon pushes birds away, and within 14 px it alarms them
                ax += dx * 420 // (d2 + 1024); ay += dy * 420 // (d2 + 1024)
                if a == 0 and d2 < 50176:
                    a = 77
        if a > 0:
            a -= 1
        elif e * 5 > d:
            # a fifth of the neighbours are flashing: the alarm passes on, faster than a bird flies
            a = 78
        if a > 66 and a <= 76:
            # alarmed birds turn away from the falcon, wherever it is
            t = (dx if dx > 0 else -dx) + (dy if dy > 0 else -dy) + 256
            ax += dx * 10 // t; ay += dy * 10 // t
        s = (s * 69069 + 12345) & 1073741823
        vx += ax + ((s >> 10) & 31) - ((s >> 15) & 31); vy += ay + ((s >> 20) & 31) - ((s >> 25) & 31)
        t = 120 - ((vx * vx + vy * vy) >> 8)
        if t < -1024:
            t = -1024
        vx += (vx * t) >> 11; vy += (vy * t) >> 11
        F[o] = x + vx; F[o + 1] = y + vy; F[o + 2] = vx; F[o + 3] = vy; F[o + 4] = a
        o += 5
    F[6456] = s


@micropython.viper
def draw(pixels: ptr32, F: ptr32, fade: int):  # noqa: F821
    """Birds as soft discs 1.5 px in radius, cool blue or flashing warm white, and the falcon in amber at 3.6 px.
    Placed to 1/16 px, and the light adds up where the flock is dense."""
    i = 0
    while i < 16384:
        pixels[i] = -16777216  # opaque black
        i += 1
    o = 0
    while o <= 3000:
        r = 80 * fade; g = 130 * fade; b = 255 * fade
        reach = 1; fall = 455
        if o < 3000:
            x = (int(F[o]) >> 4) - 520; y = (int(F[o + 1]) >> 4) - 520
            a = int(F[o + 4])
            if a > 66 and a <= 76:
                r = 255 * fade; g = 235 * fade; b = 200 * fade
        else:
            if int(F[6461]) == 0:
                break
            x = (int(F[6457]) >> 4) - 520; y = (int(F[6458]) >> 4) - 520
            r = 255 * fade; g = 140 * fade; b = 30 * fade
            reach = 4; fall = 80
        Y = (y >> 4) - reach
        if Y < 0:
            Y = 0
        y1 = (y >> 4) + 1 + reach
        if y1 > 127:
            y1 = 127
        x0 = (x >> 4) - reach
        if x0 < 0:
            x0 = 0
        x1 = (x >> 4) + 1 + reach
        if x1 > 127:
            x1 = 127
        while Y <= y1:
            ey = (Y << 4) - y
            X = x0
            while X <= x1:
                ex = (X << 4) - x
                w = 256 - (((ex * ex + ey * ey) * fall) >> 10)
                if w > 0:
                    k = (Y << 7) + X
                    p = int(pixels[k])
                    cr = (p & 255) + ((r * w) >> 16)
                    cg = ((p >> 8) & 255) + ((g * w) >> 16)
                    cb = ((p >> 16) & 255) + ((b * w) >> 16)
                    if cr > 255:
                        cr = 255
                    if cg > 255:
                        cg = 255
                    if cb > 255:
                        cb = 255
                    pixels[k] = -16777216 | (cb << 16) | (cg << 8) | cr
                X += 1
            Y += 1
        o += 5


def wave(p):
    # a sine made of parabolas: -1024 to 1024, once round every 1024
    h = p & 511
    v = (h * (512 - h)) >> 6
    return -v if p & 512 else v


scr = None
buf = None
n = 0
owed = 0
last = time.ticks_ms()
seed(F, random.getrandbits(16))
gc.collect()


def update():
    global scr, buf, n, owed, last
    now = time.ticks_ms()
    owed = min(STEP_MS, owed + time.ticks_diff(now, last))
    last = now
    if owed >= STEP_MS:
        owed -= STEP_MS
        if n >= REST:
            # the screen is black here, so the pause can't be seen
            seed(F, random.getrandbits(16))
            gc.collect()
            n = 0
        if n < ROOST:
            F[6463] = 24576 + 4 * wave(3 * n); F[6464] = 24576 + 3 * wave(2 * n + 300)
        else:
            # the roost is below the screen
            F[6463] = 24576; F[6464] = 58000
        F[6466] = 1 if WAKE < n < ROOST else 0
        step(F)
        n += 1

    # a memoryview allocates, so make one only if the firmware swaps the screen
    if screen is not scr:  # noqa: F821
        scr = screen  # noqa: F821
        buf = memoryview(screen)  # noqa: F821
    draw(buf, F, n * 256 // 60 if n < 60 else 256 if n < REST - 64 else (REST - n) * 4)
