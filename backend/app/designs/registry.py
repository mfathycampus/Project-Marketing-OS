"""Internal design schema + template registry. Providers translate this to their own fields."""
from dataclasses import dataclass


@dataclass(frozen=True)
class FieldSpec:
    name: str  # internal key (lowercase)
    required: bool = True
    max_len: int = 200
    kind: str = "text"  # text | image


@dataclass(frozen=True)
class TemplateSpec:
    key: str
    width: int
    height: int
    fields: tuple[FieldSpec, ...]
    canva_template_env: str = ""  # filled via DesignTemplate mapping in DB later


REGISTRY: dict[str, TemplateSpec] = {
    "offer_square": TemplateSpec("offer_square", 1080, 1080, (
        FieldSpec("image_media_id", required=False, max_len=40), FieldSpec("eyebrow", required=False, max_len=32), FieldSpec("headline", max_len=60), FieldSpec("price", required=False, max_len=30),
        FieldSpec("description", required=False, max_len=140), FieldSpec("label", required=False, max_len=34), FieldSpec("cta", max_len=40), FieldSpec("footer", required=False, max_len=60),
    )),
    "quote_square": TemplateSpec("quote_square", 1080, 1080, (
        FieldSpec("image_media_id", required=False, max_len=40), FieldSpec("eyebrow", required=False, max_len=32), FieldSpec("headline", max_len=60), FieldSpec("description", required=False, max_len=140),
        FieldSpec("label", required=False, max_len=34), FieldSpec("cta", required=False, max_len=40), FieldSpec("footer", required=False, max_len=60),
    )),
    "announcement_story": TemplateSpec("announcement_story", 1080, 1920, (
        FieldSpec("image_media_id", required=False, max_len=40), FieldSpec("eyebrow", required=False, max_len=32), FieldSpec("headline", max_len=60), FieldSpec("description", required=False, max_len=140),
        FieldSpec("label", required=False, max_len=34), FieldSpec("cta", max_len=40), FieldSpec("footer", required=False, max_len=60),
    )),
    "problem_solution_square": TemplateSpec("problem_solution_square", 1080, 1080, (
        FieldSpec("image_media_id", required=False, max_len=40), FieldSpec("eyebrow", required=False, max_len=32), FieldSpec("headline", max_len=60), FieldSpec("before", max_len=70), FieldSpec("after", max_len=70),
        FieldSpec("description", required=False, max_len=120), FieldSpec("cta", max_len=40), FieldSpec("footer", required=False, max_len=60),
    )),
    "steps_square": TemplateSpec("steps_square", 1080, 1080, (
        FieldSpec("image_media_id", required=False, max_len=40), FieldSpec("eyebrow", required=False, max_len=32), FieldSpec("headline", max_len=60), FieldSpec("step_1", max_len=50), FieldSpec("step_2", max_len=50), FieldSpec("step_3", max_len=50),
        FieldSpec("cta", max_len=40), FieldSpec("footer", required=False, max_len=60),
    )),
}


class DesignSpecError(ValueError):
    pass


DEFAULT_TEMPLATE = "offer_square"  # what a post saved without a (known) template has always been drawn with


def legacy_template(template_key: str | None, headline: str, cta: str, fields: dict | None) -> tuple[str, str]:
    """(template that can draw this post, why it differs from the saved one or ""): posts saved by older versions
    keep opening and re-rendering. No template key -> the default layout; a structured layout (problem/solution,
    steps) whose own fields were never filled -> the default layout with the same headline and description,
    rather than an error that leaves the post without a design."""
    key = (template_key or "").strip()
    if key not in REGISTRY:
        return DEFAULT_TEMPLATE, ("no_template" if not key else "unknown_template")
    try:
        build_values(key, headline, cta, fields or {})
        return key, ""
    except DesignSpecError:
        if key == DEFAULT_TEMPLATE or not headline.strip():
            return key, ""  # the post itself is incomplete (no headline / cta): the caller reports that
        try:
            build_values(DEFAULT_TEMPLATE, headline, cta, fields or {})
        except DesignSpecError:
            return key, ""
        return DEFAULT_TEMPLATE, "missing_fields"


def build_values(template_key: str, headline: str, cta: str, fields: dict[str, str]) -> dict[str, str]:
    """Normalise Claude's design.fields (any key case) + item headline/cta into validated values."""
    spec = REGISTRY.get(template_key)
    if spec is None:
        raise DesignSpecError(f"unknown template {template_key}")
    raw = {k.lower(): str(v) for k, v in fields.items()}
    raw.setdefault("headline", headline)
    raw.setdefault("cta", cta)
    values: dict[str, str] = {}
    for f in spec.fields:
        v = raw.get(f.name, "").strip()
        if not v:
            if f.required:
                raise DesignSpecError(f"missing required field {f.name}")
            continue
        values[f.name] = v[: f.max_len]  # trim rather than fail; design must fit
    return values
