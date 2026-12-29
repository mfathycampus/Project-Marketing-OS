from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_ROOT = Path(__file__).resolve().parents[2]  # repo root; .env may live here or in backend/
_BACKEND = _ROOT / "backend"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(_ROOT / ".env", _ROOT / "backend" / ".env"), extra="ignore",
        env_file_encoding="utf-8-sig",  # Windows Notepad may add a BOM
    )

    database_url: str = "postgresql+psycopg://marketing:marketing@localhost:5432/marketing_os"
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-sonnet-5-5"
    ai_provider: str = "anthropic"  # anthropic | fake | free | hybrid (free chain, then Anthropic)
    free_llm_providers: str = "groq,gemini,cerebras,mistral,openrouter,nvidia"  # failover order
    free_llm_cooldown_s: float = 60.0
    ai_max_output_tokens: int = 16000  # Anthropic only, includes thinking tokens (free providers set their own)
    ai_effort: str = "medium"  # low | medium | high | xhigh | max
    app_user: str = "admin"
    app_password: str = ""


    storage_dir: str = "./var/storage"
    design_provider: str = "auto"  # auto (Chromium, falls back to Pillow) | html (same as auto) | pillow | canva
    encryption_key: str = ""  # Fernet key, required for Canva token storage
    canva_client_id: str = ""
    canva_client_secret: str = ""
    canva_redirect_uri: str = "http://127.0.0.1:8000/api/v1/canva/callback"
    canva_api_base: str = "https://api.canva.com/rest/v1"
    canva_template_map: dict = {}  # {"offer_square": {"brand_template_id": "...", "fields": {"headline": "HEADLINE"}}}
    canva_poll_timeout_s: int = 60
    worker_enabled: bool = True  # run the background workers inside this process (local / single process)
    workers_external: bool = False  # the workers run in `python -m app.worker`; /health/ready reads their heartbeats
    meta_app_id: str = ""
    meta_app_secret: str = ""
    meta_redirect_uri: str = "http://localhost:8000/api/v1/meta/callback"
    meta_graph_version: str = "v23.0"
    meta_scopes: str = ("pages_show_list,pages_read_engagement,pages_manage_posts,instagram_basic,instagram_content_publish,"
                        "read_insights,instagram_manage_insights")
    linkedin_client_id: str = ""
    linkedin_client_secret: str = ""
    linkedin_redirect_uri: str = "http://localhost:8000/api/v1/linkedin/callback"
    linkedin_api_version: str = "202510"  # YYYYMM; LinkedIn retires old versions after ~a year
    linkedin_scopes: str = "r_organization_social w_organization_social rw_organization_admin"
    # YouTube / TikTok comment connections («تجربة» claim links). Empty = not configured;
    # the publishing tab then shows the exact one-time setup instead of a dead button.
    youtube_client_id: str = ""
    youtube_client_secret: str = ""
    youtube_redirect_uri: str = ""  # empty: derived from PUBLIC_BASE_URL / CLAIM_BASE_URL
    tiktok_client_id: str = ""  # TikTok API for Business app id
    tiktok_client_secret: str = ""
    tiktok_authorize_url: str = ""  # portal-generated "TikTok account holder authorization URL"
    tiktok_redirect_uri: str = ""  # empty: derived (must end with '/' for TikTok)
    meta_config_id: str = ""  # only for 'Facebook Login for Business' apps (replaces scopes)
    # With META_CONFIG_ID, also send the scope list: Meta still honours `scope` for user tokens, and it is the only
    # way to get read_insights (Facebook reach) when the Business Login configuration does not offer it.
    meta_config_with_scope: bool = True
    azure_speech_key: str = ""  # Azure AI Speech (free tier F0: 0.5M characters/month) -> Arabic voiceover
    azure_speech_region: str = ""  # e.g. westeurope / eastus / uaenorth (from the resource's "Keys and Endpoint")
    tts_voice: str = "ar-SA-HamedNeural"  # ar-SA-ZariyahNeural, ar-AE-FatimaNeural, ar-AE-HamdanNeural, ar-KW-FahedNeural ...
    tts_rate: str = "+8%"  # speaking speed; slightly fast reads better in short social video
    voice_provider: str = "auto"  # auto (elevenlabs > azure > edge) | elevenlabs | azure | edge | off
    elevenlabs_api_key: str = ""
    elevenlabs_voice_id: str = ""  # from your ElevenLabs "My Voices" (python -m app.video.voice lists them)
    elevenlabs_model: str = "eleven_multilingual_v2"  # supports Arabic
    # the owner's voice, generated (open-source SILMA TTS in its own environment: deploy/setup-voice-clone.sh)
    voice_clone_python: str = "/opt/marketing-os/tts-venv/bin/python"
    voice_clone_threads: int = 2
    whisper_model: str = "small"  # speech-to-text for "your face" videos: tiny | base | small | medium (bigger = better, slower)
    pexels_api_key: str = ""  # free key from pexels.com/api -> real footage behind video scenes
    pixabay_api_key: str = ""  # alternative footage source (free key: pixabay.com/api/docs) when Pexels is unavailable
    public_base_url: str = ""  # optional; without it Instagram images are hosted via the linked Facebook Page
    publish_provider: str = "manual"  # manual | dryrun (real platform providers plug in here)
    publish_poll_interval_s: float = 5.0
    code_daily_cap: int = 20  # max activation codes issued per project per day (0 = no codes)
    claim_base_url: str = ""  # public base for one-time code claim links (default: public_base_url / marketing site)
    claim_link_hours: int = 72  # how long a YouTube/TikTok/LinkedIn claim link stays usable
    code_server_allowlist: str = "license.getmaeen.com"  # comma-separated hosts allowed to receive the code key
    comments_poll_minutes: float = 15.0  # how often new comments on recent Meta posts are read (0 = never)
    comments_days: int = 14  # comments are read on posts published in the last N days
    cta_watch_days: int = 90  # ...and on older posts that got the standing call-to-action comment, for N days after it
    old_posts_check_minutes: float = 60.0  # how often those older posts are read (fewer calls to Meta)
    cta_backfill_per_run: int = 5  # older posts that get the call-to-action comment per comments check
    metrics_refresh_hours: float = 6.0  # how often results of published Meta posts are fetched (0 = never)
    publish_default_time: str = "19:00"  # local project time
    auto_schedule_on_approval: bool = True  # create platform publications after approval
    alert_poll_interval_s: float = 300.0
    alert_webhook_url: str = ""
    integration_api_key_hash: str = ""  # SHA-256 hex of Muse API key; empty disables /integration
    # Balance-alert webhook (license server -> here -> Zoho SMTP email).
    # Only the SHA-256 hex of the shared secret is configured, never the raw
    # secret; empty disables the endpoint. Recipient is fixed server-side.
    balance_alert_secret_hash: str = ""
    balance_alert_recipient: str = "hello@getmaeen.com"
    smtp_host: str = "smtp.zoho.com"
    smtp_port: int = 465
    smtp_username: str = ""  # official Zoho mailbox that sends the alert
    smtp_password: str = ""  # Zoho app password; server env only, never in code
    smtp_from: str = ""  # default: smtp_username
    telegram_bot_token: str = ""  # optional: notices (approval needed, gaps, failures) to Telegram via @BotFather bot
    telegram_chat_id: str = ""  # your chat id (send /start to the bot, then see docs/autopilot-ar.md)
    ai_monthly_budget_usd: float = 30.0  # per project, unless the project sets its own (0 = no cap)
    autopilot_interval_s: float = 600.0  # how often the autopilot checks every project (0 = off)
    auto_reschedule_on_alert: bool = False  # opt-in: move future posts after a confirmed drop
    publish_max_attempts: int = 3
    auto_migrate: bool = True  # sqlite only: create/upgrade tables on startup
    worker_poll_interval_s: float = 1.0

    @field_validator("database_url", mode="after")
    @classmethod
    def _anchor_sqlite_path(cls, v: str) -> str:
        """A relative sqlite path must not depend on the directory uvicorn was started from."""
        prefix = "sqlite:///"
        if v.startswith(prefix):
            path = v[len(prefix):]
            if path and path != ":memory:" and not Path(path).is_absolute() and not path.startswith("/"):
                return prefix + (_BACKEND / path).as_posix()
        return v

    @field_validator("encryption_key", "app_password", "canva_client_id", "canva_client_secret", "anthropic_api_key", "meta_app_id", "meta_app_secret", "linkedin_client_id", "linkedin_client_secret", "youtube_client_id", "youtube_client_secret", "tiktok_client_id", "tiktok_client_secret", "tiktok_authorize_url", "azure_speech_key", "pexels_api_key", "pixabay_api_key", "elevenlabs_api_key", "elevenlabs_voice_id", "telegram_bot_token", "telegram_chat_id", mode="before")
    @classmethod
    def _clean_secret(cls, v):
        """Tolerate quotes, stray whitespace and inline '# comments' pasted into .env."""
        if not isinstance(v, str):
            return v
        v = v.split(" #")[0].strip().strip("\"'").strip()
        return v


settings = Settings()
