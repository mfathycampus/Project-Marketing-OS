"""Product-first composition for campaigns with or without app/media-library screenshots."""
from __future__ import annotations

import math

from PIL import Image, ImageDraw, ImageEnhance

from app.video.templates.base import TemplateFrame, TemplateInfo, contrast_ink, radial_glow


class ProductShowcase:
    key = "product_showcase"
    info = TemplateInfo(key, "عرض المنتج", "تكوين يبرز المنتج أو لقطات التطبيق، مع مساحة واضحة للفائدة والدعوة للإجراء.")

    def text_box(self, frame: TemplateFrame, margin: int, device_layout: dict | None):
        if device_layout:
            return device_layout["text"]
        if frame.height >= frame.width:
            return (frame.width//2, int(frame.height*(.34 if not frame.is_cta else .42)),
                    frame.width-2*margin, int(frame.height*(.34 if not frame.is_cta else .34)))
        return (int(frame.width*(.70 if frame.rtl else .30)), int(frame.height*.48),
                int(frame.width*.42), int(frame.height*.70))

    def scene_look(self, frame: TemplateFrame, base_look: dict) -> dict:
        return {**base_look, "name": "modern", "fg": (250,251,255), "emph": frame.secondary,
                "pill": frame.secondary, "pill_fg": contrast_ink(frame.secondary), "shadow": True, "glows": 0,
                "glow_speed": .75, "transition": ("fade", .38), "enter": (.48,42,False),
                "text_k": .98, "bar_track": (255,255,255,60)}

    def background(self, frame: TemplateFrame, source: Image.Image | None = None) -> Image.Image:
        w,h=frame.width,frame.height
        p,s=frame.primary,frame.secondary
        if source is None:
            bg=Image.new("RGBA",(w,h),(15,22,39,255))
        else:
            bg=ImageEnhance.Brightness(source.convert("RGB")).enhance(.42).convert("RGBA")
            bg.alpha_composite(Image.new("RGBA",(w,h),(12,20,36,112)))
        glow_center=(w//2,int(h*(.75 if h>w else .67)))
        bg.alpha_composite(radial_glow((w,h),glow_center,int(min(w,h)*.49),s,76))
        d=ImageDraw.Draw(bg,"RGBA"); unit=min(w,h); line=max(2,int(unit*.004))
        d.arc((-int(w*.25),-int(h*.08),int(w*.55),int(h*.58)),5,115,fill=(*p,78),width=line)
        d.arc((int(w*.54),int(h*.48),int(w*1.26),int(h*1.14)),195,305,fill=(*s,82),width=line)
        d.rounded_rectangle((int(w*.055),int(h*.10),int(w*.071),int(h*.28)),radius=line,fill=(*s,230))
        if not frame.has_media:
            # Deliberate UI hero card instead of an empty product placeholder.
            if h >= w:
                cx,cy,cw,ch=w//2,int(h*.75),int(w*.70),int(h*.245)
            else:
                cx,cy,cw,ch=int(w*(.30 if frame.rtl else .70)),h//2,int(w*.42),int(h*.63)
            x0,y0=cx-cw//2,cy-ch//2; radius=int(min(w,h)*.035)
            d.rounded_rectangle((x0+line*2,y0+line*3,x0+cw+line*2,y0+ch+line*3),radius=radius,fill=(0,0,0,75))
            d.rounded_rectangle((x0,y0,x0+cw,y0+ch),radius=radius,fill=(31,43,65,242),outline=(255,255,255,55),width=line)
            # Micro-layout: top navigation, feature rail, and animated metric chart.
            d.rounded_rectangle((x0+int(cw*.08),y0+int(ch*.12),x0+int(cw*.92),y0+int(ch*.17)),radius=7,fill=(255,255,255,74))
            d.rounded_rectangle((x0+int(cw*.08),y0+int(ch*.29),x0+int(cw*.42),y0+int(ch*.37)),radius=9,fill=(*s,225))
            d.rounded_rectangle((x0+int(cw*.08),y0+int(ch*.47),x0+int(cw*.49),y0+int(ch*.51)),radius=6,fill=(255,255,255,112))
            d.rounded_rectangle((x0+int(cw*.08),y0+int(ch*.59),x0+int(cw*.65),y0+int(ch*.63)),radius=6,fill=(255,255,255,67))
            chart=(x0+int(cw*.68),y0+int(ch*.35),x0+int(cw*.90),y0+int(ch*.82))
            vals=(.70,.48,.64,.37,.55,.27); pts=[]
            for i,val in enumerate(vals):
                xx=chart[0]+(chart[2]-chart[0])*i/(len(vals)-1)
                yy=chart[3]-(chart[3]-chart[1])*val+math.sin(frame.time*1.4+i*.5)*3
                pts.append((int(xx),int(yy)))
            d.line(pts,fill=(*s,245),width=max(3,line*2),joint="curve")
            for x,y in pts[::2]:
                rr=max(4,line*2); d.ellipse((x-rr,y-rr,x+rr,y+rr),fill=(*s,245))
        else:
            cx,cy=w//2,int(h*(.72 if h>w else .55)); rr=int(min(w,h)*.26)
            d.ellipse((cx-rr,cy-rr,cx+rr,cy+rr),outline=(*s,52),width=line)
        return bg


TEMPLATE=ProductShowcase()
