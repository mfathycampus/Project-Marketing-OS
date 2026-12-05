"""Reference-inspired illustrated story template with restrained, adult art direction."""
from __future__ import annotations

import math

from PIL import Image, ImageDraw, ImageEnhance

from app.video.templates.base import TemplateFrame, TemplateInfo, contrast_ink, radial_glow


class IllustratedStory:
    key = "illustrated_story"
    info = TemplateInfo(key, "قصة مصوّرة", "مشاهد رمزية مرسومة، بتباين دافئ بين الكحلي والعاجي ولمسات برتقالية.")

    def text_box(self, frame: TemplateFrame, margin: int, device_layout: dict | None):
        if device_layout:
            return device_layout["text"]
        if frame.height >= frame.width:
            center_y = int(frame.height * (0.245 if not frame.is_cta else 0.35))
            max_h = int(frame.height * (0.30 if not frame.is_cta else 0.30))
            return (frame.width // 2, center_y, frame.width - 2 * margin, max_h)
        return (int(frame.width * 0.53), int(frame.height * 0.37), int(frame.width * 0.50), int(frame.height * 0.52))

    def scene_look(self, frame: TemplateFrame, base_look: dict) -> dict:
        dark = frame.index % 2 == 0
        fg = (250, 247, 239) if dark else (34, 39, 50)
        accent = (233, 129, 66) if dark else (177, 83, 47)
        out = {**base_look, "name": "calm", "fg": fg, "emph": accent, "pill": accent,
               "pill_fg": contrast_ink(accent), "shadow": dark, "glows": 0,
               "glow_speed": 0.45, "transition": ("fade", 0.48),
               "enter": (0.72, 34, False), "text_k": 0.96,
               "bar_track": (255, 255, 255, 55) if dark else (34, 39, 50, 35)}
        if frame.has_footage:
            out.update(fg=(255, 255, 255), shadow=True, bar_track=(255, 255, 255, 65))
        return out

    def background(self, frame: TemplateFrame, source: Image.Image | None = None) -> Image.Image:
        w, h = frame.width, frame.height
        dark = frame.index % 2 == 0
        navy, cream = (26, 29, 43), (244, 238, 229)
        orange = (233, 129, 66) if dark else (177, 83, 47)
        if source is None:
            base = navy if dark else cream
            bg = Image.new("RGBA", (w, h), (*base, 255))
        else:
            bg = ImageEnhance.Brightness(source.convert("RGB")).enhance(0.42 if dark else 0.58).convert("RGBA")
            bg.alpha_composite(Image.new("RGBA", (w, h), (*navy, 105) if dark else (*cream, 80)))
        portal_x, portal_y = int(w * (.69 if h >= w else .16)), int(h * .755)
        bg.alpha_composite(radial_glow((w, h), (portal_x, portal_y-int(h*.09)), int(min(w,h)*.30), orange, 72 if dark else 34))
        d = ImageDraw.Draw(bg, "RGBA")
        # Clean architectural arch, restrained horizon, and a small constellation on dark scenes.
        aw, ah = int(w*.24), int(h*.25)
        x0, x1 = portal_x-aw//2, portal_x+aw//2
        y0, y1 = portal_y-ah, portal_y
        stroke = max(3, int(w*.006))
        d.arc((x0, y0, x1, y0+aw), 180, 360, fill=(*orange, 230), width=stroke)
        d.line((x0, y0+aw//2, x0, y1), fill=(*orange, 210), width=stroke)
        d.line((x1, y0+aw//2, x1, y1), fill=(*orange, 210), width=stroke)
        ground_y = int(h*.84)
        horizon = (238,229,215,82) if dark else (39,44,54,72)
        for x in range(int(w*.07), int(w*.93), max(20,int(w*.035))):
            d.line((x,ground_y,min(x+int(w*.014),int(w*.93)),ground_y), fill=horizon,width=2)
        if dark:
            for j in range(13):
                x, y = (j*137+53)%w, int(h*(.48+.18*((j*17)%11)/11))
                r=max(1,int(w*.0025))
                d.ellipse((x-r,y-r,x+r,y+r),fill=(245,223,190,95 if j%3==0 else 45))
        # A consistent, filled traveler silhouette with a gentle step cycle, staged below the text.
        unit=min(w,h); fx=int(w*(.29 if h >= w and frame.index%3 else .35 if h >= w else .84)); fy=ground_y-int(unit*.015)
        head=max(8,int(unit*.020)); stroke=max(3,int(unit*.006))
        figure=(238,135,72,245) if dark else (180,80,45,235)
        sway=math.sin((frame.time+frame.index*.3)*2.2)*unit*.012
        head_y=fy-int(unit*.17)
        d.ellipse((fx-head,head_y-head,fx+head,head_y+head),fill=figure)
        shoulder_y, hip_y = fy-int(unit*.13), fy-int(unit*.065)
        body_w=max(8,int(unit*.035)); body_x=fx+int(sway)
        d.rounded_rectangle((body_x-body_w,shoulder_y,body_x+body_w,hip_y),radius=body_w//2,fill=figure)
        arm=int(unit*.055)
        if frame.is_cta:
            d.line((body_x,shoulder_y+int(unit*.02),fx-arm,shoulder_y-arm//2),fill=figure,width=stroke*2)
            d.line((body_x,shoulder_y+int(unit*.02),fx+arm,shoulder_y-arm),fill=figure,width=stroke*2)
        else:
            d.line((body_x,shoulder_y+int(unit*.02),fx-arm,shoulder_y+int(unit*.05)),fill=figure,width=stroke*2)
            d.line((body_x,shoulder_y+int(unit*.02),fx+arm,shoulder_y+int(unit*.045)),fill=figure,width=stroke*2)
        leg=int(unit*.065); step=int(math.sin(frame.time*3+frame.index)*unit*.014)
        d.line((body_x,hip_y,fx-leg+step,fy),fill=figure,width=stroke*2)
        d.line((body_x,hip_y,fx+leg-step,fy),fill=figure,width=stroke*2)
        return bg


TEMPLATE = IllustratedStory()
