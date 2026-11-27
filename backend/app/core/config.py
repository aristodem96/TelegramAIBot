from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore", env_ignore_empty=True)

    app_env: Literal["dev", "prod", "test"] = "dev"
    log_level: str = "INFO"

    database_url: str = "postgresql+asyncpg://tgaibot:tgaibot@localhost:5432/tgaibot"
    # Connections per process: the worker runs many jobs at once (publications, interaction steps).
    db_pool_size: int = Field(default=10, ge=1)
    db_max_overflow: int = Field(default=20, ge=0)
    redis_url: str = "redis://localhost:6379/0"
    # Worker processes (ADR-068): the accounts are spread over N processes (`account_id % N`), each with its own job
    # queue; process 0 also runs the schedule and the jobs of no account. 1 = one process, as before. Every process has
    # its own database pool (DB_POOL_SIZE + DB_MAX_OVERFLOW): with 2+ raise Postgres' max_connections (100 by default).
    worker_shards: int = Field(default=1, ge=1, le=16)
    worker_shard: int = Field(default=0, ge=0)  # this process's number, set by the launcher (app/workers/launcher.py)

    # Fernet key used to encrypt Telegram sessions, api_hash and proxy credentials at rest.
    session_encryption_key: SecretStr
    jwt_secret: SecretStr
    # Short-lived access token of the web panel (ADR-010, ADR-023); the refresh token (cookie) comes with step 4.1.
    access_token_minutes: int = Field(default=15, ge=1)
    refresh_token_days: int = Field(default=30, ge=1)
    # Origins allowed to call the API from a browser (Vite dev server by default).
    cors_origins: list[str] = ["http://localhost:5173"]

    tg_default_api_id: int | None = None
    tg_default_api_hash: SecretStr | None = None
    # Proxy check: ipinfo.io works without a token at a small volume; a free token (ipinfo.io/signup) lifts the limit.
    ipinfo_token: SecretStr | None = None

    anthropic_api_key: SecretStr | None = None
    ai_model: str = "claude-haiku-5-5"
    # Thinking depth: thinking tokens are billed as output, the main AI cost. "low" is enough for short posts.
    ai_effort: Literal["low", "medium", "high"] = "low"
    # AI chat that puts campaigns together (ADR-035): its own model switch (empty = ai_model) and limits.
    ai_chat_model: str | None = None
    ai_chat_effort: Literal["low", "medium", "high"] = "medium"
    ai_chat_max_turns: int = Field(default=30, ge=1)  # user messages in one chat
    ai_chat_tool_rounds: int = Field(default=10, ge=1)  # AI requests for one user message
    ai_chat_keep_days: int = Field(default=30, ge=1)
    # Price of the AI model, USD per million tokens, for the cost estimate in the admin statistics (7.6). Defaults are
    # Claude Haiku 5.5 for prompts up to 100K tokens; the cache prices are the usual 0.1x / 1.25x of the input price
    # (to verify against the price list when the model or the prices change).
    ai_price_input_per_mtok: float = Field(default=0.10, ge=0)
    ai_price_output_per_mtok: float = Field(default=0.50, ge=0)
    ai_price_cache_read_per_mtok: float = Field(default=0.01, ge=0)
    ai_price_cache_write_per_mtok: float = Field(default=0.125, ge=0)

    cryptobot_token: SecretStr | None = None
    cryptobot_testnet: bool = True
    # How long a CryptoBot invoice can be paid, minutes (ADR-026).
    cryptobot_invoice_minutes: int = Field(default=60, ge=5, le=1440)
    # Payou (ADR-057): card payments in UAH / RUB through the Payou page. Off until the three keys are set.
    payou_merchant_id: str | None = None
    payou_password: SecretStr | None = None  # signs payment links and status requests
    payou_secret: SecretStr | None = None  # signs the webhook
    payou_base_url: str = "https://payou.pro"
    # Payment systems offered (Payou codes, see services/billing/payou.py METHODS), comma-separated.
    payou_methods: str = "Insi_MoneyUAH,card_ru_rand_card,card_ru_rand_tg,card_ru_rand_sbp,MoneyRUB_prm_qr"
    # How long a Payou order is offered again instead of a new one, minutes (Payou's own timer is on its page).
    payou_order_minutes: int = Field(default=30, ge=5, le=1440)
    # Subscription (ADR-026): free trial for a new user (Start limits) and the grace period after a subscription ends.
    billing_trial_days: int = Field(default=3, ge=0)
    billing_grace_days: int = Field(default=3, ge=0)
    # "Subscription ends soon" problem appears this many days before the end (ADR-026).
    billing_reminder_days: int = Field(default=3, ge=1)
    # Plan limits and the expired state are enforced; off only for local tests and demos (the API shows the state).
    billing_enforce: bool = True

    # Uploaded media files (local storage; relative to the backend dir, shared with containers via the mount).
    media_root: str = "data/media"
    # Largest file the panel accepts per upload, MB (Telegram itself allows 2 GB, Premium 4 GB).
    media_upload_max_mb: int = Field(default=200, ge=1)

    # Telegram Login Widget (ADR-010, ADR-030): off until both are set. The bot's domain is set in @BotFather
    # (/setdomain).
    telegram_login_bot_token: SecretStr | None = None
    telegram_login_bot_username: str | None = None
    telegram_login_max_age_seconds: int = Field(default=86400, ge=60)  # how old the widget's `auth_date` may be

    # Google login (ADR-059): the OAuth client id from Google Cloud Console (public, no secret is needed: the browser
    # gets a signed ID token and the server checks it with Google's public keys). Off while empty.
    google_client_id: str | None = None

    # Monitor (ADR-029): alerts to the owner in Telegram. Without a token and a chat id it only writes to the log.
    # E-mail (ADR-053): confirmation of new registrations and password reset. Gmail: smtp.gmail.com:587, the address as
    # the user and an app password (myaccount.google.com/apppasswords). Without SMTP_HOST in prod confirmation is off.
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: SecretStr | None = None
    # Brevo (HTTPS API, https://api.brevo.com): used instead of SMTP when set - the server's provider blocks SMTP.
    # The sender in MAIL_FROM must be a sender / domain confirmed in Brevo.
    brevo_api_key: SecretStr | None = None
    mail_from: str = "Telebot <telebot.my@gmail.com>"
    public_url: str = "http://localhost:5173"  # links in letters
    email_code_minutes: int = Field(default=30, ge=5, le=1440)
    email_verification: bool | None = None  # None: on with SMTP or outside prod; true / false force it
    alert_bot_token: SecretStr | None = None
    alert_chat_id: str | None = None
    # Support chat (ADR-052): AI answers a day per visitor (not from the plan's AI quota), messages an hour per chat,
    # new guest conversations a day per IP, message length; the owner's replies come through the alert bot above.
    support_ai_per_day_user: int = Field(default=30, ge=0)
    support_ai_per_day_guest: int = Field(default=10, ge=0)
    support_messages_per_hour: int = Field(default=30, ge=1)
    support_guest_chats_per_ip_day: int = Field(default=10, ge=1)
    support_message_max: int = Field(default=2000, ge=100, le=4000)
    monitor_interval_seconds: int = Field(default=60, ge=5)
    monitor_api_url: str = "http://api:8000/health"
    monitor_queue_max: int = Field(default=500, ge=1)  # tasks waiting in the queue
    monitor_overdue_max: int = Field(default=5, ge=1)  # sends planned > 10 minutes ago and still waiting
    monitor_backup_max_hours: int = Field(default=36, ge=1)
    monitor_backup_marker: str = "/backups/last_success"
    monitor_disk_max_percent: int = Field(default=90, ge=50, le=99)
    monitor_repeat_hours: int = Field(default=6, ge=1)  # a problem that stays is mentioned again this often
    # Capacity (owner's "when to expand the server"): above the first number the owner is told it is time to plan an
    # upgrade, above the second the situation is urgent (the disk's urgent line is `monitor_disk_max_percent`).
    monitor_disk_warn_percent: int = Field(default=80, ge=30, le=99)
    monitor_memory_warn_percent: int = Field(default=80, ge=30, le=99)  # memory in use
    monitor_memory_max_percent: int = Field(default=92, ge=50, le=100)
    monitor_load_warn: float = Field(default=1.0, gt=0)  # load over 15 minutes per CPU core
    monitor_load_max: float = Field(default=2.0, gt=0)
    monitor_forecast_warn_days: int = Field(default=30, ge=1)  # the disk fills up in fewer days than this
    monitor_forecast_max_days: int = Field(default=10, ge=1)
    monitor_sample_minutes: int = Field(default=5, ge=1)  # how often the load is recorded for the trend

    # Suggest excluding a chat from an account's sending pool after this many errors in a row.
    exclusion_suggest_threshold: int = Field(default=3, ge=1)
    # Problem scan (ADR-025): thresholds for the automatic problems.
    problem_campaign_streak: int = Field(default=5, ge=2)  # last N finished sends of an active campaign all failed
    problem_flood_count: int = Field(default=3, ge=2)  # FloodWait pauses of one account in 24 h
    premium_expiring_days: int = Field(default=3, ge=1)  # warn this many days before the given end of Premium
    # Auto-leave (if the user enabled it) after this many "write forbidden" errors in a row in the chat (ADR-021).
    auto_leave_threshold: int = Field(default=2, ge=1)

    # Automatic re-sync of every account's chats and folders: every N hours plus a per-account offset of up to N hours
    # (so 12-24 h with N = 12), at most M accounts started per minute.
    tg_chats_sync_hours: float = Field(default=12, gt=0)
    tg_chats_sync_per_tick: int = Field(default=10, ge=0)

    # Bulk profile editing: pause between applying changes to two accounts (profile changes often get FloodWait).
    profile_change_interval: float = Field(default=45, ge=0)

    # Minimal pause between two joins (group / folder) of the same account, seconds. VERIFY on live accounts.
    tg_join_interval: float = Field(default=120.0, ge=0)

    # Idle connections are closed after this many minutes; accounts working in campaigns / interaction groups
    # (keep_alive) stay connected longer: frequent reconnects look less like a real client.
    tg_idle_timeout_minutes: float = Field(default=10, gt=0)
    tg_keep_alive_minutes: float = Field(default=120, gt=0)

    # Sending limits per account across all campaigns (messages to groups / comments under channel posts);
    # 0 = no limit; an account may have its own values. VERIFY on live accounts.
    tg_max_messages_per_hour: int = Field(default=30, ge=0)
    tg_max_messages_per_day: int = Field(default=200, ge=0)
    tg_max_comments_per_hour: int = Field(default=20, ge=0)
    tg_max_comments_per_day: int = Field(default=120, ge=0)
    # Private messages to the recipients of a campaign (ADR-044): strangers are limited by Telegram much harder than
    # groups, so the defaults are careful (owner decision 2026-11-14). VERIFY on live accounts.
    tg_max_direct_per_hour: int = Field(default=5, ge=0)
    tg_max_direct_per_day: int = Field(default=20, ge=0)

    # Minimal pause between two messages sent by the same account, seconds.
    tg_min_send_interval: float = Field(default=5.0, ge=0)

    # Spam block detection (ADR-019): unexplained BadRequests in a row (sending / joining) before the @SpamBot check,
    # hold while waiting for the check, pause when limited without a date, pause when SpamBot gave no clear answer.
    spam_suspect_threshold: int = Field(default=3, ge=1)
    spam_check_hold_minutes: int = Field(default=30, ge=1)
    spam_pause_hours: int = Field(default=24, ge=1)
    spam_unknown_pause_hours: int = Field(default=6, ge=1)
    spam_blocked_pause_days: int = Field(default=7, ge=1)  # SpamBot: blocked / frozen for ToS violations
    # Write to @SpamBot right after a long FloodWait: some accounts get a "mute" that lasts until they message SpamBot.
    # "free" after a FloodWait shortens the pause to a retry in N minutes; FloodWait alone does not re-ask SpamBot
    # for some hours after a "free" answer.
    spam_check_on_flood_wait: bool = True
    spam_check_flood_min_seconds: int = Field(default=60, ge=0)
    spam_flood_retry_minutes: int = Field(default=5, ge=1)
    spam_recheck_after_free_hours: int = Field(default=6, ge=0)

    # Account interaction (ADR-020). Values marked VERIFY are checked on live accounts.
    interaction_enabled: bool = True
    interaction_max_messages_per_hour: int = Field(default=8, ge=0)  # per account, VERIFY
    interaction_max_messages_per_day: int = Field(default=30, ge=0)  # per account (owner decision 2026-11-06)
    # Auto-replies (ADR-038): how often an account's unread private chats are checked, and replies per account.
    auto_reply_scan_min_seconds: int = Field(default=60, ge=10)
    auto_reply_scan_max_seconds: int = Field(default=180, ge=10)
    auto_reply_max_per_hour: int = Field(default=20, ge=0)
    auto_reply_max_per_day: int = Field(default=100, ge=0)
    auto_reply_dialogs: int = Field(default=30, ge=1, le=100)  # latest dialogs looked at per check
    interaction_max_new_dialogs_per_day: int = Field(default=5, ge=0)  # per account (owner decision 2026-11-06)
    interaction_max_messages_per_group_day: int = Field(default=1500, ge=0)
    interaction_max_active_dialogs: int = Field(default=3, ge=1)  # per account at the same time
    interaction_history_window: int = Field(default=20, ge=2, le=100)  # dialog lines given to the AI
    interaction_typing_chars_per_second: float = Field(default=6.0, gt=0)  # "typing..." pause, VERIFY
    interaction_reaction_chance: int = Field(default=30, ge=0, le=100)  # % of replies with a reaction to the partner
    interaction_max_concurrency: int = Field(default=20, ge=1)  # interaction steps running at once per worker
    interaction_ai_concurrency: int = Field(default=5, ge=1)  # parallel AI calls per worker

    # Idle-time account activity (ADR-018): global switch and the shortest pause worth filling with activity, seconds.
    activity_enabled: bool = True
    activity_min_budget: float = Field(default=5.0, ge=0)
    # Default pause between two sends of one account when the campaign has idle activity and no own pause.
    activity_pause_min_seconds: int = Field(default=30, ge=0)
    activity_pause_max_seconds: int = Field(default=40, ge=0)
    # Random gap between two activity requests and the history page size per opened chat. VERIFY on live accounts.
    activity_step_delay_min: float = Field(default=1.0, ge=0)
    activity_step_delay_max: float = Field(default=2.5, ge=0)
    activity_history_min: int = Field(default=5, ge=1, le=100)
    activity_history_max: int = Field(default=20, ge=1, le=100)
    # Reactions: limits per account, max message age, how long a chat's allowed reactions are cached.
    activity_max_reactions_per_hour: int = Field(default=20, ge=0)
    activity_max_reactions_per_day: int = Field(default=100, ge=0)
    activity_reaction_max_age_days: int = Field(default=3, ge=0)
    activity_reactions_ttl_hours: int = Field(default=24, ge=1)


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
