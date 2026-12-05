"""Draws the app icon. Run directly to (re)generate assets/icon.ico for the exe."""
import pathlib

from PIL import Image, ImageDraw

STATUS = {"ok": (63, 191, 111), "bad": (229, 72, 77), "wait": (242, 163, 58)}


def draw_icon(size=64, status=None):
    s = size / 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # camera body
    d.rounded_rectangle([4 * s, 16 * s, 48 * s, 52 * s], radius=7 * s, fill=(36, 40, 47), outline=(242, 163, 58),
                        width=max(1, round(3 * s)))
    # lens
    d.ellipse([14 * s, 22 * s, 38 * s, 46 * s], fill=(14, 16, 19), outline=(231, 233, 236), width=max(1, round(2 * s)))
    d.ellipse([21 * s, 29 * s, 31 * s, 39 * s], fill=(76, 141, 255))
    # viewfinder / handle
    d.polygon([(48 * s, 26 * s), (60 * s, 20 * s), (60 * s, 48 * s), (48 * s, 42 * s)], fill=(242, 163, 58))
    if status:
        r = 11 * s
        d.ellipse([size - 2 * r - 1, 1, size - 1, 2 * r + 1], fill=STATUS[status], outline=(14, 16, 19),
                  width=max(1, round(2 * s)))
    return img


if __name__ == "__main__":
    out = pathlib.Path(__file__).resolve().parent / "assets" / "icon.ico"
    out.parent.mkdir(exist_ok=True)
    draw_icon(256).save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("wrote", out)
    # home-screen icons for tablets/phones (solid background, as iOS/Android expect)
    static = out.parent.parent / "static"
    for size in (192, 512):
        bg = Image.new("RGBA", (size, size), (14, 16, 19, 255))
        pad = size // 8
        bg.alpha_composite(draw_icon(size - 2 * pad), (pad, pad))
        bg.convert("RGB").save(static / f"icon-{size}.png")
        print("wrote", static / f"icon-{size}.png")
