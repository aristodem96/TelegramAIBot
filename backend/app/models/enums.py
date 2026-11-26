from enum import StrEnum

from sqlalchemy import Enum as SAEnum


def str_enum(enum_cls: type[StrEnum]) -> SAEnum:
    """Store enums as VARCHAR (no native PG enum) so adding values needs no migration."""
    return SAEnum(enum_cls, native_enum=False, length=32, values_callable=lambda e: [m.value for m in e])


class UserRole(StrEnum):
    USER = "user"
    ADMIN = "admin"
    OWNER = "owner"


class UserStatus(StrEnum):
    ACTIVE = "active"
    BLOCKED = "blocked"


class AccountStatus(StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"  # FloodWait or manual pause, see paused_until
    DEAD = "dead"  # session revoked / account deleted
    DISCONNECTED = "disconnected"


class ChatType(StrEnum):
    CHANNEL = "channel"  # broadcast channel; campaign target only with comments (Chat.linked_chat_id)
    GROUP = "group"
    SUPERGROUP = "supergroup"


class ActivityScope(StrEnum):
    """Where an account shows idle-time activity (ADR-018)."""

    CHANNELS = "channels"
    GROUPS = "groups"
    BOTH = "both"
    SELECTED = "selected"  # only the campaign's chosen chats


class InteractionGroupStatus(StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"
    STOPPED = "stopped"


class InteractionIntensity(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class InteractionMemberStatus(StrEnum):
    ACTIVE = "active"
    LEFT = "left"  # removed by safety rules (FloodWait / spam block / dead session) or by the user


class InteractionPairStatus(StrEnum):
    ACTIVE = "active"
    CLOSED = "closed"  # dialog ended; the pair may get a new topic later


class SpamStatus(StrEnum):
    """Last @SpamBot answer for an account (ADR-019)."""

    FREE = "free"
    LIMITED = "limited"
    BLOCKED = "blocked"  # "blocked / frozen for violations of the Terms of Service": the account cannot work
    UNKNOWN = "unknown"  # no reply / unrecognised text


class AccountEventType(StrEnum):
    CONNECTED = "connected"
    DISCONNECTED = "disconnected"
    STATUS_CHANGED = "status_changed"
    PREMIUM_CHANGED = "premium_changed"
    FLOOD_WAIT = "flood_wait"
    CHATS_SYNCED = "chats_synced"
    PROFILE_CHANGED = "profile_changed"  # bulk profile editing: {batch, fields}
    CHAT_LEFT = "chat_left"  # account left a chat: {chat_id, title, reason, auto}
    SPAM_CHECK = "spam_check"  # @SpamBot answer: {status, until, trigger, text}
    ACTIVITY = "activity"  # one idle-activity session: {chats, read, views, reactions, seconds, stopped_by}
    INTERACTION = "interaction"  # account interaction session: {group, pairs, messages, reactions, views, tokens}
    SESSION_RESET = "session_reset"  # another session of the account was ended from the panel: {device, app, place}
    PREMIUM_TERM = "premium_term"  # the user gave the end of Premium: {until}
    BACKUP_CREATED = "backup_created"  # a backup session was made: {confirmed}
    BACKUP_LOST = "backup_lost"  # the backup session is gone (ended in Telegram, dead): {reason}
    BACKUP_REMOVED = "backup_removed"  # the user removed the backup session
    SESSION_FAILOVER = "session_failover"  # the main session died, the backup took over: {reason}
    PHOTOS_CLEARED = "photos_cleared"  # the profile photos were deleted: {count}
    PRIVACY_CHANGED = "privacy_changed"  # phone number hidden / calls forbidden changed: {phone_hidden, calls_blocked}
    FROZEN = "frozen"  # Telegram froze the account (ADR-065): {during, code, since, until, appeal_url}
    ERROR = "error"


class PostSource(StrEnum):
    EDITOR = "editor"
    IMPORT = "import"
    AI = "ai"


class PublicationStatus(StrEnum):
    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"
    SKIPPED = "skipped"
    RETRY = "retry"


class ProfileBatchStatus(StrEnum):
    DRAFT = "draft"  # preview: values can still be edited
    APPLYING = "applying"
    DONE = "done"
    CANCELLED = "cancelled"


class ProfileItemStatus(StrEnum):
    DRAFT = "draft"
    PENDING = "pending"  # queued for the worker
    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"  # nothing to change / cancelled


class CampaignAiMode(StrEnum):
    """AI generation in a campaign (ADR-015): a new post from the campaign's template for every run."""

    OFF = "off"
    APPROVAL = "approval"  # generated posts wait for the user's approval
    AUTO = "auto"  # posts that pass validation go out without review


class PostReview(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class CampaignStatus(StrEnum):
    DRAFT = "draft"
    ACTIVE = "active"
    PAUSED = "paused"
    FINISHED = "finished"


class TargetMode(StrEnum):
    GROUPS = "groups"  # only messages to groups
    CHANNELS = "channels"  # only comments under channel posts
    MIXED = "mixed"
    DIRECT = "direct"  # private messages to a list of people (ADR-044); no groups or channels


class SenderMode(StrEnum):
    FIXED = "fixed"  # target's own account (CampaignTarget.account_id)
    ANY = "any"  # first available campaign account that is in the chat
    ROUND_ROBIN = "round_robin"  # rotate campaign accounts that are in the chat
    ALL = "all"  # every campaign account that is in the chat writes there (ADR-040)


class ScheduleType(StrEnum):
    ONCE = "once"
    INTERVAL = "interval"  # legacy: saved as CONTINUOUS since 2026-11-11 (ADR-040), kept for old clients
    CRON = "cron"
    # Non-stop at the accounts' pace; a chat gets a post at most once per `interval_seconds` (from each account with
    # sender mode ALL, from one account otherwise) (ADR-040).
    CONTINUOUS = "continuous"


class PostRotation(StrEnum):
    SEQUENTIAL = "sequential"
    RANDOM = "random"


class ImportItemStatus(StrEnum):
    PENDING = "pending"  # waits for the worker
    DONE = "done"
    FAILED = "failed"


class JoinTaskStatus(StrEnum):
    ACTIVE = "active"
    DONE = "done"
    CANCELLED = "cancelled"


class JoinItemStatus(StrEnum):
    PENDING = "pending"
    JOINED = "joined"
    ALREADY = "already"  # already a member
    REQUESTED = "requested"  # join request sent, waits for admin approval
    FAILED = "failed"
    SKIPPED = "skipped"  # task cancelled


JOIN_ITEM_FINAL = {
    JoinItemStatus.JOINED,
    JoinItemStatus.ALREADY,
    JoinItemStatus.REQUESTED,
    JoinItemStatus.FAILED,
    JoinItemStatus.SKIPPED,
}


class ProblemType(StrEnum):
    """Automatically detected problems (docs/modules/analytics.md, ADR-025)."""

    ACCOUNT_DEAD = "account_dead"
    ACCOUNT_FROZEN = "account_frozen"  # (account): Telegram froze it, deleted at `until` unless appealed (ADR-065)
    ACCOUNT_NO_CONNECTION = "account_no_connection"  # (account): Telegram cannot be reached (its proxy?)
    PEER_FLOOD = "peer_flood"
    CHAT_ACCESS_LOST = "chat_access_lost"  # (account, chat): banned / restricted / cannot write
    CHAT_MEDIA_FORBIDDEN = "chat_media_forbidden"  # (account, chat): posts with media / links are refused
    CAMPAIGN_ERROR_STREAK = "campaign_error_streak"
    PREMIUM_LOST = "premium_lost"  # (campaign, account): lost Premium, the campaign has Premium posts
    PREMIUM_MISMATCH = "premium_mismatch"  # (campaign, account): Premium post assigned to an account without Premium
    FLOOD_WAIT_FREQUENT = "flood_wait_frequent"
    SUBSCRIPTION_EXPIRED = "subscription_expired"  # ended for good: campaigns and groups are paused
    SUBSCRIPTION_EXPIRING = "subscription_expiring"  # a few days left, or already in the grace period
    PLAN_LIMIT = "plan_limit"  # one limit of the plan is used up / exceeded (details.kind)
    PREMIUM_EXPIRING = "premium_expiring"  # (account): the given end of Premium is a few days away (details.until)


class ProblemSeverity(StrEnum):
    CRITICAL = "critical"  # red
    SERIOUS = "serious"  # orange
    WARNING = "warning"  # yellow


class SubscriptionState(StrEnum):
    """Derived from `Subscription` dates and the grace period, never stored (ADR-026)."""

    TRIAL = "trial"
    ACTIVE = "active"
    GRACE = "grace"  # expired, but everything still works for BILLING_GRACE_DAYS
    EXPIRED = "expired"  # campaigns and interaction groups are paused, creating / starting is blocked


class Restriction(StrEnum):
    """A feature an admin can forbid to one user (ADR-027); the API answers 403 `FEATURE_RESTRICTED`."""

    AI = "ai"
    NEW_ACCOUNTS = "new_accounts"
    NEW_CAMPAIGNS = "new_campaigns"


class LimitKind(StrEnum):
    """What a plan limits (ADR-026); the same names are used in the API and the panel texts."""

    ACCOUNTS = "accounts"
    CHATS_PER_ACCOUNT = "chats_per_account"
    PUBLICATIONS_PER_DAY = "publications_per_day"
    AI_GENERATIONS = "ai_generations"
    ACTIVE_CAMPAIGNS = "active_campaigns"
    SEARCHES_PER_DAY = "searches_per_day"  # topic group searches in the last 24 h (ADR-042)
    DIRECT_PER_DAY = "direct_per_day"  # private messages to the campaigns' recipients in the last 24 h (ADR-044)


class PaymentStatus(StrEnum):
    PENDING = "pending"  # the invoice waits for payment
    PAID = "paid"  # paid and applied to the subscription
    EXPIRED = "expired"  # the invoice ran out unpaid


class StopWordKind(StrEnum):
    WORD = "word"  # a word or a phrase, matched whole and without regard to case
    DOMAIN = "domain"  # a site: any link to it or to its subdomains


class OwnerTaskStatus(StrEnum):
    """A global task of the service owner (ADR-036)."""

    ACTIVE = "active"
    PAUSED = "paused"
    STOPPED = "stopped"
    DONE = "done"  # a one-time task after its run


class OwnerTargetKind(StrEnum):
    CHAT = "chat"  # a group / chat: @username, t.me link or invite
    COMMENTS = "comments"  # comments under a channel post (t.me/channel/123; no number = the latest post)
    USER = "user"  # a private message to @username


class OwnerContentKind(StrEnum):
    AI = "ai"  # a unique AI text for every account
    POST = "post"  # a ready post of the owner


class OwnerScheduleKind(StrEnum):
    ONCE = "once"
    DAILY = "daily"  # every day at `daily_time` (owner's time zone)
    INTERVAL = "interval"  # every `interval_minutes`, inside the hour window


class OwnerRunStatus(StrEnum):
    PREPARING = "preparing"  # AI texts are being written
    RUNNING = "running"
    DONE = "done"
    STOPPED = "stopped"


class OwnerItemStatus(StrEnum):
    WAITING = "waiting"  # the run is preparing texts
    PENDING = "pending"
    RETRY = "retry"
    SENT = "sent"
    FAILED = "failed"
    SKIPPED = "skipped"


class CatalogKind(StrEnum):
    """A catalog entry (ADR-031); `unknown` until the link is checked."""

    GROUP = "group"
    CHANNEL = "channel"
    FOLDER = "folder"
    UNKNOWN = "unknown"


class AutoReplyMode(StrEnum):
    """What an auto-reply template answers with (ADR-038)."""

    TEXT = "text"  # one of the chosen posts (Premium emoji and media as in the editor)
    AI = "ai"  # written by the AI from the template's instruction and the person's message


class AutoReplyStatus(StrEnum):
    SENT = "sent"
    FAILED = "failed"  # Telegram refused: the person is not answered again
    SKIPPED = "skipped"  # not sent on purpose (AI limit of the plan, stop word): not answered again either


class PremiumOrderStatus(StrEnum):
    """Buying Telegram Premium for an account by card through @PremiumBot (ADR-045)."""

    QUOTING = "quoting"  # the worker asks @PremiumBot for the invoice and the payment form
    READY = "ready"  # the price is known, waiting for the card token from the browser
    PAYING = "paying"  # the token was given to the account's payment form
    VERIFICATION = "verification"  # the bank wants 3-D Secure: the user opens the link and confirms
    CHECKING = "checking"  # paid / confirmed: waiting for Premium to show up on the account
    PAID = "paid"
    FAILED = "failed"
    CANCELLED = "cancelled"


OPEN_PREMIUM_STATUSES = (
    PremiumOrderStatus.QUOTING,
    PremiumOrderStatus.READY,
    PremiumOrderStatus.PAYING,
    PremiumOrderStatus.VERIFICATION,
    PremiumOrderStatus.CHECKING,
)


class DiscoveryStatus(StrEnum):
    """A topic group search (ADR-042)."""

    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class CollectionStatus(StrEnum):
    """Groups built into folders (ADR-042): join -> build the folders -> share them with the other accounts."""

    JOINING = "joining"  # the lead account joins the chosen groups
    BUILDING = "building"  # the folders are being made (transient: the step is running)
    SHARING = "sharing"  # the other accounts join by the folders' links
    DONE = "done"
    FAILED = "failed"


class DiscoveryMode(StrEnum):
    """How a topic search works (ADR-042): `precise` is quick and keeps close to the topic's own words; `broad` asks
    many different queries, builds a second wave from the best groups and looks at similar channels."""

    PRECISE = "precise"
    BROAD = "broad"


class RecipientStatus(StrEnum):
    """One person of a campaign's list of recipients for private messages (ADR-044)."""

    PENDING = "pending"  # waits for an account
    QUEUED = "queued"  # an account and a time are chosen
    SENT = "sent"
    FAILED = "failed"  # cannot be written to (not found, privacy, blocked ...): final
    SKIPPED = "skipped"  # the campaign was stopped / the post is blocked ...
