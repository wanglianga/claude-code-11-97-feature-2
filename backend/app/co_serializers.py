"""共有财产委托：模型 → JSON dict。金额统一字符串，门槛给精确比值与双布尔。"""
from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from .enums import MandateStatus
from .models import (
    CoOwner,
    CoPropertyCase,
    MandateProposal,
    ProxyGrant,
    User,
)
from .serializers import money
from .services.coownership import compute_threshold, find_overlaps


def _dt(v) -> str | None:
    return v.isoformat() if v else None


def owner_out(o: CoOwner) -> dict:
    return {
        "id": o.id,
        "seq": o.seq,
        "name": o.name,
        "id_no": o.id_no,
        "share_percent": money(o.share_percent),
        "user_id": o.user_id,
        "username": None,  # 由 case_out 批量补
        "verified": o.verified,
        "verified_at": _dt(o.verified_at),
        "verify_note": o.verify_note,
        "active": o.active,
    }


def component_out(c) -> dict:
    return {
        "id": c.id,
        "seq": c.seq,
        "name": c.name,
        "kind": c.kind,
        "loss_amount": money(c.loss_amount),
        "note": c.note,
    }


def proxy_out(db: Session, g: ProxyGrant) -> dict:
    principal = db.get(CoOwner, g.principal_owner_id)
    proxy_user = db.get(User, g.proxy_user_id)
    return {
        "id": g.id,
        "owner_id": g.principal_owner_id,
        "owner_name": principal.name if principal else "",
        "proxy_user_id": g.proxy_user_id,
        "proxy_username": proxy_user.username if proxy_user else "",
        "proxy_display_name": proxy_user.display_name if proxy_user else "",
        "note": g.note,
        "active": g.active,
        "created_at": _dt(g.created_at),
        "revoked_at": _dt(g.revoked_at),
    }


def ballot_out(db: Session, b) -> dict:
    owner = db.get(CoOwner, b.owner_id)
    voter = db.get(User, b.voter_user_id)
    return {
        "id": b.id,
        "owner_id": b.owner_id,
        "owner_name": owner.name if owner else "",
        "owner_share": money(owner.share_percent) if owner else "0",
        "voter_user_id": b.voter_user_id,
        "voter_name": voter.display_name if voter else "",
        "voter_username": voter.username if voter else "",
        "capacity": b.capacity.value,
        "choice": b.choice.value,
        "status": b.status.value,
        "created_at": _dt(b.created_at),
        "updated_at": _dt(b.updated_at),
        "withdrawn_at": _dt(b.withdrawn_at),
    }


def certificate_out(cert) -> dict:
    return {
        "id": cert.id,
        "cert_no": cert.cert_no,
        "roster_version": cert.roster_version,
        "total_persons": cert.total_persons,
        "approve_persons": cert.approve_persons,
        "total_share": money(cert.total_share),
        "approve_share": money(cert.approve_share),
        "person_ratio": money(cert.person_ratio),
        "share_ratio": money(cert.share_ratio),
        "roster_snapshot": cert.roster_snapshot,
        "ballot_snapshot": cert.ballot_snapshot,
        "issued_at": _dt(cert.issued_at),
    }


def exit_out(db: Session, e) -> dict:
    owner = db.get(CoOwner, e.owner_id)
    handler = db.get(User, e.processed_by_id) if e.processed_by_id else None
    return {
        "id": e.id,
        "owner_id": e.owner_id,
        "owner_name": owner.name if owner else "",
        "reason": e.reason,
        "status": e.status.value,
        "handling_note": e.handling_note,
        "processed_by_name": handler.display_name if handler else None,
        "created_at": _dt(e.created_at),
        "processed_at": _dt(e.processed_at),
    }


def escrow_payment_out(p) -> dict:
    return {
        "id": p.id,
        "amount": money(p.amount),
        "escrow_account_name": p.escrow_account_name,
        "escrow_account_no": p.escrow_account_no,
        "escrow_bank": p.escrow_bank,
        "status": p.status.value,
        "gateway_ref": p.gateway_ref,
        "note": p.note,
        "paid_by_id": p.paid_by_id,
        "created_at": _dt(p.created_at),
    }


def correction_out(db: Session, c) -> dict:
    target = db.get(CoOwner, c.target_owner_id) if c.target_owner_id else None
    filer = db.get(User, c.filed_by_id)
    ruler = db.get(User, c.ruled_by_id) if c.ruled_by_id else None
    return {
        "id": c.id,
        "kind": c.kind.value,
        "target_owner_id": c.target_owner_id,
        "target_owner_name": target.name if target else None,
        "payload": c.payload,
        "reason": c.reason,
        "status": c.status.value,
        "ruling_note": c.ruling_note,
        "filed_by_name": filer.display_name if filer else "",
        "ruled_by_name": ruler.display_name if ruler else None,
        "created_at": _dt(c.created_at),
        "ruled_at": _dt(c.ruled_at),
    }


def _steps_and_blockers(p: MandateProposal, thr: dict, overlaps: list[dict]) -> tuple[list[str], list[str]]:
    blockers: list[str] = []
    steps: list[str] = []
    st = p.status

    if st == MandateStatus.DRAFT:
        steps.append("案件经理继续编辑议案（构件、受托方、修复专户）后开启表决")
    elif st == MandateStatus.VOTING:
        if not thr["person_ok"]:
            blockers.append(
                f"业主人数门槛未达：{thr['approve_persons']}/{thr['total_persons']} 人赞成，"
                f"须人数 ≥ 2/3（{thr['total_persons']} 名业主时至少 {_min_persons(thr['total_persons'])} 人）"
            )
        if not thr["share_ok"]:
            blockers.append(
                f"共有份额门槛未达：{money(thr['approve_share'])}%/{money(thr['total_share'])}% 赞成份额，须份额 ≥ 2/3"
            )
        if thr["person_ok"] and not thr["share_ok"]:
            steps.append("争取更多高份额业主赞成")
        elif thr["share_ok"] and not thr["person_ok"]:
            steps.append("份额虽可能达标，但仍须争取足够业主人数（双门槛同时满足）")
        else:
            steps.append("等待双门槛达成，系统将自动生效并签发授权凭证")
        steps.append("业主可在生效前撤回自己的票，门槛即时重算；经理也可截止并公布未通过")
    elif st == MandateStatus.AUTHORIZED:
        if overlaps:
            names = "、".join(sorted({o["component_name"] for o in overlaps}))
            blockers.append(f"授权构件（{names}）与另一份有效委托重叠，须移出重叠构件或先对原委托解约，否则不能接受和解/付款")
        steps.append("受托人核对授权凭证与范围后接受相应和解")
        steps.append("付款复核员将款项付入约定修复专户")
        steps.append("生效后业主要退出，走退出/解约处理，原投票与凭证保留")
    elif st == MandateStatus.ACCEPTED:
        if overlaps:
            blockers.append("付款前复核发现授权范围与其他有效委托重叠，已阻止付款")
        steps.append("付款复核员向约定修复专户付款")
    elif st == MandateStatus.PAID:
        steps.append("修复专户已收款；后续退出/争议按解约或更正流程处理")
    elif st == MandateStatus.FAILED:
        blockers.append("表决未达双门槛，本委托未获授权，不能接受和解或付款")
        steps.append("可按未覆盖构件重新沟通并发起新议案（分开委托可先启动已达标构件）")
    elif st == MandateStatus.TERMINATED:
        blockers.append(f"委托已解约终止：{p.terminate_reason or ''}")
        steps.append("原投票与授权凭证保留备查，构件占用已释放，可由替代委托承接")

    return blockers, steps


def _min_persons(total: int) -> int:
    # 3*n >= 2*total 的最小整数 n
    n = (2 * total + 2) // 3  # ceil(2total/3)
    return n


def proposal_out(db: Session, p: MandateProposal) -> dict:
    thr = compute_threshold(db, p)
    overlaps = find_overlaps(db, p) if p.status != MandateStatus.DRAFT else []
    amount = sum((pc.amount_snapshot for pc in p.proposal_components), Decimal("0"))
    paid = [x for x in p.escrow_payments if x.status.value == "succeeded"]
    paid_amount = sum((x.amount for x in paid), Decimal("0"))
    blockers, steps = _steps_and_blockers(p, thr, overlaps)

    return {
        "id": p.id,
        "proposal_no": p.proposal_no,
        "title": p.title,
        "ballot_type": p.ballot_type,
        "status": p.status.value,
        "note": p.note,
        "trustee_user_id": p.trustee_user_id,
        "trustee_name": p.trustee_name,
        "escrow_account_name": p.escrow_account_name,
        "escrow_account_no": p.escrow_account_no,
        "escrow_bank": p.escrow_bank,
        "amount": money(amount),
        "settlement_amount": money(p.settlement_amount),
        "paid_amount": money(paid_amount),
        "threshold": {
            "total_persons": thr["total_persons"],
            "approve_persons": thr["approve_persons"],
            "oppose_persons": thr["oppose_persons"],
            "total_share": money(thr["total_share"]),
            "approve_share": money(thr["approve_share"]),
            "person_ok": thr["person_ok"],
            "share_ok": thr["share_ok"],
            "passed": thr["passed"],
            "person_ratio": money(thr["person_ratio"].quantize(Decimal("0.000001"))),
            "share_ratio": money(thr["share_ratio"].quantize(Decimal("0.000001"))),
            "required_persons": _min_persons(thr["total_persons"]),
        },
        "overlaps": overlaps,
        "blockers": blockers,
        "next_steps": steps,
        "components": [
            {
                "component_id": pc.component_id,
                "component_name": pc.component_name,
                "amount_snapshot": money(pc.amount_snapshot),
            }
            for pc in p.proposal_components
        ],
        "ballots": [ballot_out(db, b) for b in p.ballots],
        "certificate": certificate_out(p.certificate) if p.certificate else None,
        "exits": [exit_out(db, e) for e in p.exits],
        "escrow_payments": [escrow_payment_out(x) for x in p.escrow_payments],
        "opened_at": _dt(p.opened_at),
        "authorized_at": _dt(p.authorized_at),
        "failed_at": _dt(p.failed_at),
        "accepted_at": _dt(p.accepted_at),
        "terminated_at": _dt(p.terminated_at),
        "terminate_reason": p.terminate_reason,
        "created_at": _dt(p.created_at),
    }


def _viewer(db: Session, case: CoPropertyCase, user: User | None) -> dict | None:
    if user is None:
        return None
    self_ids = [o.id for o in case.owners if o.active and o.user_id == user.id]
    proxy_rows = db.scalars(
        select(ProxyGrant).where(ProxyGrant.case_id == case.id, ProxyGrant.proxy_user_id == user.id)
    ).all()
    proxy_map = {g.principal_owner_id: {"grant_id": g.id, "active": g.active} for g in proxy_rows}
    representable = []
    for o in case.owners:
        if not o.active:
            continue
        if o.id in self_ids:
            representable.append({"owner_id": o.id, "capacity": "self"})
        elif o.id in proxy_map and proxy_map[o.id]["active"]:
            representable.append({"owner_id": o.id, "capacity": "proxy", "grant_id": proxy_map[o.id]["grant_id"]})
    return {
        "user_id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "role": user.role.value,
        "self_owner_ids": self_ids,
        "proxy_owner_ids": [oid for oid, m in proxy_map.items() if m["active"]],
        "representable": representable,
    }


def _comparison(proposals: list[dict]) -> dict:
    def summarize(items: list[dict]) -> dict:
        paid_now = sum((Decimal(p["paid_amount"] or "0") for p in items), Decimal("0"))
        # 已接受待付款 / 已授权可接受（且无重叠）视为“走完授权即可安排”的金额
        authorized_ready = Decimal("0")
        for p in items:
            if p["status"] in ("authorized", "accepted") and not p["overlaps"]:
                authorized_ready += Decimal(p["settlement_amount"] or p["amount"] or "0")
        rows = []
        for p in items:
            if p["status"] == "paid":
                timing = f"已付款 ¥{p['paid_amount']} 到修复专户"
            elif p["status"] == "accepted":
                timing = f"和解已接受，待专户付款 ¥{p['settlement_amount']}"
            elif p["status"] == "authorized":
                timing = "授权已达成，待受托人接受和解后付款" + ("（存在重叠，被阻塞）" if p["overlaps"] else "")
            elif p["status"] == "voting":
                t = p["threshold"]
                timing = (
                    f"等待表决（人数 {t['approve_persons']}/{t['total_persons']}"
                    f"{'✓' if t['person_ok'] else '✗'}，份额 {t['approve_share']}%/{t['total_share']}%"
                    f"{'✓' if t['share_ok'] else '✗'}），当前不能付款"
                )
            elif p["status"] == "failed":
                timing = "未通过，不能付款，剩余构件/费用须重新议案"
            elif p["status"] == "terminated":
                timing = "已解约，原安排终止"
            else:
                timing = "草稿，尚未进入表决"
            rows.append(
                {
                    "proposal_no": p["proposal_no"],
                    "title": p["title"],
                    "status": p["status"],
                    "amount": p["amount"],
                    "paid_amount": p["paid_amount"],
                    "component_names": [c["component_name"] for c in p["components"]],
                    "timing": timing,
                    "remaining": p["blockers"] + p["next_steps"],
                }
            )
        return {
            "rows": rows,
            "paid_now_total": money(paid_now),
            "authorized_ready_total": money(authorized_ready),
        }

    split = [p for p in proposals if p["ballot_type"] == "component"]
    unified = [p for p in proposals if p["ballot_type"] == "unified"]
    return {"split": summarize(split), "unified": summarize(unified)}


def case_out(db: Session, case: CoPropertyCase, user: User | None = None) -> dict:
    username_map = {u.id: u.username for u in db.scalars(select(User)).all()}

    owners = []
    for o in case.owners:
        oo = owner_out(o)
        oo["username"] = username_map.get(o.user_id) if o.user_id else None
        owners.append(oo)

    proposals = [proposal_out(db, p) for p in case.proposals]
    events = []
    user_cache: dict[int, str] = {}
    for ev in case.events:
        name = None
        if ev.actor_id:
            if ev.actor_id not in user_cache:
                u = db.get(User, ev.actor_id)
                user_cache[ev.actor_id] = u.display_name if u else ""
            name = user_cache[ev.actor_id]
        events.append(
            {
                "id": ev.id,
                "proposal_id": ev.proposal_id,
                "event_type": ev.event_type,
                "detail": ev.detail,
                "actor_name": name,
                "created_at": _dt(ev.created_at),
            }
        )

    return {
        "id": case.id,
        "case_no": case.case_no,
        "building_address": case.building_address,
        "accident_date": case.accident_date.isoformat(),
        "event_desc": case.event_desc,
        "claim_id": case.claim_id,
        "roster_status": case.roster_status.value,
        "roster_version": case.roster_version,
        "frozen_at": _dt(case.frozen_at),
        "escrow_account_name": case.escrow_account_name,
        "escrow_account_no": case.escrow_account_no,
        "escrow_bank": case.escrow_bank,
        "created_at": _dt(case.created_at),
        "owners": owners,
        "components": [component_out(c) for c in case.components],
        "proxies": [proxy_out(db, g) for g in case.proxy_grants],
        "proposals": proposals,
        "corrections": [correction_out(db, c) for c in case.corrections],
        "events": events,
        "viewer": _viewer(db, case, user),
        "comparison": _comparison(proposals),
    }


def case_summary(db: Session, case: CoPropertyCase) -> dict:
    active = [o for o in case.owners if o.active]
    return {
        "id": case.id,
        "case_no": case.case_no,
        "building_address": case.building_address,
        "accident_date": case.accident_date.isoformat(),
        "roster_status": case.roster_status.value,
        "roster_version": case.roster_version,
        "owner_count": len(active),
        "component_count": len(case.components),
        "proposal_count": len(case.proposals),
    }
