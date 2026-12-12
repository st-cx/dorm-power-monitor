"""Original scalable line icons and a small campus illustration for the balance panel."""

import math
from functools import lru_cache

import customtkinter as ctk
from PIL import Image, ImageDraw


@lru_cache(maxsize=80)
def vector(name, color, size):
    # Render at high resolution so 125%, 150% and 200% displays use the same shapes.
    k = 8
    img = Image.new("RGBA", (24 * k, 24 * k))
    d = ImageDraw.Draw(img)

    def pts(*xy):
        return tuple(round(x * k) for x in xy)

    def line(*values, w=1.75):
        d.line(pts(*values), width=round(k * w), fill=color, joint="curve")
        for x, y in (values[:2], values[-2:]):
            r = w / 2
            d.ellipse(pts(x - r, y - r, x + r, y + r), fill=color)

    def box(x, y, a, b, r=2):
        d.rounded_rectangle(pts(x, y, a, b), r * k, outline=color, width=round(1.75 * k))

    def ring(x, y, r):
        d.ellipse(pts(x - r, y - r, x + r, y + r), outline=color, width=round(1.7 * k))

    if name == "brand":
        d.rounded_rectangle(pts(0, 0, 23.9, 23.9), k * 7, fill="#64E8BE")
        d.polygon(
            pts(13.2, 2.3, 5.2, 13.6, 10.5, 13.6, 9.5, 21.8, 18.8, 9.3, 13.2, 9.3, 14.7, 2.3),
            fill="#0E332F",
        )
    elif name == "home":
        for x in (3, 13.5):
            for y in (3, 13.5):
                box(x, y, x + 7.5, y + 7.5, 1.7)
    elif name == "chart":
        line(3, 3, 3, 21, 21, 21)
        for x, h in [(8, 11), (13, 5), (18, 9)]:
            line(x, h, x, 16.5, w=2.6)
    elif name == "trend":
        line(2.5, 17.5, 9, 11, 13, 14.5, 21, 6.5)
        line(14.5, 6.5, 21, 6.5, 21, 13)
    elif name == "clock":
        ring(12, 12, 10)
        line(12, 6.7, 12, 12.5, 16, 14.7)
    elif name == "book":
        box(4, 2.5, 20.5, 21.5, 2.4)
        line(4.8, 17, 20, 17)
        line(8.5, 7.5, 16, 7.5)
        line(8.5, 11.5, 13.5, 11.5)
    elif name == "rooms":
        box(3, 2, 15.5, 22, 1.6)
        box(14, 8, 21.5, 22, 1.6)
        for y in (6.5, 10.3, 14.1):
            line(7, y, 7.5, y)
            line(11, y, 11.5, y)
        line(9, 21, 9, 18)
    elif name == "log":
        ring(10.5, 10.5, 8)
        line(16.5, 16.5, 21, 21)
        line(6.5, 10.5, 9, 10.5, 10.5, 7.8, 12, 13, 13.5, 10.5, 15, 10.5, w=1.3)
    elif name == "tools":
        line(3, 8.5, 3, 5, 9.2, 5, 11.8, 7.6, 21, 7.6, 21, 19.7, 3, 19.7, 3, 8.5)
        line(3, 10.5, 20, 10.5)
    elif name == "settings":
        for y, x in ((5, 9), (12, 16), (19, 7)):
            line(3, y, x - 2, y)
            line(x + 2, y, 21, y)
            ring(x, y, 2.8)
    elif name == "refresh":
        for a in (0, 180):
            d.arc(pts(3.7, 3.7, 20.3, 20.3), a + 17, a + 157, fill=color, width=k * 2)
        line(3, 4.5, 3.5, 10, 9, 9)
        line(21, 19.5, 20.5, 14, 15, 15)
    elif name == "plus":
        line(4, 12, 20, 12)
        line(12, 4, 12, 20)
    elif name == "wallet":
        box(2.5, 5, 21.5, 20, 3)
        box(13.5, 10, 22, 15.5, 1.6)
        line(4, 5, 16, 2.7, 17, 5)
    elif name == "bolt":
        line(14, 2, 4, 14, 11, 14, 10, 22, 20, 9, 13, 9, 14, 2)
    elif name == "arrow":
        line(4, 12, 20, 12)
        line(13, 5, 20, 12, 13, 19)
    elif name == "copy":
        box(8, 8, 21, 21)
        line(5, 16, 3, 16, 3, 3, 16, 3, 16, 5)
    elif name == "compare":
        line(3, 8, 20, 8, 15.5, 3.5)
        line(21, 16, 4, 16, 8.5, 20.5)
    elif name == "sun":
        ring(12, 12, 5.3)
        for i in range(8):
            a = i * math.pi / 4
            line(*(v for r in (8, 10) for v in (12 + r * math.cos(a), 12 + r * math.sin(a))))
    elif name == "moon":
        d.ellipse(pts(2, 2, 22, 22), outline=color, width=k * 2)
        d.ellipse(pts(8, -2, 26, 16), fill=(0, 0, 0, 0))
        d.arc(pts(8, -2, 26, 16), 66, 210, fill=color, width=k * 2)
    else:
        raise KeyError(name)
    return img.resize((size * 2, size * 2), Image.Resampling.LANCZOS)


def icon(name, color, size=18):
    return ctk.CTkImage(vector(name, color, size), size=(size, size))


@lru_cache(maxsize=1)
def campus():
    """Layered hills, clock tower, lit dorm windows and a crescent moon."""
    k = 4
    im = Image.new("RGBA", (236 * k, 112 * k))
    d = ImageDraw.Draw(im)

    def p(*coords):
        return tuple(round(z * k) for z in coords)

    def poly(c, *coords):
        d.polygon(p(*coords), fill=c)

    def rect(c, *coords):
        d.rectangle(p(*coords), fill=c)

    def circle(c, x, y, r):
        d.ellipse(p(x - r, y - r, x + r, y + r), fill=c)

    def stroke(c, *coords, w=1):
        d.line(p(*coords), width=int(w * k), fill=c)

    for r in range(83, 0, -1):
        circle((93, 240, 191, round((83 - r) * 0.5)), 159, 67, r)
    for x, y, r in [
        (36, 63, 1),
        (85, 32, 1),
        (105, 18, 0.9),
        (143, 30, 0.8),
        (180, 8, 1.1),
        (193, 41, 0.8),
        (52, 28, 0.7),
        (202, 24, 1),
        (70, 12, 0.7),
        (116, 44, 1),
    ]:
        circle("#9BD7BE", x, y, r)
    for x, y in ((125, 10), (79, 49), (218, 37)):
        poly(
            "#A8EDD4",
            x,
            y - 3,
            x + 0.9,
            y - 1,
            x + 3,
            y,
            x + 1,
            y + 1,
            x,
            y + 3,
            x - 0.8,
            y + 1,
            x - 3,
            y,
            x - 1,
            y - 1,
        )
    circle("#FFE8A6", 159, 21, 11)
    circle("#16473F", 163, 17, 10)
    for x, y, w in ((49, 45, 19), (176, 37, 21), (108, 29, 21), (39, 50, 12), (191, 33, 10)):
        stroke("#498A78", x, y, x + w, y, w=0.7)
    poly(
        "#215A50",
        0,
        103,
        45,
        74,
        65,
        78,
        96,
        57,
        117,
        65,
        143,
        49,
        172,
        64,
        198,
        44,
        236,
        76,
        236,
        110,
        0,
        110,
    )
    poly(
        "#2D7061",
        10,
        105,
        61,
        84,
        95,
        70,
        122,
        82,
        162,
        63,
        172,
        67,
        215,
        55,
        236,
        68,
        236,
        111,
        10,
        111,
    )
    for x, y, n, h in [
        (31, 86, 5, 2),
        (57, 67, 6, 4),
        (99, 76, 6, 3),
        (160, 69, 9, 4),
        (191, 56, 5, 5),
        (215, 82, 3, 2),
    ]:
        w = n * 6 + 3
        rect("#16423E", x, y, x + w, 109)
        poly("#1E514B", x + w, y, x + w + 7, y + 4, x + w + 7, 110, x + w, 110)
        rect("#61AB8E", x - 1, y - 1, x + w, y)
        for i in range(n):
            for j in range(h):
                c = ("#72C6A4", "#143832", "#308775", "#FFDF91", "#FFDF91", "#397266")[
                    (13 * i + j * 7 + i * j + x) % 6
                ]
                rect(c, x + 3 + 6 * i, y + 4 + j * 8, x + 5.7 + 6 * i, y + 8 + j * 8)
    # Brick tower and illuminated dial
    x = 137
    rect("#0F3533", x - 12, 53, x + 12, 106)
    rect("#589880", x - 10, 53, x + 10, 102)
    rect("#1C524A", x - 7, 70, x + 7, 105)
    for i in (-4, 0, 4):
        rect("#EACD8A", x + i - 0.6, 74, x + i + 0.6, 92)
    rect("#80C3A6", x - 13, 51, x + 13, 54)
    poly("#153F38", x - 15, 51, x - 7, 46, x, 33, x + 7, 46, x + 15, 51)
    stroke("#99DAB4", x - 15, 51, x - 7, 46, x, 33, x + 7, 46, x + 15, 51, w=0.9)
    stroke("#8FCBAE", x, 32, x, 26)
    circle("#FFE7A1", x, 26, 1.6)
    circle("#163F3B", x, 62, 7.2)
    circle("#FBE3AC", x, 62, 5.8)
    stroke("#224941", x - 3, 60, x, 62, x + 2, 58)
    for x, y in [
        (33, 96),
        (45, 89),
        (83, 88),
        (94, 94),
        (110, 86),
        (158, 87),
        (169, 92),
        (183, 85),
        (208, 93),
        (220, 85),
    ]:
        for dx, dy, r in [(0, 0, 4), (-2, 4, 5), (3, 6, 5)]:
            circle("#123C39", x + dx, y + dy, r)
        rect("#123C39", x - 1, y, x + 1, 111)
    poly(
        "#123C39",
        0,
        108,
        23,
        101,
        47,
        103,
        72,
        98,
        92,
        101,
        107,
        97,
        135,
        102,
        167,
        98,
        200,
        101,
        236,
        94,
        236,
        112,
        0,
        112,
    )
    alpha = im.getchannel("A")
    fade = Image.new("L", im.size)
    fade.putdata(
        [min(255, round(x / k * 6), round((236 - x / k) * 14)) for x in range(im.width)] * im.height
    )
    from PIL import ImageChops

    im.putalpha(ImageChops.multiply(alpha, fade))
    return im
