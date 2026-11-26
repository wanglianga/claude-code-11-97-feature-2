<template>
  <div class="container" v-if="data">
    <router-link to="/co" class="back-link">← 返回共有委托案件列表</router-link>

    <div class="panel">
      <h2>
        {{ data.case_no }}
        <span class="tag" :class="tag(ROSTER_STATUS, data.roster_status).cls">
          {{ tag(ROSTER_STATUS, data.roster_status).text }} v{{ data.roster_version }}
        </span>
      </h2>
      <p class="muted" style="margin:4px 0">{{ data.building_address }}</p>
      <p class="muted" style="margin:4px 0">事故日：{{ data.accident_date }}｜{{ data.event_desc }}</p>
      <p class="muted" style="margin:4px 0">
        约定修复专户：{{ data.escrow_account_name || '—' }} /
        <span class="num">{{ data.escrow_account_no || '未约定' }}</span>
        <span v-if="data.escrow_bank">（{{ data.escrow_bank }}）</span>
      </p>
      <div v-if="data.roster_status === 'draft' && auth.role === 'case_manager'" class="action-row">
        <button @click="freezeRoster">🔒 核对无误，冻结为事故日名册（表决唯一依据）</button>
      </div>
    </div>

    <div v-if="error" class="alert alert-error">{{ error }}</div>
    <div v-if="notice" class="alert alert-ok">{{ notice }}</div>

    <!-- 统一 vs 分开 付款时点比较 -->
    <div class="panel">
      <h2>统一委托 vs 按构件先行：付款时点与剩余办理</h2>
      <div class="grid-2">
        <div class="sub-card">
          <h3>🧩 分开委托 / 屋顶先行</h3>
          <p>现已可付（已成功到账）：<b class="num" style="color:var(--ok)">¥{{ data.comparison.split.paid_now_total }}</b>
            ｜授权/接受就绪：<b class="num">¥{{ data.comparison.split.authorized_ready_total }}</b></p>
          <div v-for="r in data.comparison.split.rows" :key="r.proposal_no" class="timing-row">
            <div><b>{{ r.title }}</b> <span class="tag" :class="tag(MANDATE_STATUS, r.status).cls">{{ tag(MANDATE_STATUS, r.status).text }}</span></div>
            <div class="muted">费用 ¥{{ r.amount }}，已付 ¥{{ r.paid_amount }}</div>
            <div>⏱ {{ r.timing }}</div>
          </div>
          <p v-if="!data.comparison.split.rows.length" class="muted">暂无按构件议案。</p>
        </div>
        <div class="sub-card">
          <h3>🏢 屋顶+外墙统一委托（等待）</h3>
          <p>现已可付：<b class="num" style="color:var(--danger)">¥{{ data.comparison.unified.paid_now_total }}</b></p>
          <div v-for="r in data.comparison.unified.rows" :key="r.proposal_no" class="timing-row">
            <div><b>{{ r.title }}</b> <span class="tag" :class="tag(MANDATE_STATUS, r.status).cls">{{ tag(MANDATE_STATUS, r.status).text }}</span></div>
            <div class="muted">费用 ¥{{ r.amount }}，已付 ¥{{ r.paid_amount }}</div>
            <div>⏱ {{ r.timing }}</div>
          </div>
          <p v-if="!data.comparison.unified.rows.length" class="muted">暂无统一议案（勾选 ≥2 个构件即创建统一委托）。</p>
          <p class="muted" style="margin-top:8px">
            比较结论：合并可减少合同与交接，但任一共有人数/份额不足的构件会拖住整份委托，屋顶也无法付款；
            分开委托可先让已双过门槛的屋顶（12000 元）完成接受和解与专户付款，仅余外墙 8000 元待重新争取授权，
            但两份委托不得重叠占用同一构件与费用。
          </p>
        </div>
      </div>
    </div>

    <!-- 事故日名册 -->
    <div class="panel">
      <h2>事故日业主名册与共有份额（表决依据，事后过户不直接改写）</h2>
      <table>
        <thead>
          <tr><th>seq</th><th>姓名</th><th>证件号</th><th>份额</th><th>登录账号</th><th>身份/份额核对</th><th>状态</th><th>操作</th></tr>
        </thead>
        <tbody>
          <tr v-for="o in data.owners" :key="o.id" :class="{ 'row-inactive': !o.active }">
            <td>{{ o.seq }}</td>
            <td>{{ o.name }}</td>
            <td class="muted">{{ o.id_no || '—' }}</td>
            <td class="num"><b>{{ o.share_percent }}%</b></td>
            <td>{{ o.username || '未绑定账号' }}</td>
            <td>
              <span v-if="o.verified" class="tag tag-green">已核对</span>
              <span v-else class="tag tag-amber">待核对</span>
            </td>
            <td>{{ o.active ? '在名册' : '已经裁定剔除' }}</td>
            <td>
              <button v-if="canVerify(o)" class="small secondary" @click="verify(o.id, true)">核对无误</button>
            </td>
          </tr>
        </tbody>
      </table>

      <!-- 草稿态：经理直接加业主 -->
      <div v-if="data.roster_status === 'draft' && auth.role === 'case_manager'" class="inline-form" style="margin-top:10px">
        <input v-model="newOwner.name" placeholder="业主姓名" />
        <input v-model="newOwner.share_percent" type="number" placeholder="份额%" style="width:100px" />
        <input v-model="newOwner.username" placeholder="关联账号(可空)" />
        <button class="secondary" @click="addOwner">＋加入名册</button>
      </div>

      <!-- 代理授权 -->
      <h3 style="margin-top:16px">代理授权（代理票只能代表同一业主一次）</h3>
      <table>
        <thead><tr><th>业主（委托人）</th><th>代理账号</th><th>说明</th><th>状态</th><th></th></tr></thead>
        <tbody>
          <tr v-for="g in data.proxies" :key="g.id">
            <td>{{ g.owner_name }}</td>
            <td>{{ g.proxy_display_name }}（{{ g.proxy_username }}）</td>
            <td class="muted">{{ g.note }}</td>
            <td><span class="tag" :class="g.active ? 'tag-blue' : 'tag-gray'">{{ g.active ? '有效' : '已撤销' }}</span></td>
            <td>
              <button v-if="g.active && auth.role === 'case_manager'" class="small danger" @click="revokeProxy(g.id)">撤销</button>
            </td>
          </tr>
        </tbody>
      </table>
      <div v-if="auth.role === 'case_manager'" class="inline-form" style="margin-top:8px">
        <select v-model="proxyForm.owner_id">
          <option :value="null" disabled>选择委托业主</option>
          <option v-for="o in activeOwners" :key="o.id" :value="o.id">{{ o.name }}（{{ o.share_percent }}%）</option>
        </select>
        <input v-model="proxyForm.proxy_username" placeholder="代理人登录账号，如 agent_zhou" />
        <input v-model="proxyForm.note" placeholder="授权说明（可空）" />
        <button class="secondary" @click="addProxy">登记代理</button>
      </div>

      <!-- 名册更正 / 异议 -->
      <h3 style="margin-top:16px">名册更正 / 异议（有争议须先裁定，期间禁止表决）</h3>
      <div v-for="c in data.corrections" :key="c.id" class="sub-card">
        <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
          <span class="tag" :class="tag(CORRECTION_STATUS, c.status).cls">{{ tag(CORRECTION_STATUS, c.status).text }}</span>
          <b>{{ CORRECTION_KIND[c.kind] }}</b>
          <span v-if="c.target_owner_name" class="muted">针对：{{ c.target_owner_name }}</span>
          <span class="muted">提出：{{ c.filed_by_name }}</span>
        </div>
        <div style="margin:6px 0">{{ c.reason }}</div>
        <div v-if="c.ruling_note" class="muted">裁定：{{ c.ruling_note }}（{{ c.ruled_by_name }}）</div>
        <div v-if="c.status === 'pending' && auth.role === 'case_manager'" class="inline-form" style="margin-top:6px">
          <input v-model="rulingNote[c.id]" placeholder="裁定意见" style="min-width:280px" />
          <button class="small" @click="rule(c.id, true)">裁定成立并更正</button>
          <button class="small secondary" @click="rule(c.id, false)">驳回</button>
        </div>
      </div>

      <details v-if="canFileCorrection" style="margin-top:10px">
        <summary style="cursor:pointer;font-weight:600">＋ 发起名册更正 / 异议</summary>
        <div class="grid-2" style="margin-top:8px">
          <label class="field">更正类型
            <select v-model="corrForm.kind">
              <option value="owner_identity">更正业主身份</option>
              <option value="owner_share">更正共有份额</option>
              <option value="remove_owner">剔除误登业主（如事故后过户）</option>
              <option value="add_owner">补登遗漏业主</option>
            </select>
          </label>
          <label v-if="corrForm.kind !== 'add_owner'" class="field">目标业主
            <select v-model="corrForm.target_owner_id">
              <option :value="null" disabled>选择业主</option>
              <option v-for="o in activeOwners" :key="o.id" :value="o.id">{{ o.name }}</option>
            </select>
          </label>
        </div>
        <label class="field">事实与理由（必填）<input v-model="corrForm.reason" placeholder="以事故日不动产登记簿等为依据" /></label>

        <div v-if="corrForm.kind === 'owner_identity'" class="grid-2">
          <label class="field">正确姓名<input v-model="corrForm.new_name" /></label>
          <label class="field">正确证件号<input v-model="corrForm.new_id_no" /></label>
        </div>
        <div v-if="corrForm.kind === 'owner_share'" class="grid-2">
          <label class="field">该业主正确份额%<input v-model="corrForm.new_share" type="number" step="0.0001" /></label>
          <label class="field">同时再平衡：另一业主（可选）
            <select v-model="corrForm.bal_owner_id"><option :value="null">不调整</option><option v-for="o in activeOwners" :key="o.id" :value="o.id">{{ o.name }}</option></select>
          </label>
          <label v-if="corrForm.bal_owner_id" class="field">其调整后份额%<input v-model="corrForm.bal_share" type="number" step="0.0001" /></label>
        </div>
        <div v-if="corrForm.kind === 'remove_owner'" class="grid-2">
          <label class="field">把其份额再分配给（保持合计100%）
            <select v-model="corrForm.bal_owner_id"><option :value="null">不调整（将无法通过合计校验）</option><option v-for="o in activeOwners.filter(x=>x.id!==corrForm.target_owner_id)" :key="o.id" :value="o.id">{{ o.name }}</option></select>
          </label>
          <label v-if="corrForm.bal_owner_id" class="field">该业主调整后份额%<input v-model="corrForm.bal_share" type="number" step="0.0001" /></label>
        </div>
        <div v-if="corrForm.kind === 'add_owner'" class="grid-3">
          <label class="field">姓名<input v-model="corrForm.new_name" /></label>
          <label class="field">份额%<input v-model="corrForm.new_share" type="number" step="0.0001" /></label>
          <label class="field">账号(可空)<input v-model="corrForm.username" /></label>
        </div>
        <button class="secondary" @click="fileCorrection">提交更正/异议（名册将标记为争议，待裁定）</button>
      </details>
    </div>

    <!-- 构件损失 -->
    <div class="panel">
      <h2>共有构件损失与拟受托修复方</h2>
      <table>
        <thead><tr><th>seq</th><th>构件</th><th>类型</th><th>登记损失/修复报价</th><th>说明</th></tr></thead>
        <tbody>
          <tr v-for="c in data.components" :key="c.id">
            <td>{{ c.seq }}</td><td>{{ c.name }}</td><td>{{ COMPONENT_KIND[c.kind] }}</td>
            <td class="num">¥{{ c.loss_amount }}</td><td class="muted">{{ c.note }}</td>
          </tr>
        </tbody>
      </table>
      <div v-if="auth.role === 'case_manager'" class="inline-form" style="margin-top:10px">
        <input v-model="newComp.name" placeholder="构件名称" />
        <select v-model="newComp.kind" style="width:130px">
          <option value="roof">屋顶</option><option value="exterior_wall">外墙</option><option value="other">其他</option>
        </select>
        <input v-model="newComp.loss_amount" type="number" placeholder="损失/报价" style="width:140px" />
        <input v-model="newComp.note" placeholder="说明（可空）" />
        <button class="secondary" @click="addComponent">＋构件</button>
      </div>
    </div>

    <!-- 发起议案 -->
    <div v-if="auth.role === 'case_manager'" class="panel">
      <h2>发起修复委托议案</h2>
      <label class="field">议案标题<input v-model="proposalForm.title" placeholder="如：屋顶+外墙整栋统一修复委托" /></label>
      <div class="field">
        选择纳入构件（仅选 1 个＝按构件委托；选 ≥2 个＝合并统一委托）：
        <label v-for="c in data.components" :key="c.id" style="display:inline-block;margin:4px 16px 4px 0">
          <input type="checkbox" :value="c.id" v-model="proposalForm.component_ids" style="width:auto" />
          {{ c.name }}（¥{{ c.loss_amount }}）
        </label>
      </div>
      <div class="grid-3">
        <label class="field">受托修复方账号<input v-model="proposalForm.trustee_username" placeholder="trustee_hong" /></label>
        <label class="field">专户名称<input v-model="proposalForm.escrow_account_name" /></label>
        <label class="field">专户账号<input v-model="proposalForm.escrow_account_no" /></label>
      </div>
      <label class="field"><input type="checkbox" v-model="proposalForm.open_now" style="width:auto" /> 创建后立即开启逐人表决（否则存草稿可编辑）</label>
      <button @click="createProposal">发起议案</button>
    </div>

    <!-- 议案卡片 -->
    <div class="panel">
      <h2>委托议案、双门槛表决、授权凭证与付款闭环</h2>
      <ProposalCard v-for="p in data.proposals" :key="p.id" :proposal="p" :case-data="data"
                    @changed="reload" @error="showError" />
      <p v-if="!data.proposals.length" class="muted">暂无议案。</p>
    </div>

    <!-- 审计轨迹 -->
    <div class="panel">
      <h2>操作审计轨迹</h2>
      <div class="event-log">
        <div v-for="e in data.events" :key="e.id" class="event-line">
          <span class="muted num">{{ fmt(e.created_at) }}</span>
          <span class="tag tag-gray">{{ e.event_type }}</span>
          <span>{{ e.detail }}</span>
          <span v-if="e.actor_name" class="muted">— {{ e.actor_name }}</span>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import api from '../api'
import { useAuthStore } from '../store'
import ProposalCard from '../components/co/ProposalCard.vue'
import { COMPONENT_KIND, CORRECTION_KIND, CORRECTION_STATUS, MANDATE_STATUS, ROSTER_STATUS, tag } from '../labels'

const props = defineProps({ id: [String, Number] })
const auth = useAuthStore()
const data = ref(null)
const error = ref('')
const notice = ref('')

const newOwner = reactive({ name: '', share_percent: '', username: '' })
const newComp = reactive({ name: '', kind: 'other', loss_amount: '', note: '' })
const proxyForm = reactive({ owner_id: null, proxy_username: '', note: '' })
const corrForm = reactive({
  kind: 'owner_identity', target_owner_id: null, reason: '',
  new_name: '', new_id_no: '', new_share: '', username: '',
  bal_owner_id: null, bal_share: '',
})
const rulingNote = reactive({})
const proposalForm = reactive({
  title: '', component_ids: [], trustee_username: 'trustee_hong',
  escrow_account_name: '', escrow_account_no: '', open_now: true,
})

const activeOwners = computed(() => (data.value?.owners || []).filter((o) => o.active))
const canFileCorrection = computed(() =>
  auth.role === 'case_manager' || auth.role === 'co_owner')

function showError(msg) {
  error.value = typeof msg === 'string' ? msg : msg?.message || '操作失败'
  window.scrollTo({ top: 0, behavior: 'smooth' })
  setTimeout(() => (error.value = ''), 8000)
}
function flash() {
  notice.value = '操作成功，数据已刷新'
  setTimeout(() => (notice.value = ''), 2200)
}
async function load() {
  const { data: d } = await api.get(`/co/cases/${props.id}`)
  data.value = d
  if (!proposalForm.escrow_account_name) {
    proposalForm.escrow_account_name = d.escrow_account_name || ''
    proposalForm.escrow_account_no = d.escrow_account_no || ''
  }
}
async function reload() { await load(); flash() }
async function run(fn) {
  try { await fn(); await reload() } catch (e) { showError(e) }
}
function fmt(s) { return s ? s.replace('T', ' ').slice(0, 16) : '' }
function canVerify(o) {
  if (auth.role === 'case_manager') return true
  return (data.value.viewer?.self_owner_ids || []).includes(o.id)
}

function freezeRoster() { run(() => api.post(`/co/cases/${props.id}/freeze-roster`)) }
function addOwner() {
  if (!newOwner.name || newOwner.share_percent === '') return showError('业主姓名与份额必填')
  run(async () => {
    await api.post(`/co/cases/${props.id}/owners`, { ...newOwner })
    Object.assign(newOwner, { name: '', share_percent: '', username: '' })
  })
}
function verify(ownerId, confirmed) {
  run(() => api.post(`/co/owners/${ownerId}/verify`, { confirmed }))
}
function addComponent() {
  if (!newComp.name || newComp.loss_amount === '') return showError('构件名称与损失金额必填')
  run(async () => {
    await api.post(`/co/cases/${props.id}/components`, { ...newComp })
    Object.assign(newComp, { name: '', kind: 'other', loss_amount: '', note: '' })
  })
}
function addProxy() {
  if (!proxyForm.owner_id || !proxyForm.proxy_username) return showError('请选择业主并填写代理账号')
  run(async () => {
    await api.post(`/co/cases/${props.id}/proxies`, { ...proxyForm })
    Object.assign(proxyForm, { owner_id: null, proxy_username: '', note: '' })
  })
}
function revokeProxy(grantId) { run(() => api.post(`/co/proxies/${grantId}/revoke`)) }

function buildCorrectionPayload() {
  const f = corrForm
  const payload = {}
  if (f.kind === 'owner_identity') {
    if (f.new_name) payload.new_name = f.new_name
    if (f.new_id_no) payload.new_id_no = f.new_id_no
  } else if (f.kind === 'owner_share') {
    payload.new_share_percent = f.new_share
    if (f.bal_owner_id) payload.share_updates = [{ owner_id: f.bal_owner_id, share_percent: f.bal_share }]
  } else if (f.kind === 'remove_owner') {
    if (f.bal_owner_id) payload.share_updates = [{ owner_id: f.bal_owner_id, share_percent: f.bal_share }]
  } else if (f.kind === 'add_owner') {
    payload.name = f.new_name
    payload.share_percent = f.new_share
    if (f.username) payload.username = f.username
  }
  return payload
}
function fileCorrection() {
  if (!corrForm.reason) return showError('请填写更正的事实与理由')
  if (corrForm.kind !== 'add_owner' && !corrForm.target_owner_id) return showError('请选择目标业主')
  run(async () => {
    await api.post(`/co/cases/${props.id}/corrections`, {
      kind: corrForm.kind,
      target_owner_id: corrForm.target_owner_id,
      reason: corrForm.reason,
      payload: buildCorrectionPayload(),
    })
    Object.assign(corrForm, { target_owner_id: null, reason: '', new_name: '', new_id_no: '', new_share: '', bal_owner_id: null, bal_share: '' })
  })
}
function rule(corrId, approve) {
  run(() => api.post(`/co/corrections/${corrId}/rule`, {
    approve, ruling_note: rulingNote[corrId] || (approve ? '裁定成立' : '依据不足，驳回'),
  }))
}
function createProposal() {
  if (!proposalForm.title) return showError('请填写议案标题')
  if (!proposalForm.component_ids.length) return showError('请至少选择一个构件')
  run(async () => {
    await api.post(`/co/cases/${props.id}/proposals`, { ...proposalForm })
    proposalForm.title = ''
    proposalForm.component_ids = []
  })
}

onMounted(load)
</script>
