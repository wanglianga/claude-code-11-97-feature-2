import enum


class Role(str, enum.Enum):
    REPORTER = "reporter"        # 报案人
    SURVEYOR = "surveyor"        # 查勘员
    ADJUSTER = "adjuster"        # 理算员
    PAY_OFFICER = "pay_officer"  # 付款复核员
    CASE_MANAGER = "case_manager"  # 案件经理（登记共有业主名册/构件/议案、裁定名册更正）
    CO_OWNER = "co_owner"        # 共有业主（核对身份份额、表决、退出）
    TRUSTEE = "trustee"          # 受托修复方/受托人（接受授权范围内的和解）


class ItemStatus(str, enum.Enum):
    SUBMITTED = "submitted"          # 已上传，待查勘
    RECOGNIZED = "recognized"        # 查勘认可（认可金额确定）
    DISPUTED = "disputed"            # 有争议，待补证/报价
    RECOGNIZED_AFTER_DISPUTE = "recognized_after_dispute"  # 争议后补证获认可


class MaterialStatus(str, enum.Enum):
    PENDING = "pending"        # 待补证
    SUBMITTED = "submitted"    # 已补交，待审核
    ACCEPTED = "accepted"      # 审核通过
    REJECTED = "rejected"      # 审核不通过


class OfferStatus(str, enum.Enum):
    OPEN = "open"              # 待报案人接受
    ACCEPTED = "accepted"      # 已接受
    REJECTED = "rejected"      # 已拒绝
    CONFLICTED = "conflicted"  # 接受期间认可金额变化，报价冲突失效


class BatchStatus(str, enum.Enum):
    PENDING_ACCEPTANCE = "pending_acceptance"  # 待报案人接受
    ACCEPTED = "accepted"                      # 已接受，待付款
    PAID = "paid"                              # 全部款项支付成功
    CANCELLED = "cancelled"                    # 作废（冲突后重建）


class PaymentStatus(str, enum.Enum):
    LOCKED = "locked"                  # 已锁定待支付（占用事故额度）
    SUBMITTED_UNKNOWN = "submitted_unknown"  # 已提交，结果未知（回执丢失）
    SUCCEEDED = "succeeded"            # 支付成功
    DECLINED = "declined"              # 明确拒绝
    TIMED_OUT = "timed_out"            # 提交超时（结果未知，不重新生成付款）


class CorrectionStatus(str, enum.Enum):
    OPEN = "open"          # 待人工处理
    PROCESSED = "processed"  # 已处理


class GatewayOutcome(str, enum.Enum):
    SUCCESS = "success"                # 成功并即时返回回执
    SUCCESS_RECEIPT_LOST = "success_receipt_lost"  # 成功但响应丢失
    LATE_SUCCESS = "late_success"      # 首次结果未知，稍后查询成功
    DECLINE = "decline"                # 明确拒绝


# ---------------------------------------------------------------------------
# 共有财产委托办理
# ---------------------------------------------------------------------------

class RosterStatus(str, enum.Enum):
    DRAFT = "draft"        # 名册登记中，案件经理可直接增删改
    FROZEN = "frozen"      # 已冻结为事故日名册，作为表决依据
    DISPUTED = "disputed"  # 存在待裁定的名册异议/更正，须先裁定，期间禁止表决


class CorrectionKind(str, enum.Enum):
    OWNER_IDENTITY = "owner_identity"  # 更正业主身份信息
    OWNER_SHARE = "owner_share"        # 更正共有份额（可同时更正身份）
    ADD_OWNER = "add_owner"            # 补登遗漏的事故日业主
    REMOVE_OWNER = "remove_owner"      # 剔除不属于事故日名册的登记


class RosterCorrectionStatus(str, enum.Enum):
    PENDING = "pending"    # 待裁定（名册进入 disputed）
    APPROVED = "approved"  # 裁定成立，已更正冻结名册并升版本
    REJECTED = "rejected"  # 裁定驳回，原名册不变


class MandateStatus(str, enum.Enum):
    DRAFT = "draft"                # 议案编辑中
    VOTING = "voting"              # 表决中（未达双门槛）
    AUTHORIZED = "authorized"      # 人数与份额双 ≥ 2/3，授权生效，已签发凭证
    FAILED = "failed"              # 截止表决仍未达双门槛（未通过）
    ACCEPTED = "accepted"          # 受托人已在授权范围内接受和解
    PAID = "paid"                  # 修复专户已收到款项
    TERMINATED = "terminated"      # 解约终止（生效后退出/合并替代，原投票与凭证保留）


class BallotChoice(str, enum.Enum):
    APPROVE = "approve"  # 赞成委托
    OPPOSE = "oppose"    # 明确反对


class BallotStatus(str, enum.Enum):
    ACTIVE = "active"        # 当前有效票（计入门槛）
    WITHDRAWN = "withdrawn"  # 生效前撤票（不再计入，保留撤票痕迹，门槛重算）
    VOIDED = "voided"        # 因事故日名册更正剔除该业主而作废


class VoteCapacity(str, enum.Enum):
    SELF = "self"    # 本人票
    PROXY = "proxy"  # 代理票


class ExitStatus(str, enum.Enum):
    REQUESTED = "requested"    # 生效后业主申请退出，待解约处理
    PROCESSED = "processed"    # 已登记解约处理结论


class EscrowPayStatus(str, enum.Enum):
    SUCCEEDED = "succeeded"  # 已付入修复专户
    DECLINED = "declined"    # 模拟网关拒绝，可重新发起
