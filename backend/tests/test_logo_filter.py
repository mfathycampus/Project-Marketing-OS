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


def _mark(path, color):
    im = Image.new("RGBA", (600, 240), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse((20, 60, 140, 180), outline=color, width=18)
    d.rounded_rectangle((170, 95, 580, 145), radius=24, fill=color)
    im.save(path)
    return str(path)


def test_white_logo_is_found_and_used_on_dark_backgrounds(tmp_path):
    from app.designs.assets import find_light_logo, is_light_logo
    from app.designs.pillow_renderer import PillowRenderer
    from app.designs.provider import DesignRequest

    logo = _mark(tmp_path / "logo.png", (15, 118, 110, 255))
    white = _mark(tmp_path / "white.png", (255, 255, 255, 255))
    photo = _photo(tmp_path / "photo.png")
    assert is_light_logo(white) and not is_light_logo(logo)
    items = [{"id": "p", "kind": "image", "filename": "a.png"}, {"id": "w", "kind": "image", "filename": "b.png"}]
    paths = {"p": photo, "w": white}
    assert find_light_logo(items, logo, paths.get) == "w"  # found by its shape, no name needed

    req = DesignRequest(template_key="steps_square", values={"headline": "عنوان", "step_1": "أ", "step_2": "ب",
                        "step_3": "ج", "cta": "جرّب"}, primary_color="#0F766E", brand_name="x",
                        logo=logo, logo_light=white, output_size=(1080, 1080))
    png = PillowRenderer().render_platform(req).png
    import io
    corner = Image.open(io.BytesIO(png)).convert("L").crop((880, 30, 1050, 140))
    assert max(corner.tobytes()) > 240  # the white mark is visible on the dark green background


def test_video_text_lines_reveal_in_order():
    from app.video.renderer import reveal_lines

    layer = Image.new("RGBA", (800, 300), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.rectangle((100, 40, 700, 100), fill=(255, 255, 255, 255))
    d.rectangle((100, 180, 700, 240), fill=(255, 255, 255, 255))
    cache: dict = {}
    early = reveal_lines(layer, 0.1, True, cache).getchannel("A")
    assert max(early.crop((0, 170, 800, 260)).tobytes()) == 0  # second line not started yet
    assert max(early.crop((600, 0, 800, 120)).tobytes()) > 0  # first line enters from the right (Arabic)
    assert reveal_lines(layer, 5.0, True, cache) is layer  # finished: the original layer
