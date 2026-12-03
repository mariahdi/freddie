"""Generate the Habbaday app icons (the H-mark on gold) at the sizes phones
need for home-screen install. Run: ~/.venvs/habbaday/bin/python scripts/gen_icons.py"""
import os

from PIL import Image, ImageDraw

GOLD = (186, 117, 23, 255)   # #BA7517
WHITE = (255, 255, 255, 255)


def make(size, with_bg=True):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    s = size / 32.0  # the mark is drawn in a 32x32 coordinate space
    if with_bg:
        d.rounded_rectangle([0, 0, size - 1, size - 1], radius=size * 0.22, fill=GOLD)
    w = 2.6 * s
    for x in (9, 23):  # two vertical bars
        d.rounded_rectangle([x * s - w / 2, 6 * s - w / 2, x * s + w / 2, 26 * s + w / 2],
                            radius=w / 2, fill=WHITE)
    d.rounded_rectangle([9 * s - w / 2, 14 * s - w / 2, 23 * s + w / 2, 14 * s + w / 2],
                        radius=w / 2, fill=WHITE)  # crossbar
    return img


os.makedirs("static/icons", exist_ok=True)
make(512).save("static/icons/icon-512.png")
make(192).save("static/icons/icon-192.png")
make(180).save("static/icons/apple-touch-icon.png")
make(32).save("static/icons/favicon.png")
print("wrote static/icons/{icon-512,icon-192,apple-touch-icon,favicon}.png")
