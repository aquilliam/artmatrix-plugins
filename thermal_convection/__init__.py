import gc
import random
import time
import micropython
from array import array

STEP_MS = 33
# the cycle, in steps: gentle heat, heat rising, fade to black
WAKE = 1500
STORM = 5100
REST = 5400

# 64x64 fields, fixed point: temperature (0 cold ceiling .. 4096 hot floor) at 0, two scratch copies at 4096 and 8192,
# vorticity at 12288, its scratch at 16384, streamfunction at 20480 (both in 1/65536), then per row the mean
# temperature at 24576 and the mean vorticity at 24640
F = array("i", [0] * 24704)
BASE = bytearray(768)
LUT = array("i", [0] * 256)

for k in range(256):
    m = abs(k - 128) / 127
    p = min(255, int(434 * m ** 1.5)); s = int(217 * m ** 1.8); q = int(153 * m ** 4)
    # warmer than its row in amber, colder in blue, the same in black
    BASE[3 * k] = q if k < 128 else p; BASE[3 * k + 1] = s; BASE[3 * k + 2] = p if k < 128 else q


@micropython.viper
def tint(lut: ptr32, base: ptr8, fade: int):  # noqa: F821
    k = 0
    while k < 256:
        o = 3 * k
        lut[k] = -16777216 | (((int(base[o + 2]) * fade) >> 8) << 16) | (((int(base[o + 1]) * fade) >> 8) << 8) | ((int(base[o]) * fade) >> 8)
        k += 1


@micropython.viper
def seed(F: ptr32, s: int):  # noqa: F821
    """Still fluid with heat conducting from floor to ceiling, plus noise in 4x4 blocks."""
    b = 0
    while b < 256:
        s = (s * 20077 + 12345) & 65535
        F[16384 + b] = ((s >> 7) & 511) - 256
        b += 1
    i = 4095
    while i >= 0:
        y = i >> 6
        t = ((y * 4161) >> 6) + int(F[16384 + ((y >> 2) << 4) + ((i & 63) >> 2)])
        if y == 0:
            t = 0
        if y == 63:
            t = 4096
        F[i] = t; F[4096 + i] = t; F[8192 + i] = t
        F[12288 + i] = 0; F[20480 + i] = 0
        i -= 1
    i = 0
    while i < 4096:
        F[16384 + i] = 0
        i += 1
    y = 0
    while y < 64:
        F[24576 + y] = (y * 4161) >> 6
        F[24640 + y] = 0
        y += 1
    F[24576] = 0; F[24639] = 4096


@micropython.viper
def step(F: ptr32, g: int):  # noqa: F821
    """One time step with buoyancy g. Sides wrap; floor and ceiling are free-slip walls."""
    # carry temperature and vorticity along the flow
    i = 64
    while i < 4032:
        x = i & 63
        r = i - x
        u = (int(F[20544 + i]) - int(F[20416 + i])) >> 7
        v = (int(F[20480 + r + ((x - 1) & 63)]) - int(F[20480 + r + ((x + 1) & 63)])) >> 7
        px = ((x << 10) - u) & 65535
        py = ((i >> 6) << 10) - v
        if py < 0:
            py = 0
        if py > 64511:
            py = 64511
        fx = px & 1023; fy = py & 1023
        j = (py >> 10) << 6
        k = j + (((px >> 10) + 1) & 63)
        j += px >> 10
        a = int(F[j]); b = int(F[j + 64])
        a += ((int(F[k]) - a) * fx + 512) >> 10
        b += ((int(F[k + 64]) - b) * fx + 512) >> 10
        F[4096 + i] = a + (((b - a) * fy + 512) >> 10)
        a = int(F[12288 + j]); b = int(F[12352 + j])
        a += ((int(F[12288 + k]) - a) * fx) >> 10
        b += ((int(F[12352 + k]) - b) * fx) >> 10
        F[16384 + i] = a + (((b - a) * fy) >> 10)
        i += 1
    # carry the temperature back again and correct by half the error, which keeps plumes sharp
    i = 64
    while i < 4032:
        x = i & 63
        r = i - x
        u = (int(F[20544 + i]) - int(F[20416 + i])) >> 7
        v = (int(F[20480 + r + ((x - 1) & 63)]) - int(F[20480 + r + ((x + 1) & 63)])) >> 7
        px = ((x << 10) + u) & 65535
        py = ((i >> 6) << 10) + v
        if py < 0:
            py = 0
        if py > 64511:
            py = 64511
        fx = px & 1023; fy = py & 1023
        j = (py >> 10) << 6
        k = j + (((px >> 10) + 1) & 63)
        j += px >> 10
        a = int(F[4096 + j]); b = int(F[4160 + j])
        a += ((int(F[4096 + k]) - a) * fx + 512) >> 10
        b += ((int(F[4160 + k]) - b) * fx + 512) >> 10
        a = int(F[4096 + i]) + ((int(F[i]) - a - (((b - a) * fy + 512) >> 10) + (i & 1)) >> 1)
        if a < 0:
            a = 0
        if a > 4096:
            a = 4096
        F[8192 + i] = a
        i += 1
    # diffusion, buoyancy, and the mean wind taken out: left alone it shears the plumes flat
    i = 64
    m = 0; zw = 0
    z = int(F[24641])
    while i < 4032:
        x = i & 63
        r = i - x
        l = r + ((x - 1) & 63); e = r + ((x + 1) & 63)
        a = int(F[8192 + i])
        a += (12 * (int(F[8192 + l]) + int(F[8192 + e]) + int(F[8128 + i]) + int(F[8256 + i]) - 4 * a) + 512) >> 10
        F[i] = a
        m += a
        a = int(F[16384 + i])
        a += ((12 * (int(F[16384 + l]) + int(F[16384 + e]) + int(F[16320 + i]) + int(F[16448 + i]) - 4 * a)) >> 10) - ((g * (int(F[8192 + e]) - int(F[8192 + l]))) >> 9) - z
        F[12288 + i] = a
        zw += a
        i += 1
        if (i & 63) == 0:
            F[24576 + (r >> 6)] = m >> 6
            F[24640 + (r >> 6)] = zw >> 6
            m = 0; zw = 0
            z = int(F[24640 + (i >> 6)])
    # streamfunction from vorticity: three relaxation sweeps, starting from the last step's answer
    n = 0
    while n < 3:
        i = 64
        while i < 4032:
            x = i & 63
            r = i - x
            p = int(F[20480 + i])
            F[20480 + i] = p + ((27 * (((int(F[20480 + r + ((x - 1) & 63)]) + int(F[20480 + r + ((x + 1) & 63)]) + int(F[20416 + i]) + int(F[20544 + i]) + int(F[12288 + i])) >> 2) - p)) >> 4)
            i += 1
        n += 1


@micropython.viper
def draw(pixels: ptr32, F: ptr32, lut: ptr32, gain: int):  # noqa: F821
    """Each cell's difference from its row's mean temperature, doubled in size with smooth blending."""
    Y = 0
    while Y < 128:
        y0 = Y >> 1
        y1 = y0 + ((Y & 1) << 1) - 1
        if y1 < 0:
            y1 = 0
        if y1 > 63:
            y1 = 63
        m = 12 * int(F[24576 + y0]) + 4 * int(F[24576 + y1])
        r0 = y0 << 6; r1 = y1 << 6
        o = Y << 7
        X = 0
        while X < 128:
            x0 = X >> 1
            x1 = (x0 + ((X & 1) << 1) - 1) & 63
            k = 128 + ((gain * (9 * int(F[r0 + x0]) + 3 * (int(F[r0 + x1]) + int(F[r1 + x0])) + int(F[r1 + x1]) - m)) >> 16)
            if k < 0:
                k = 0
            if k > 255:
                k = 255
            pixels[o + X] = lut[k]
            X += 1
        Y += 1


scr = None
buf = None
n = 0
heat = 8
owed = 0
shown = -1
last = time.ticks_ms()
seed(F, random.getrandbits(16))
gc.collect()


def update():
    global scr, buf, n, heat, owed, shown, last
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
        heat = 8 if n < WAKE else 8 + (n - WAKE) * 56 // (STORM - WAKE) if n < STORM else 0
        step(F, heat)
        n += 1

    fade = min(256, n * 256 // 90) if n < STORM else max(0, 256 - (n - STORM) * 256 // (REST - STORM))
    if fade != shown:
        shown = fade
        tint(LUT, BASE, fade)
    # a memoryview allocates, so make one only if the firmware swaps the screen
    if screen is not scr:  # noqa: F821
        scr = screen  # noqa: F821
        buf = memoryview(screen)  # noqa: F821
    draw(buf, F, LUT, 280 + 4 * heat if n < STORM else 536)
