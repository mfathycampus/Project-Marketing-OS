"""AIOrchestrator: the single entry point for all LLM-powered operations."""
import json
import re
import uuid
from datetime import date, timedelta
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.ai.context import build_campaign_context
from app.ai.provider import LLMProvider, LLMRequest, LLMResult
from app.ai.schemas import (CAPTION_LIMITS, VIDEO_SCENE_MAX, VIDEO_SCENES_MAX, AdaptOut, CampaignOut,
                            CampaignRequest, CommentRepliesOut)
from app.media.library import describe_for_ai, get_library
from app.models import AIRun, Campaign, ContentItem, ContentVariant, Project

PROMPTS = Path(__file__).parent / "prompts"
ALLOWED_TEMPLATES = ("offer_square", "quote_square", "announcement_story", "problem_solution_square", "steps_square")
MAX_ATTEMPTS = 2  # one repair retry


def _fit_copy(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    clipped = text[: limit + 1].rsplit(" ", 1)[0].rstrip("،,:؛.!؟")
    return (clipped or text[:limit]).rstrip() + "…"


_TASHKEEL = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")  # diacritics + tatweel
_LETTERS = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي"})


def clean_hashtags(tags) -> list[str]:
    """'#tag' with no spaces or punctuation inside, unique, at most five (more reads as spam)."""
    out: list[str] = []
    for t in tags or []:
        if not isinstance(t, str):
            continue
        word = re.sub(r"[^\w]", "", str(t).strip().replace(" ", "_").lstrip("#"), flags=re.UNICODE).strip("_")
        tag = f"#{word}" if word else ""
        if tag and len(tag) <= 40 and tag.lower() not in (x.lower() for x in out):
            out.append(tag)
    return out[:5]


def normalize_ar(text: str) -> str:
    """Fold the spellings of one Arabic word together (diacritics, tatweel, alef/ya/ta-marbuta forms, case)."""
    return " ".join(_TASHKEEL.sub("", text or "").translate(_LETTERS).lower().split())


def find_forbidden(text: str, forbidden: list[str]) -> str | None:
    """The first forbidden word found in `text`, matched on normalized Arabic (so مجّاناً catches مجانا)."""
    norm = normalize_ar(text)
    return next((w for w in forbidden if (n := normalize_ar(w)) and n in norm), None)


def _sentences(text: str) -> list[str]:
    return [x.strip(" ،,:؛") for x in re.split(r"[.!؟!\n]+", text or "") if x.strip()]


def _safe(text: str) -> str:
    """Text from strangers cannot close our tags."""
    return (text or "").replace("<", "‹").replace(">", "›")


class AIGenerationError(RuntimeError):
    pass


def _load_prompt(name: str) -> tuple[str, str]:
    return (PROMPTS / f"{name}.md").read_text(encoding="utf-8"), name


class AIOrchestrator:
    def __init__(self, session: Session, provider: LLMProvider):
        self.session = session
        self.provider = provider

    def generate_campaign(self, project_id: uuid.UUID, req: CampaignRequest, before_commit=None,
                          prompt: str = "campaign.v10") -> Campaign:
        """`before_commit(campaign)` runs inside the same transaction that saves the campaign, so a caller
        (the campaign worker) can record the result atomically: a crash can never leave a saved campaign
        whose job still looks unfinished and gets generated again."""
        project = self.session.get(Project, project_id)
        if project is None:
            raise LookupError("project not found")

        instructions, prompt_version = _load_prompt(prompt)  # another version only from the eval harness
        ctx = build_campaign_context(self.session, project, req.brief)
        forbidden = [r.text.lower() for r in project.rules if r.kind == "forbidden_word"]
        user_message = (
            f"{ctx.volatile}\n\n<request>\n"
            f"objective: {req.objective}\nduration_days: {req.duration_days}\n"
            f"post_count: {req.post_count}\nvideo_count: {min(req.video_count, req.post_count)}\n"
            f"platforms: {', '.join(req.platforms)}\n"
            f"tone: {req.tone or 'per brand'}\nbrief: {req.brief}\n"
            f"allowed_template_keys: {', '.join(ALLOWED_TEMPLATES)}\n</request>"
        )
        from app.content.variety import FORMAT_TEXT, media_usage, novelty_issues, pick_formats, recent_phrases

        from app.insights.experiments import assign, prompt_line

        seed = uuid.uuid4().hex
        formats = pick_formats(self.session, project_id, req.post_count, seed=seed)
        tests = assign(self.session, project_id, req.post_count, seed=seed)  # A/B: hook and CTA style per post
        from app.content import voice

        charter = voice.get(project)  # the owner's fixed voice: one conviction per post, in turn
        convictions = (voice.assign_convictions(charter, req.post_count, voice.next_conviction(self.session, project_id))
                       if charter else [])
        from app.content import topics as feature_topics

        features = feature_topics.get(project)  # the product's features: one per post, the least shown first
        assigned = feature_topics.assign(features, req.post_count, *feature_topics.recent_usage(self.session, project_id))
        user_message += ("\n\n<item_formats>\n" + "\n".join(
            f"item {i + 1}: {FORMAT_TEXT[f]} | {prompt_line(tests[i], voice=bool(charter))}"
            + (f" | conviction: {convictions[i]}" if convictions else "")
            + (f" | {feature_topics.item_line(assigned[i])}" if assigned else "")
            for i, f in enumerate(formats)) + "\n</item_formats>")
        library = get_library().list(project_id=str(project_id), status="active")  # hold is never offered
        if features:
            user_message += "\n\n" + feature_topics.prompt_block(features, {m["id"] for m in library})
        standing = voice.standing(project)  # the brand's fixed closing line is the post's one call to action
        if standing:
            user_message += "\n\n" + voice.standing_prompt(standing)
        said = recent_phrases(self.session, project_id)
        if said:
            user_message += "\n\n<recent_video_lines>\n" + "\n".join(f"- {x}" for x in said) + "\n</recent_video_lines>"
        if library:
            usage = media_usage(self.session, project_id)
            user_message += f"\n\n<media_library>\n{describe_for_ai(library, usage=usage)}\n</media_library>"
        known_media = {m["id"] for m in library}
        media_kinds = {m["id"]: m["kind"] for m in library}
        llm_req = LLMRequest(
            instructions=instructions,
            stable_context=ctx.stable,
            user_message=user_message,
            output_model=CampaignOut,
        )
        images = {m["id"] for m in library if m["kind"] == "image"}
        valid_first: list[CampaignOut] = []

        def validate(data: dict) -> CampaignOut:
            out = self._validate(data, req, forbidden, images)
            # a campaign that repeats itself (or the last weeks) goes back once to be rewritten. The first valid
            # answer is kept as the fallback, so a campaign is never lost over repetition alone.
            if not valid_first:
                issues = novelty_issues(out.content_items, self.session, project_id)
                picked = [it.design.fields.image_media_id for it in out.content_items if it.design.fields.image_media_id]
                if len(picked) != len(set(picked)):
                    issues.append("the same image_media_id is used by two items: give each item a different picture")
                if charter:
                    issues += voice.issues(out.content_items, charter)
                if issues:
                    valid_first.append(out)
                    raise ValueError("too repetitive; rewrite these parts with new ideas and new wording: "
                                     + "; ".join(issues[:8]))
            return out

        parsed, run = self._run(project_id, "generate_campaign", prompt_version, llm_req,
                                req.model_dump(mode="json"), validate, fallback=valid_first)
        run_ok = run
        start = req.start_date or date.today()
        campaign = Campaign(
            project_id=project_id,
            name=parsed.name,
            objective=parsed.objective,
            brief=req.brief,
            strategy=parsed.strategy,
            duration_days=req.duration_days,
            start_date=start,
        )
        self.session.flush()
        campaign.ai_run_id = run_ok.id
        used_images = {it.design.fields.image_media_id for it in parsed.content_items if it.design.fields.image_media_id}
        for n, item in enumerate(parsed.content_items):
            design = {**item.design.model_dump(),
                      "video_media": [m if m in known_media else "" for m in item.design.video_media],
                      "story_format": formats[n % len(formats)], **tests[n % len(tests)],
                      **({"conviction": convictions[n]} if convictions else {}),
                      "hashtags": clean_hashtags(item.hashtags)}
            if assigned:
                topic = assigned[n % len(assigned)]
                kinds = {k: v for k, v in media_kinds.items() if k not in used_images or item.media_type == "video"}
                design = {**feature_topics.apply_media(design, topic, item.media_type, kinds), "feature": topic.title}
                used_images.add((design.get("fields") or {}).get("image_media_id") or "")
            campaign.items.append(
                ContentItem(
                    project_id=project_id,
                    type=item.type,
                    platform=item.platform,
                    day_offset=item.day_offset,
                    planned_date=start + timedelta(days=item.day_offset),
                    headline=item.headline,
                    caption=item.caption,
                    cta=(standing.standing_cta_short.strip() if standing and standing.standing_cta_short.strip()
                         else item.cta),
                    design=design,
                    media_type=item.media_type,
                )
            )
        self.session.add(campaign)
        if before_commit is not None:
            self.session.flush()
            before_commit(campaign)
        self.session.commit()
        return campaign

    def _run(self, project_id: uuid.UUID, operation: str, prompt_version: str, llm_req: LLMRequest,
             request_dump: dict, validate, fallback: list | None = None):
        """Call the model with one repair retry, validate, and audit the run in `ai_runs`. `fallback`: a valid
        result the validator set aside while asking for a better one; used when the retry does not give one."""
        from app.ai.costs import BudgetExceeded, check_budget

        try:
            check_budget(self.session, project_id)
        except BudgetExceeded as exc:
            raise AIGenerationError(str(exc)) from exc
        run = AIRun(
            project_id=project_id, operation=operation, prompt_version=prompt_version,
            model=getattr(self.provider, "model", "unknown"), status="error", attempts=1,
            input_tokens=0, output_tokens=0, cache_read_tokens=0, cache_write_tokens=0, latency_ms=0,
            request=request_dump,
        )
        self.session.add(run)
        result: LLMResult | None = None
        parsed = None
        error: str | None = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            run.attempts = attempt
            try:
                result = self.provider.generate_structured(llm_req)
                run.raw_output = result.data
                self._add_usage(run, result)
                parsed = validate(result.data)
                break
            except (ValidationError, ValueError) as exc:
                error = str(exc)
                if result is not None:  # ask the model to repair its own output
                    llm_req.history = [
                        {"role": "assistant", "content": json.dumps(result.data, ensure_ascii=False)},
                        {"role": "user", "content": f"The output was invalid: {error}\nFix it."},
                    ]
            except Exception as exc:  # provider/network failure
                error = str(exc)
                break
        if parsed is None and fallback:
            parsed = fallback[0]
            run.error = f"kept the first answer; the rewrite failed: {error}"[:2000]
        if parsed is None:
            run.status = "invalid_output" if result is not None else "error"
            run.error = error
            self.session.commit()
            raise AIGenerationError(error or "generation failed")
        run.status = "ok"
        run.model = result.model if result else run.model
        self.session.flush()
        return parsed, run

    def adapt_content(self, item_id: uuid.UUID, platforms: list[str]) -> list[ContentVariant]:
        """Rewrite an item's caption for other platforms (same message, platform-appropriate form)."""
        item = self.session.get(ContentItem, item_id)
        if item is None:
            raise LookupError("content item not found")
        project = self.session.get(Project, item.project_id)
        existing = {v.platform for v in item.variants} | {item.platform}
        targets = [p for p in dict.fromkeys(platforms) if p not in existing]
        if not targets:
            return []
        instructions, prompt_version = _load_prompt("adapt.v2")
        ctx = build_campaign_context(self.session, project, item.caption)
        forbidden = [r.text.lower() for r in project.rules if r.kind == "forbidden_word"]
        limits = ", ".join(f"{p}: max {CAPTION_LIMITS[p]} chars" for p in targets)
        user_message = (
            f"{ctx.volatile}\n\n<source_post>\nplatform: {item.platform}\nheadline: {item.headline}\n"
            f"caption: {item.caption}\ncta: {item.cta}\n</source_post>\n\n"
            f"<request>\ntarget_platforms: {', '.join(targets)}\nlimits: {limits}\n</request>"
        )
        llm_req = LLMRequest(instructions=instructions, stable_context=ctx.stable, user_message=user_message,
                             output_model=AdaptOut)

        def validate(data: dict) -> AdaptOut:
            out = AdaptOut.model_validate(data)
            got = [v.platform for v in out.variants]
            if sorted(got) != sorted(targets):
                raise ValueError(f"expected exactly one caption per platform {targets}, got {got}")
            for v in out.variants:
                if not v.caption.strip():
                    raise ValueError(f"empty caption for {v.platform}")
                if word := find_forbidden(v.caption, forbidden):
                    raise ValueError(f"forbidden word used: {word}")
            return out

        parsed, run = self._run(item.project_id, "adapt_content", prompt_version, llm_req,
                                {"item_id": str(item_id), "platforms": targets}, validate)
        created = []
        for v in parsed.variants:
            variant = ContentVariant(content_item_id=item.id, platform=v.platform, caption=v.caption, ai_run_id=run.id)
            self.session.add(variant)
            created.append(variant)
        self.session.commit()
        return created

    def draft_comment_replies(self, project_id: uuid.UUID, comments: list, posts: dict) -> dict:
        """{comment.id: {kind, reply}} for comments on the project's posts. `posts`: comment.id -> its ContentItem."""
        from app.content.quality import fact_issues

        project = self.session.get(Project, project_id)
        if project is None:
            raise LookupError("project not found")
        instructions, prompt_version = _load_prompt("comments.v2")
        ctx = build_campaign_context(self.session, project, "")
        forbidden = [r.text.lower() for r in project.rules if r.kind == "forbidden_word"]
        keys = {f"c{i + 1}": c for i, c in enumerate(comments)}
        rows = []
        for key, c in keys.items():
            item = posts.get(c.id)
            post = f"{item.headline} — {_fit_copy(item.caption, 300)}" if item else ""
            rows.append(f"<comment id=\"{key}\" platform=\"{c.platform}\">\n<post>{post}</post>\n"
                        f"<author>{_safe(c.author_name)}</author>\n<text>{_safe(_fit_copy(c.text, 600))}</text>\n</comment>")
        facts = ctx.stable + " " + " ".join(f"{i.headline} {i.caption}" for i in posts.values() if i)
        user_message = f"{ctx.volatile}\n\n<comments>\n" + "\n".join(rows) + "\n</comments>"
        llm_req = LLMRequest(instructions=instructions, stable_context=ctx.stable, user_message=user_message,
                             output_model=CommentRepliesOut)

        def validate(data: dict) -> CommentRepliesOut:
            out = CommentRepliesOut.model_validate(data)
            got = [r.id for r in out.replies]
            if sorted(got) != sorted(keys):
                raise ValueError(f"expected exactly one reply per comment {sorted(keys)}, got {got}")
            for r in out.replies:
                if word := find_forbidden(r.reply, forbidden):
                    raise ValueError(f"forbidden word used in {r.id}: {word}")
                if bad := [i["value"] for i in fact_issues([r.reply], facts) if i["severity"] == "error"]:
                    raise ValueError(f"{r.id} states a price that is not in the context: {bad}; do not invent prices")
            return out

        parsed, _run = self._run(project_id, "draft_comment_replies", prompt_version, llm_req,
                                 {"comments": len(keys)}, validate)
        self.session.flush()
        return {keys[r.id].id: {"kind": r.kind, "reply": r.reply.strip()} for r in parsed.replies}

    @staticmethod
    def _add_usage(run: AIRun, r: LLMResult) -> None:
        run.input_tokens += r.input_tokens
        run.output_tokens += r.output_tokens
        run.cache_read_tokens += r.cache_read_tokens
        run.cache_write_tokens += r.cache_write_tokens
        run.latency_ms += r.latency_ms

    @staticmethod
    def _validate(data: dict, req: CampaignRequest, forbidden: list[str], images: set[str] | None = None) -> CampaignOut:
        """`images`: ids of the project's library images a design may use (None = no image check context)."""
        out = CampaignOut.model_validate(data)
        if len(out.content_items) != req.post_count:
            raise ValueError(f"expected {req.post_count} items, got {len(out.content_items)}")
        videos = sum(it.media_type == "video" for it in out.content_items)
        if videos != min(req.video_count, req.post_count):
            raise ValueError(f"expected {min(req.video_count, req.post_count)} video items, got {videos}")
        for it in out.content_items:
            headline_limit = 42 if it.platform == "x" else (52 if it.platform == "linkedin" else 60)
            it.headline = _fit_copy(it.headline, headline_limit)
            if it.platform not in req.platforms:
                raise ValueError(f"platform {it.platform} was not requested")
            if it.day_offset >= req.duration_days:
                raise ValueError(f"day_offset {it.day_offset} outside campaign duration")
            if it.design.template_key not in ALLOWED_TEMPLATES:
                raise ValueError(f"unknown template_key {it.design.template_key}")
            fields = it.design.fields
            sentences = _sentences(it.caption)
            if not fields.description:
                fields.description = _fit_copy(sentences[0] if sentences else it.headline, 140)
            # Missing design fields are taken from the post's own sentences, never from canned copy that
            # belongs to another brand; when the post cannot supply them, the model is asked to repair.
            if it.design.template_key == "problem_solution_square":
                before = fields.before or (sentences[0] if sentences else "")
                after = fields.after or (sentences[1] if len(sentences) > 1 else "")
                if not before or not after:
                    raise ValueError("problem_solution_square needs design.fields.before and design.fields.after")
                fields.before, fields.after = _fit_copy(before, 70), _fit_copy(after, 70)
            if it.design.template_key == "steps_square":
                parts = sentences[:3]
                steps = [fields.step_1 or (parts[0] if parts else ""),
                         fields.step_2 or (parts[1] if len(parts) > 1 else ""),
                         fields.step_3 or (parts[2] if len(parts) > 2 else "")]
                if not all(steps):
                    raise ValueError("steps_square needs design.fields.step_1, step_2 and step_3")
                fields.step_1, fields.step_2, fields.step_3 = (_fit_copy(x, 50) for x in steps)
            image_id = getattr(it.design.fields, "image_media_id", "")
            if image_id and image_id not in (images or set()):
                raise ValueError(f"unknown image_media_id {image_id}")
            if it.media_type == "video":
                if not 1 <= len(it.design.video_scenes) <= VIDEO_SCENES_MAX:
                    raise ValueError(f"video item needs 1-{VIDEO_SCENES_MAX} video_scenes")
                if any(len(x.replace("*", "")) > VIDEO_SCENE_MAX for x in it.design.video_scenes):
                    raise ValueError(f"each video scene must be at most {VIDEO_SCENE_MAX} characters")
            on_image = " ".join(str(getattr(fields, k, "") or "") for k in
                                ("description", "eyebrow", "label", "footer", "before", "after", "step_1", "step_2", "step_3", "price"))
            text = f"{it.headline} {it.caption} {it.cta} {on_image} {' '.join(it.design.video_scenes)}"
            if word := find_forbidden(text, forbidden):
                raise ValueError(f"forbidden word used: {word}")
        return out
