"""虚构演示数据：保单（免赔 5000 / 上限 40000）、地震报案、三项损失、四个角色账号。

认可 18000、12000，第三项争议 8000（报案 10000）：
- 第三项两天后获认可时：分批先付 25000（=18000+12000-5000），再补 8000；
- 整案办理：稍后一次付 33000（=18000+12000+8000-5000，未超 40000 上限）。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from .database import Base, SessionLocal, engine
from .enums import ItemStatus, MaterialStatus, Role
from .models import Claim, LossItem, Material, Policy, User
from .services.auth import hash_password

SEED_USERS = [
    ("reporter", "张报案", Role.REPORTER, "test1234"),
    ("surveyor", "李查勘", Role.SURVEYOR, "test1234"),
    ("adjuster", "王理算", Role.ADJUSTER, "test1234"),
    ("officer_zhao", "赵复核", Role.PAY_OFFICER, "test1234"),
    ("officer_qian", "钱复核", Role.PAY_OFFICER, "test1234"),
    # 共有财产委托办理
    ("manager_chen", "陈案件", Role.CASE_MANAGER, "test1234"),
    ("owner_wang", "王大业主", Role.CO_OWNER, "test1234"),
    ("owner_li", "李二业主", Role.CO_OWNER, "test1234"),
    ("owner_zhang", "张三业主", Role.CO_OWNER, "test1234"),
    ("owner_liu", "刘四业主", Role.CO_OWNER, "test1234"),
    ("agent_zhou", "周代理", Role.CO_OWNER, "test1234"),
    ("trustee_hong", "洪修缮（受托修复方）", Role.TRUSTEE, "test1234"),
]


def seed_all(db: Session) -> None:
    users: dict[str, User] = {}
    for username, display, role, pwd in SEED_USERS:
        existing = db.scalar(select(User).where(User.username == username))
        if existing is None:
            existing = User(
                username=username,
                display_name=display,
                role=role,
                password_hash=hash_password(pwd),
            )
            db.add(existing)
        users[username] = existing
    db.flush()

    if db.scalar(select(Claim).where(Claim.claim_no == "CLM-2026-1120-01")):
        seed_coownership(db, users)
        db.commit()
        return

    policy = Policy(
        policy_no="POL-EQ-2026-0088",
        subject="成都市温江区柳城街道自建房（建筑主体及室内财产）",
        coverage_start=date(2026, 1, 1),
        coverage_end=date(2026, 12, 31),
        deductible=5000,
        limit_amount=40000,
        payee_name="张报案",
        payee_account="6222 8888 0001 2026",
    )
    db.add(policy)
    db.flush()

    event_time = datetime(2026, 11, 20, 9, 15, tzinfo=timezone.utc)
    claim = Claim(
        claim_no="CLM-2026-1120-01",
        policy_id=policy.id,
        event_time=event_time,
        event_desc="2026-11-20 里氏 6.1 级地震，房屋墙体开裂、室内家具电器及装修受损",
    )
    db.add(claim)
    db.flush()

    items_spec = [
        {
            "title": "建筑主体墙体裂缝修复",
            "category": "building",
            "claimed": 20000,
            "status": ItemStatus.RECOGNIZED,
            "approved": 18000,
            "material": "房屋安全鉴定报告、维修报价单（3 家施工队比价）",
        },
        {
            "title": "室内家具与电器损失",
            "category": "indoor",
            "claimed": 15000,
            "status": ItemStatus.RECOGNIZED,
            "approved": 12000,
            "material": "受损家具电器照片、购买发票、残值评估单",
        },
        {
            "title": "室内吊顶与墙面装修损失",
            "category": "indoor",
            "claimed": 10000,
            "status": ItemStatus.DISPUTED,
            "approved": None,
            "material": "装修合同与付款凭证（关联性与金额待核实）",
        },
    ]
    for seq, spec in enumerate(items_spec, start=1):
        item = LossItem(
            claim_id=claim.id,
            seq=seq,
            title=spec["title"],
            category=spec["category"],
            claimed_amount=spec["claimed"],
            approved_amount=spec["approved"],
            status=spec["status"],
            revision=2 if spec["approved"] is not None else 1,
            dispute_reason=("吊顶脱落与本次地震的关联性及装修现值待补证核实，暂列争议 8000 元"
                            if spec["status"] == ItemStatus.DISPUTED else None),
        )
        db.add(item)
        db.flush()
        db.add(
            Material(
                item_id=item.id,
                status=MaterialStatus.ACCEPTED,
                request_note="报案初始材料",
                file_name=f"material-item-{seq}.zip",
                file_note=spec["material"],
                review_note="随案上传" if spec["status"] == ItemStatus.RECOGNIZED else "待查勘核实",
                requested_by_id=users["reporter"].id,
                reviewed_by_id=users["surveyor"].id,
            )
        )

    seed_coownership(db, users)
    db.commit()


def seed_coownership(db: Session, users: dict[str, User]) -> None:
    """共有财产委托演示案（幂等）。

    四名业主份额 40/30/20/10；屋顶 12000 由前三人赞成 → 人数 3/4、份额 90% 双过 → 授权生效；
    外墙 8000 仅前两人赞成 → 份额 70% 虽过 2/3，但人数 2/4 不足 → 不通过；
    统一（屋顶+外墙）议案同样仅前两人赞成 → 整份等待、不能付款，与屋顶先行形成付款时点对照。
    """
    from .enums import RosterStatus
    from .models import (
        CoOwner,
        CoPropertyCase,
        CommonComponent,
        ProxyGrant,
    )
    from .schemas import ProposalCreateIn
    from .services import coownership as co_svc

    case_no = "CO-ROOF-2026"
    case = db.scalar(select(CoPropertyCase).where(CoPropertyCase.case_no == case_no))
    if case is not None:
        return

    manager = users["manager_chen"]
    case = CoPropertyCase(
        case_no=case_no,
        building_address="成都市温江区柳城共有住宅楼（屋顶与外墙为全体业主共有）",
        accident_date=date(2026, 11, 20),
        event_desc="2026-11-20 地震造成共有屋顶防水层开裂、外墙饰面脱落渗水，需委托修复方统一或分构件维修",
        roster_status=RosterStatus.FROZEN,
        roster_version=1,
        escrow_account_name="柳城住宅楼共有维修资金专户",
        escrow_account_no="5100 2026 1120 0001",
        escrow_bank="建设银行温江支行",
        created_by_id=manager.id,
    )
    db.add(case)
    db.flush()

    owner_spec = [
        ("owner_wang", "王大业主", "5101**********0011", Decimal("40")),
        ("owner_li", "李二业主", "5101**********0022", Decimal("30")),
        ("owner_zhang", "张三业主", "5101**********0033", Decimal("20")),
        ("owner_liu", "刘四业主", "5101**********0044", Decimal("10")),
    ]
    owners: dict[str, CoOwner] = {}
    for seq, (uname, name, idno, share) in enumerate(owner_spec, start=1):
        o = CoOwner(
            case_id=case.id,
            seq=seq,
            name=name,
            id_no=idno,
            share_percent=share,
            user_id=users[uname].id,
            verified=True,
            verify_note="业主已核对身份与事故日共有份额",
            active=True,
        )
        db.add(o)
        owners[uname] = o
    db.flush()

    roof = CommonComponent(
        case_id=case.id, seq=1, name="屋顶防水及结构修复", kind="roof",
        loss_amount=Decimal("12000"), note="屋面防水层重做、裂缝灌浆，三家报价比价后修复报价 12000",
    )
    wall = CommonComponent(
        case_id=case.id, seq=2, name="外墙饰面及防渗修复", kind="exterior_wall",
        loss_amount=Decimal("8000"), note="外墙空鼓饰面铲除重做、窗边防渗，修复报价 8000",
    )
    db.add_all([roof, wall])
    db.flush()

    # 代理安排：刘四(10%)委托王大；张三(20%)另向专职代理周代理授权（本人已投票时代理不得重复代表）
    db.add(ProxyGrant(
        case_id=case.id, principal_owner_id=owners["owner_liu"].id,
        proxy_user_id=users["owner_wang"].id, note="刘四年长，委托王大代为操作投票",
        active=True, created_by_id=manager.id,
    ))
    db.add(ProxyGrant(
        case_id=case.id, principal_owner_id=owners["owner_zhang"].id,
        proxy_user_id=users["agent_zhou"].id, note="张三书面委托周代理（备用）",
        active=True, created_by_id=manager.id,
    ))
    db.flush()

    trustee_name = "trustee_hong"

    # 议案一：屋顶按构件先行，前三人赞成 → 双门槛通过并自动签发授权凭证
    p_roof = co_svc.create_proposal(
        db, case.id,
        ProposalCreateIn(
            title="屋顶修复委托（按构件先行）",
            component_ids=[roof.id],
            trustee_username=trustee_name,
            note="先启动已获双门槛授权的屋顶修复，款项付入修复专户",
            open_now=True,
        ),
        manager,
    )
    for uname, okey in [("owner_wang", "owner_wang"), ("owner_li", "owner_li"), ("owner_zhang", "owner_zhang")]:
        co_svc.cast_ballot(db, p_roof.id, owners[okey].id, "approve", users[uname])

    # 议案二：外墙按构件，仅前两人赞成 → 份额 70% 达标但人数 2/4 不足 → 截止公布不通过
    p_wall = co_svc.create_proposal(
        db, case.id,
        ProposalCreateIn(
            title="外墙修复委托（按构件）",
            component_ids=[wall.id],
            trustee_username=trustee_name,
            note="仅前两名业主赞成，人数不足三分之二",
            open_now=True,
        ),
        manager,
    )
    for uname in ["owner_wang", "owner_li"]:
        co_svc.cast_ballot(db, p_wall.id, owners[uname].id, "approve", users[uname])
    co_svc.close_voting(db, p_wall.id, manager)

    # 议案三：屋顶+外墙统一委托，同样仅前两人赞成（第三人反对外墙）→ 整份不通过、只能等待
    p_all = co_svc.create_proposal(
        db, case.id,
        ProposalCreateIn(
            title="屋顶+外墙整栋统一修复委托",
            component_ids=[roof.id, wall.id],
            trustee_username=trustee_name,
            note="合并可减少合同与交接，但外墙反对会拖住已通过的屋顶；与屋顶先行形成时点对照",
            open_now=True,
        ),
        manager,
    )
    for uname in ["owner_wang", "owner_li"]:
        co_svc.cast_ballot(db, p_all.id, owners[uname].id, "approve", users[uname])
    co_svc.cast_ballot(db, p_all.id, owners["owner_zhang"].id, "oppose", users["owner_zhang"])
    co_svc.close_voting(db, p_all.id, manager)

    # 议案四：外墙 M02 未通过后，经理重新发起的表决中议案（已有王/李两票）。
    # 用 owner_zhang 登录投赞成 → 3/4 人 + 90% 份额，立即双过生效，便于直接体验逐人表决/代理/撤票。
    p_wall_revote = co_svc.create_proposal(
        db, case.id,
        ProposalCreateIn(
            title="外墙修复委托（未通过后重新征求授权·表决中）",
            component_ids=[wall.id],
            trustee_username=trustee_name,
            note="可直接用 owner_zhang 投赞成完成双门槛；也可用 owner_wang 对刘四投代理票",
            open_now=True,
        ),
        manager,
    )
    for uname in ["owner_wang", "owner_li"]:
        co_svc.cast_ballot(db, p_wall_revote.id, owners[uname].id, "approve", users[uname])


def reset_and_seed() -> None:
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_all(db)
    finally:
        db.close()


if __name__ == "__main__":
    reset_and_seed()
    print("种子数据已写入：保单 POL-EQ-2026-0088 / 报案 CLM-2026-1120-01 / 5 个角色账号")
