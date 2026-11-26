from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field


class LoginIn(BaseModel):
    username: str
    password: str


class TokenOut(BaseModel):
    token: str
    user: "UserOut"


class UserOut(BaseModel):
    id: int
    username: str
    display_name: str
    role: str


class PolicyOut(BaseModel):
    id: int
    policy_no: str
    subject: str
    coverage_start: date
    coverage_end: date
    deductible: Decimal
    limit_amount: Decimal
    payee_name: str
    payee_account: str


class ClaimSummary(BaseModel):
    id: int
    claim_no: str
    policy: PolicyOut
    event_time: datetime
    event_desc: str


class MaterialIn(BaseModel):
    file_name: str
    file_note: str = ""


class MaterialRequestIn(BaseModel):
    request_note: str


class MaterialReviewIn(BaseModel):
    accept: bool
    review_note: str = ""


class SurveyIn(BaseModel):
    # 认可金额；为空表示该项目有争议（转入 disputed）
    approved_amount: Decimal | None = Field(default=None, ge=0)
    dispute_reason: str | None = None


class MaterialCreateIn(BaseModel):
    """报案人新增损失项目及材料。"""

    title: str
    category: Literal["building", "indoor"]
    claimed_amount: Decimal = Field(ge=0)
    file_name: str
    file_note: str = ""


class OfferItemIn(BaseModel):
    item_id: int
    quoted_amount: Decimal = Field(ge=0)


class OfferIn(BaseModel):
    item_ids: list[int]
    note: str = ""


class BatchIn(BaseModel):
    kind: Literal["partial", "whole_case"]
    item_ids: list[int] | None = None  # partial 时指定项目；whole_case 自动纳入全部已认可项目


class AcceptIn(BaseModel):
    accepted: bool


class PayIn(BaseModel):
    gateway_outcome: Literal["success", "success_receipt_lost", "late_success", "decline"]


class CorrectionIn(BaseModel):
    item_id: int
    payment_id: int
    reason: str


class CorrectionProcessIn(BaseModel):
    process_note: str


TokenOut.model_rebuild()


# ===========================================================================
# 共有财产委托办理 schemas
# ===========================================================================

class CoOwnerIn(BaseModel):
    name: str
    id_no: str | None = None
    share_percent: Decimal = Field(gt=0, le=100)
    username: str | None = None  # 关联平台登录账号（本人投票）
    seq: int | None = None


class CoOwnerUpdateIn(BaseModel):
    name: str | None = None
    id_no: str | None = None
    share_percent: Decimal | None = Field(default=None, gt=0, le=100)
    username: str | None = None


class CommonComponentIn(BaseModel):
    name: str
    kind: Literal["roof", "exterior_wall", "other"] = "other"
    loss_amount: Decimal = Field(ge=0)
    note: str | None = None
    seq: int | None = None


class CoCaseCreateIn(BaseModel):
    case_no: str | None = None
    building_address: str
    accident_date: date
    event_desc: str = ""
    claim_id: int | None = None
    escrow_account_name: str | None = None
    escrow_account_no: str | None = None
    escrow_bank: str | None = None
    owners: list[CoOwnerIn] = []
    components: list[CommonComponentIn] = []
    freeze_roster: bool = False  # 创建后直接冻结名册


class CoCaseUpdateIn(BaseModel):
    building_address: str | None = None
    event_desc: str | None = None
    escrow_account_name: str | None = None
    escrow_account_no: str | None = None
    escrow_bank: str | None = None


class VerifyIdentityIn(BaseModel):
    confirmed: bool = True
    note: str | None = None


class ProxyGrantIn(BaseModel):
    owner_id: int
    proxy_username: str
    note: str | None = None


class ProposalCreateIn(BaseModel):
    title: str
    component_ids: list[int]
    note: str | None = None
    trustee_username: str | None = None
    escrow_account_name: str | None = None
    escrow_account_no: str | None = None
    escrow_bank: str | None = None
    open_now: bool = True  # 创建后立即进入表决（否则存为草稿可继续编辑）


class ProposalUpdateIn(BaseModel):
    title: str | None = None
    note: str | None = None
    component_ids: list[int] | None = None
    trustee_username: str | None = None
    escrow_account_name: str | None = None
    escrow_account_no: str | None = None
    escrow_bank: str | None = None


class VoteIn(BaseModel):
    owner_id: int
    choice: Literal["approve", "oppose"]


class WithdrawIn(BaseModel):
    owner_id: int
    reason: str | None = None


class ExitIn(BaseModel):
    owner_id: int
    reason: str


class ExitProcessIn(BaseModel):
    handling_note: str
    terminate: bool = False  # 同时宣告整份委托解约终止


class TerminateIn(BaseModel):
    reason: str


class RosterCorrectionIn(BaseModel):
    kind: Literal["owner_identity", "owner_share", "add_owner", "remove_owner"]
    reason: str
    target_owner_id: int | None = None
    # 各类型所需字段统一放在 payload（new_name/new_id_no/new_share/owner 等）
    payload: dict = {}


class RulingIn(BaseModel):
    approve: bool
    ruling_note: str = ""


class SettlementAcceptIn(BaseModel):
    note: str | None = None


class EscrowPayIn(BaseModel):
    gateway_outcome: Literal["success", "decline"] = "success"
