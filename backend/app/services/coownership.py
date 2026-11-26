"""共有财产委托办理领域服务。

核心规则（与题目约定一一对应）：
- 双门槛：每个议案须**同时**达到“业主人数 ≥ 2/3”且“共有份额 ≥ 2/3”，用整数交叉相乘精确比较；
- 表决依据**事故日冻结名册**：名册登记后冻结；有未裁定的更正/异议时名册为 disputed，禁止表决，
  裁定成立才更正并升 roster_version；事后房屋过户不自动改写名册与该事故投票权；
- 一人一票落到“业主”这个权利主体上：本人票与代理票都写同一 (proposal, owner) 唯一行，
  因此代理票只能代表同一业主一次，本人+代理重复代表会被拒绝；
- 生效（双门槛达成、签发凭证）前撤票：本票置 withdrawn 不再计入并即时重算门槛；
  生效后“撤票”转为业主退出/解约案件，**不删除、不改写**原始赞成票与凭证快照；
- 构件/费用不得被两份有效委托重复占用：authorized/accepted/paid 的议案构成有效授权范围，
  和解接受与专户付款前都做重叠硬校验；
- 和解接受与撤票用同一行级锁串行化，处理“接受瞬间撤票”竞态：先提交者决定走向，
  后提交者要么看到已接受而转入解约，要么看到仍表决中而正常撤票重算，不会出现脏写/重复凭证。
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..enums import (
    BallotChoice,
    BallotStatus,
    CorrectionKind,
    RosterCorrectionStatus,
    EscrowPayStatus,
    ExitStatus,
    MandateStatus,
    Role,
    RosterStatus,
    VoteCapacity,
)
from ..models import (
    AuthorizationCertificate,
    CoAuditEvent,
    CoOwner,
    CoPropertyCase,
    CommonComponent,
    EscrowPayment,
    MandateBallot,
    MandateProposal,
    OwnerExitCase,
    ProposalComponent,
    ProxyGrant,
    RosterCorrection,
    User,
)
from .gateway import GatewayOutcome, gateway

TWO_THIRDS = Decimal(2) / Decimal(3)

# 构成“有效授权范围/占用”的议案状态（草稿、表决中、未通过、已终止均不占用）
EFFECTIVE_STATUSES = [
    MandateStatus.AUTHORIZED,
    MandateStatus.ACCEPTED,
    MandateStatus.PAID,
]


def now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# 基础辅助
# ---------------------------------------------------------------------------

def log_event(
    db: Session,
    case_id: int,
    event_type: str,
    detail: str,
    actor_id: int | None = None,
    proposal_id: int | None = None,
) -> None:
    db.add(
        CoAuditEvent(
            case_id=case_id,
            proposal_id=proposal_id,
            event_type=event_type,
            detail=detail,
            actor_id=actor_id,
        )
    )


def get_case(db: Session, case_id: int) -> CoPropertyCase:
    case = db.get(CoPropertyCase, case_id)
    if case is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "共有财产委托案件不存在")
    return case


def get_proposal(db: Session, proposal_id: int, lock: bool = False) -> MandateProposal:
    if lock:
        proposal = db.scalar(
            select(MandateProposal).where(MandateProposal.id == proposal_id).with_for_update()
        )
    else:
        proposal = db.get(MandateProposal, proposal_id)
    if proposal is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "委托议案不存在")
    return proposal


def get_user_by_username(db: Session, username: str | None) -> User | None:
    if not username:
        return None
    user = db.scalar(select(User).where(User.username == username.strip()))
    if user is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"账号 {username} 不存在")
    return user


def next_seq(db: Session, model, case_id: int) -> int:
    rows = db.scalars(select(model).where(model.case_id == case_id)).all()
    return (max((r.seq for r in rows), default=0)) + 1


def active_owners(case: CoPropertyCase) -> list[CoOwner]:
    return [o for o in case.owners if o.active]


def ensure_roster_votable(case: CoPropertyCase) -> None:
    if case.roster_status == RosterStatus.DRAFT:
        raise HTTPException(status.HTTP_409_CONFLICT, "事故日名册尚未冻结，案件经理冻结名册后才能表决")
    if case.roster_status == RosterStatus.DISPUTED:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "事故日名册存在待裁定的更正/异议，须先由案件经理裁定后才能继续表决",
        )


# ---------------------------------------------------------------------------
# 双门槛计算（精确交叉相乘）
# ---------------------------------------------------------------------------

def compute_threshold(db: Session, proposal: MandateProposal) -> dict:
    case = db.get(CoPropertyCase, proposal.case_id)
    owners = active_owners(case)
    total_persons = len(owners)
    total_share = sum((o.share_percent for o in owners), Decimal("0"))

    approve_rows = db.execute(
        select(MandateBallot, CoOwner.share_percent)
        .join(CoOwner, CoOwner.id == MandateBallot.owner_id)
        .where(MandateBallot.proposal_id == proposal.id)
        .where(MandateBallot.status == BallotStatus.ACTIVE)
        .where(MandateBallot.choice == BallotChoice.APPROVE)
    ).all()
    approve_persons = len(approve_rows)
    approve_share = sum((share for _, share in approve_rows), Decimal("0"))

    # 人数门槛：approve_persons / total_persons >= 2/3  <=>  3*approve >= 2*total
    person_ok = total_persons > 0 and approve_persons * 3 >= total_persons * 2
    share_ok = total_share > 0 and approve_share * 3 >= total_share * 2

    return {
        "total_persons": total_persons,
        "approve_persons": approve_persons,
        "oppose_persons": _count_active_choice(db, proposal.id, BallotChoice.OPPOSE),
        "total_share": total_share,
        "approve_share": approve_share,
        "person_ok": person_ok,
        "share_ok": share_ok,
        "passed": person_ok and share_ok,
        "person_ratio": (Decimal(approve_persons) / Decimal(total_persons)) if total_persons else Decimal("0"),
        "share_ratio": (approve_share / total_share) if total_share else Decimal("0"),
    }


def _count_active_choice(db: Session, proposal_id: int, choice: BallotChoice) -> int:
    return len(
        db.scalars(
            select(MandateBallot)
            .where(MandateBallot.proposal_id == proposal_id)
            .where(MandateBallot.status == BallotStatus.ACTIVE)
            .where(MandateBallot.choice == choice)
        ).all()
    )


def _snapshot_roster(case: CoPropertyCase) -> list[dict]:
    return [
        {
            "owner_id": o.id,
            "seq": o.seq,
            "name": o.name,
            "id_no": o.id_no,
            "share_percent": str(o.share_percent),
            "user_id": o.user_id,
        }
        for o in active_owners(case)
    ]


def _snapshot_ballots(db: Session, proposal: MandateProposal) -> list[dict]:
    rows = db.scalars(
        select(MandateBallot).where(MandateBallot.proposal_id == proposal.id)
    ).all()
    out = []
    for b in rows:
        owner = db.get(CoOwner, b.owner_id)
        out.append(
            {
                "owner_id": b.owner_id,
                "owner_name": owner.name if owner else "",
                "share_percent": str(owner.share_percent) if owner else "0",
                "voter_user_id": b.voter_user_id,
                "capacity": b.capacity.value,
                "choice": b.choice.value,
                "status": b.status.value,
            }
        )
    return out


def issue_certificate(db: Session, proposal: MandateProposal, thr: dict) -> AuthorizationCertificate:
    case = db.get(CoPropertyCase, proposal.case_id)
    cert = AuthorizationCertificate(
        cert_no=f"AUTH-P{proposal.id}-R{case.roster_version}",
        proposal_id=proposal.id,
        roster_version=case.roster_version,
        total_persons=thr["total_persons"],
        approve_persons=thr["approve_persons"],
        total_share=thr["total_share"],
        approve_share=thr["approve_share"],
        person_ratio=thr["person_ratio"].quantize(Decimal("0.000001")),
        share_ratio=thr["share_ratio"].quantize(Decimal("0.000001")),
        roster_snapshot=_snapshot_roster(case),
        ballot_snapshot=_snapshot_ballots(db, proposal),
    )
    db.add(cert)
    return cert


def recompute_and_maybe_authorize(
    db: Session, proposal: MandateProposal, actor_id: int | None = None
) -> dict:
    """刷新议案门槛冗余字段；若仍在表决中且双门槛达成，则生效并签发凭证。

    调用方应已持有 proposal 行锁（cast_ballot / 裁定更正），避免并发票务重复授权。
    """
    db.flush()  # autoflush=False：确保本事务内的票变更已写入，聚合查询可见
    thr = compute_threshold(db, proposal)
    proposal.total_persons = thr["total_persons"]
    proposal.approve_persons = thr["approve_persons"]
    proposal.total_share = thr["total_share"]
    proposal.approve_share = thr["approve_share"]

    if proposal.status == MandateStatus.VOTING and thr["passed"]:
        proposal.status = MandateStatus.AUTHORIZED
        proposal.authorized_at = now()
        issue_certificate(db, proposal, thr)
        log_event(
            db,
            proposal.case_id,
            "authorized",
            f"议案 {proposal.proposal_no} 双门槛达成：赞成 {thr['approve_persons']}/{thr['total_persons']} 人，"
            f"份额 {thr['approve_share']}/{thr['total_share']}，授权生效并签发凭证",
            actor_id,
            proposal.id,
        )
    return thr


# ---------------------------------------------------------------------------
# 代理 / 代表权
# ---------------------------------------------------------------------------

def add_proxy_grant(
    db: Session, case_id: int, owner_id: int, proxy_username: str, note: str | None, manager: User
) -> ProxyGrant:
    case = get_case(db, case_id)
    owner = db.get(CoOwner, owner_id)
    if owner is None or owner.case_id != case.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "业主不存在")
    proxy = get_user_by_username(db, proxy_username)
    if proxy is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "代理账号不能为空")
    if proxy.id == owner.user_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "不能把业主本人设置为自己的代理人")

    existing = db.scalar(
        select(ProxyGrant).where(
            ProxyGrant.principal_owner_id == owner.id, ProxyGrant.active.is_(True)
        )
    )
    if existing is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"业主 #{owner.id} {owner.name} 已有有效代理授权（代理账号 user#{existing.proxy_user_id}），"
            "一个业主只能有一条有效代理；请先撤销原代理",
        )
    grant = ProxyGrant(
        case_id=case.id,
        principal_owner_id=owner.id,
        proxy_user_id=proxy.id,
        note=note,
        active=True,
        created_by_id=manager.id,
    )
    db.add(grant)
    log_event(db, case.id, "proxy_grant", f"登记代理：{proxy.display_name} 可代表业主 {owner.name}", manager.id)
    db.commit()
    db.refresh(grant)
    return grant


def revoke_proxy_grant(db: Session, grant_id: int, manager: User) -> ProxyGrant:
    grant = db.get(ProxyGrant, grant_id)
    if grant is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "代理授权不存在")
    grant.active = False
    grant.revoked_at = now()
    log_event(db, grant.case_id, "proxy_revoke", f"撤销代理授权 #{grant.id}", manager.id)
    db.commit()
    return grant


def represent_owner(db: Session, case: CoPropertyCase, owner_id: int, user: User) -> tuple[CoOwner, VoteCapacity]:
    """判断当前账号能以何种身份代表该业主，返回 (业主, 本人/代理)，否则 403。"""
    owner = db.get(CoOwner, owner_id)
    if owner is None or owner.case_id != case.id or not owner.active:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "事故日名册中不存在该有效业主")

    if owner.user_id is not None and owner.user_id == user.id:
        return owner, VoteCapacity.SELF

    grant = db.scalar(
        select(ProxyGrant).where(
            ProxyGrant.principal_owner_id == owner.id,
            ProxyGrant.proxy_user_id == user.id,
            ProxyGrant.active.is_(True),
        )
    )
    if grant is not None:
        return owner, VoteCapacity.PROXY

    raise HTTPException(
        status.HTTP_403_FORBIDDEN,
        f"当前账号既不是业主 {owner.name} 的本人账号，也没有其有效代理授权，不能代其表决",
    )


# ---------------------------------------------------------------------------
# 表决 / 撤票 / 退出
# ---------------------------------------------------------------------------

def cast_ballot(
    db: Session, proposal_id: int, owner_id: int, choice_value: str, user: User
) -> tuple[MandateProposal, dict]:
    # 锁定议案行，串行化同一议案的并发投票，保证门槛与凭证唯一正确
    proposal = get_proposal(db, proposal_id, lock=True)
    case = get_case(db, proposal.case_id)
    ensure_roster_votable(case)
    if proposal.status != MandateStatus.VOTING:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"议案当前为 {proposal.status.value}，不在表决中；已生效议案的退出请走解约处理",
        )

    owner, capacity = represent_owner(db, case, owner_id, user)
    choice = BallotChoice(choice_value)

    ballot = db.scalar(
        select(MandateBallot).where(
            MandateBallot.proposal_id == proposal.id, MandateBallot.owner_id == owner.id
        )
    )

    if ballot is not None and ballot.status == BallotStatus.ACTIVE:
        # 同一业主已有有效票：只允许原操作账号/同一代表渠道改票，禁止本人与代理或两个代理重复代表
        if ballot.voter_user_id != user.id or ballot.capacity != capacity:
            prior_channel = "本人票" if ballot.capacity == VoteCapacity.SELF else "代理票"
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"业主 {owner.name} 已通过{prior_channel}（操作账号 user#{ballot.voter_user_id}）表决，"
                "代理票只能代表同一业主一次，不能由本人和代理或多名代理重复投票",
            )
        ballot.choice = choice
        ballot.status = BallotStatus.ACTIVE
        action = "change_vote"
    elif ballot is not None:
        # 此前已撤票/因更正作废后重新表决
        ballot.voter_user_id = user.id
        ballot.capacity = capacity
        ballot.choice = choice
        ballot.status = BallotStatus.ACTIVE
        ballot.withdrawn_at = None
        action = "revote"
    else:
        ballot = MandateBallot(
            proposal_id=proposal.id,
            owner_id=owner.id,
            voter_user_id=user.id,
            capacity=capacity,
            choice=choice,
            status=BallotStatus.ACTIVE,
        )
        db.add(ballot)
        action = "vote"

    cap_text = "本人" if capacity == VoteCapacity.SELF else "代理"
    choice_text = "赞成" if choice == BallotChoice.APPROVE else "反对"
    log_event(
        db,
        case.id,
        action,
        f"{cap_text}表决：业主 {owner.name}（份额 {owner.share_percent}%）对 {proposal.proposal_no} 投{choice_text}",
        user.id,
        proposal.id,
    )

    thr = recompute_and_maybe_authorize(db, proposal, user.id)
    db.commit()
    db.refresh(proposal)
    return proposal, thr


def withdraw_or_exit(
    db: Session,
    proposal_id: int,
    owner_id: int,
    user: User,
    reason: str | None = None,
) -> dict:
    """统一“撤票/退出”入口，按议案是否已生效分流。

    返回 {"mode": "recalculated" | "termination", ...}。
    行锁与 accept_settlement 相同，串行化“接受和解瞬间撤票”的竞态。
    """
    proposal = get_proposal(db, proposal_id, lock=True)
    case = get_case(db, proposal.case_id)
    owner, _ = represent_owner(db, case, owner_id, user)

    ballot = db.scalar(
        select(MandateBallot).where(
            MandateBallot.proposal_id == proposal.id, MandateBallot.owner_id == owner.id
        )
    )

    # 生效前：真正撤票并重算门槛
    if proposal.status == MandateStatus.VOTING:
        if ballot is None or ballot.status != BallotStatus.ACTIVE:
            raise HTTPException(status.HTTP_409_CONFLICT, "该业主没有可撤回的有效票")
        ballot.status = BallotStatus.WITHDRAWN
        ballot.withdrawn_at = now()
        log_event(
            db,
            case.id,
            "withdraw_vote",
            f"生效前撤票：业主 {owner.name} 撤回对 {proposal.proposal_no} 的表决，门槛重新计算",
            user.id,
            proposal.id,
        )
        thr = recompute_and_maybe_authorize(db, proposal, user.id)
        db.commit()
        return {"mode": "recalculated", "threshold": thr_to_plain(thr)}

    # 生效后（authorized/accepted/paid）：不抹掉原投票，转解约/退出处理
    if proposal.status in (
        MandateStatus.AUTHORIZED,
        MandateStatus.ACCEPTED,
        MandateStatus.PAID,
    ):
        if ballot is None or ballot.choice != BallotChoice.APPROVE:
            # 即便原始不是赞成，生效后也通过退出案件处理，保持闭环一致
            pass
        existing_open = db.scalar(
            select(OwnerExitCase).where(
                OwnerExitCase.proposal_id == proposal.id,
                OwnerExitCase.owner_id == owner.id,
                OwnerExitCase.status == ExitStatus.REQUESTED,
            )
        )
        if existing_open is not None:
            exit_case = existing_open
        else:
            exit_case = OwnerExitCase(
                proposal_id=proposal.id,
                owner_id=owner.id,
                reason=reason or "授权生效后申请撤票/退出，转入解约处理（原始投票保留）",
                status=ExitStatus.REQUESTED,
            )
            db.add(exit_case)
            log_event(
                db,
                case.id,
                "exit_requested",
                f"生效后退出：业主 {owner.name} 申请退出 {proposal.proposal_no}，进入解约处理；原始赞成票与凭证不删除",
                user.id,
                proposal.id,
            )
        db.commit()
        db.refresh(exit_case)
        return {"mode": "termination", "exit_id": exit_case.id, "ballot_preserved": True}

    raise HTTPException(
        status.HTTP_409_CONFLICT,
        f"议案当前状态 {proposal.status.value}，不能撤票或退出",
    )


def thr_to_plain(thr: dict) -> dict:
    return {
        k: (str(v) if isinstance(v, Decimal) else v)
        for k, v in thr.items()
    }


def process_exit(db: Session, exit_id: int, note: str, terminate: bool, manager: User) -> OwnerExitCase:
    exit_case = db.get(OwnerExitCase, exit_id)
    if exit_case is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "退出/解约案件不存在")
    if exit_case.status != ExitStatus.REQUESTED:
        raise HTTPException(status.HTTP_409_CONFLICT, "该退出案件已处理")
    proposal = get_proposal(db, exit_case.proposal_id, lock=True)

    exit_case.status = ExitStatus.PROCESSED
    exit_case.handling_note = note
    exit_case.processed_by_id = manager.id
    exit_case.processed_at = now()
    log_event(
        db,
        proposal.case_id,
        "exit_processed",
        f"解约处理结论：{note}",
        manager.id,
        proposal.id,
    )

    if terminate:
        _do_terminate(db, proposal, f"业主退出并宣告解约：{note}", manager.id)

    db.commit()
    db.refresh(exit_case)
    return exit_case


def terminate_proposal(db: Session, proposal_id: int, reason: str, user: User) -> MandateProposal:
    proposal = get_proposal(db, proposal_id, lock=True)
    if proposal.status == MandateStatus.PAID:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "议案已有成功支付到修复专户，不能直接解约终止；须另走退款/人工更正处理",
        )
    if proposal.status in (MandateStatus.TERMINATED, MandateStatus.FAILED, MandateStatus.DRAFT):
        raise HTTPException(status.HTTP_409_CONFLICT, f"议案状态为 {proposal.status.value}，无需解约")
    _do_terminate(db, proposal, reason, user.id)
    db.commit()
    db.refresh(proposal)
    return proposal


def _do_terminate(db: Session, proposal: MandateProposal, reason: str, actor_id: int) -> None:
    proposal.status = MandateStatus.TERMINATED
    proposal.terminated_at = now()
    proposal.terminate_reason = reason
    log_event(
        db,
        proposal.case_id,
        "terminated",
        f"议案 {proposal.proposal_no} 解约终止：{reason}。原投票与授权凭证保留备查，构件授权占用释放",
        actor_id,
        proposal.id,
    )


# ---------------------------------------------------------------------------
# 重叠授权校验
# ---------------------------------------------------------------------------

def find_overlaps(db: Session, proposal: MandateProposal) -> list[dict]:
    my_component_ids = [pc.component_id for pc in proposal.proposal_components]
    if not my_component_ids:
        return []
    rows = db.execute(
        select(ProposalComponent, MandateProposal)
        .join(MandateProposal, MandateProposal.id == ProposalComponent.proposal_id)
        .where(ProposalComponent.component_id.in_(my_component_ids))
        .where(MandateProposal.id != proposal.id)
        .where(MandateProposal.status.in_(EFFECTIVE_STATUSES))
    ).all()

    overlaps: list[dict] = []
    for pc, other in rows:
        component = db.get(CommonComponent, pc.component_id)
        overlaps.append(
            {
                "other_proposal_id": other.id,
                "other_proposal_no": other.proposal_no,
                "other_status": other.status.value,
                "component_id": pc.component_id,
                "component_name": component.name if component else pc.component_name,
                "other_amount": str(pc.amount_snapshot),
            }
        )
    return overlaps


# ---------------------------------------------------------------------------
# 议案创建 / 编辑 / 截止
# ---------------------------------------------------------------------------

def _sync_proposal_components(db: Session, proposal: MandateProposal, component_ids: list[int]) -> Decimal:
    ids = list(dict.fromkeys(component_ids))  # 去重保序
    if not ids:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "议案至少纳入一个构件")
    components = db.scalars(
        select(CommonComponent).where(
            CommonComponent.case_id == proposal.case_id, CommonComponent.id.in_(ids)
        )
    ).all()
    found = {c.id: c for c in components}
    missing = [i for i in ids if i not in found]
    if missing:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"构件 {missing} 不属于该案件或不存在")

    # 清空旧快照后按新范围重建
    for old in list(proposal.proposal_components):
        db.delete(old)
    db.flush()
    total = Decimal("0")
    for cid in ids:
        c = found[cid]
        db.add(
            ProposalComponent(
                proposal_id=proposal.id,
                component_id=c.id,
                component_name=c.name,
                amount_snapshot=c.loss_amount,
            )
        )
        total += c.loss_amount
    return total


def create_proposal(db: Session, case_id: int, body, user: User) -> MandateProposal:
    case = get_case(db, case_id)
    if case.roster_status == RosterStatus.DRAFT:
        raise HTTPException(status.HTTP_409_CONFLICT, "请先登记并冻结事故日业主名册，再发起委托议案")

    trustee = get_user_by_username(db, body.trustee_username)
    existing_count = len(case.proposals)
    proposal = MandateProposal(
        case_id=case.id,
        proposal_no=f"{case.case_no}-M{existing_count + 1:02d}",
        title=body.title,
        ballot_type="unified" if len(body.component_ids) >= 2 else "component",
        status=MandateStatus.DRAFT,
        note=body.note,
        trustee_user_id=trustee.id if trustee else None,
        trustee_name=trustee.display_name if trustee else "",
        escrow_account_name=body.escrow_account_name or case.escrow_account_name or "",
        escrow_account_no=body.escrow_account_no or case.escrow_account_no or "",
        escrow_bank=body.escrow_bank or case.escrow_bank,
        created_by_id=user.id,
    )
    db.add(proposal)
    db.flush()
    _sync_proposal_components(db, proposal, body.component_ids)

    if body.open_now:
        proposal.status = MandateStatus.VOTING
        proposal.opened_at = now()

    log_event(
        db,
        case.id,
        "proposal_created",
        f"发起议案 {proposal.proposal_no}《{proposal.title}》"
        f"（{'统一/合并委托' if proposal.ballot_type == 'unified' else '按构件委托'}）",
        user.id,
        proposal.id,
    )
    db.commit()
    db.refresh(proposal)
    return proposal


def update_proposal(db: Session, proposal_id: int, body, user: User) -> MandateProposal:
    proposal = get_proposal(db, proposal_id, lock=True)
    if proposal.status not in (MandateStatus.DRAFT, MandateStatus.VOTING):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"议案状态为 {proposal.status.value}，条款已固化，不能编辑（可走解约后重建）",
        )

    if body.title is not None:
        proposal.title = body.title
    if body.note is not None:
        proposal.note = body.note
    if body.trustee_username is not None:
        trustee = get_user_by_username(db, body.trustee_username)
        proposal.trustee_user_id = trustee.id if trustee else None
        proposal.trustee_name = trustee.display_name if trustee else ""
    if body.escrow_account_name is not None:
        proposal.escrow_account_name = body.escrow_account_name
    if body.escrow_account_no is not None:
        proposal.escrow_account_no = body.escrow_account_no
    if body.escrow_bank is not None:
        proposal.escrow_bank = body.escrow_bank

    if body.component_ids is not None:
        active_ballot = db.scalars(
            select(MandateBallot)
            .where(
                MandateBallot.proposal_id == proposal.id,
                MandateBallot.status == BallotStatus.ACTIVE,
            )
            .limit(1)
        ).first()
        if active_ballot is not None:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "已有业主有效表决，不能再变更构件范围/费用条款；请撤回全部未生效票或作废后重新议案",
            )
        _sync_proposal_components(db, proposal, body.component_ids)
        proposal.ballot_type = "unified" if len(set(body.component_ids)) >= 2 else "component"

    log_event(db, proposal.case_id, "proposal_updated", f"编辑议案 {proposal.proposal_no}", user.id, proposal.id)
    db.commit()
    db.refresh(proposal)
    return proposal


def open_proposal(db: Session, proposal_id: int, user: User) -> MandateProposal:
    proposal = get_proposal(db, proposal_id, lock=True)
    if proposal.status != MandateStatus.DRAFT:
        raise HTTPException(status.HTTP_409_CONFLICT, f"议案状态为 {proposal.status.value}，不能开启表决")
    if not proposal.proposal_components:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "议案尚未纳入任何构件")
    proposal.status = MandateStatus.VOTING
    proposal.opened_at = now()
    recompute_and_maybe_authorize(db, proposal, user.id)
    log_event(db, proposal.case_id, "proposal_opened", f"议案 {proposal.proposal_no} 开启逐人表决", user.id, proposal.id)
    db.commit()
    db.refresh(proposal)
    return proposal


def close_voting(db: Session, proposal_id: int, user: User) -> MandateProposal:
    proposal = get_proposal(db, proposal_id, lock=True)
    if proposal.status != MandateStatus.VOTING:
        raise HTTPException(status.HTTP_409_CONFLICT, f"议案状态为 {proposal.status.value}，无需截止")
    thr = recompute_and_maybe_authorize(db, proposal, user.id)
    if proposal.status == MandateStatus.VOTING:
        proposal.status = MandateStatus.FAILED
        proposal.failed_at = now()
        log_event(
            db,
            proposal.case_id,
            "proposal_failed",
            f"议案 {proposal.proposal_no} 截止表决未通过：人数 {thr['approve_persons']}/{thr['total_persons']}，"
            f"份额 {thr['approve_share']}/{thr['total_share']}（双门槛须同时 ≥ 2/3）",
            user.id,
            proposal.id,
        )
    db.commit()
    db.refresh(proposal)
    return proposal


# ---------------------------------------------------------------------------
# 受托人接受和解 + 专户付款
# ---------------------------------------------------------------------------

def accept_settlement(
    db: Session, proposal_id: int, user: User, note: str | None = None
) -> MandateProposal:
    proposal = get_proposal(db, proposal_id, lock=True)

    if proposal.status != MandateStatus.AUTHORIZED:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"议案当前为 {proposal.status.value}，只有双门槛达成（authorized）的议案可由受托人接受和解",
        )

    # 受托人校验：指定了受托人账号则必须本人；案件经理可兜底办理
    if user.role == Role.TRUSTEE:
        if proposal.trustee_user_id and proposal.trustee_user_id != user.id:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "你不是该议案指定的受托修复方账号")
    elif user.role != Role.CASE_MANAGER:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "仅受托人或案件经理可接受和解")

    overlaps = find_overlaps(db, proposal)
    if overlaps:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            {
                "message": "授权构件与另一份仍有效的委托重叠，费用会被重复占用，不能接受和解；"
                "请将已被占用构件移出本委托，或先对原委托办理解约",
                "overlaps": overlaps,
            },
        )

    amount = sum((pc.amount_snapshot for pc in proposal.proposal_components), Decimal("0"))
    proposal.status = MandateStatus.ACCEPTED
    proposal.accepted_at = now()
    proposal.accepted_by_id = user.id
    proposal.settlement_amount = amount
    log_event(
        db,
        proposal.case_id,
        "settlement_accepted",
        f"受托人 {user.display_name} 接受 {proposal.proposal_no} 对应和解，金额 {amount} 元，"
        f"收款专户 {proposal.escrow_account_no}。{note or ''}",
        user.id,
        proposal.id,
    )
    db.commit()
    db.refresh(proposal)
    return proposal


def pay_escrow(db: Session, proposal_id: int, user: User, outcome_value: str) -> EscrowPayment:
    proposal = get_proposal(db, proposal_id, lock=True)

    if proposal.status != MandateStatus.ACCEPTED:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"议案当前为 {proposal.status.value}，须先由受托人接受和解，才能向修复专户付款",
        )

    succeeded = db.scalar(
        select(EscrowPayment).where(
            EscrowPayment.proposal_id == proposal.id,
            EscrowPayment.status == EscrowPayStatus.SUCCEEDED,
        )
    )
    if succeeded is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"议案已有成功的专户付款 #{succeeded.id}（网关号 {succeeded.gateway_ref}），不能重复付款",
        )

    # 付款前再次校验：授权仍有效且范围无重叠（防止接受后另一份委托先生效造成重叠）
    overlaps = find_overlaps(db, proposal)
    if overlaps:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            {
                "message": "付款前复核发现授权范围与另一份有效委托重叠，修复专户收款必须指向仍有效且无重叠的授权范围",
                "overlaps": overlaps,
            },
        )

    if not proposal.escrow_account_no or not proposal.escrow_account_name:
        raise HTTPException(status.HTTP_409_CONFLICT, "该议案未约定完整的修复专户名称/账号，不能付款")

    amount = proposal.settlement_amount or sum(
        (pc.amount_snapshot for pc in proposal.proposal_components), Decimal("0")
    )
    outcome = GatewayOutcome(outcome_value)
    ref = gateway.new_ref()
    payment = EscrowPayment(
        proposal_id=proposal.id,
        case_id=proposal.case_id,
        amount=amount,
        escrow_account_name=proposal.escrow_account_name,
        escrow_account_no=proposal.escrow_account_no,
        escrow_bank=proposal.escrow_bank,
        status=EscrowPayStatus.SUCCEEDED,
        gateway_ref=ref,
        paid_by_id=user.id,
        note="付入约定修复专户",
    )
    db.add(payment)
    db.flush()

    txn = gateway.submit(ref, str(amount), outcome)
    if outcome == GatewayOutcome.DECLINE or not txn.accepted:
        payment.status = EscrowPayStatus.DECLINED
        payment.note = "模拟网关明确拒绝，本笔未到账，可重新发起"
        log_event(db, proposal.case_id, "escrow_pay_declined", f"专户付款被网关拒绝，网关号 {ref}", user.id, proposal.id)
        db.commit()
        db.refresh(payment)
        return payment

    payment.status = EscrowPayStatus.SUCCEEDED
    proposal.status = MandateStatus.PAID
    log_event(
        db,
        proposal.case_id,
        "escrow_paid",
        f"修复专户到账 {amount} 元：{proposal.escrow_account_name} / {proposal.escrow_account_no}，网关号 {ref}",
        user.id,
        proposal.id,
    )
    db.commit()
    db.refresh(payment)
    return payment


# ---------------------------------------------------------------------------
# 名册冻结与更正裁定
# ---------------------------------------------------------------------------

def freeze_roster(db: Session, case_id: int, user: User) -> CoPropertyCase:
    case = get_case(db, case_id)
    if case.roster_status != RosterStatus.DRAFT:
        raise HTTPException(status.HTTP_409_CONFLICT, f"名册状态为 {case.roster_status.value}，无需重复冻结")
    owners = active_owners(case)
    if not owners:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "至少登记一名业主才能冻结名册")
    total = sum((o.share_percent for o in owners), Decimal("0"))
    if abs(total - Decimal("100")) > Decimal("0.0001"):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"事故日名册共有份额合计应为 100%，当前为 {total}%，请先更正份额",
        )
    case.roster_status = RosterStatus.FROZEN
    case.frozen_at = now()
    log_event(db, case.id, "roster_frozen", f"事故日名册冻结（v{case.roster_version}），共 {len(owners)} 名业主，份额合计 {total}%", user.id)
    db.commit()
    db.refresh(case)
    return case


def file_correction(db: Session, case_id: int, body, user: User) -> RosterCorrection:
    case = get_case(db, case_id)
    if case.roster_status == RosterStatus.DRAFT:
        raise HTTPException(status.HTTP_409_CONFLICT, "名册尚在登记中，可由案件经理直接修改，无需发起更正裁定")
    pending = db.scalar(
        select(RosterCorrection).where(
            RosterCorrection.case_id == case.id,
            RosterCorrection.status == RosterCorrectionStatus.PENDING,
        )
    )
    if pending is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "已有待裁定的名册更正/异议，须先裁定后再提交新的更正")

    kind = CorrectionKind(body.kind)
    if kind != CorrectionKind.ADD_OWNER and body.target_owner_id is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "该更正类型必须指定 target_owner_id")
    if body.target_owner_id is not None:
        target = db.get(CoOwner, body.target_owner_id)
        if target is None or target.case_id != case.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "被更正的业主不存在")

    correction = RosterCorrection(
        case_id=case.id,
        kind=kind,
        target_owner_id=body.target_owner_id,
        payload=body.payload or {},
        reason=body.reason,
        status=RosterCorrectionStatus.PENDING,
        filed_by_id=user.id,
    )
    db.add(correction)
    case.roster_status = RosterStatus.DISPUTED
    log_event(db, case.id, "roster_disputed", f"提出名册更正/异议（{kind.value}）：{body.reason}", user.id)
    db.commit()
    db.refresh(correction)
    return correction


def rule_correction(db: Session, correction_id: int, approve: bool, ruling_note: str, user: User) -> RosterCorrection:
    correction = db.get(RosterCorrection, correction_id)
    if correction is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "名册更正案件不存在")
    if correction.status != RosterCorrectionStatus.PENDING:
        raise HTTPException(status.HTTP_409_CONFLICT, "该更正已裁定，不能重复裁定")
    case = get_case(db, correction.case_id)

    correction.ruled_by_id = user.id
    correction.ruled_at = now()
    correction.ruling_note = ruling_note

    if not approve:
        correction.status = RosterCorrectionStatus.REJECTED
        case.roster_status = RosterStatus.FROZEN
        log_event(db, case.id, "correction_rejected", f"名册更正裁定驳回：{ruling_note}", user.id)
        db.commit()
        db.refresh(correction)
        return correction

    # 裁定成立：按类型更正名册
    payload = correction.payload or {}
    kind = correction.kind

    def apply_share_updates() -> None:
        # 一次更正可附带多业主份额再平衡，保证事故日共有份额合计仍为 100%
        updates = payload.get("share_updates") or []
        for item in updates:
            oid = item.get("owner_id")
            owner = db.get(CoOwner, int(oid)) if oid is not None else None
            if owner is None or owner.case_id != case.id:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, f"share_updates 中的业主 {oid} 不存在")
            try:
                val = Decimal(str(item.get("share_percent")))
            except Exception:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "share_updates 含非法 share_percent")
            if val <= 0 or val > 100:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "份额必须在 (0,100] 之间")
            owner.share_percent = val

    if kind in (CorrectionKind.OWNER_IDENTITY, CorrectionKind.OWNER_SHARE):
        owner = db.get(CoOwner, correction.target_owner_id)
        if owner is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "目标业主已不存在")
        if payload.get("new_name"):
            owner.name = str(payload["new_name"])
        if payload.get("new_id_no") is not None:
            owner.id_no = str(payload["new_id_no"])
        if kind == CorrectionKind.OWNER_SHARE or payload.get("new_share_percent") is not None:
            try:
                new_share = Decimal(str(payload["new_share_percent"]))
            except Exception:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "new_share_percent 不是合法数字")
            if new_share <= 0 or new_share > 100:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "份额必须在 (0,100] 之间")
            owner.share_percent = new_share
        if payload.get("username"):
            linked = get_user_by_username(db, str(payload["username"]))
            owner.user_id = linked.id if linked else owner.user_id
        apply_share_updates()

    elif kind == CorrectionKind.REMOVE_OWNER:
        owner = db.get(CoOwner, correction.target_owner_id)
        if owner is not None:
            owner.active = False
            # 该业主在所有议案中的有效票作废（历史凭证快照不动）
            ballots = db.scalars(
                select(MandateBallot).where(
                    MandateBallot.owner_id == owner.id,
                    MandateBallot.status != BallotStatus.VOIDED,
                )
            ).all()
            for b in ballots:
                b.status = BallotStatus.VOIDED
                b.withdrawn_at = now()
        # 剔除误登业主后，通常须同步把其份额再分配给其余业主，保持合计 100%
        apply_share_updates()

    elif kind == CorrectionKind.ADD_OWNER:
        try:
            share = Decimal(str(payload.get("share_percent")))
        except Exception:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "补登业主缺少合法 share_percent")
        linked = get_user_by_username(db, payload.get("username")) if payload.get("username") else None
        new_owner = CoOwner(
            case_id=case.id,
            seq=next_seq(db, CoOwner, case.id),
            name=str(payload.get("name") or "补登业主"),
            id_no=payload.get("id_no"),
            share_percent=share,
            user_id=linked.id if linked else None,
            active=True,
        )
        db.add(new_owner)
        db.flush()
        apply_share_updates()

    case.roster_version += 1
    case.roster_status = RosterStatus.FROZEN
    correction.status = RosterCorrectionStatus.APPROVED

    # 份额合计仍须为 100（事故日共有份额）
    db.flush()
    owners = active_owners(case)
    total = sum((o.share_percent for o in owners), Decimal("0"))
    if abs(total - Decimal("100")) > Decimal("0.0001"):
        # 不提交，回滚更正，要求裁定内容保持份额闭合
        db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"更正后名册份额合计为 {total}%，不等于 100%；请在同一次更正中同步调整相关业主份额",
        )

    log_event(
        db,
        case.id,
        "correction_approved",
        f"名册更正裁定成立，名册升级为 v{case.roster_version}：{ruling_note}",
        user.id,
    )

    # 用更正后的名册重算所有表决中议案（可能因此达到/失去双门槛）
    voting = db.scalars(
        select(MandateProposal).where(
            MandateProposal.case_id == case.id, MandateProposal.status == MandateStatus.VOTING
        )
    ).all()
    for p in voting:
        # 行锁顺序：裁定事务内统一重算
        recompute_and_maybe_authorize(db, p, user.id)

    db.commit()
    db.refresh(correction)
    return correction
