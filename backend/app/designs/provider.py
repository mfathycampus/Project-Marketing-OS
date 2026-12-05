from dataclasses import dataclass
from typing import Protocol


@dataclass
class DesignRequest:
    template_key: str
    values: dict[str, str]
    primary_color: str = "#0F766E"
    secondary_color: str = "#F59E0B"
    brand_name: str = ""
    rtl: bool = True
    idempotency_key: str = ""
    logo: str = ""  # path of the brand logo (used by videos)
    logo_light: str = ""  # white logo for dark backgrounds (falls back to `logo`)
    logo_position: str = "top_right"  # top_left | top_right | bottom_left | bottom_right
    video_style: str = "auto"  # brand's ready-made video look (auto = light looks rotated with the design look)
    video_template: str = "classic"  # project-selected composition preset for videos
    video_voice: str = "auto"  # auto = the configured voice-over | off = music and on-screen text only
    website: str = ""  # brand link for the video end card
    offer: str = ""
    image_path: str = ""  # optional media-library image used by social templates
    image_focus: tuple[float, float] | None = None  # normalized x/y focus for smart cropping
    platform: str = ""  # target social platform for responsive layout
    output_size: tuple[int, int] | None = None  # concrete platform canvas size
    with_cta: bool = False  # kept for callers; the CTA button is now drawn in every size (like the HTML renderer)
    look: str = ""  # visual look (pro_templates.LOOKS); "" = the template's classic look


@dataclass
class DesignResult:
    png: bytes
    width: int
    height: int
    external_job_id: str | None = None
    external_url: str | None = None
    qa: dict | None = None  # measured layout checks (HTML renderer only): {"issues": [{code, severity, value?}]}


class DesignProvider(Protocol):
    name: str

    def render(self, req: DesignRequest) -> DesignResult: ...
