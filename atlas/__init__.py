import gc
import math
import random
import time
import micropython
from array import array

# worlds.bin holds several hand-composed geographies, one after another:
# region of each LED, resistance of each LED (1 open to 12 ridge), then 64x64 tables of
# shared border length and border difficulty, the middle of each region, and the region count
WORLD = 41216
with open("/lib/plugins/atlas/worlds.bin", "rb") as file:
    file.seek(0, 2)
    file.seek(random.randrange(file.tell() // WORLD) * WORLD)
    REGION = file.read(16384)
    GROUND = file.read(16384)
    BORDER = file.read(4096)
    HARD = file.read(4096)
    MIDDLE = file.read(128)
    K = file.read(128)[0]

# a country is its colour: the same entry returns if the country does
PALETTE = (
    (196, 92, 66), (226, 170, 60), (112, 164, 206), (128, 166, 104), (206, 128, 146), (66, 160, 156),
    (156, 132, 196), (238, 212, 122), (164, 108, 62), (72, 110, 172), (176, 204, 146), (160, 78, 112),
    (232, 156, 112), (150, 206, 210), (106, 118, 74), (222, 192, 200), (108, 86, 146), (190, 176, 84),
)
C = len(PALETTE)
NONE = 255
RGB = array("i", [0] * 256)
for i in range(C):
    r, g, b = PALETTE[i]
    RGB[i] = -16777216 | b << 16 | g << 8 | r
# how alike two colours look, 1 for the same down to 0 for easily told apart
ALIKE = array("f", [0.0] * (C * C))
for i in range(C):
    for j in range(C):
        a = PALETTE[i]; b = PALETTE[j]
        m = (a[0] + b[0]) / 512
        d = math.sqrt((2 + m) * (a[0] - b[0]) ** 2 + 4 * (a[1] - b[1]) ** 2 + (3 - m) * (a[2] - b[2]) ** 2)
        ALIKE[i * C + j] = max(0, 1 - d / 190)

AREA = array("i", [0] * 64)
for i in REGION:
    AREA[i] += 1
NEAR = [bytes([j for j in range(K) if BORDER[64 * i + j]]) for i in range(K)]

# regions
owner = bytearray(256)
former = bytearray(256)                     # last country it was settled in
joined = array("f", [0.0] * 64)
settled = array("f", [1.0] * 64)            # 0 just taken to 1 part of the country
quiet = array("f", [0.0] * 64)
busy = bytearray([NONE] * 64)               # front crossing it
anchor = bytearray(64)                      # a front has set out from it

# countries
size = bytearray(C)                         # regions
land = array("i", [0] * C)                  # LEDs
capital = bytearray(C)
cohesion = array("f", [0.8] * C)
mood = array("f", [0.5] * C)
mood_goal = array("f", [0.5] * C)
mood_until = array("f", [0.0] * C)
aggression = array("f", [0.5] * C)
tolerance = array("f", [0.5] * C)
golden = array("f", [0.0] * C)              # until
collapse = array("f", [0.0] * C)            # until
young = array("f", [0.0] * C)               # until
died = array("f", [-9999.0] * C)
fronts = bytearray(C)                       # being fought

# fronts. A front sweeps a field across its regions: LEDs below its level are the challenger's
S = 10
FREE, SURVEY, MOVE, HOLD = 0, 1, 2, 3
state = bytearray(S)
challenger = bytearray(S)
defender = bytearray(S)
source = bytearray(S)                       # region it set out from, NONE for a breakaway
target = bytearray(S)                       # region, or a breakaway's first region
fails = bytearray(S)
part = array("f", [0.0] * S)                # share of the area taken
speed = array("f", [0.0] * S)               # LEDs a second
luck = array("f", [0.0] * S)
gust = array("f", [0.0] * S)
until = array("f", [0.0] * S)
began = array("f", [0.0] * S)
stop = array("f", [0.0] * S)                # share at which it could settle, 0 if nowhere
area = array("i", [0] * S)
CDF = array("i", [0] * (65 * S))            # LEDs below each of 64 levels
ROUGH = array("i", [0] * (64 * S))          # resistance at each level, x16
top = array("i", [0] * S)

FIELD = array("i", [0] * 16384)
level = array("i", [0] * 256)               # by region
under = array("i", [0] * 256)               # colours, by region
over = array("i", [0] * 256)
ONE = 1 << 24
role = bytearray(256)
BOX = array("i", [0] * 8)                   # x0, y0, x1, y1, pin x, pin y, pin value + 1 (0 none), rise
sweeps = 0
surveying = NONE

now = 0             # whole seconds: a float would stop taking small steps after a few hours
spare = 0.0
era = 1.0
era_until = 0.0
alive = 0
group = bytearray(64)
stack = bytearray(64)
seen = bytearray(64)


@micropython.viper
def draw(pixels: ptr32, region: ptr8, field: ptr32, level: ptr32, under: ptr32, over: ptr32):  # noqa: F821
    i = 0
    while i < 16384:
        r = region[i]
        if field[i] < level[r]:
            pixels[i] = over[r]
        else:
            pixels[i] = under[r]
        i += 1


# One pass of relaxation towards a field that is 0 on the front's start line and ONE on the frontier
# it is heading for. Its contours turn the old frontier smoothly into the new one, stay pinned at the
# junctions, and crowd together along ridges, which is where a front slows.
# role: 0 outside, 1 being crossed, 2 start, 3 finish
@micropython.viper
def relax(field: ptr32, region: ptr8, ground: ptr8, role: ptr8, box: ptr32, back: int):  # noqa: F821
    x0 = box[0]; y0 = box[1]; x1 = box[2]; y1 = box[3]
    px = box[4]; py = box[5]; pin = box[6]; rise = box[7]
    step = 1
    y = y0
    if back:
        step = -1
        y = y1
    while y >= y0 and y <= y1:
        x = x0
        if back:
            x = x1
        while x >= x0 and x <= x1:
            p = (y << 7) + x
            if role[region[p]] == 1:
                dx = x - px; dy = y - py
                if pin and dx * dx + dy * dy <= 2:
                    field[p] = pin - 1
                else:
                    g = ground[p]
                    total = 0
                    weight = 0
                    n = 0
                    while n < 4:
                        q = -1
                        if n == 0:
                            if x > 0:
                                q = p - 1
                        elif n == 1:
                            if x < 127:
                                q = p + 1
                        elif n == 2:
                            if y > 0:
                                q = p - 128
                        elif y < 127:
                            q = p + 128
                        if q >= 0:
                            k = role[region[q]]
                            if k:
                                c = 32 // (g + ground[q])
                                weight += c
                                if k == 1:
                                    total += c * (field[q] >> 4)
                                elif k == 3:
                                    total += c << 20
                        n += 1
                    if weight:
                        old = field[p]
                        new = ((total + rise) // weight) << 4
                        # over-relaxed, or a wide region would take seconds
                        new = old + (((new - old) * 7) >> 2)
                        if new < 0:
                            new = 0
                        field[p] = new
            x += step
        y += step


@micropython.viper
def bounds(region: ptr8, role: ptr8, box: ptr32, field: ptr32, start: int):  # noqa: F821
    x0 = 127; y0 = 127; x1 = 0; y1 = 0
    p = 0
    while p < 16384:
        if role[region[p]] == 1:
            x = p & 127; y = p >> 7
            if x < x0:
                x0 = x
            if x > x1:
                x1 = x
            if y < y0:
                y0 = y
            y1 = y
            field[p] = start
        p += 1
    box[0] = x0; box[1] = y0; box[2] = x1; box[3] = y1


@micropython.viper
def measure(region: ptr8, role: ptr8, field: ptr32, ground: ptr8, cdf: ptr32, rough: ptr32) -> int:  # noqa: F821
    high = 1
    p = 0
    while p < 16384:
        if role[region[p]] == 1:
            if field[p] > high:
                high = field[p]
        p += 1
    unit = (high >> 6) + 1
    n = 0
    while n < 64:
        cdf[n] = 0
        rough[n] = 0
        n += 1
    cdf[64] = 0
    p = 0
    while p < 16384:
        if role[region[p]] == 1:
            n = field[p] // unit
            cdf[n + 1] = cdf[n + 1] + 1
            rough[n] = rough[n] + (ground[p] << 4)
        p += 1
    n = 0
    while n < 64:
        c = cdf[n + 1]
        if c:
            rough[n] = rough[n] // c
        else:
            rough[n] = 16
        cdf[n + 1] = cdf[n] + c
        n += 1
    return unit


def gauss():
    # near enough normal, and MicroPython has no random.gauss
    return (random.random() + random.random() + random.random() - 1.5) * 2


def between(a, b):
    dx = MIDDLE[2 * a] - MIDDLE[2 * b]; dy = MIDDLE[2 * a + 1] - MIDDLE[2 * b + 1]
    return math.sqrt(dx * dx + dy * dy)


def recount():
    global alive
    for c in range(C):
        size[c] = 0; land[c] = 0; fronts[c] = 0
    for r in range(K):
        size[owner[r]] += 1
        land[owner[r]] += AREA[r]
        under[r] = RGB[owner[r]]
    for s in range(S):
        if state[s] == SURVEY or state[s] == MOVE:
            fronts[challenger[s]] += 1
            fronts[defender[s]] += 1
    alive = 0
    for c in range(C):
        if size[c]:
            alive += 1


def reach(start, c, without):
    """Marks in seen what c can reach from start, and returns how many regions that is."""
    for r in range(K):
        seen[r] = 0
    seen[start] = 1
    stack[0] = start
    n = 1; count = 0
    while n:
        n -= 1
        r = stack[n]
        count += 1
        for q in NEAR[r]:
            if not seen[q] and owner[q] == c and q != without:
                seen[q] = 1
                stack[n] = q
                n += 1
    return count


def strength(c, r):
    """How much c can bring to bear at region r."""
    v = 0.35 + cohesion[c] * 0.8 + mood[c] * 0.7
    if golden[c] > now:
        v += 0.45
    if collapse[c] > now:
        v *= 0.4
    v *= 0.75 + 0.05 * min(size[c], 9)
    v *= math.exp(-between(capital[c], r) / 110)
    return v / (0.75 + 0.25 * max(1, fronts[c]))


def drive(s):
    """The push behind a front: positive while the challenger has the upper hand."""
    a = challenger[s]; d = defender[s]; r = target[s]
    if source[s] == NONE:
        return -0.9 if fails[s] and part[s] > 0.45 else 1.0
    v = 1.7 * math.log(strength(a, source[s]) / strength(d, r))
    v += 0.5 * settled[source[s]] - 0.4 * settled[r]
    v -= 0.9 * HARD[64 * source[s] + r] / 255
    if r == capital[d]:
        v -= 0.5
    if former[r] == a:
        v += 0.25
    if joined[r] > now - 60 or young[d] > now:
        v -= 0.6
    if size[d] == 1 and alive <= 8:
        v -= 0.7
    if size[d] <= 2 and alive >= 13:
        v += 0.6
    # cut off from its country
    if not connected(r, d):
        v += 1.6
    return v + luck[s] + gust[s] + 0.35


def connected(r, d):
    if r == capital[d]:
        return True
    for q in NEAR[r]:
        if owner[q] == d:
            return True
    return False


def can_contest(r):
    if busy[r] != NONE or anchor[r]:
        return False
    for q in NEAR[r]:
        # two fronts side by side in one country could pinch off a sliver between them
        if busy[q] != NONE and owner[q] == owner[r]:
            return False
    return True


def free_slot():
    for s in range(S):
        if state[s] == FREE:
            return s
    return NONE


def survey(s, pin_region, pin, rise):
    """Starts working out the route of front s, whose regions are marked 1 in role."""
    global sweeps, surveying
    BOX[4] = MIDDLE[2 * pin_region]; BOX[5] = MIDDLE[2 * pin_region + 1]
    BOX[6] = pin + 1; BOX[7] = rise
    bounds(REGION, role, BOX, FIELD, 0 if rise else ONE >> 1)
    sweeps = 70 + 3 * max(BOX[2] - BOX[0], BOX[3] - BOX[1])
    surveying = s
    state[s] = SURVEY
    part[s] = 0.0; speed[s] = 0.0
    gust[s] = 1.1       # an advance opens with some momentum, even one that will fail
    began[s] = now
    for r in range(K):
        if role[r] == 1:
            busy[r] = s
            level[r] = 0
            over[r] = RGB[challenger[s]]
    recount()


def march(a, n, r, bonus):
    """Country a sets out from its region n into region r."""
    s = free_slot()
    d = owner[r]
    challenger[s] = a; defender[s] = d; source[s] = n; target[s] = r; fails[s] = 0
    luck[s] = gauss() * 0.35 + bonus
    finish = False
    for q in range(256):
        role[q] = 0
    for q in NEAR[r]:
        if owner[q] == d:
            role[q] = 3
            finish = True
    if finish:
        role[n] = 2
    else:
        # nowhere to fall back to, so it is closed in on from every side
        for q in NEAR[r]:
            if owner[q] == a:
                role[q] = 2
    role[r] = 1
    anchor[n] += 1
    survey(s, r, -1 if finish else ONE, 0)


def threat(c):
    """The largest country's share, unless that is c."""
    big = 0
    for i in range(C):
        if i != c and land[i] > land[big]:
            big = i
    return big if land[big] > 3700 else NONE


def pick_war():
    """Weighs every possible advance and starts one of them."""
    total = 0.0
    ba = bn = br = NONE
    for a in range(C):
        if not size[a] or collapse[a] > now or young[a] > now + 120:
            continue
        rival = threat(a)
        will = (0.15 + aggression[a]) * (0.1 + mood[a]) / (1 + 1.5 * fronts[a])
        if golden[a] > now:
            will *= 4
        if land[a] > 4100:
            will *= 0.35
        if land[a] > 5400:
            will *= 0.1
        for r in range(K):
            d = owner[r]
            if d == a or not can_contest(r):
                continue
            if quiet[r] > now and collapse[d] < now:
                continue
            # what the territory would do for a's shape, and how exposed it is
            held = 0; loose = 0; whole = 0; n = NONE; alike = 0.0
            for q in NEAR[r]:
                b = BORDER[64 * r + q]
                whole += b
                o = owner[q]
                if o == a:
                    held += b
                    if not anchor[q] and busy[q] == NONE and b >= 8 and settled[q] > 0.3 \
                            and (n == NONE or b * (300 - HARD[64 * r + q]) > BORDER[64 * r + n] * (300 - HARD[64 * r + n])):
                        n = q
                elif o != d:
                    loose += b
                    alike = max(alike, ALIKE[a * C + o])
            if n == NONE:
                continue
            w = will * (0.25 + 2.2 * held / whole + 0.8 * loose / whole)
            w *= (1.1 - HARD[64 * n + r] / 255) * math.exp(-between(capital[a], r) / 60)
            w *= math.exp(1.5 * (strength(a, n) - strength(d, r)))
            w *= (1 - 0.95 * alike)
            if former[r] == a:
                w *= 2
            if collapse[d] > now:
                w *= 6 * between(capital[d], r) / 40
            if young[d] > now:
                w *= 0.1
            if rival != NONE:
                w *= 2.2 if d == rival else 0.5
            if size[d] == 1:
                w *= 0.1 if alive <= 8 else 0.7 if alive < 13 else 3
            elif collapse[d] < now and reach(capital[d], d, r) < size[d] - 1 and r != capital[d]:
                w *= 0.12
            total += w
            if random.random() * total < w:
                ba = a; bn = n; br = r
    if ba != NONE:
        march(ba, bn, br, 0.0)


def colour_for(first):
    """The country to found around region first: an old one come back, or the most distinct colour going."""
    best = NONE; most = -1.0
    for c in range(C):
        if size[c] or now - died[c] < 240:
            continue
        used = False
        for s in range(S):
            if state[s] != FREE and challenger[s] == c:
                used = True
        if used:
            continue
        worst = 0.0
        for r in range(K):
            if group[r]:
                for q in NEAR[r]:
                    if not group[q]:
                        worst = max(worst, ALIKE[c * C + owner[q]])
        score = 1 - worst + random.random() * 0.15
        if former[first] == c and worst < 0.35:
            score += 0.5
        if score > most:
            most = score; best = c
    return best


def secede(s, d, first, fail, rise):
    """The regions in group try to leave d, starting from region first."""
    c = colour_for(first)
    if c == NONE:
        return
    challenger[s] = c; defender[s] = d; source[s] = NONE; target[s] = first; fails[s] = fail
    luck[s] = random.random()
    for q in range(256):
        role[q] = 0
    for r in range(K):
        if group[r]:
            role[r] = 1
            for q in NEAR[r]:
                if not group[q] and owner[q] == d:
                    role[q] = 3
    survey(s, first, 0, rise)


def pick_secession(d):
    """Finds the part of d with the best claim to be somewhere else, and has it try."""
    s = free_slot()
    if s == NONE:
        return
    most = 0.0
    chosen = None
    for _ in range(6):
        first = random.randrange(K)
        if owner[first] != d or first == capital[d] or not can_contest(first):
            continue
        for r in range(K):
            group[r] = 0
        group[first] = 1
        n = 1
        want = random.randint(2, 5)
        if land[d] > 4100:
            want = random.randint(4, 7)
        want = min(want, size[d] - 2)
        while n < want:
            pick = NONE; high = 0.0
            for r in range(K):
                if group[r] or owner[r] != d or r == capital[d] or not can_contest(r):
                    continue
                inside = 0; whole = 0; soft = 0.0
                for q in NEAR[r]:
                    whole += BORDER[64 * r + q]
                    if group[q]:
                        inside += BORDER[64 * r + q]
                        soft = max(soft, 1 - HARD[64 * r + q] / 255)
                if not inside:
                    continue
                v = inside / whole + 0.5 * soft
                if former[r] == former[first] and former[r] != d:
                    v += 0.5
                if abs(joined[r] - joined[first]) < 300:
                    v += 0.15
                if v > high:
                    high = v; pick = r
            if pick == NONE:
                break
            group[pick] = 1
            n += 1
        if n < 2:
            continue
        # what is left must hold together, or the split would leave scraps
        for r in range(K):
            if group[r]:
                owner[r] = NONE
        left = reach(capital[d], d, NONE)
        for r in range(K):
            if group[r]:
                owner[r] = d
        if left != size[d] - n:
            continue
        edge = 0; hard = 0.0; loyal = 0.0; far = 0.0
        for r in range(K):
            if group[r]:
                loyal += settled[r] / n
                far += between(r, capital[d]) / n
                for q in NEAR[r]:
                    if owner[q] == d and not group[q]:
                        edge += BORDER[64 * r + q]
                        hard += BORDER[64 * r + q] * HARD[64 * r + q] / 255
        v = 0.6 + hard / edge + 20 / edge - 0.6 * loyal + far / 60
        if v > most:
            most = v
            chosen = bytes(group)
            start = first
    if chosen is None:
        return
    for r in range(K):
        group[r] = chosen[r]
    # it gathers around whichever of its regions is furthest from the frontier
    high = -1
    for r in range(K):
        if group[r]:
            v = AREA[r] // 8 + (15 if r == start else 0)
            for q in NEAR[r]:
                v += BORDER[64 * r + q] if group[q] else -BORDER[64 * r + q] if owner[q] == d else 0
            if v > high or high == -1:
                high = v; first = r
    odds = 0.12 if alive < 7 else 0.3 if alive < 12 else 0.6
    if collapse[d] > now:
        odds *= 0.5
    secede(s, d, first, random.random() < odds, 0)


def found(c, parent):
    capital[c] = 0
    cohesion[c] = 0.85
    mood[c] = mood_goal[c] = 0.5
    mood_until[c] = now + random.uniform(180, 400)
    young[c] = now + random.uniform(240, 480)
    golden[c] = collapse[c] = 0.0
    aggression[c] = random.random() ** 1.4
    tolerance[c] = random.random()
    if parent != NONE:
        aggression[c] = 0.3 * aggression[parent] + 0.7 * aggression[c]
        tolerance[c] = 0.3 * tolerance[parent] + 0.7 * tolerance[c]


def move_capital(d):
    """d has lost its seat, so the best placed of its regions takes over."""
    high = -1
    for r in range(K):
        if owner[r] == d:
            v = AREA[r]
            for q in NEAR[r]:
                if owner[q] == d:
                    v += AREA[q]
            if v > high:
                high = v
                capital[d] = r


def close(s):
    """Front s is over, at one end of its course or the other."""
    a = challenger[s]; d = defender[s]
    won = part[s] >= 1
    split = source[s] == NONE
    if not split:
        anchor[source[s]] -= 1
    if won and split:
        found(a, d)
        capital[a] = target[s]
    for r in range(K):
        if busy[r] == s:
            busy[r] = NONE
            level[r] = 0
            quiet[r] = now + random.uniform(120, 600)
            if won:
                if settled[r] > 0.7:
                    former[r] = d
                owner[r] = a
                joined[r] = now
                settled[r] = 1.0 if split else 0.0
    state[s] = FREE
    recount()
    if won:
        if not size[d]:
            died[d] = now
        elif owner[capital[d]] != d:
            move_capital(d)
            cohesion[d] -= 0.2
        cohesion[d] -= 0.05 if split else 0.07
        if not split:
            mood[a] = max(0, mood[a] - (0.06 if golden[a] > now else 0.22))
    elif not split:
        cohesion[a] -= 0.05
        mood[a] *= 0.6
        n = source[s]
        # sometimes the defender keeps going
        if random.random() < 0.3 and size[a] > 1 and collapse[d] < now and can_contest(n) \
                and BORDER[64 * n + target[s]] >= 8 and surveying == NONE and connected(n, a):
            march(d, target[s], n, 0.5)


def begin(s):
    """The route is known: finds where a front might settle part way, and lets it go."""
    unit = measure(REGION, role, FIELD, GROUND, memoryview(CDF)[65 * s:], memoryview(ROUGH)[64 * s:])
    top[s] = unit
    area[s] = CDF[65 * s + 64]
    stop[s] = 0.0
    if source[s] != NONE and area[s] > 200:
        high = 30
        for n in range(64):
            share = CDF[65 * s + n] / area[s]
            if 0.35 < share < 0.65 and ROUGH[64 * s + n] > high:
                high = ROUGH[64 * s + n]
                stop[s] = share
    state[s] = MOVE


def advance(s, dt):
    base = 65 * s
    total = area[s]
    taken = part[s] * total
    # the level at which that many LEDs lie below
    n = 0; m = 64
    while m - n > 1:
        i = (n + m) >> 1
        if CDF[base + i] <= taken:
            n = i
        else:
            m = i
    push = drive(s)
    gust[s] += -gust[s] * dt / 14 + gauss() * 0.17 * math.sqrt(dt)
    split = source[s] == NONE
    if split:
        width = 6 + 2.2 * math.sqrt(max(0, taken))
        goal = push * (1.25 - 0.75 * part[s]) + 0.4 * gust[s]
        if fails[s] and part[s] > 0.42 + 0.25 * luck[s]:
            fails[s] = 2
        if fails[s] == 2:
            goal = -0.55 + 0.3 * gust[s]
        elif goal < 0.15:
            goal = 0.15
    else:
        width = math.sqrt(total)
        goal = max(-0.75, min(1.5 if push > 1.6 else 0.8, push * 0.65))
        # ridges slow it, and so does arriving
        goal *= 26 / (10 + ROUGH[64 * s + n])
        if part[s] > 0.9 or (part[s] < 0.06 and goal < 0):
            goal *= 0.6
        age = now - began[s]
        if fails[s] == 2:
            goal = min(goal, -0.35)
        elif fails[s] == 3:
            goal = max(goal, 0.35)
        elif until[s] > now:
            goal = 0.0
        elif age > 25 and stop[s] and abs(part[s] - stop[s]) < 0.02 and push < 0.7 and held_fronts() < 3:
            state[s] = HOLD
            until[s] = now + random.uniform(120, 420)
            recount()
            return
        elif age > 12 and abs(push) < 0.12 and random.random() < dt / 6:
            until[s] = now + random.uniform(6, 30)
        elif age > 100 + 80 * aggression[challenger[s]]:
            fails[s] = 3 if part[s] > 0.6 else 2
    speed[s] += (goal - speed[s]) * min(1, dt / 2.5)
    part[s] += speed[s] * width / total * dt
    if part[s] >= 1:
        part[s] = 1.0
        close(s)
        return
    if part[s] <= 0:
        part[s] = 0.0
        if speed[s] < 0 and now - began[s] > 4:
            close(s)
            return
    taken = part[s] * total
    while n < 63 and CDF[base + n + 1] <= taken:
        n += 1
    while n > 0 and CDF[base + n] > taken:
        n -= 1
    here = CDF[base + n + 1] - CDF[base + n]
    lvl = int((n + ((taken - CDF[base + n]) / here if here else 0)) * top[s])
    for r in range(K):
        if busy[r] == s:
            level[r] = lvl


def held_fronts():
    n = 0
    for s in range(S):
        if state[s] == HOLD:
            n += 1
    return n


def mend():
    """Territory cut off from its capital becomes a country of its own or is absorbed."""
    for d in range(C):
        if not size[d] or reach(capital[d], d, NONE) == size[d]:
            continue
        for r in range(K):
            if owner[r] != d or seen[r] or not can_contest(r):
                continue
            count = reach(r, d, NONE)
            ready = True; lit = 0
            for q in range(K):
                group[q] = seen[q]
                if seen[q]:
                    lit += AREA[q]
                    if busy[q] != NONE or anchor[q]:
                        ready = False
            if count >= 2 and lit > 480 and alive < 14:
                if ready:
                    secede(free_slot(), d, r, 0, 60000)
                    if surveying != NONE:
                        return
            else:
                best = NONE; most = 0.0
                for q in NEAR[r]:
                    a = owner[q]
                    if a != d and not anchor[q] and busy[q] == NONE and BORDER[64 * r + q] >= 6:
                        v = strength(a, q) * BORDER[64 * r + q] * (0.3 if land[a] > 4100 else 1)
                        if v > most:
                            most = v; best = q
                if best != NONE:
                    march(owner[best], best, r, 1.0)
                    return
            reach(capital[d], d, NONE)


def politics():
    """Once a second: moods, cohesion, crises, and whatever starts next."""
    global era, era_until
    if now > era_until:
        era = random.choice((0.35, 0.8, 1.0, 1.2, 1.8))
        era_until = now + random.uniform(120, 420)
    for r in range(K):
        settled[r] = min(1, settled[r] + 1 / 300)
        if former[r] != owner[r] and now - joined[r] > 2400:
            former[r] = owner[r]
    glory = False
    for c in range(C):
        if golden[c] > now:
            glory = True
    for c in range(C):
        if not size[c]:
            continue
        if now > mood_until[c]:
            mood_goal[c] = random.random()
            mood_until[c] = now + random.uniform(120, 400)
        mood[c] += (mood_goal[c] - mood[c]) / 50
        far = 0.0; raw = 0.0
        for r in range(K):
            if owner[r] == c:
                far += between(r, capital[c]) / size[c]
                raw += (1 - settled[r]) / size[c]
        share = land[c] / 16384
        goal = 1.0 - far / 170 - 0.35 * raw - 0.07 * fronts[c] - (1.6 - tolerance[c]) * max(0, share - 0.14)
        if share > 0.25:
            goal -= 1.5 * (share - 0.25)
        if golden[c] > now:
            goal += 0.25
        elif not glory and size[c] < 9 and collapse[c] < now and random.random() < aggression[c] / 5000:
            golden[c] = now + random.uniform(600, 1200)
            mood_goal[c] = 1.0
            mood_until[c] = golden[c]
            glory = True
        cohesion[c] = max(0, min(1, cohesion[c] + (goal - cohesion[c]) / 150))
        if collapse[c] < now and young[c] < now and size[c] > 2:
            risk = max(0, 0.62 - cohesion[c]) / 60 + 1 / 9000
            if share > 0.33:
                risk += 0.01
            if alive > 13:
                risk *= 0.5
            if random.random() < risk:
                collapse[c] = now + random.uniform(60, 240)
                golden[c] = 0.0
                mood[c] = 0.1
                mood_goal[c] = 0.4
                mood_until[c] = collapse[c] + 200
        elif 0 < collapse[c] < now:
            collapse[c] = 0.0
            cohesion[c] = max(cohesion[c], 0.75)
            young[c] = now + 180

    # a settlement part way lasts a few minutes, then one side or the other presses on
    moving = 0
    for s in range(S):
        if state[s] == HOLD and until[s] < now:
            state[s] = MOVE
            began[s] = now
            fails[s] = 3 if drive(s) + gauss() * 0.4 > 0 else 2
            recount()
        if state[s] == SURVEY or state[s] == MOVE:
            moving += 1
    if surveying != NONE or free_slot() == NONE:
        return
    mend()
    if surveying != NONE:
        return

    crisis = NONE
    for c in range(C):
        if size[c] and collapse[c] > now:
            crisis = c
    if moving < (6 if crisis != NONE else 4):
        for c in range(C):
            if size[c] < 4 or young[c] > now or alive >= 15:
                continue
            p = 0.0009 * max(0, 1.1 - cohesion[c]) * (size[c] - 3)
            p *= 6 if alive < 7 else 3 if alive < 9 else 1.3 if alive < 12 else 0.4
            if collapse[c] > now:
                p = 0.02 if alive < 14 else 0.004
            if land[c] > 5400:
                p += 0.02
            if random.random() < p:
                pick_secession(c)
                if surveying != NONE:
                    return
    odds = (0.25, 0.12, 0.05, 0.008, 0, 0)[min(moving, 5)] * era
    if crisis != NONE:
        odds = max(odds, (0.4, 0.3, 0.2, 0.12, 0.06, 0)[min(moving, 5)])
    if random.random() < odds:
        pick_war()


def create():
    """Divides the regions very unequally between ten or eleven countries."""
    global surveying
    for r in range(K):
        owner[r] = NONE
        quiet[r] = random.uniform(-200, 400)
        joined[r] = -9999.0
    shares = [13, 9, 7, 6, 5, 4, 4, 3, 2, 2]
    if random.random() < 0.5:
        shares.append(2)
    scale = K / sum(shares)
    seats = []
    while len(seats) < len(shares):
        # each capital as far from the others as a few tries allow
        best = NONE; most = -1.0
        for _ in range(5):
            r = random.randrange(K)
            v = 200.0
            for q in seats:
                v = min(v, between(q, r))
            if v > most:
                most = v; best = r
        seats.append(best)
    taken = []
    for i in range(len(seats)):
        best = NONE; most = -9.0
        for c in range(C):
            if c in taken:
                continue
            v = random.random() * 0.4
            for j in range(i):
                v -= ALIKE[c * C + taken[j]] * max(0, 1 - between(seats[i], seats[j]) / 90) * 2
            if v > most:
                most = v; best = c
        taken.append(best)
        found(best, NONE)
        young[best] = 0.0
        mood[best] = random.random()
        cohesion[best] = random.uniform(0.6, 0.95)
        capital[best] = seats[i]
        owner[seats[i]] = best
        size[best] = 1
    left = K - len(seats)
    while left:
        most = -999.0; br = bc = NONE
        for r in range(K):
            if owner[r] != NONE:
                continue
            whole = 0
            for q in NEAR[r]:
                whole += BORDER[64 * r + q]
            for i in range(len(taken)):
                c = taken[i]
                held = 0.0
                for q in NEAR[r]:
                    if owner[q] == c:
                        held += BORDER[64 * r + q] * (1.3 - HARD[64 * r + q] / 255)
                if held:
                    v = 1.5 * held / whole - 2.5 * size[c] / (shares[i] * scale) - between(seats[i], r) / 90
                    if v > most:
                        most = v; br = r; bc = c
        owner[br] = bc
        size[bc] += 1
        left -= 1
    for r in range(K):
        former[r] = owner[r]
    recount()


create()
scr = None
buf = None
last = time.ticks_ms()
gc.collect()


def update():
    global scr, buf, last, now, spare, sweeps, surveying
    t = time.ticks_ms()
    dt = min(0.1, time.ticks_diff(t, last) / 1000)
    last = t
    spare += dt
    if spare >= 1:
        spare -= 1
        now += 1
        politics()
    if surveying != NONE:
        for i in range(3):
            relax(FIELD, REGION, GROUND, role, BOX, sweeps & 1)
            sweeps -= 1
        if sweeps <= 0:
            begin(surveying)
            surveying = NONE
    for s in range(S):
        if state[s] == MOVE:
            advance(s, dt)
    # a memoryview allocates, so make one only if the firmware swaps the screen
    if screen is not scr:  # noqa: F821
        scr = screen  # noqa: F821
        buf = memoryview(screen)  # noqa: F821
    draw(buf, REGION, FIELD, level, under, over)
