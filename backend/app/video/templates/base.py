"""Shared, small interface for project-selectable video templates.

Templates only own composition and visual layers. Audio, narration, captions, device media, timing and
encoding remain in the existing VideoRenderer.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol

from PIL import Image


@dataclass(frozen=True)
class TemplateInfo:
    key: str
    label: str
    description: str


@dataclass(frozen=True)
class TemplateFrame:
    width: int
    height: int
    index: int
    count: int
    time: float
    duration: float
    primary: tuple[int, int, int]
    secondary: tuple[int, int, int]
    is_cta: bool = False
    has_media: bool = False
    has_footage: bool = False
    rtl: bool = True

    @property
    def progress(self) -> float:
        return max(0.0, min(1.0, self.time / max(0.1, self.duration)))


class VideoTemplate(Protocol):
    key: str
    info: TemplateInfo

    def text_box(self, frame: TemplateFrame, margin: int,
                 device_layout: dict | None) -> tuple[int, int, int, int]:
        """Return (center_x, center_y, maximum_text_width, maximum_text_height)."""
        ...

    def scene_look(self, frame: TemplateFrame, base_look: dict) -> dict:
        """Return a copy of the existing look with readable colors and template motion defaults."""
        ...

    def background(self, frame: TemplateFrame, source: Image.Image | None = None) -> Image.Image:
        """Render one RGBA background frame; source is existing stock footage when available."""
        ...


def mix(a: tuple[int, int, int], b: tuple[int, int, int], amount: float) -> tuple[int, int, int]:
    amount = max(0.0, min(1.0, amount))
    return tuple(round(x + (y - x) * amount) for x, y in zip(a, b))


def contrast_ink(color: tuple[int, int, int]) -> tuple[int, int, int]:
    """Choose black or white CTA text from relative luminance, including custom brand accents."""
    channels = []
    for value in color:
        channel = value / 255
        channels.append(channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4)
    luminance = 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]
    return (26, 31, 40) if luminance > 0.179 else (255, 255, 255)


@lru_cache(maxsize=8)
def radial_glow(size: tuple[int, int], center: tuple[int, int], radius: int,
                color: tuple[int, int, int], alpha: int = 95) -> Image.Image:
    """Cached soft RGBA glow. It is generated at low resolution, then smoothly enlarged."""
    import math

    w, h = size
    cx, cy = center
    r = max(1, radius)
    sample = 128
    small = Image.new("RGBA", (sample, sample), (0, 0, 0, 0))
    px = small.load()
    for y in range(sample):
        for x in range(sample):
            d = math.sqrt(((x - sample / 2) / (sample / 2)) ** 2 + ((y - sample / 2) / (sample / 2)) ** 2)
            if d < 1:
                px[x, y] = (*color, int(alpha * (1 - d) ** 2))
    patch = small.resize((2*r, 2*r), Image.Resampling.BICUBIC)
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    layer.alpha_composite(patch, (cx-r, cy-r))
    return layer
