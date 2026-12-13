import micropython

with open("/lib/plugins/portal/portal.rgba", "rb") as file:
    IMAGE = file.read()

scr = None
buf = None


@micropython.viper
def blit(pixels: ptr32, image: ptr32):  # noqa: F821
    i = 0
    while i < 16384:
        pixels[i] = image[i]
        i += 1


def update():
    global scr, buf
    # a memoryview allocates, so make one only if the firmware swaps the screen
    if screen is not scr:  # noqa: F821
        scr = screen  # noqa: F821
        buf = memoryview(screen)  # noqa: F821
    blit(buf, IMAGE)
