"""Muse creator style: the look of the Maeen reels Muse produced by hand.

Dark navy stage, teal/amber accents, dotted grid, soft glows, one big bold
message per scene and a real product screenshot card when media exists.
Structure the scenes feed it (hook in the first two seconds, before/after,
fast demo cuts, one trust point, one closing CTA) comes from the script;
this template owns the composition those scenes are rendered in. Audio,
narration (Muse's voice for Maeen) and captions stay in VideoRenderer.
"""
from __future__ import annotations

import math

from PIL import Image, ImageDraw, ImageEnhance

from app.video.templates.base import TemplateFrame, TemplateInfo, radial_glow

BG = (11, 18, 32)
CARD = (17, 28, 48)
WHITE = (255, 255, 255)
TEAL = (45, 212, 191)
AMBER = (251, 191, 36)
LINE = (51, 65, 85)


class ClaudeCreator:
    key = "claude_creator"
    info = TemplateInfo(
        key, "ستايل Muse (صانع محتوى)",
        "كحلي داكن بفيروزي وكهرماني: هوك كبير في أول ثانيتين، لقطات حقيقية مكبّرة، "
        "قطع سريع، نقطة ثقة واحدة ونهاية واحدة واضحة.")

    def text_box(self, frame: TemplateFrame, margin: int, device_layout: dict | None):
        if device_layout:
            return device_layout["text"]
        if frame.height >= frame.width:
            # Headline sits in the upper-middle like the hand-made reels, clear of
            # the brand mark on top and the caption/button zone at the bottom.
            y = int(frame.height * (.36 if not frame.is_cta else .46))
            return (frame.width // 2, y, frame.width - 2 * margin, int(frame.height * .38))
        return (frame.width // 2, int(frame.height * .48),
                int(frame.width * .78), int(frame.height * .66))

    def scene_look(self, frame: TemplateFrame, base_look: dict) -> dict:
        # Hook scene punches in amber, body scenes emphasise teal, CTA is an
        # amber pill with navy ink — the hand-made reels' colour grammar.
        emph = AMBER if frame.index == 0 and not frame.is_cta else TEAL
        return {**base_look, "name": "energetic", "fg": WHITE, "emph": emph,
                "pill": AMBER, "pill_fg": BG, "shadow": True, "glows": 0,
                "glow_speed": 1.0, "transition": ("punch", .22), "enter": (.38, 36, True),
                "text_k": 1.06, "bar_track": (*LINE, 170), "full_hook": True,
                "phrase_captions": True, "single_end": True, "proof_card": True}

    def background(self, frame: TemplateFrame, source: Image.Image | None = None) -> Image.Image:
        w, h = frame.width, frame.height
        if source is None:
            bg = Image.new("RGBA", (w, h), (*BG, 255))
        else:
            bg = ImageEnhance.Brightness(source.convert("RGB")).enhance(.34).convert("RGBA")
            bg.alpha_composite(Image.new("RGBA", (w, h), (*BG, 150)))
        unit = min(w, h)
        # Soft teal/amber glows, drifting slowly like the originals.
        drift = math.sin(frame.time * .7) * unit * .03
        bg.alpha_composite(radial_glow((w, h), (int(w * .14 + drift), int(h * .14)),
                                       int(unit * .42), TEAL, 42))
        bg.alpha_composite(radial_glow((w, h), (int(w * .92 - drift), int(h * .86)),
                                       int(unit * .52), AMBER, 30))
        d = ImageDraw.Draw(bg, "RGBA")
        # Dotted grid.
        step = max(28, int(unit * .067))
        r = max(1, int(unit * .0022))
        for x in range(step, w, step):
            for y in range(step, h, step):
                d.ellipse((x - r, y - r, x + r, y + r), fill=(148, 163, 184, 26))
        line = max(2, int(unit * .0035))
        if not frame.has_media and not frame.is_cta:
            # Numbered-guide card under the headline: steps with screenshot
            # thumbs and a blurred-name bar, as in the hand-made demo scene.
            if h >= w:
                cx, cy, cw, ch = w // 2, int(h * .74), int(w * .80), int(h * .30)
            else:
                cx, cy, cw, ch = w // 2, int(h * .76), int(w * .62), int(h * .34)
            x0, y0 = cx - cw // 2, cy - ch // 2
            radius = int(unit * .04)
            d.rounded_rectangle((x0 + line * 2, y0 + line * 3, x0 + cw + line * 2, y0 + ch + line * 3),
                                radius=radius, fill=(0, 0, 0, 90))
            d.rounded_rectangle((x0, y0, x0 + cw, y0 + ch), radius=radius,
                                fill=(*CARD, 245), outline=(*LINE, 255), width=line)
            rows = 3
            row_h = ch / (rows + .6)
            active = min(rows - 1, int(frame.progress * rows)) if frame.duration else 0
            for i in range(rows):
                sy = y0 + row_h * (i + .55)
                alpha = 255 if i <= active else 95
                if i == active:
                    d.rounded_rectangle((x0 + line * 3, sy - row_h * .46, x0 + cw - line * 3, sy + row_h * .46),
                                        radius=int(row_h * .18), outline=(*AMBER, 210), width=line)
                # Step number disc on the RTL start side.
                nr = row_h * .30
                nx = x0 + cw - int(cw * .10) if frame.rtl else x0 + int(cw * .10)
                d.ellipse((nx - nr, sy - nr, nx + nr, sy + nr), fill=(*TEAL, alpha))
                if i < active:  # completed proof step
                    d.line((nx - nr*.45, sy, nx - nr*.1, sy + nr*.38), fill=(*BG, 255), width=max(2,line))
                    d.line((nx - nr*.1, sy + nr*.38, nx + nr*.5, sy - nr*.42), fill=(*BG, 255), width=max(2,line))
                # Step line + screenshot thumb with a blurred-name bar.
                tx1 = nx - nr * 1.7 if frame.rtl else nx + nr * 1.7
                tx0 = x0 + int(cw * .34) if frame.rtl else x0 + int(cw * .12)
                d.rounded_rectangle((min(tx0, tx1), sy - row_h * .10, max(tx0, tx1), sy + row_h * .10),
                                    radius=max(1,int(row_h * .07)), fill=(248, 250, 252, alpha))
                sx0 = x0 + int(cw * .07) if frame.rtl else x0 + int(cw * .72)
                sx1 = sx0 + int(cw * .21)
                d.rounded_rectangle((sx0, sy - row_h * .34, sx1, sy + row_h * .34),
                                    radius=int(unit * .016), fill=(30, 41, 59, 255),
                                    outline=(*LINE, 255), width=line)
                d.rounded_rectangle((sx0 + int(cw * .03), sy - row_h * .16, sx1 - int(cw * .03),
                                     sy - row_h * .02), radius=max(1,int(row_h * .05)),
                                    fill=(100, 116, 139, 200))  # blurred name
                d.rounded_rectangle((sx0 + int(cw * .03), sy + row_h * .08, sx0 + int(cw * .13),
                                     sy + row_h * .20), radius=max(1,int(row_h * .04)), fill=(*TEAL, 170))
        if frame.is_cta:
            # Amber underline accent under the closing card, like the originals.
            y = int(h * .80)
            half = int(unit * .17)
            d.rounded_rectangle((w // 2 - half, y, w // 2 + half, y + max(4, line * 2)),
                                radius=line, fill=(*AMBER, 255))
        return bg


TEMPLATE = ClaudeCreator()
