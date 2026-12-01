"""Draws the app icon in code, so there are no image assets to ship."""
from PIL import Image, ImageDraw, ImageFilter


def make_icon(size: int = 256, color=(255, 42, 42)) -> Image.Image:
    s = size * 4                                     # supersample, then shrink
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((0, 0, s, s), fill=(14, 16, 20, 255))
    glow = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    g = ImageDraw.Draw(glow)
    g.ellipse((s * .16, s * .16, s * .84, s * .84), outline=color + (255,), width=int(s * .07))
    g.ellipse((s * .36, s * .36, s * .64, s * .64), fill=color + (255,))
    img.alpha_composite(glow.filter(ImageFilter.GaussianBlur(s * .04)))
    img.alpha_composite(glow)
    d = ImageDraw.Draw(img)
    d.ellipse((s * .44, s * .44, s * .56, s * .56), fill=(255, 220, 210, 255))
    return img.resize((size, size), Image.LANCZOS)


def save_ico(path) -> None:
    make_icon(256).save(path, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
