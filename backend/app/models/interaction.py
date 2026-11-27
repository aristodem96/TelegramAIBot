"""Account interaction (ADR-020, docs/modules/account-interaction.md): groups of accounts that talk to each other
in private messages, react and browse chats. Dialog replies are written by the AI from the account's persona."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin
from app.models.enums import (
    ActivityScope,
    InteractionGroupStatus,
    InteractionIntensity,
    InteractionMemberStatus,
    InteractionPairStatus,
    str_enum,
)


class InteractionGroup(TimestampMixin, Base):
    __tablename__ = "interaction_groups"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    status: Mapped[InteractionGroupStatus] = mapped_column(
        str_enum(InteractionGroupStatus), default=InteractionGroupStatus.PAUSED, index=True
    )
    intensity: Mapped[InteractionIntensity] = mapped_column(
        str_enum(InteractionIntensity), default=InteractionIntensity.MEDIUM
    )
    # Working hours in the group's time zone: [active_from_hour, active_to_hour); equal values = around the clock.
    active_from_hour: Mapped[int] = mapped_column(Integer, default=9)
    active_to_hour: Mapped[int] = mapped_column(Integer, default=23)
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    # Dialog language (ISO 639-1) chosen by the user at launch; NULL = every account writes in its own language
    # (persona / session lang_code).
    language: Mapped[str | None] = mapped_column(String(8))
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # NULL = until stopped
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Between messages the accounts scroll chats and channels, view posts and like some (ADR-037); the AI picks
    # chats and topics that fit each account's persona. Off = the accounts only talk.
    browse_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    browse_scope: Mapped[ActivityScope] = mapped_column(
        str_enum(ActivityScope), default=ActivityScope.BOTH, server_default=ActivityScope.BOTH.value
    )  # channels / groups / both (not "selected")
    browse_reaction_chance: Mapped[int | None] = mapped_column(Integer)  # % of looked-at posts liked; NULL = intensity

    members: Mapped[list["InteractionMember"]] = relationship(
        back_populates="group", cascade="all, delete-orphan", lazy="selectin"
    )


class InteractionMember(TimestampMixin, Base):
    """An account in a group. The scheduler gives it one action at `next_action_at`."""

    __tablename__ = "interaction_members"
    __table_args__ = (
        UniqueConstraint("group_id", "account_id"),
        Index("ix_interaction_members_status_next", "status", "next_action_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("interaction_groups.id", ondelete="CASCADE"), index=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("tg_accounts.id", ondelete="CASCADE"), index=True)
    status: Mapped[InteractionMemberStatus] = mapped_column(
        str_enum(InteractionMemberStatus), default=InteractionMemberStatus.ACTIVE
    )
    left_reason: Mapped[str | None] = mapped_column(String(64))  # FLOOD_WAIT / SPAM_SUSPECTED / ACCOUNT_DEAD / ...
    paused_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # interaction-only pause
    next_action_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # How the member's last step ended, for the group page: a member that does not write says why (2026-11-27).
    last_step_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_step: Mapped[str | None] = mapped_column(String(32))  # sent / ended / reacted / browsed / idle / no_peer / ...
    last_step_note: Mapped[str | None] = mapped_column(String(200))  # the reason code, the partner or the error

    group: Mapped[InteractionGroup] = relationship(back_populates="members")


class InteractionPair(TimestampMixin, Base):
    """A dialog between two members (account_a_id < account_b_id). Peers are cached per viewer: Telegram access
    hashes differ for every account, so A keeps B's hash and B keeps A's."""

    __tablename__ = "interaction_pairs"
    __table_args__ = (Index("ix_interaction_pairs_group_status", "group_id", "status"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("interaction_groups.id", ondelete="CASCADE"))
    account_a_id: Mapped[int] = mapped_column(ForeignKey("tg_accounts.id", ondelete="CASCADE"), index=True)
    account_b_id: Mapped[int] = mapped_column(ForeignKey("tg_accounts.id", ondelete="CASCADE"), index=True)
    status: Mapped[InteractionPairStatus] = mapped_column(
        str_enum(InteractionPairStatus), default=InteractionPairStatus.ACTIVE
    )
    topic: Mapped[str | None] = mapped_column(String(255))
    language: Mapped[str | None] = mapped_column(String(8))  # group language when the dialog started (NULL = own)
    summary: Mapped[str | None] = mapped_column(Text)  # what was already said, so a new dialog does not repeat it
    a_peer_hash: Mapped[int | None] = mapped_column(BigInteger)  # B's access hash as seen by A
    b_peer_hash: Mapped[int | None] = mapped_column(BigInteger)  # A's access hash as seen by B
    contacts_added: Mapped[bool] = mapped_column(Boolean, default=False)  # mutual contacts: safer to message
    messages_count: Mapped[int] = mapped_column(Integer, default=0)
    # Who wrote the first message of this dialog: the per-account limit of new dialogs counts only these
    # (not dialogs the account was invited to, not attempts that never sent anything).
    started_by: Mapped[int | None] = mapped_column(ForeignKey("tg_accounts.id", ondelete="SET NULL"), index=True)
    last_sender_id: Mapped[int | None] = mapped_column(Integer)
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class InteractionMessage(Base):
    """Journal of dialog lines (shown in the panel; also counts per-account / per-group limits)."""

    __tablename__ = "interaction_messages"
    __table_args__ = (
        Index("ix_interaction_messages_sender_created", "sender_account_id", "created_at"),
        Index("ix_interaction_messages_group_created", "group_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("interaction_groups.id", ondelete="CASCADE"))
    pair_id: Mapped[int] = mapped_column(ForeignKey("interaction_pairs.id", ondelete="CASCADE"), index=True)
    sender_account_id: Mapped[int] = mapped_column(ForeignKey("tg_accounts.id", ondelete="CASCADE"))
    receiver_account_id: Mapped[int] = mapped_column(ForeignKey("tg_accounts.id", ondelete="CASCADE"))
    text: Mapped[str] = mapped_column(Text)
    tg_message_id: Mapped[int | None] = mapped_column(BigInteger)
    ai_tokens: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
