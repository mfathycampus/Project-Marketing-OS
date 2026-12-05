"""Premium editorial composition: typographic hierarchy, quiet geometry and controlled accent motion."""
from __future__ import annotations

import math

from PIL import Image, ImageDraw, ImageEnhance

from app.video.templates.base import TemplateFrame, TemplateInfo, contrast_ink


class EditorialPremium:
    key="editorial_premium"
    info=TemplateInfo(key,"تحريري فاخر","تصميم طباعي راقٍ بعناوين عربية بارزة، ومساحات هادئة، وخطوط هندسية دقيقة.")

    def text_box(self,frame:TemplateFrame,margin:int,device_layout:dict|None):
        if device_layout:
            return device_layout["text"]
        if frame.height>=frame.width:
            y=int(frame.height*(.46 if not frame.is_cta else .52))
            return (frame.width//2,y,int(frame.width*.84),int(frame.height*(.46 if not frame.is_cta else .42)))
        return (frame.width//2,int(frame.height*.48),int(frame.width*.68),int(frame.height*.64))

    def scene_look(self,frame:TemplateFrame,base_look:dict)->dict:
        dark=frame.index==frame.count-1 and frame.is_cta
        fg=(248,246,240) if dark else (34,39,48)
        accent=frame.secondary if dark else frame.primary
        return {**base_look,"name":"calm","fg":fg,"emph":accent,"pill":accent,"pill_fg":contrast_ink(accent),
                "shadow":dark,"glows":0,"glow_speed":.35,"transition":("fade",.52),"enter":(.62,28,False),
                "text_k":1.0,"bar_track":(255,255,255,52) if dark else (34,39,48,36)}

    def background(self,frame:TemplateFrame,source:Image.Image|None=None)->Image.Image:
        w,h=frame.width,frame.height
        dark=frame.index==frame.count-1 and frame.is_cta
        if source is not None:
            bg=ImageEnhance.Brightness(source.convert("RGB")).enhance(.38 if dark else .87).convert("RGBA")
            bg.alpha_composite(Image.new("RGBA",(w,h),(20,25,36,118) if dark else (247,244,237,35)))
        else:
            bg=Image.new("RGBA",(w,h),(24,29,42,255) if dark else (246,244,238,255))
        d=ImageDraw.Draw(bg,"RGBA"); unit=min(w,h); line=max(2,int(unit*.003)); pad=int(unit*.075)
        top,bottom=int(h*.14),int(h*.84)
        quiet=(255,255,255,48) if dark else (30,39,48,38)
        accent=frame.secondary if dark else frame.primary
        # Open editorial frame, leaving platform controls and subtitle zones clear.
        # Skip the rules on a media scene: the phone/browser layout owns the text position there (it can
        # sit right where a fixed rule would be), so a line drawn through the headline reads as a strikethrough.
        if not frame.has_media:
            d.line((pad,top,w-pad,top),fill=quiet,width=line)
            d.line((pad,bottom,w-pad,bottom),fill=quiet,width=line)
        folio=f"{frame.index+1:02d} / {max(1,frame.count):02d}"
        try:
            from app.designs.pillow_renderer import _font
            font=_font(max(18,int(unit*.025)),bold=True); bbox=d.textbbox((0,0),folio,font=font)
            fx=pad if frame.rtl else w-pad-(bbox[2]-bbox[0])
            d.text((fx,int(top*.47)),folio,font=font,fill=(*accent,210))
        except Exception:
            pass
        # A thin animated page marker and an oversized, low-opacity seal build hierarchy, not clutter.
        y=bottom+int(unit*.028); x0,x1=pad,w-pad; bar=max(3,line)
        d.rounded_rectangle((x0,y,x1,y+bar),radius=bar//2,fill=quiet)
        active=max(bar,int((x1-x0)*max(.06,frame.progress)))
        if frame.rtl: d.rounded_rectangle((x1-active,y,x1,y+bar),radius=bar//2,fill=(*accent,235))
        else: d.rounded_rectangle((x0,y,x0+active,y+bar),radius=bar//2,fill=(*accent,235))
        cx=int(w*(.15 if frame.rtl else .85)); cy=int(h*(.69 if h>w else .72))
        r=int(unit*(.12+.006*math.sin(frame.time*1.2)))
        d.ellipse((cx-r,cy-r,cx+r,cy+r),outline=(*accent,74),width=line)
        d.arc((cx-r//2,cy-r//2,cx+r//2,cy+r//2),25,310,fill=(*accent,118),width=line)
        d.line((cx-r,cy,cx+r,cy),fill=quiet,width=max(1,line//2))
        return bg


TEMPLATE=EditorialPremium()
