from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base
from .enums import (
    BallotChoice,
    BallotStatus,
    BatchStatus,
    CorrectionStatus,
    CorrectionKind,
    EscrowPayStatus,
    ExitStatus,
    ItemStatus,
    MandateStatus,
    MaterialStatus,
    OfferStatus,
    PaymentStatus,
    RosterCorrectionStatus,
    RosterStatus,
    Role,
    VoteCapacity,
)


def pg_enum(py_enum, type_name: str) -> SAEnum:
    """PG 枚举类型统一存储枚举的 value（小写），与 API 取值一致。"""
    return SAEnum(
        py_enum,
        name=type_name,
        values_callable=lambda members: [m.value for m in members],
    )


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    display_name: Mapped[str] = mapped_column(String(64))
    role: Mapped[Role] = mapped_column(pg_enum(Role, "user_role"))

    api_tokens: Mapped[list["ApiToken"]] = relationship(back_populates="user")


class ApiToken(Base):
    __tablename__ = "api_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    user: Mapped[User] = relationship(back_populates="api_tokens")


class Policy(Base):
    """保单：保险标的、保障起止、事故免赔额、事故赔偿上限、收款人。"""

    __tablename__ = "policies"

    id: Mapped[int] = mapped_column(primary_key=True)
    policy_no: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    subject: Mapped[str] = mapped_column(String(255))  # 保险标的
    coverage_start: Mapped[date] = mapped_column(Date)
    coverage_end: Mapped[date] = mapped_column(Date)
    deductible: Mapped[Decimal] = mapped_column(Numeric(12, 2))   # 事故免赔额（一次事故共享一次）
    limit_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))  # 事故赔偿上限
    payee_name: Mapped[str] = mapped_column(String(64))
    payee_account: Mapped[str] = mapped_column(String(64))

    claims: Mapped[list["Claim"]] = relationship(back_populates="policy")


class Claim(Base):
    """一次地震事故的报案（同一保单项下一次事故共享免赔与上限）。"""

    __tablename__ = "claims"

    id: Mapped[int] = mapped_column(primary_key=True)
    claim_no: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    policy_id: Mapped[int] = mapped_column(ForeignKey("policies.id"))
    event_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    event_desc: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    policy: Mapped[Policy] = relationship(back_populates="claims")
    items: Mapped[list["LossItem"]] = relationship(
        back_populates="claim", cascade="all, delete-orphan", order_by="LossItem.seq"
    )
    batches: Mapped[list["SettlementBatch"]] = relationship(
        back_populates="claim", cascade="all, delete-orphan", order_by="SettlementBatch.id"
    )
    payments: Mapped[list["Payment"]] = relationship(
        back_populates="claim", cascade="all, delete-orphan", order_by="Payment.id"
    )


class LossItem(Base):
    """分项损失（建筑 / 室内财产可分项查勘）。revision 在每次金额或材料修订时递增，用于报价冲突检测。"""

    __tablename__ = "loss_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    claim_id: Mapped[int] = mapped_column(ForeignKey("claims.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(255))
    category: Mapped[str] = mapped_column(String(32))  # building / indoor
    claimed_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    approved_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    status: Mapped[ItemStatus] = mapped_column(pg_enum(ItemStatus, "item_status"))
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    dispute_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    claim: Mapped[Claim] = relationship(back_populates="items")
    materials: Mapped[list["Material"]] = relationship(
        back_populates="item", cascade="all, delete-orphan", order_by="Material.id"
    )

    __table_args__ = (UniqueConstraint("claim_id", "seq", name="uq_loss_item_seq"),)


class Material(Base):
    """补证请求与材料修订记录。"""

    __tablename__ = "materials"

    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("loss_items.id", ondelete="CASCADE"), index=True)
    status: Mapped[MaterialStatus] = mapped_column(pg_enum(MaterialStatus, "material_status"))
    request_note: Mapped[str] = mapped_column(Text)
    file_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    file_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    requested_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    item: Mapped[LossItem] = relationship(back_populates="materials")


class Offer(Base):
    """理算员就争议项目提出的报价，绑定具体项目及材料修订快照。"""

    __tablename__ = "offers"

    id: Mapped[int] = mapped_column(primary_key=True)
    claim_id: Mapped[int] = mapped_column(ForeignKey("claims.id", ondelete="CASCADE"), index=True)
    status: Mapped[OfferStatus] = mapped_column(pg_enum(OfferStatus, "offer_status"))
    note: Mapped[str] = mapped_column(Text, default="")
    conflict_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    offer_items: Mapped[list["OfferItem"]] = relationship(
        back_populates="offer", cascade="all, delete-orphan"
    )


class OfferItem(Base):
    __tablename__ = "offer_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    offer_id: Mapped[int] = mapped_column(ForeignKey("offers.id", ondelete="CASCADE"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("loss_items.id"))
    quoted_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    snapshot_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    snapshot_revision: Mapped[int] = mapped_column(Integer)

    offer: Mapped[Offer] = relationship(back_populates="offer_items")


class SettlementBatch(Base):
    """和解批次：无争议先行的部分和解（partial）或整案和解（whole_case）。"""

    __tablename__ = "settlement_batches"

    id: Mapped[int] = mapped_column(primary_key=True)
    claim_id: Mapped[int] = mapped_column(ForeignKey("claims.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(32))  # partial / whole_case
    status: Mapped[BatchStatus] = mapped_column(pg_enum(BatchStatus, "batch_status"))
    expected_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("0"), server_default="0")
    cancel_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    claim: Mapped[Claim] = relationship(back_populates="batches")
    batch_items: Mapped[list["BatchItem"]] = relationship(
        back_populates="batch", cascade="all, delete-orphan"
    )
    payments: Mapped[list["Payment"]] = relationship(
        back_populates="batch", cascade="all, delete-orphan", order_by="Payment.id"
    )


class BatchItem(Base):
    __tablename__ = "batch_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("settlement_batches.id", ondelete="CASCADE"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("loss_items.id"))
    snapshot_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))  # 接受时的认可金额快照
    snapshot_revision: Mapped[int] = mapped_column(Integer)            # 接受时的项目修订号快照

    batch: Mapped[SettlementBatch] = relationship(back_populates="batch_items")


class Payment(Base):
    """一笔付款。LOCKED / 结果未知状态均占用事故额度；超时不重新生成新付款，只能查询回执。"""

    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(primary_key=True)
    claim_id: Mapped[int] = mapped_column(ForeignKey("claims.id", ondelete="CASCADE"), index=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("settlement_batches.id", ondelete="CASCADE"), index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    status: Mapped[PaymentStatus] = mapped_column(pg_enum(PaymentStatus, "payment_status"))
    gateway_outcome: Mapped[str] = mapped_column(String(40))  # 模拟器选择的结果模式
    gateway_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    poll_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    reviewer_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    last_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    claim: Mapped[Claim] = relationship(back_populates="payments")
    batch: Mapped[SettlementBatch] = relationship(back_populates="payments")
    events: Mapped[list["PaymentEvent"]] = relationship(
        back_populates="payment", cascade="all, delete-orphan", order_by="PaymentEvent.id"
    )


class PaymentEvent(Base):
    """付款过程审计轨迹（提交、回执丢失、查询、成功、拒绝）。"""

    __tablename__ = "payment_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id", ondelete="CASCADE"), index=True)
    event_type: Mapped[str] = mapped_column(String(40))
    detail: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    payment: Mapped[Payment] = relationship(back_populates="events")


class CorrectionCase(Base):
    """已付款项目再发现错误时的人工更正案件；不静默修改历史付款。"""

    __tablename__ = "correction_cases"

    id: Mapped[int] = mapped_column(primary_key=True)
    claim_id: Mapped[int] = mapped_column(ForeignKey("claims.id", ondelete="CASCADE"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("loss_items.id"))
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id"))
    status: Mapped[CorrectionStatus] = mapped_column(
        pg_enum(CorrectionStatus, "correction_status"),
        default=CorrectionStatus.OPEN,
        server_default=CorrectionStatus.OPEN.value,
    )
    reason: Mapped[str] = mapped_column(Text)
    process_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    opened_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    processed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# ===========================================================================
# 共有财产委托办理
# 事故日冻结名册（份额）→ 构件损失 → 议案（合并/分构件）→ 逐人表决（本人/代理）
# → 人数+份额双 2/3 门槛 → 授权凭证 → 受托人接受和解 → 付入修复专户；
# 生效前撤票重算门槛，生效后退出走解约而不抹掉原投票；授权范围不得重叠重复占用。
# ===========================================================================

class CoPropertyCase(Base):
    """一栋共有住宅 / 一个共有财产委托案。表决以事故日冻结名册为准。"""

    __tablename__ = "co_property_cases"

    id: Mapped[int] = mapped_column(primary_key=True)
    case_no: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    building_address: Mapped[str] = mapped_column(String(255))
    accident_date: Mapped[date] = mapped_column(Date)
    event_desc: Mapped[str] = mapped_column(Text, default="")
    # 可选关联到既有地震报案（仅作跳转引用，不强制）
    claim_id: Mapped[int | None] = mapped_column(ForeignKey("claims.id"), nullable=True)

    roster_status: Mapped[RosterStatus] = mapped_column(
        pg_enum(RosterStatus, "roster_status"),
        default=RosterStatus.DRAFT,
        server_default=RosterStatus.DRAFT.value,
    )
    roster_version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    frozen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # 约定的修复专户（可作为议案默认值，议案可单独约定）
    escrow_account_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    escrow_account_no: Mapped[str | None] = mapped_column(String(64), nullable=True)
    escrow_bank: Mapped[str | None] = mapped_column(String(128), nullable=True)

    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    owners: Mapped[list["CoOwner"]] = relationship(
        back_populates="case", cascade="all, delete-orphan", order_by="CoOwner.seq"
    )
    components: Mapped[list["CommonComponent"]] = relationship(
        back_populates="case", cascade="all, delete-orphan", order_by="CommonComponent.seq"
    )
    proposals: Mapped[list["MandateProposal"]] = relationship(
        back_populates="case", cascade="all, delete-orphan", order_by="MandateProposal.id"
    )
    corrections: Mapped[list["RosterCorrection"]] = relationship(
        back_populates="case", cascade="all, delete-orphan", order_by="RosterCorrection.id"
    )
    proxy_grants: Mapped[list["ProxyGrant"]] = relationship(
        back_populates="case", cascade="all, delete-orphan", order_by="ProxyGrant.id"
    )
    events: Mapped[list["CoAuditEvent"]] = relationship(
        back_populates="case", cascade="all, delete-orphan", order_by="CoAuditEvent.id"
    )


class CoOwner(Base):
    """事故日名册上的业主及其共有份额。事后房屋过户不直接改写本记录与该事故投票权。"""

    __tablename__ = "co_owners"

    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("co_property_cases.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(64))
    id_no: Mapped[str | None] = mapped_column(String(64), nullable=True)  # 证件号（可脱敏展示）
    share_percent: Mapped[Decimal] = mapped_column(Numeric(8, 4))         # 共有份额（百分数，如 40）
    # 关联到平台登录账号（本人投票）；可为空表示尚未开通账号
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    verified: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verify_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")  # 名册更正剔除后置 False

    case: Mapped[CoPropertyCase] = relationship(back_populates="owners")

    __table_args__ = (UniqueConstraint("case_id", "seq", name="uq_co_owner_seq"),)


class CommonComponent(Base):
    """共有构件及其登记损失（屋顶 / 外墙等）。"""

    __tablename__ = "common_components"

    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("co_property_cases.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(128))
    kind: Mapped[str] = mapped_column(String(32), default="other")  # roof / exterior_wall / other
    loss_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))    # 登记损失 / 修复费用
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    case: Mapped[CoPropertyCase] = relationship(back_populates="components")

    __table_args__ = (UniqueConstraint("case_id", "seq", name="uq_common_component_seq"),)


class ProxyGrant(Base):
    """委托代理授权：proxy_user 可代表 principal_owner 投票。一个业主至多一条有效代理。"""

    __tablename__ = "proxy_grants"

    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("co_property_cases.id", ondelete="CASCADE"), index=True)
    principal_owner_id: Mapped[int] = mapped_column(ForeignKey("co_owners.id", ondelete="CASCADE"), index=True)
    proxy_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    case: Mapped[CoPropertyCase] = relationship(back_populates="proxy_grants")


class MandateProposal(Base):
    """修复委托议案：可合并多个构件（统一委托）或仅一个构件（按构件委托）。"""

    __tablename__ = "mandate_proposals"

    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("co_property_cases.id", ondelete="CASCADE"), index=True)
    proposal_no: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(255))
    # unified=屋顶外墙合并的统一委托；component=按单一构件分别委托
    ballot_type: Mapped[str] = mapped_column(String(16), default="component")
    status: Mapped[MandateStatus] = mapped_column(
        pg_enum(MandateStatus, "mandate_status"),
        default=MandateStatus.DRAFT,
        server_default=MandateStatus.DRAFT.value,
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    trustee_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    trustee_name: Mapped[str] = mapped_column(String(128), default="")
    escrow_account_name: Mapped[str] = mapped_column(String(128), default="")
    escrow_account_no: Mapped[str] = mapped_column(String(64), default="")
    escrow_bank: Mapped[str | None] = mapped_column(String(128), nullable=True)

    # 门槛达成时的汇总（冗余落库，便于列表与凭证）
    total_persons: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    approve_persons: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    total_share: Mapped[Decimal] = mapped_column(Numeric(9, 4), default=0, server_default="0")
    approve_share: Mapped[Decimal] = mapped_column(Numeric(9, 4), default=0, server_default="0")

    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    authorized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    failed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    settlement_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    terminated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    terminate_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    case: Mapped[CoPropertyCase] = relationship(back_populates="proposals")
    proposal_components: Mapped[list["ProposalComponent"]] = relationship(
        back_populates="proposal", cascade="all, delete-orphan"
    )
    ballots: Mapped[list["MandateBallot"]] = relationship(
        back_populates="proposal", cascade="all, delete-orphan", order_by="MandateBallot.id"
    )
    certificate: Mapped["AuthorizationCertificate | None"] = relationship(
        back_populates="proposal", cascade="all, delete-orphan", uselist=False
    )
    exits: Mapped[list["OwnerExitCase"]] = relationship(
        back_populates="proposal", cascade="all, delete-orphan", order_by="OwnerExitCase.id"
    )
    escrow_payments: Mapped[list["EscrowPayment"]] = relationship(
        back_populates="proposal", cascade="all, delete-orphan", order_by="EscrowPayment.id"
    )


class ProposalComponent(Base):
    """议案纳入的构件及纳入时的费用快照（议案编辑/后续构件改价不改变在表决条款）。"""

    __tablename__ = "proposal_components"

    id: Mapped[int] = mapped_column(primary_key=True)
    proposal_id: Mapped[int] = mapped_column(ForeignKey("mandate_proposals.id", ondelete="CASCADE"), index=True)
    component_id: Mapped[int] = mapped_column(ForeignKey("common_components.id"))
    component_name: Mapped[str] = mapped_column(String(128))
    amount_snapshot: Mapped[Decimal] = mapped_column(Numeric(14, 2))

    proposal: Mapped[MandateProposal] = relationship(back_populates="proposal_components")

    __table_args__ = (UniqueConstraint("proposal_id", "component_id", name="uq_proposal_component"),)


class MandateBallot(Base):
    """逐人表决票。一个议案 × 一个业主至多一行（本人或代理都落到同一业主上，保证只计一次）。"""

    __tablename__ = "mandate_ballots"

    id: Mapped[int] = mapped_column(primary_key=True)
    proposal_id: Mapped[int] = mapped_column(ForeignKey("mandate_proposals.id", ondelete="CASCADE"), index=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("co_owners.id"))
    voter_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))  # 实际操作账号
    capacity: Mapped[VoteCapacity] = mapped_column(pg_enum(VoteCapacity, "vote_capacity"))
    choice: Mapped[BallotChoice] = mapped_column(pg_enum(BallotChoice, "ballot_choice"))
    status: Mapped[BallotStatus] = mapped_column(
        pg_enum(BallotStatus, "ballot_status"),
        default=BallotStatus.ACTIVE,
        server_default=BallotStatus.ACTIVE.value,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    proposal: Mapped[MandateProposal] = relationship(back_populates="ballots")

    __table_args__ = (UniqueConstraint("proposal_id", "owner_id", name="uq_ballot_proposal_owner"),)


class AuthorizationCertificate(Base):
    """双门槛达成后签发的授权凭证，固化名册版本、各票与门槛快照。"""

    __tablename__ = "authorization_certificates"

    id: Mapped[int] = mapped_column(primary_key=True)
    cert_no: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    proposal_id: Mapped[int] = mapped_column(ForeignKey("mandate_proposals.id", ondelete="CASCADE"), unique=True)
    roster_version: Mapped[int] = mapped_column(Integer)
    total_persons: Mapped[int] = mapped_column(Integer)
    approve_persons: Mapped[int] = mapped_column(Integer)
    total_share: Mapped[Decimal] = mapped_column(Numeric(9, 4))
    approve_share: Mapped[Decimal] = mapped_column(Numeric(9, 4))
    person_ratio: Mapped[Decimal] = mapped_column(Numeric(9, 6))
    share_ratio: Mapped[Decimal] = mapped_column(Numeric(9, 6))
    # 签发时名册与表决的完整快照（JSON）
    roster_snapshot: Mapped[dict] = mapped_column(JSON)
    ballot_snapshot: Mapped[list] = mapped_column(JSON)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    proposal: Mapped[MandateProposal] = relationship(back_populates="certificate")


class OwnerExitCase(Base):
    """授权生效后业主退出 → 解约处理；不删除/改写其原始赞成票与凭证快照。"""

    __tablename__ = "owner_exit_cases"

    id: Mapped[int] = mapped_column(primary_key=True)
    proposal_id: Mapped[int] = mapped_column(ForeignKey("mandate_proposals.id", ondelete="CASCADE"), index=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("co_owners.id"))
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[ExitStatus] = mapped_column(
        pg_enum(ExitStatus, "exit_status"),
        default=ExitStatus.REQUESTED,
        server_default=ExitStatus.REQUESTED.value,
    )
    handling_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    processed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    proposal: Mapped[MandateProposal] = relationship(back_populates="exits")


class EscrowPayment(Base):
    """付入约定修复专户的款项。收款必须指向仍有效且无重叠的授权范围。"""

    __tablename__ = "escrow_payments"

    id: Mapped[int] = mapped_column(primary_key=True)
    proposal_id: Mapped[int] = mapped_column(ForeignKey("mandate_proposals.id", ondelete="CASCADE"), index=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("co_property_cases.id", ondelete="CASCADE"), index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    escrow_account_name: Mapped[str] = mapped_column(String(128))
    escrow_account_no: Mapped[str] = mapped_column(String(64))
    escrow_bank: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[EscrowPayStatus] = mapped_column(pg_enum(EscrowPayStatus, "escrow_pay_status"))
    gateway_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    paid_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    proposal: Mapped[MandateProposal] = relationship(back_populates="escrow_payments")


class RosterCorrection(Base):
    """事故日名册更正 / 异议，须裁定；成立后才修改冻结名册并升 roster_version。"""

    __tablename__ = "roster_corrections"

    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("co_property_cases.id", ondelete="CASCADE"), index=True)
    kind: Mapped[CorrectionKind] = mapped_column(pg_enum(CorrectionKind, "correction_kind"))
    target_owner_id: Mapped[int | None] = mapped_column(ForeignKey("co_owners.id"), nullable=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[RosterCorrectionStatus] = mapped_column(
        pg_enum(RosterCorrectionStatus, "roster_correction_status"),
        default=RosterCorrectionStatus.PENDING,
        server_default=RosterCorrectionStatus.PENDING.value,
    )
    ruling_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    filed_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    ruled_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    ruled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    case: Mapped[CoPropertyCase] = relationship(back_populates="corrections")


class CoAuditEvent(Base):
    """共有委托操作审计轨迹（登记/冻结/编辑/表决/撤票/授权/接受/付款/退出/解约/更正）。"""

    __tablename__ = "co_audit_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("co_property_cases.id", ondelete="CASCADE"), index=True)
    proposal_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    event_type: Mapped[str] = mapped_column(String(48))
    detail: Mapped[str] = mapped_column(Text, default="")
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    case: Mapped[CoPropertyCase] = relationship(back_populates="events")
