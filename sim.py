"""Runs a plugin in a window: python sim.py chaotic_triple (needs pip install pygame-ce)"""
import builtins
import importlib
import os
import sys
import time
import types

import pygame

SIZE = 128
SCALE = 5
ROOT = os.path.dirname(os.path.abspath(__file__))


class Screen(bytearray):
    width = height = SIZE


class ptr8:
    fmt, mask, sign = "B", 0xff, 0

    def __init__(self, buf):
        self.mem = memoryview(buf).cast("B").cast(self.fmt)

    def __getitem__(self, i):
        if i < 0:
            raise IndexError("viper pointer before start of buffer")
        return self.mem[i]

    def __setitem__(self, i, value):
        if i < 0:
            raise IndexError("viper pointer before start of buffer")
        self.mem[i] = ((value + self.sign) & self.mask) - self.sign


class ptr16(ptr8):
    fmt, mask = "H", 0xffff


class ptr32(ptr8):
    fmt, mask, sign = "i", 0xffffffff, 0x80000000


def viper(f):
    casts = [f.__annotations__.get(name, lambda v: v) for name in f.__code__.co_varnames[:f.__code__.co_argcount]]
    return lambda *args: f(*(cast(arg) for cast, arg in zip(casts, args)))


def board_open(path, *args, _open=open, **kwargs):
    if isinstance(path, str) and path.startswith("/lib/plugins/"):
        path = os.path.join(ROOT, path[len("/lib/plugins/"):])
    return _open(path, *args, **kwargs)


if len(sys.argv) != 2:
    sys.exit(__doc__)
name = sys.argv[1].strip("/\\")

pygame.init()
window = pygame.display.set_mode((SIZE * SCALE, SIZE * SCALE))

time.ticks_us = lambda: time.perf_counter_ns() // 1000
time.ticks_ms = lambda: time.perf_counter_ns() // 1000000
time.ticks_diff = lambda a, b: a - b
sys.modules["micropython"] = types.SimpleNamespace(native=lambda f: f, viper=viper)
sys.modules["plugin_config"] = types.SimpleNamespace(plugin_config=lambda name, defaults: dict(defaults))
builtins.ptr8, builtins.ptr16, builtins.ptr32 = ptr8, ptr16, ptr32
builtins.open = board_open
builtins.screen = screen = Screen(b"\0\0\0\xff" * (SIZE * SIZE))

plugin = importlib.import_module(name)
image = pygame.image.frombuffer(screen, (SIZE, SIZE), "RGBX")
clock = pygame.time.Clock()

while not any(event.type == pygame.QUIT for event in pygame.event.get()):
    plugin.update()
    # the blur stands in for the diffuser: radius 9 at double size is 4.5 LEDs
    double = pygame.transform.smoothscale(image.convert(), (SIZE * 2, SIZE * 2))
    pygame.transform.smoothscale(pygame.transform.gaussian_blur(double, 9), window.get_size(), window)
    pygame.display.flip()
    pygame.display.set_caption(f"{name} - {clock.get_fps():.0f} fps")
    clock.tick(60)
