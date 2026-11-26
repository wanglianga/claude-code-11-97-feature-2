"""共有财产委托办理 API：名册/构件、代理、议案、表决撤票、更正裁定、授权、和解、专户付款、解约。"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..co_serializers import case_out, case_summary, proxy_out
from ..database import get_db
from ..enums import Role, RosterStatus
from ..models import CoOwner, CoPropertyCase, CommonComponent, User
from ..schemas import (
    CoCaseCreateIn,
    CoCaseUpdateIn,
    CommonComponentIn,
    CoOwnerUpdateIn,
    EscrowPayIn,
    ExitProcessIn,
    ExitIn,
    ProposalCreateIn,
    ProposalUpdateIn,
    ProxyGrantIn,
    RosterCorrectionIn,
    RulingIn,
    SettlementAcceptIn,
    TerminateIn,
    VerifyIdentityIn,
    VoteIn,
    WithdrawIn,
)
from ..services.auth import current_user, require_roles
from ..services import coownership as svc

router = APIRouter(prefix="/co", tags=["co-ownership"])


# ---------------------------------------------------------------------------
# 案件与名册
# ---------------------------------------------------------------------------

@router.post("/cases", status_code=status.HTTP_201_CREATED)
def create_case(
    body: CoCaseCreateIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.CASE_MANAGER)),
):
    case = CoPropertyCase(
        case_no=body.case_no or f"CO-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}",
        building_address=body.building_address,
        accident_date=body.accident_date,
        event_desc=body.event_desc,
        claim_id=body.claim_id,
        escrow_account_name=body.escrow_account_name,
        escrow_account_no=body.escrow_account_no,
        escrow_bank=body.escrow_bank,
        roster_status=RosterStatus.DRAFT,
        created_by_id=user.id,
    )
    db.add(case)
    db.flush()

    for i, o in enumerate(body.owners, start=1):
        linked = svc.get_user_by_username(db, o.username) if o.username else None
        db.add(
            CoOwner(
                case_id=case.id,
                seq=o.seq or i,
                name=o.name,
                id_no=o.id_no,
                share_percent=o.share_percent,
                user_id=linked.id if linked else None,
            )
        )
    for i, c in enumerate(body.components, start=1):
        db.add(
            CommonComponent(
                case_id=case.id,
                seq=c.seq or i,
                name=c.name,
                kind=c.kind,
                loss_amount=c.loss_amount,
                note=c.note,
            )
        )

    svc.log_event(db, case.id, "case_created", f"案件经理 {user.display_name} 登记共有财产委托案", user.id)
    db.commit()
    db.refresh(case)

    if body.freeze_roster:
        svc.freeze_roster(db, case.id, user)
        db.refresh(case)

    return case_out(db, case, user)


@router.get("/cases")
def list_cases(db: Session = Depends(get_db), user: User = Depends(current_user)):
    cases = db.scalars(select(CoPropertyCase).order_by(CoPropertyCase.id)).all()
    return [case_summary(db, c) for c in cases]


@router.get("/cases/{case_id}")
def get_case(case_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    case = svc.get_case(db, case_id)
    return case_out(db, case, user)


@router.patch("/cases/{case_id}")
def update_case(
    case_id: int,
    body: CoCaseUpdateIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.CASE_MANAGER)),
):
    case = svc.get_case(db, case_id)
    for field in (
        "building_address",
        "event_desc",
        "escrow_account_name",
        "escrow_account_no",
        "escrow_bank",
    ):
        val = getattr(body, field)
        if val is not None:
            setattr(case, field, val)
    db.commit()
    db.refresh(case)
    return case_out(db, case, user)


@router.post("/cases/{case_id}/freeze-roster")
def freeze_roster(
    case_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.CASE_MANAGER)),
):
    case = svc.freeze_roster(db, case_id, user)
    return case_out(db, case, user)


# ---------------------------------------------------------------------------
# 业主与构件的初始登记（名册冻结前可直接编辑；冻结后改动须走更正裁定）
# ---------------------------------------------------------------------------

@router.post("/cases/{case_id}/owners", status_code=status.HTTP_201_CREATED)
def add_owner(
    case_id: int,
    body: CoOwnerUpdateIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.CASE_MANAGER)),
):
    case = svc.get_case(db, case_id)
    if case.roster_status != RosterStatus.DRAFT:
        raise HTTPException(status.HTTP_409_CONFLICT, "事故日名册已冻结，增删/修改业主须发起名册更正并裁定")
    if not body.name or body.share_percent is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "业主姓名与份额必填")
    linked = svc.get_user_by_username(db, body.username) if body.username else None
    owner = CoOwner(
        case_id=case.id,
        seq=svc.next_seq(db, CoOwner, case.id),
        name=body.name,
        id_no=body.id_no,
        share_percent=body.share_percent,
        user_id=linked.id if linked else None,
    )
    db.add(owner)
    db.commit()
    db.refresh(case)
    return case_out(db, case, user)


@router.patch("/owners/{owner_id}")
def update_owner(
    owner_id: int,
    body: CoOwnerUpdateIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.CASE_MANAGER)),
):
    owner = db.get(CoOwner, owner_id)
    if owner is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "业主不存在")
    case = svc.get_case(db, owner.case_id)
    if case.roster_status != RosterStatus.DRAFT:
        raise HTTPException(status.HTTP_409_CONFLICT, "名册已冻结，身份/份额修改须发起名册更正并裁定")
    if body.name is not None:
        owner.name = body.name
    if body.id_no is not None:
        owner.id_no = body.id_no
    if body.share_percent is not None:
        owner.share_percent = body.share_percent
    if body.username is not None:
        linked = svc.get_user_by_username(db, body.username)
        owner.user_id = linked.id if linked else None
    db.commit()
    return case_out(db, case, user)


@router.post("/owners/{owner_id}/verify")
def verify_owner(
    owner_id: int,
    body: VerifyIdentityIn,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    owner = db.get(CoOwner, owner_id)
    if owner is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "业主不存在")
    is_self = owner.user_id == user.id
    is_manager = user.role == Role.CASE_MANAGER
    if not (is_self or is_manager):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "只能由业主本人或案件经理核对身份与份额")
    if body.confirmed:
        owner.verified = True
        owner.verified_at = datetime.now(timezone.utc)
        owner.verify_note = body.note or "业主已核对身份信息与共有份额，无误"
    else:
        owner.verified = False
        owner.verify_note = body.note or "业主认为身份/份额有误，待发起名册更正"
    db.commit()
    case = svc.get_case(db, owner.case_id)
    return case_out(db, case, user)


@router.post("/cases/{case_id}/components", status_code=status.HTTP_201_CREATED)
def add_component(
    case_id: int,
    body: CommonComponentIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.CASE_MANAGER)),
):
    case = svc.get_case(db, case_id)
    comp = CommonComponent(
        case_id=case.id,
        seq=body.seq or svc.next_seq(db, CommonComponent, case.id),
        name=body.name,
        kind=body.kind,
        loss_amount=body.loss_amount,
        note=body.note,
    )
    db.add(comp)
    db.commit()
    db.refresh(case)
    return case_out(db, case, user)


@router.patch("/components/{component_id}")
def update_component(
    component_id: int,
    body: CommonComponentIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.CASE_MANAGER)),
):
    comp = db.get(CommonComponent, component_id)
    if comp is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "构件不存在")
    comp.name = body.name
    comp.kind = body.kind
    comp.loss_amount = body.loss_amount
    comp.note = body.note
    db.commit()
    case = svc.get_case(db, comp.case_id)
    return case_out(db, case, user)


# ---------------------------------------------------------------------------
# 代理授权
# ---------------------------------------------------------------------------

@router.post("/cases/{case_id}/proxies", status_code=status.HTTP_201_CREATED)
def add_proxy(
    case_id: int,
    body: ProxyGrantIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.CASE_MANAGER)),
):
    grant = svc.add_proxy_grant(db, case_id, body.owner_id, body.proxy_username, body.note, user)
    return proxy_out(db, grant)


@router.post("/proxies/{grant_id}/revoke")
def revoke_proxy(
    grant_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.CASE_MANAGER)),
):
    grant = svc.revoke_proxy_grant(db, grant_id, user)
    return proxy_out(db, grant)


# ---------------------------------------------------------------------------
# 名册更正 / 异议与裁定
# ---------------------------------------------------------------------------

@router.post("/cases/{case_id}/corrections", status_code=status.HTTP_201_CREATED)
def file_correction(
    case_id: int,
    body: RosterCorrectionIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.CASE_MANAGER, Role.CO_OWNER)),
):
    correction = svc.file_correction(db, case_id, body, user)
    return {"id": correction.id, "status": correction.status.value}


@router.post("/corrections/{correction_id}/rule")
def rule_correction(
    correction_id: int,
    body: RulingIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.CASE_MANAGER)),
):
    svc.rule_correction(db, correction_id, body.approve, body.ruling_note, user)
    from ..models import RosterCorrection

    c = db.get(RosterCorrection, correction_id)
    return {"id": c.id, "status": c.status.value, "roster_status": svc.get_case(db, c.case_id).roster_status.value}


# ---------------------------------------------------------------------------
# 议案
# ---------------------------------------------------------------------------

@router.post("/cases/{case_id}/proposals", status_code=status.HTTP_201_CREATED)
def create_proposal(
    case_id: int,
    body: ProposalCreateIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.CASE_MANAGER)),
):
    p = svc.create_proposal(db, case_id, body, user)
    from ..co_serializers import proposal_out

    return proposal_out(db, p)


@router.patch("/mandates/{proposal_id}")
def update_proposal(
    proposal_id: int,
    body: ProposalUpdateIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.CASE_MANAGER)),
):
    p = svc.update_proposal(db, proposal_id, body, user)
    from ..co_serializers import proposal_out

    return proposal_out(db, p)


@router.post("/mandates/{proposal_id}/open")
def open_proposal(
    proposal_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.CASE_MANAGER)),
):
    p = svc.open_proposal(db, proposal_id, user)
    from ..co_serializers import proposal_out

    return proposal_out(db, p)


@router.post("/mandates/{proposal_id}/close-voting")
def close_voting(
    proposal_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.CASE_MANAGER)),
):
    p = svc.close_voting(db, proposal_id, user)
    from ..co_serializers import proposal_out

    return proposal_out(db, p)


# ---------------------------------------------------------------------------
# 表决 / 撤票 / 退出 / 解约
# ---------------------------------------------------------------------------

@router.post("/mandates/{proposal_id}/votes")
def cast_vote(
    proposal_id: int,
    body: VoteIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.CO_OWNER)),
):
    p, _thr = svc.cast_ballot(db, proposal_id, body.owner_id, body.choice, user)
    from ..co_serializers import proposal_out

    return proposal_out(db, p)


@router.post("/mandates/{proposal_id}/withdraw")
def withdraw_vote(
    proposal_id: int,
    body: WithdrawIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.CO_OWNER)),
):
    result = svc.withdraw_or_exit(db, proposal_id, body.owner_id, user, body.reason)
    p = svc.get_proposal(db, proposal_id)
    from ..co_serializers import proposal_out

    return {"result": result, "proposal": proposal_out(db, p)}


@router.post("/mandates/{proposal_id}/exits")
def request_exit(
    proposal_id: int,
    body: ExitIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.CO_OWNER)),
):
    result = svc.withdraw_or_exit(db, proposal_id, body.owner_id, user, body.reason)
    p = svc.get_proposal(db, proposal_id)
    from ..co_serializers import proposal_out

    return {"result": result, "proposal": proposal_out(db, p)}


@router.post("/exits/{exit_id}/process")
def process_exit(
    exit_id: int,
    body: ExitProcessIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.CASE_MANAGER)),
):
    e = svc.process_exit(db, exit_id, body.handling_note, body.terminate, user)
    return {"id": e.id, "status": e.status.value}


@router.post("/mandates/{proposal_id}/terminate")
def terminate(
    proposal_id: int,
    body: TerminateIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.CASE_MANAGER)),
):
    p = svc.terminate_proposal(db, proposal_id, body.reason, user)
    from ..co_serializers import proposal_out

    return proposal_out(db, p)


# ---------------------------------------------------------------------------
# 受托人接受和解 + 付款复核员付入修复专户
# ---------------------------------------------------------------------------

@router.post("/mandates/{proposal_id}/accept-settlement")
def accept_settlement(
    proposal_id: int,
    body: SettlementAcceptIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.TRUSTEE, Role.CASE_MANAGER)),
):
    p = svc.accept_settlement(db, proposal_id, user, body.note)
    from ..co_serializers import proposal_out

    return proposal_out(db, p)


@router.post("/mandates/{proposal_id}/pay-escrow")
def pay_escrow(
    proposal_id: int,
    body: EscrowPayIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.PAY_OFFICER)),
):
    pay = svc.pay_escrow(db, proposal_id, user, body.gateway_outcome)
    from ..co_serializers import escrow_payment_out

    return escrow_payment_out(pay)


# ---------------------------------------------------------------------------
# 辅助：演示/选择账号
# ---------------------------------------------------------------------------

@router.get("/actors")
def list_actors(db: Session = Depends(get_db), user: User = Depends(current_user)):
    users = db.scalars(select(User).order_by(User.id)).all()
    grouped: dict[str, list[dict]] = {}
    for u in users:
        grouped.setdefault(u.role.value, []).append(
            {"id": u.id, "username": u.username, "display_name": u.display_name, "role": u.role.value}
        )
    return grouped
