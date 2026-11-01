"""A post's picture must never be the brand logo, a copy of it (even inverted on a dark tile) or an icon."""
from PIL import Image, ImageDraw, ImageOps

from app.designs.assets import looks_like_logo


def _logo(path, dark=False):
    im = Image.new("RGB", (800, 800), (255, 255, 255))
    d = ImageDraw.Draw(im)
    d.ellipse((80, 250, 330, 500), outline=(15, 118, 110), width=40)
    d.rectangle((380, 320, 720, 430), fill=(15, 118, 110))
    if dark:
        im = ImageOps.invert(im)
    im.save(path)
    return str(path)


def _photo(path):
    im = Image.new("RGB", (1200, 900), (90, 140, 200))
    ImageDraw.Draw(im).polygon([(0, 900), (600, 200), (1200, 900)], fill=(240, 200, 120))
    im.save(path)
    return str(path)


def _item(**kw):
    return {"id": "x", "kind": "image", "width": 1200, "height": 900, "description": "", "filename": "a.png", **kw}


def test_named_logo_or_icon_is_excluded():
    assert looks_like_logo(_item(filename="moeen_logo.png"))
    assert looks_like_logo(_item(description="شعار معين"))
    assert looks_like_logo(_item(description="أيقونة التطبيق"))
    assert not looks_like_logo(_item(description="شاشة التطبيق وهو يحوّل الفيديو"))


def test_small_images_are_icons():
    assert looks_like_logo(_item(width=256, height=256))


def test_copy_of_the_logo_is_excluded_even_inverted(tmp_path):
    logo = _logo(tmp_path / "logo.png")
    copy = _logo(tmp_path / "copy.png")
    dark = _logo(tmp_path / "dark.png", dark=True)
    photo = _photo(tmp_path / "photo.png")
    assert looks_like_logo(_item(width=800, height=800), logo, copy)
    assert looks_like_logo(_item(width=800, height=800), logo, dark)
    assert not looks_like_logo(_item(), logo, photo)
