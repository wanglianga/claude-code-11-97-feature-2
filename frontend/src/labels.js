export const ITEM_STATUS = {
  submitted: ['待查勘', 'tag-gray'],
  recognized: ['已认可', 'tag-green'],
  disputed: ['争议中', 'tag-red'],
  recognized_after_dispute: ['争议后认可', 'tag-green'],
}

export const MATERIAL_STATUS = {
  pending: ['待补证', 'tag-red'],
  submitted: ['已提交待审核', 'tag-amber'],
  accepted: ['审核通过', 'tag-green'],
  rejected: ['审核不通过', 'tag-red'],
}

export const OFFER_STATUS = {
  open: ['待接受', 'tag-amber'],
  accepted: ['已接受', 'tag-green'],
  rejected: ['已拒绝', 'tag-gray'],
  conflicted: ['冲突失效', 'tag-red'],
}

export const BATCH_STATUS = {
  pending_acceptance: ['待接受', 'tag-amber'],
  accepted: ['待付款', 'tag-blue'],
  paid: ['已付清', 'tag-green'],
  cancelled: ['已作废', 'tag-gray'],
}

export const PAYMENT_STATUS = {
  locked: ['已锁定', 'tag-amber'],
  submitted_unknown: ['支付结果未知', 'tag-amber'],
  timed_out: ['提交超时·结果未知', 'tag-amber'],
  succeeded: ['支付成功', 'tag-green'],
  declined: ['网关拒绝', 'tag-red'],
}

export const STAGE = {
  survey_pending: '查勘理算中',
  awaiting_evidence: '待补证',
  awaiting_acceptance: '待接受',
  awaiting_payment: '待付款',
  payment_unknown: '支付结果未知',
  in_progress: '部分履行中',
  completed: '已完成',
}

export const GATEWAY_OPTIONS = [
  { value: 'success', label: '即时成功并返回回执' },
  { value: 'success_receipt_lost', label: '成功但响应丢失（稍后查询成功）' },
  { value: 'late_success', label: '提交超时，第二次查询才成功' },
  { value: 'decline', label: '网关明确拒绝' },
]

export function tag(map, key) {
  const entry = map[key] || [key, 'tag-gray']
  return { text: entry[0], cls: entry[1] }
}

// ---------------------------------------------------------------------------
// 共有财产委托办理
// ---------------------------------------------------------------------------

export const ROSTER_STATUS = {
  draft: ['名册登记中', 'tag-gray'],
  frozen: ['事故日名册已冻结', 'tag-blue'],
  disputed: ['名册争议待裁定', 'tag-red'],
}

export const MANDATE_STATUS = {
  draft: ['议案草稿', 'tag-gray'],
  voting: ['逐人表决中', 'tag-amber'],
  authorized: ['双门槛达成·已授权', 'tag-purple'],
  failed: ['未达双门槛·不通过', 'tag-red'],
  accepted: ['受托人已接受和解', 'tag-blue'],
  paid: ['修复专户已收款', 'tag-green'],
  terminated: ['解约终止', 'tag-gray'],
}

export const CORRECTION_KIND = {
  owner_identity: '更正业主身份',
  owner_share: '更正共有份额',
  add_owner: '补登遗漏业主',
  remove_owner: '剔除误登业主',
}

export const CORRECTION_STATUS = {
  pending: ['待裁定', 'tag-amber'],
  approved: ['裁定成立·已更正', 'tag-green'],
  rejected: ['裁定驳回', 'tag-red'],
}

export const BALLOT_STATUS = {
  active: ['有效票', 'tag-green'],
  withdrawn: ['生效前已撤票', 'tag-gray'],
  voided: ['名册更正作废', 'tag-red'],
}

export const CAPACITY = {
  self: '本人票',
  proxy: '代理票',
}

export const EXIT_STATUS = {
  requested: ['退出待解约处理', 'tag-amber'],
  processed: ['已解约处理', 'tag-green'],
}

export const COMPONENT_KIND = {
  roof: '屋顶',
  exterior_wall: '外墙',
  other: '其他构件',
}
