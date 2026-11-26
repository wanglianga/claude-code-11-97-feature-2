"""共有财产委托办理：双门槛、代理唯一性、撤票重算/生效后解约、重叠授权、
和解接受瞬间撤票竞态、事故日名册更正等全部题目演示场景的端到端测试。
"""
from __future__ import annotations

import threading
from uuid import uuid4

import pytest

from app.database import SessionLocal
from app.models import CoOwner, CoPropertyCase, MandateProposal, User
from app.services import coownership as svc


PWD = "test1234"


def login(client, username: str) -> dict:
    resp = client.post("/auth/login", json={"username": username, "password": PWD})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['token']}"}


@pytest.fixture()
def H(client):
    return {
        "manager": login(client, "manager_chen"),
        "wang": login(client, "owner_wang"),
        "li": login(client, "owner_li"),
        "zhang": login(client, "owner_zhang"),
        "liu": login(client, "owner_liu"),
        "agent": login(client, "agent_zhou"),
        "trustee": login(client, "trustee_hong"),
        "officer": login(client, "officer_zhao"),
    }


def seeded_case(client, H) -> dict:
    rows = client.get("/co/cases", headers=H["manager"]).json()
    cid = next(r["id"] for r in rows if r["case_no"] == "CO-ROOF-2026")
    return client.get(f"/co/cases/{cid}", headers=H["manager"]).json()


def owner_id(case: dict, username: str) -> int:
    return next(o["id"] for o in case["owners"] if o["username"] == username)


def proposal(case: dict, key: str) -> dict:
    # key: M01 / M02 / M03
    return next(p for p in case["proposals"] if p["proposal_no"].endswith(key))


def make_fresh_case(client, H, *, shares=("40", "30", "20", "10"), freeze=True) -> dict:
    no = f"T-{uuid4().hex[:10]}"
    body = {
        "case_no": no,
        "building_address": "测试共有楼栋",
        "accident_date": "2026-11-20",
        "freeze_roster": freeze,
        "escrow_account_name": "测试维修专户",
        "escrow_account_no": "6222-TEST-0001",
        "owners": [
            {"name": f"业主{i}", "share_percent": s, "username": u}
            for i, (s, u) in enumerate(
                zip(shares, ["owner_wang", "owner_li", "owner_zhang", "owner_liu"]), start=1
            )
        ],
        "components": [
            {"name": "屋顶", "kind": "roof", "loss_amount": "12000"},
            {"name": "外墙", "kind": "exterior_wall", "loss_amount": "8000"},
        ],
    }
    r = client.post("/co/cases", json=body, headers=H["manager"])
    assert r.status_code == 201, r.text
    return r.json()


def create_proposal(client, H, case_id, component_ids, *, open_now=True, title="测试议案"):
    r = client.post(
        f"/co/cases/{case_id}/proposals",
        json={
            "title": title,
            "component_ids": component_ids,
            "trustee_username": "trustee_hong",
            "escrow_account_name": "测试维修专户",
            "escrow_account_no": "6222-TEST-0001",
            "open_now": open_now,
        },
        headers=H["manager"],
    )
    assert r.status_code == 201, r.text
    return r.json()


def vote(client, H_token, pid, oid, choice="approve"):
    return client.post(
        f"/co/mandates/{pid}/votes", json={"owner_id": oid, "choice": choice}, headers=H_token
    )


# ---------------------------------------------------------------------------
# 1) 经典 40/30/20/10 双门槛
# ---------------------------------------------------------------------------

def test_canonical_roof_passes_wall_fails_on_headcount(client, H):
    case = seeded_case(client, H)
    assert [o["share_percent"] for o in sorted(case["owners"], key=lambda o: o["seq"])] == [
        "40.00",
        "30.00",
        "20.00",
        "10.00",
    ]

    roof = proposal(case, "M01")
    assert roof["status"] == "authorized"
    assert roof["threshold"]["approve_persons"] == 3
    assert roof["threshold"]["total_persons"] == 4
    assert roof["threshold"]["person_ok"] is True
    assert roof["threshold"]["share_ok"] is True
    assert roof["threshold"]["approve_share"] == "90.00"
    assert roof["certificate"] is not None
    assert roof["certificate"]["cert_no"].startswith("AUTH-")

    wall = proposal(case, "M02")
    assert wall["status"] == "failed"
    # 外墙份额 70% 已达 2/3，但人数只有 2/4，人数门槛不过 → 整案不通过
    assert wall["threshold"]["approve_share"] == "70.00"
    assert wall["threshold"]["share_ok"] is True
    assert wall["threshold"]["approve_persons"] == 2
    assert wall["threshold"]["person_ok"] is False
    assert wall["threshold"]["passed"] is False

    unified = proposal(case, "M03")
    assert unified["status"] == "failed"
    assert unified["threshold"]["person_ok"] is False


def test_headcount_formula_needs_3_of_4():
    # 2/3 * 4 = 2.666…，交叉相乘：2 人 -> 6 < 8 不过；3 人 -> 9 >= 8 过
    assert 2 * 3 < 4 * 2
    assert 3 * 3 >= 4 * 2


# ---------------------------------------------------------------------------
# 2) 屋顶先行：授权凭证 → 受托人接受和解 → 专户付款 闭环 + 时点比较
# ---------------------------------------------------------------------------

def test_roof_accept_settlement_and_pay_escrow_closed_loop(client, H):
    case = seeded_case(client, H)
    roof = proposal(case, "M01")
    pid = roof["id"]

    # 未接受和解前不能付款
    r = client.post(f"/co/mandates/{pid}/pay-escrow", json={}, headers=H["officer"])
    assert r.status_code == 409

    # 受托人接受和解，金额为屋顶费用快照 12000
    r = client.post(f"/co/mandates/{pid}/accept-settlement", json={}, headers=H["trustee"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "accepted"
    assert r.json()["settlement_amount"] == "12000.00"

    # 只有付款复核员能付款，业主不行
    r = client.post(f"/co/mandates/{pid}/pay-escrow", json={}, headers=H["wang"])
    assert r.status_code == 403

    r = client.post(
        f"/co/mandates/{pid}/pay-escrow", json={"gateway_outcome": "success"}, headers=H["officer"]
    )
    assert r.status_code == 200, r.text
    pay = r.json()
    assert pay["status"] == "succeeded"
    assert pay["amount"] == "12000.00"
    assert pay["escrow_account_no"] == "5100 2026 1120 0001"

    # 重复付款被拒绝
    r = client.post(f"/co/mandates/{pid}/pay-escrow", json={}, headers=H["officer"])
    assert r.status_code == 409

    updated = client.get(f"/co/cases/{case['id']}", headers=H["manager"]).json()
    paid_roof = proposal(updated, "M01")
    assert paid_roof["status"] == "paid"
    # 分开委托路径：屋顶 12000 已可先行支付；外墙仍未通过、剩余 8000 待重新议案
    assert updated["comparison"]["split"]["paid_now_total"] == "12000.00"
    wall_row = next(r for r in updated["comparison"]["split"]["rows"] if "外墙" in r["title"])
    assert wall_row["status"] == "failed"
    assert any("重新" in x or "未达双门槛" in x for x in wall_row["remaining"])
    # 统一委托仍失败、0 付款，整栋（含屋顶）都在等待
    assert updated["comparison"]["unified"]["paid_now_total"] == "0.00"
    assert updated["comparison"]["unified"]["rows"][0]["status"] == "failed"


def test_declined_escrow_payment_can_retry(client, H):
    case = seeded_case(client, H)
    pid = proposal(case, "M01")["id"]
    client.post(f"/co/mandates/{pid}/accept-settlement", json={}, headers=H["trustee"])
    r = client.post(
        f"/co/mandates/{pid}/pay-escrow", json={"gateway_outcome": "decline"}, headers=H["officer"]
    )
    assert r.status_code == 200
    assert r.json()["status"] == "declined"
    # 被明确拒绝不形成成功付款，可重新发起
    r = client.post(
        f"/co/mandates/{pid}/pay-escrow", json={"gateway_outcome": "success"}, headers=H["officer"]
    )
    assert r.status_code == 200
    assert r.json()["status"] == "succeeded"


# ---------------------------------------------------------------------------
# 3) 生效前撤票重算门槛
# ---------------------------------------------------------------------------

def test_pre_effect_withdraw_recalculates(client, H):
    case = make_fresh_case(client, H)
    roof_id = case["components"][0]["id"]
    p = create_proposal(client, H, case["id"], [roof_id])
    pid = p["id"]
    w = owner_id(case, "owner_wang")
    l = owner_id(case, "owner_li")
    z = owner_id(case, "owner_zhang")

    assert vote(client, H["wang"], pid, w).status_code == 200
    assert vote(client, H["li"], pid, l).status_code == 200
    cur = client.get(f"/co/cases/{case['id']}", headers=H["manager"]).json()
    pp = next(x for x in cur["proposals"] if x["id"] == pid)
    assert pp["status"] == "voting"
    assert pp["threshold"]["approve_persons"] == 2

    # 李二生效前撤票 → 门槛重算为 1 人
    r = client.post(f"/co/mandates/{pid}/withdraw", json={"owner_id": l}, headers=H["li"])
    assert r.status_code == 200, r.text
    assert r.json()["result"]["mode"] == "recalculated"
    assert r.json()["result"]["threshold"]["approve_persons"] == 1

    # 李二可以重新赞成；随后张三加入，3/4 + 90% 双过 → 生效
    assert vote(client, H["li"], pid, l).status_code == 200
    r = vote(client, H["zhang"], pid, z)
    assert r.status_code == 200
    assert r.json()["status"] == "authorized"


def test_non_representative_cannot_vote(client, H):
    case = make_fresh_case(client, H)
    roof_id = case["components"][0]["id"]
    pid = create_proposal(client, H, case["id"], [roof_id])["id"]
    w = owner_id(case, "owner_wang")
    # 周代理没有王大的代理授权 → 403
    r = vote(client, H["agent"], pid, w)
    assert r.status_code == 403


# ---------------------------------------------------------------------------
# 4) 本人 + 代理：同一人可投两种身份，但代理只能代表同一业主一次
# ---------------------------------------------------------------------------

def test_self_and_proxy_vote_and_single_representation(client, H):
    case = seeded_case(client, H)
    wall_id = next(c["id"] for c in case["components"] if c["kind"] == "exterior_wall")
    # 在已冻结种子案上新建一个外墙议案（旧外墙案已 failed，不构成占用）
    p = create_proposal(client, H, case["id"], [wall_id], title="代理演示议案")
    pid = p["id"]
    w = owner_id(case, "owner_wang")
    z = owner_id(case, "owner_zhang")
    liu = owner_id(case, "owner_liu")

    # 周代理凭授权代张三投票
    r = vote(client, H["agent"], pid, z, "approve")
    assert r.status_code == 200, r.text
    ballots = r.json()["ballots"]
    zb = next(b for b in ballots if b["owner_id"] == z)
    assert zb["capacity"] == "proxy"
    assert zb["voter_username"] == "agent_zhou"

    # 张三本人再投 → 同一业主被重复代表，拒绝
    r = vote(client, H["zhang"], pid, z, "approve")
    assert r.status_code == 409
    assert "只能代表同一业主一次" in r.json()["detail"]

    # 王大同一账号：先投本人票，再凭代理授权代刘四投代理票（不同业主，均有效）
    assert vote(client, H["wang"], pid, w, "approve").status_code == 200
    r = vote(client, H["wang"], pid, liu, "oppose")
    assert r.status_code == 200, r.text
    lb = next(b for b in r.json()["ballots"] if b["owner_id"] == liu)
    assert lb["capacity"] == "proxy"
    assert lb["voter_username"] == "owner_wang"

    # 刘四本人再投 → 已被代理代表，拒绝（409，可能是重复代表或已生效，二者都阻止重复计票）
    r = vote(client, H["liu"], pid, liu, "approve")
    assert r.status_code == 409

    fresh = client.get(f"/co/cases/{case['id']}", headers=H["manager"]).json()
    pp = next(x for x in fresh["proposals"] if x["id"] == pid)
    active = [b for b in pp["ballots"] if b["status"] == "active"]
    # 张三、王大、刘四各恰好一票，没有因本人+代理重复计数
    assert len([b for b in active if b["owner_id"] == z]) == 1
    assert len([b for b in active if b["owner_id"] == liu]) == 1
    # 张三20 + 王大40 = 60 赞成份额；刘四为反对，不重复计入
    assert pp["threshold"]["approve_share"] == "60.00"


def test_duplicate_active_proxy_grant_rejected(client, H):
    case = seeded_case(client, H)
    liu = owner_id(case, "owner_liu")
    r = client.post(
        f"/co/cases/{case['id']}/proxies",
        json={"owner_id": liu, "proxy_username": "agent_zhou"},
        headers=H["manager"],
    )
    assert r.status_code == 409


# ---------------------------------------------------------------------------
# 5) 生效后退出 → 解约处理，不抹掉原投票
# ---------------------------------------------------------------------------

def test_post_effect_exit_preserves_ballot(client, H):
    case = seeded_case(client, H)
    roof = proposal(case, "M01")
    pid = roof["id"]
    z = owner_id(case, "owner_zhang")

    r = client.post(
        f"/co/mandates/{pid}/withdraw", json={"owner_id": z, "reason": "业主张三反悔"}, headers=H["zhang"]
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["result"]["mode"] == "termination"
    assert body["result"]["ballot_preserved"] is True
    pp = body["proposal"]
    zb = next(b for b in pp["ballots"] if b["owner_id"] == z)
    assert zb["status"] == "active" and zb["choice"] == "approve"
    assert len(pp["exits"]) == 1

    exit_id = pp["exits"][0]["id"]
    r = client.post(
        f"/co/exits/{exit_id}/process",
        json={"handling_note": "按共有委托解约条款登记，后续权利义务清算", "terminate": False},
        headers=H["manager"],
    )
    assert r.status_code == 200
    assert r.json()["status"] == "processed"

    # 原始凭证仍在
    again = client.get(f"/co/cases/{case['id']}", headers=H["manager"]).json()
    assert proposal(again, "M01")["certificate"] is not None


def test_terminate_releases_overlap_but_keeps_history(client, H):
    case = seeded_case(client, H)
    roof = proposal(case, "M01")
    pid = roof["id"]
    r = client.post(
        f"/co/mandates/{pid}/terminate", json={"reason": "并入整栋统一委托，原屋顶委托解约"},
        headers=H["manager"],
    )
    assert r.status_code == 200
    assert r.json()["status"] == "terminated"
    # 原投票与凭证保留
    assert r.json()["certificate"] is not None
    assert len([b for b in r.json()["ballots"] if b["status"] == "active"]) == 3


# ---------------------------------------------------------------------------
# 6) 已生效屋顶又纳入整栋：重叠阻断接受/付款；解约释放后整栋可成交
# ---------------------------------------------------------------------------

def test_overlap_blocks_whole_until_roof_terminated(client, H):
    case = seeded_case(client, H)
    roof_comp = case["components"][0]["id"]
    wall_comp = case["components"][1]["id"]
    roof_pid = proposal(case, "M01")["id"]
    w = owner_id(case, "owner_wang")
    l = owner_id(case, "owner_li")
    z = owner_id(case, "owner_zhang")

    whole = create_proposal(
        client, H, case["id"], [roof_comp, wall_comp], title="整栋委托（含已生效屋顶）"
    )
    wid = whole["id"]
    for tok, oid in [(H["wang"], w), (H["li"], l), (H["zhang"], z)]:
        assert vote(client, tok, wid, oid).status_code == 200
    authed = client.get(f"/co/cases/{case['id']}", headers=H["manager"]).json()
    whole_p = next(x for x in authed["proposals"] if x["id"] == wid)
    assert whole_p["status"] == "authorized"
    assert whole_p["overlaps"], "应检出与已生效屋顶委托的构件重叠"

    # 受托人接受整栋和解 → 因屋顶重叠被硬拒绝
    r = client.post(f"/co/mandates/{wid}/accept-settlement", json={}, headers=H["trustee"])
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert isinstance(detail, dict) and detail["overlaps"]
    assert any(o["component_name"].startswith("屋顶") for o in detail["overlaps"])

    # 先对原屋顶委托办理解约，释放占用
    r = client.post(
        f"/co/mandates/{roof_pid}/terminate", json={"reason": "由整栋委托统一承接"}, headers=H["manager"]
    )
    assert r.status_code == 200

    # 整栋现在可以接受和解并支付 20000（屋顶12000+外墙8000，不重复占用）
    r = client.post(f"/co/mandates/{wid}/accept-settlement", json={}, headers=H["trustee"])
    assert r.status_code == 200, r.text
    assert r.json()["settlement_amount"] == "20000.00"
    r = client.post(f"/co/mandates/{wid}/pay-escrow", json={}, headers=H["officer"])
    assert r.status_code == 200
    assert r.json()["amount"] == "20000.00"
    assert r.json()["status"] == "succeeded"


def test_pay_time_overlap_recheck_blocks_escrow(client, H):
    """已接受的屋顶委托在付款前，另一份整栋委托先生效造成重叠 → 付款前复核拦截。"""
    case = seeded_case(client, H)
    roof_comp = case["components"][0]["id"]
    wall_comp = case["components"][1]["id"]
    roof_pid = proposal(case, "M01")["id"]
    w = owner_id(case, "owner_wang")
    l = owner_id(case, "owner_li")
    z = owner_id(case, "owner_zhang")

    r = client.post(f"/co/mandates/{roof_pid}/accept-settlement", json={}, headers=H["trustee"])
    assert r.status_code == 200

    whole = create_proposal(client, H, case["id"], [roof_comp, wall_comp], title="后生效整栋委托")
    wid = whole["id"]
    for tok, oid in [(H["wang"], w), (H["li"], l), (H["zhang"], z)]:
        vote(client, tok, wid, oid)
    # 整栋授权生效（允许并存授权，但重叠被标记）
    fresh = client.get(f"/co/cases/{case['id']}", headers=H["manager"]).json()
    assert next(x for x in fresh["proposals"] if x["id"] == wid)["status"] == "authorized"

    # 此时支付屋顶专户 → 付款前无重叠复核失败，收款不得指向重叠授权范围
    r = client.post(f"/co/mandates/{roof_pid}/pay-escrow", json={}, headers=H["officer"])
    assert r.status_code == 409
    assert isinstance(r.json()["detail"], dict) and r.json()["detail"]["overlaps"]


# ---------------------------------------------------------------------------
# 7) 和解接受瞬间撤票：两种提交顺序都安全 + 真实并发
# ---------------------------------------------------------------------------

def test_withdraw_right_before_accept_becomes_exit_and_accept_ok(client, H):
    case = seeded_case(client, H)
    pid = proposal(case, "M01")["id"]
    z = owner_id(case, "owner_zhang")

    # 撤票请求先拿到行锁：因授权已生效，转为解约案件，不删票、不降级
    r = client.post(f"/co/mandates/{pid}/withdraw", json={"owner_id": z}, headers=H["zhang"])
    assert r.json()["result"]["mode"] == "termination"
    # 和解接受随后仍可成立（退出走解约，不回溯否定授权）
    r = client.post(f"/co/mandates/{pid}/accept-settlement", json={}, headers=H["trustee"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "accepted"


def test_accept_first_then_withdraw_is_termination(client, H):
    case = seeded_case(client, H)
    pid = proposal(case, "M01")["id"]
    z = owner_id(case, "owner_zhang")
    assert client.post(f"/co/mandates/{pid}/accept-settlement", json={}, headers=H["trustee"]).status_code == 200
    r = client.post(f"/co/mandates/{pid}/withdraw", json={"owner_id": z}, headers=H["zhang"])
    assert r.status_code == 200
    assert r.json()["result"]["mode"] == "termination"
    assert r.json()["proposal"]["status"] == "accepted"


def test_concurrent_accept_and_withdraw_no_lost_update(client):
    # client fixture 已 reset_and_seed；这里直接用独立会话 + 行锁制造真实并发
    db = SessionLocal()
    try:
        case = db.query(CoPropertyCase).filter_by(case_no="CO-ROOF-2026").one()
        pid = db.query(MandateProposal).filter_by(case_id=case.id).order_by(MandateProposal.id).first().id
        zhang = db.query(User).filter_by(username="owner_zhang").one()
        z_owner = db.query(CoOwner).filter_by(case_id=case.id, user_id=zhang.id).one()
        trustee = db.query(User).filter_by(username="trustee_hong").one()
        oid = z_owner.id
    finally:
        db.close()

    barrier = threading.Barrier(2)
    errors: list[Exception] = []

    def do_accept():
        s = SessionLocal()
        try:
            barrier.wait()
            svc.accept_settlement(s, pid, trustee, None)
        except Exception as e:  # noqa: BLE001
            errors.append(e)
        finally:
            s.close()

    def do_withdraw():
        s = SessionLocal()
        try:
            barrier.wait()
            svc.withdraw_or_exit(s, pid, oid, zhang, "并发瞬间撤票")
        except Exception as e:  # noqa: BLE001
            errors.append(e)
        finally:
            s.close()

    t1 = threading.Thread(target=do_accept)
    t2 = threading.Thread(target=do_withdraw)
    t1.start(); t2.start(); t1.join(timeout=30); t2.join(timeout=30)
    assert not t1.is_alive() and not t2.is_alive(), "并发事务未在超时内完成（可能死锁）"
    assert not errors, [str(e) for e in errors]

    chk = SessionLocal()
    try:
        p = chk.get(MandateProposal, pid)
        assert p.status.value == "accepted"  # 接受终成立
        ballot = next(b for b in p.ballots if b.owner_id == oid)
        assert ballot.status.value == "active" and ballot.choice.value == "approve"  # 原票未被抹掉
        assert len(p.exits) >= 1  # 瞬间撤票落入解约处理
    finally:
        chk.close()


# ---------------------------------------------------------------------------
# 8) 事故日名册：冻结后不得直接改；争议先裁定；更正后重算门槛
# ---------------------------------------------------------------------------

def test_frozen_roster_direct_edit_blocked(client, H):
    case = seeded_case(client, H)
    w = owner_id(case, "owner_wang")
    r = client.patch(f"/co/owners/{w}", json={"share_percent": "99"}, headers=H["manager"])
    assert r.status_code == 409


def test_roster_dispute_must_be_ruled_before_vote(client, H):
    case = seeded_case(client, H)
    wall_id = next(c["id"] for c in case["components"] if c["kind"] == "exterior_wall")
    pid = create_proposal(client, H, case["id"], [wall_id], title="争议名册测试议案")["id"]
    l = owner_id(case, "owner_li")

    # 业主对身份/份额提出异议（更正）→ 名册 disputed
    r = client.post(
        f"/co/cases/{case['id']}/corrections",
        json={
            "kind": "owner_identity",
            "target_owner_id": l,
            "reason": "李二认为证件号登记有误",
            "payload": {"new_name": "李二业主"},
        },
        headers=H["li"],
    )
    assert r.status_code == 201, r.text
    cid_corr = r.json()["id"]
    disputed = client.get(f"/co/cases/{case['id']}", headers=H["manager"]).json()
    assert disputed["roster_status"] == "disputed"

    # 争议期间禁止表决
    assert vote(client, H["li"], pid, l).status_code == 409

    # 裁定驳回 → 名册恢复 frozen，可继续表决
    r = client.post(
        f"/co/corrections/{cid_corr}/rule",
        json={"approve": False, "ruling_note": "证件无误，驳回异议"},
        headers=H["manager"],
    )
    assert r.status_code == 200
    assert r.json()["roster_status"] == "frozen"
    assert vote(client, H["li"], pid, l).status_code == 200


def test_roster_correction_remove_owner_recomputes_to_pass(client, H):
    """事后过户被误列入事故日名册：经裁定剔除并再平衡份额后，分母 4→3，2 人即可达人数门槛。"""
    case = seeded_case(client, H)
    wall_id = next(c["id"] for c in case["components"] if c["kind"] == "exterior_wall")
    pid = create_proposal(client, H, case["id"], [wall_id], title="名册更正后重算议案")["id"]
    w = owner_id(case, "owner_wang")
    l = owner_id(case, "owner_li")
    z = owner_id(case, "owner_zhang")
    liu = owner_id(case, "owner_liu")

    vote(client, H["wang"], pid, w)
    vote(client, H["li"], pid, l)
    before = next(x for x in client.get(f"/co/cases/{case['id']}", headers=H["manager"]).json()["proposals"] if x["id"] == pid)
    assert before["status"] == "voting"
    assert before["threshold"]["person_ok"] is False  # 2/4

    # 裁定：刘四系事故后过户的新业主，误列入事故日名册；其 10% 调整给张三（20→30），份额仍合计 100
    r = client.post(
        f"/co/cases/{case['id']}/corrections",
        json={
            "kind": "remove_owner",
            "target_owner_id": liu,
            "reason": "经查不动产登记，刘四为 2026-12 月事故后过户取得，事故日并非业主，不享有该事故投票权",
            "payload": {"share_updates": [{"owner_id": z, "share_percent": "30"}]},
        },
        headers=H["manager"],
    )
    assert r.status_code == 201, r.text
    corr_id = r.json()["id"]
    r = client.post(
        f"/co/corrections/{corr_id}/rule",
        json={"approve": True, "ruling_note": "以事故日不动产登记簿为准，裁定剔除刘四并更正份额"},
        headers=H["manager"],
    )
    assert r.status_code == 200, r.text

    after_case = client.get(f"/co/cases/{case['id']}", headers=H["manager"]).json()
    assert after_case["roster_status"] == "frozen"
    assert after_case["roster_version"] == 2
    after = next(x for x in after_case["proposals"] if x["id"] == pid)
    # 在册业主变为 3 人，王+李 2 人赞成 → 2/3 人数达标；份额 70/100 达标 → 自动生效
    assert after["threshold"]["total_persons"] == 3
    assert after["threshold"]["approve_persons"] == 2
    assert after["status"] == "authorized"
    assert after["certificate"]["roster_version"] == 2


def test_share_total_must_remain_100_after_correction(client, H):
    case = seeded_case(client, H)
    liu = owner_id(case, "owner_liu")
    r = client.post(
        f"/co/cases/{case['id']}/corrections",
        json={
            "kind": "owner_share",
            "target_owner_id": liu,
            "reason": "仅提高刘四份额而不再平衡，应被拒绝",
            "payload": {"new_share_percent": "20"},
        },
        headers=H["manager"],
    )
    corr_id = r.json()["id"]
    r = client.post(
        f"/co/corrections/{corr_id}/rule",
        json={"approve": True, "ruling_note": "试裁定"},
        headers=H["manager"],
    )
    assert r.status_code == 409
    assert "100%" in r.json()["detail"]


# ---------------------------------------------------------------------------
# 9) 身份核对
# ---------------------------------------------------------------------------

def test_owner_identity_verification(client, H):
    case = make_fresh_case(client, H)
    w = owner_id(case, "owner_wang")
    r = client.post(f"/co/owners/{w}/verify", json={"confirmed": True}, headers=H["wang"])
    assert r.status_code == 200
    ow = next(o for o in r.json()["owners"] if o["id"] == w)
    assert ow["verified"] is True


# ---------------------------------------------------------------------------
# 10) 议案编辑：草稿可改范围；已有有效票后不得改构件条款
# ---------------------------------------------------------------------------

def test_proposal_edit_draft_scope(client, H):
    case = make_fresh_case(client, H)
    roof_id, wall_id = case["components"][0]["id"], case["components"][1]["id"]
    # 建草稿（不立即开启）
    p = create_proposal(client, H, case["id"], [roof_id], open_now=False, title="草稿议案")
    assert p["status"] == "draft"
    # 草稿可改为屋顶+外墙 → 自动变 unified，金额 20000
    r = client.patch(
        f"/co/mandates/{p['id']}",
        json={"title": "改后的整栋议案", "component_ids": [roof_id, wall_id]},
        headers=H["manager"],
    )
    assert r.status_code == 200, r.text
    assert r.json()["ballot_type"] == "unified"
    assert r.json()["amount"] == "20000.00"
    # 开启后可正常表决
    assert client.post(f"/co/mandates/{p['id']}/open", headers=H["manager"]).status_code == 200


def test_proposal_scope_locked_after_active_ballot(client, H):
    case = make_fresh_case(client, H)
    roof_id, wall_id = case["components"][0]["id"], case["components"][1]["id"]
    p = create_proposal(client, H, case["id"], [roof_id])
    w = owner_id(case, "owner_wang")
    assert vote(client, H["wang"], p["id"], w).status_code == 200
    # 已有有效票，变更构件范围 → 409
    r = client.patch(
        f"/co/mandates/{p['id']}", json={"component_ids": [roof_id, wall_id]}, headers=H["manager"]
    )
    assert r.status_code == 409
    # 但标题等非条款字段仍可编辑
    r = client.patch(f"/co/mandates/{p['id']}", json={"title": "仅改标题"}, headers=H["manager"])
    assert r.status_code == 200 and r.json()["title"] == "仅改标题"
