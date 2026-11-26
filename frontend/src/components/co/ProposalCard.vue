<template>
  <div class="sub-card mandate-card">
    <div style="display:flex; gap:8px; align-items:center; flex-wrap:wrap">
      <strong>{{ p.proposal_no }}《{{ p.title }}》</strong>
      <span class="tag" :class="tag(MANDATE_STATUS, p.status).cls">{{ tag(MANDATE_STATUS, p.status).text }}</span>
      <span class="tag tag-gray">{{ p.ballot_type === 'unified' ? '合并/统一委托' : '按构件委托' }}</span>
      <span class="muted">受托方：{{ p.trustee_name || '未指定' }}</span>
    </div>

    <!-- 草稿编辑 -->
    <div v-if="p.status === 'draft' && auth.role === 'case_manager'" class="draft-edit">
      <label class="field">议案标题<input v-model="edit.title" /></label>
      <div class="field">
        构件范围（≥2 个自动成为统一委托）：
        <label v-for="c in caseData.components" :key="c.id" style="display:inline-block; margin:2px 12px 2px 0">
          <input type="checkbox" :value="c.id" v-model="edit.component_ids" style="width:auto" />
          {{ c.name }}（¥{{ c.loss_amount }}）
        </label>
      </div>
      <button class="secondary" @click="saveEdit">保存编辑</button>
      <button @click="openProposal">开启表决</button>
    </div>
    <div v-else-if="p.status === 'draft'" class="muted" style="margin-top:6px">议案草稿，等待案件经理开启表决。</div>

    <!-- 范围与金额 -->
    <table style="margin-top:8px">
      <thead><tr><th>纳入构件</th><th style="width:160px">费用快照</th></tr></thead>
      <tbody>
        <tr v-for="c in p.components" :key="c.component_id">
          <td>{{ c.component_name }}</td>
          <td class="num">¥{{ c.amount_snapshot }}</td>
        </tr>
        <tr><td><strong>委托费用合计 / 和解金额</strong></td><td class="num"><strong>¥{{ p.settlement_amount || p.amount }}</strong></td></tr>
      </tbody>
    </table>
    <p class="muted" style="margin:6px 0">
      修复专户：{{ p.escrow_account_name }} / <span class="num">{{ p.escrow_account_no }}</span>
      <span v-if="p.escrow_bank">（{{ p.escrow_bank }}）</span>
      <span v-if="p.paid_amount !== '0.00'" class="tag tag-green" style="margin-left:8px">已到账 ¥{{ p.paid_amount }}</span>
    </p>

    <!-- 双门槛 -->
    <div class="threshold-grid">
      <div class="threshold-box" :class="{ ok: p.threshold.person_ok, bad: !p.threshold.person_ok }">
        <div class="th-head">
          业主人数门槛
          <span>{{ p.threshold.person_ok ? '✓ 达标' : '✗ 不足' }}</span>
        </div>
        <div class="bar"><div class="bar-fill" :style="{ width: barW(p.threshold.approve_persons, p.threshold.total_persons) }"></div><div class="bar-mark"></div></div>
        <div class="th-num">{{ p.threshold.approve_persons }} / {{ p.threshold.total_persons }} 人赞成（须 ≥ {{ p.threshold.required_persons }} 人，即 2/3）</div>
      </div>
      <div class="threshold-box" :class="{ ok: p.threshold.share_ok, bad: !p.threshold.share_ok }">
        <div class="th-head">
          共有份额门槛
          <span>{{ p.threshold.share_ok ? '✓ 达标' : '✗ 不足' }}</span>
        </div>
        <div class="bar"><div class="bar-fill" :style="{ width: barW(p.threshold.approve_share, p.threshold.total_share) }"></div><div class="bar-mark"></div></div>
        <div class="th-num">{{ p.threshold.approve_share }}% / {{ p.threshold.total_share }}% 份额赞成（须 ≥ 66.67%）</div>
      </div>
    </div>
    <div v-if="p.status === 'voting'" class="verdict" :class="p.threshold.passed ? 'ok' : 'wait'">
      {{ p.threshold.passed ? '双门槛已达成，议案应已自动生效' : '双门槛须同时满足：当前' + (p.threshold.person_ok ? '人数达标、' : '人数不足、') + (p.threshold.share_ok ? '份额达标' : '份额不足') }}
    </div>

    <!-- 重叠警示 -->
    <div v-if="p.overlaps && p.overlaps.length" class="conflict-box">
      <strong>⚠ 授权范围重叠：</strong>
      构件
      <span v-for="(o, i) in p.overlaps" :key="i">
        「{{ o.component_name }}」已被 <b>{{ o.other_proposal_no }}</b>（{{ statusText(o.other_status) }}，快照 ¥{{ o.other_amount }}）占用；
      </span>
      两份委托不得重复占用同一构件与费用，和解接受/专户付款将被后端拒绝。可移出重叠构件，或先对原委托解约。
    </div>

    <!-- 阻塞与后续 -->
    <div v-if="p.blockers.length" class="alert alert-error" style="margin:8px 0">
      <ul class="tight" style="margin:0">
        <li v-for="(b, i) in p.blockers" :key="'b' + i">{{ b }}</li>
      </ul>
    </div>
    <ul class="tight muted" style="margin:6px 0">
      <li v-for="(s, i) in p.next_steps" :key="'s' + i">{{ s }}</li>
    </ul>

    <!-- 逐人表决表 -->
    <h4 style="margin:10px 0 4px">逐人表决（表决依据事故日冻结名册 v{{ caseData.roster_version }}）</h4>
    <table>
      <thead>
        <tr><th> seq</th><th>业主</th><th>份额</th><th>核对</th><th>当前表决</th><th style="width:300px">操作</th></tr>
      </thead>
      <tbody>
        <tr v-for="o in activeOwners" :key="o.id">
          <td>{{ o.seq }}</td>
          <td>
            {{ o.name }}
            <span v-if="capacityOf(o.id) === 'self'" class="tag tag-blue">本人账号</span>
            <span v-else-if="capacityOf(o.id) === 'proxy'" class="tag tag-purple">可代理</span>
          </td>
          <td class="num">{{ o.share_percent }}%</td>
          <td>{{ o.verified ? '✅ 已核对' : '—' }}</td>
          <td><BallotBadge :ballot="ballotOf(o.id)" /></td>
          <td>
            <!-- 表决中：可代表该业主的账号显示投票控件 -->
            <template v-if="p.status === 'voting' && rep(o.id)">
              <template v-if="!ballotOf(o.id) || ballotOf(o.id).status !== 'active' || ballotOf(o.id).voter_user_id === viewerId">
                <button class="small" @click="vote(o.id, 'approve')">赞成</button>
                <button class="small secondary" @click="vote(o.id, 'oppose')">反对</button>
                <button v-if="activeMine(o.id)" class="small danger" @click="withdraw(o.id)">撤票</button>
              </template>
              <span v-else class="muted">已由{{ ballotOf(o.id).capacity === 'proxy' ? '代理 ' + ballotOf(o.id).voter_username : '本人 ' + ballotOf(o.id).voter_username }}表决，不能重复代表</span>
            </template>

            <!-- 生效后：退出走解约 -->
            <template v-else-if="['authorized','accepted','paid'].includes(p.status) && rep(o.id)">
              <div class="inline-form">
                <input v-model="exitReason[o.id]" :placeholder="`${o.name} 退出原因`" style="min-width:160px" />
                <button class="small danger" @click="requestExit(o.id)">申请退出/解约</button>
              </div>
            </template>
            <span v-else-if="p.status === 'voting'" class="muted">—</span>
          </td>
        </tr>
      </tbody>
    </table>

    <!-- 经理：表决中截止 -->
    <div v-if="auth.role === 'case_manager' && p.status === 'voting'" style="margin-top:8px">
      <button class="secondary" @click="closeVoting">截止表决并公布结果</button>
    </div>

    <!-- 受托人接受和解 -->
    <div v-if="['authorized'].includes(p.status) && (auth.role === 'trustee' || auth.role === 'case_manager')" class="action-row">
      <input v-model="acceptNote" placeholder="接受和解备注（可空）" style="min-width:240px" />
      <button @click="acceptSettlement">受托人在授权范围内接受和解（¥{{ p.amount }}）</button>
    </div>

    <!-- 付款复核员付入专户 -->
    <div v-if="p.status === 'accepted' && auth.role === 'pay_officer'" class="action-row">
      <button @click="pay('success')">付入修复专户（模拟即时成功）</button>
      <button class="secondary" @click="pay('decline')">模拟网关拒绝</button>
    </div>

    <!-- 付款记录 -->
    <div v-if="p.escrow_payments && p.escrow_payments.length" style="margin-top:8px">
      <h4>专户付款记录</h4>
      <table>
        <thead><tr><th>#</th><th>金额</th><th>状态</th><th>收款专户</th><th>网关号</th><th>时间</th></tr></thead>
        <tbody>
          <tr v-for="pay in p.escrow_payments" :key="pay.id">
            <td>{{ pay.id }}</td>
            <td class="num">¥{{ pay.amount }}</td>
            <td><span class="tag" :class="pay.status === 'succeeded' ? 'tag-green' : 'tag-red'">{{ pay.status === 'succeeded' ? '成功到账' : '网关拒绝' }}</span></td>
            <td>{{ pay.escrow_account_name }} / {{ pay.escrow_account_no }}</td>
            <td class="num">{{ pay.gateway_ref }}</td>
            <td class="muted">{{ fmt(pay.created_at) }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- 退出/解约处理 -->
    <div v-if="p.exits && p.exits.length" style="margin-top:8px">
      <h4>生效后退出 / 解约处理（原始投票保留，不重算门槛）</h4>
      <div v-for="e in p.exits" :key="e.id" class="exit-row">
        <span class="tag" :class="tag(EXIT_STATUS, e.status).cls">{{ tag(EXIT_STATUS, e.status).text }}</span>
        <b>{{ e.owner_name }}</b>：{{ e.reason }}
        <span v-if="e.handling_note" class="muted">处理：{{ e.handling_note }}（{{ e.processed_by_name }}）</span>
        <template v-if="e.status === 'requested' && auth.role === 'case_manager'">
          <input v-model="processNote[e.id]" placeholder="解约处理结论" style="min-width:220px" />
          <label class="field" style="display:inline-block"><input type="checkbox" v-model="terminateFlag[e.id]" style="width:auto" /> 同时宣告整份委托解约</label>
          <button class="small" @click="processExit(e.id)">登记处理</button>
        </template>
      </div>
    </div>

    <!-- 经理解约 -->
    <div v-if="auth.role === 'case_manager' && ['authorized','accepted'].includes(p.status)" class="action-row">
      <input v-model="terminateReason" placeholder="解约原因（如并入整栋委托）" style="min-width:240px" />
      <button class="danger" @click="terminate">宣告整份委托解约终止</button>
    </div>
    <p v-if="p.status === 'terminated'" class="muted">解约原因：{{ p.terminate_reason }}（{{ fmt(p.terminated_at) }}）。原投票与凭证保留，构件占用已释放。</p>

    <!-- 授权凭证 -->
    <details v-if="p.certificate" style="margin-top:10px">
      <summary style="cursor:pointer; font-weight:600">🧾 授权凭证 {{ p.certificate.cert_no }}（名册 v{{ p.certificate.roster_version }} 快照）</summary>
      <div class="cert-box">
        <p>签发时间：{{ fmt(p.certificate.issued_at) }}｜赞成 {{ p.certificate.approve_persons }}/{{ p.certificate.total_persons }} 人，份额 {{ p.certificate.approve_share }}%/{{ p.certificate.total_share }}%</p>
        <div class="grid-2">
          <div>
            <b>冻结名册快照</b>
            <table><tbody>
              <tr v-for="r in p.certificate.roster_snapshot" :key="r.owner_id">
                <td>{{ r.seq }}. {{ r.name }}</td><td class="num">{{ r.share_percent }}%</td>
              </tr>
            </tbody></table>
          </div>
          <div>
            <b>表决快照</b>
            <table><tbody>
              <tr v-for="(b, i) in p.certificate.ballot_snapshot" :key="i">
                <td>{{ b.owner_name }}</td>
                <td>{{ CAPACITY[b.capacity] }}</td>
                <td>{{ b.choice === 'approve' ? '赞成' : '反对' }}</td>
                <td>{{ BALLOT_STATUS[b.status] ? BALLOT_STATUS[b.status][0] : b.status }}</td>
              </tr>
            </tbody></table>
          </div>
        </div>
      </div>
    </details>
  </div>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import api from '../../api'
import { useAuthStore } from '../../store'
import { BALLOT_STATUS, CAPACITY, EXIT_STATUS, MANDATE_STATUS, tag } from '../../labels'
import BallotBadge from './BallotBadge.vue'

const props = defineProps({ proposal: Object, caseData: Object })
const emit = defineEmits(['changed', 'error'])
const auth = useAuthStore()

const p = computed(() => props.proposal)
const viewer = computed(() => props.caseData.viewer)
const viewerId = computed(() => viewer.value?.user_id)
const exitReason = reactive({})
const processNote = reactive({})
const terminateFlag = reactive({})
const terminateReason = ref('')
const acceptNote = ref('')
const edit = reactive({ title: p.value.title, component_ids: p.value.components.map((c) => c.component_id) })

const activeOwners = computed(() => props.caseData.owners.filter((o) => o.active))

function rep(ownerId) {
  return (viewer.value?.representable || []).some((r) => r.owner_id === ownerId)
}
function capacityOf(ownerId) {
  const r = (viewer.value?.representable || []).find((x) => x.owner_id === ownerId)
  return r?.capacity
}
function ballotOf(ownerId) {
  return p.value.ballots.find((b) => b.owner_id === ownerId)
}
function activeMine(ownerId) {
  const b = ballotOf(ownerId)
  return b && b.status === 'active' && b.voter_user_id === viewerId.value
}
function barW(a, t) {
  const num = Number(a) || 0
  const den = Number(t) || 0
  return den ? `${Math.min(100, Math.round((num / den) * 100))}%` : '0%'
}
function statusText(s) {
  return tag(MANDATE_STATUS, s).text
}
function fmt(s) {
  return s ? s.replace('T', ' ').slice(0, 16) : ''
}

function describeError(e) {
  if (e.overlaps && e.overlaps.length) {
    return `${e.message}：${e.overlaps.map((o) => `「${o.component_name}」↔ ${o.other_proposal_no}`).join('，')}`
  }
  return e.message
}
async function run(fn) {
  try {
    await fn()
    emit('changed')
  } catch (e) {
    emit('error', describeError(e))
  }
}

function vote(ownerId, choice) {
  run(() => api.post(`/co/mandates/${p.value.id}/votes`, { owner_id: ownerId, choice }))
}
function withdraw(ownerId) {
  run(() => api.post(`/co/mandates/${p.value.id}/withdraw`, { owner_id: ownerId }))
}
function requestExit(ownerId) {
  const reason = exitReason[ownerId] || '业主在授权生效后申请退出'
  run(async () => {
    await api.post(`/co/mandates/${p.value.id}/exits`, { owner_id: ownerId, reason })
    exitReason[ownerId] = ''
  })
}
function closeVoting() {
  run(() => api.post(`/co/mandates/${p.value.id}/close-voting`))
}
function openProposal() {
  run(() => api.post(`/co/mandates/${p.value.id}/open`))
}
function saveEdit() {
  run(() => api.patch(`/co/mandates/${p.value.id}`, {
    title: edit.title,
    component_ids: edit.component_ids,
  }))
}
function acceptSettlement() {
  run(() => api.post(`/co/mandates/${p.value.id}/accept-settlement`, { note: acceptNote.value }))
}
function pay(outcome) {
  run(() => api.post(`/co/mandates/${p.value.id}/pay-escrow`, { gateway_outcome: outcome }))
}
function processExit(exitId) {
  run(() => api.post(`/co/exits/${exitId}/process`, {
    handling_note: processNote[exitId] || '已登记解约处理',
    terminate: !!terminateFlag[exitId],
  }))
}
function terminate() {
  run(() => api.post(`/co/mandates/${p.value.id}/terminate`, {
    reason: terminateReason.value || '案件经理解约',
  }))
}
</script>
