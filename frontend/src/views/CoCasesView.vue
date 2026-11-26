<template>
  <div class="container">
    <div class="panel">
      <h2>共有财产委托案件</h2>
      <p class="muted">
        同一栋共有住宅的屋顶、外墙由多名业主共同持有。案件经理登记<strong>事故日冻结名册与份额</strong>、
        构件损失与拟受托修复方；业主逐人表决，议案须<strong>业主人数与共有份额同时 ≥ 2/3</strong>。
      </p>
      <table>
        <thead>
          <tr>
            <th>案件编号</th><th>共有建筑</th><th>事故日</th><th>名册</th>
            <th>业主</th><th>构件</th><th>议案</th><th></th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="c in cases" :key="c.id">
            <td class="num">{{ c.case_no }}</td>
            <td>{{ c.building_address }}</td>
            <td class="num">{{ c.accident_date }}</td>
            <td><span class="tag" :class="tag(ROSTER_STATUS, c.roster_status).cls">{{ tag(ROSTER_STATUS, c.roster_status).text }} v{{ c.roster_version }}</span></td>
            <td class="num">{{ c.owner_count }}</td>
            <td class="num">{{ c.component_count }}</td>
            <td class="num">{{ c.proposal_count }}</td>
            <td><router-link :to="`/co/${c.id}`">进入办理 →</router-link></td>
          </tr>
          <tr v-if="!cases.length"><td colspan="8" class="muted">暂无共有委托案件。</td></tr>
        </tbody>
      </table>
    </div>

    <div class="panel" v-if="auth.role === 'case_manager'">
      <h2 style="cursor:pointer" @click="showCreate = !showCreate">
        {{ showCreate ? '▾' : '▸' }} 案件经理：登记新的共有委托案件
      </h2>
      <div v-if="showCreate">
        <div v-if="error" class="alert alert-error">{{ error }}</div>
        <div class="grid-2">
          <label class="field">建筑地址<input v-model="form.building_address" placeholder="如：温江区柳城某号楼" /></label>
          <label class="field">事故日期<input type="date" v-model="form.accident_date" /></label>
          <label class="field">修复专户名称<input v-model="form.escrow_account_name" /></label>
          <label class="field">修复专户账号<input v-model="form.escrow_account_no" /></label>
          <label class="field">开户行<input v-model="form.escrow_bank" /></label>
          <label class="field">案件编号（可留空自动）<input v-model="form.case_no" /></label>
        </div>
        <label class="field">事故/情况说明<textarea v-model="form.event_desc" rows="2"></textarea></label>

        <div class="inline-form" style="justify-content:space-between">
          <strong>事故日业主清单与共有份额（合计 100%）</strong>
          <span>
            <button type="button" class="secondary" @click="fillDemo">填入 40/30/20/10 示例</button>
            <button type="button" class="secondary" @click="addOwner">＋业主</button>
          </span>
        </div>
        <table>
          <thead><tr><th>姓名</th><th style="width:110px">份额%</th><th>关联登录账号</th><th style="width:60px"></th></tr></thead>
          <tbody>
            <tr v-for="(o, i) in form.owners" :key="i">
              <td><input v-model="o.name" placeholder="业主姓名" /></td>
              <td><input v-model="o.share_percent" type="number" step="0.0001" /></td>
              <td><input v-model="o.username" placeholder="owner_wang 等（可空）" /></td>
              <td><button class="danger" @click="form.owners.splice(i, 1)">删</button></td>
            </tr>
          </tbody>
        </table>
        <p class="muted">份额合计：<b :style="{ color: shareTotal === 100 ? 'var(--ok)' : 'var(--danger)' }">{{ shareTotal }}%</b></p>

        <div class="inline-form" style="justify-content:space-between">
          <strong>共有构件损失</strong>
          <span><button type="button" class="secondary" @click="addComponent">＋构件</button></span>
        </div>
        <table>
          <thead><tr><th>构件名称</th><th style="width:150px">类型</th><th style="width:140px">损失/报价(元)</th><th style="width:60px"></th></tr></thead>
          <tbody>
            <tr v-for="(c, i) in form.components" :key="i">
              <td><input v-model="c.name" /></td>
              <td>
                <select v-model="c.kind">
                  <option value="roof">屋顶</option>
                  <option value="exterior_wall">外墙</option>
                  <option value="other">其他</option>
                </select>
              </td>
              <td><input v-model="c.loss_amount" type="number" step="0.01" /></td>
              <td><button class="danger" @click="form.components.splice(i, 1)">删</button></td>
            </tr>
          </tbody>
        </table>

        <label class="field" style="margin-top:10px">
          <input type="checkbox" v-model="form.freeze_roster" style="width:auto" /> 保存后立即冻结为事故日名册（否则先存草稿）
        </label>
        <button @click="submit" :disabled="saving">创建案件</button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import api from '../api'
import { useAuthStore } from '../store'
import { ROSTER_STATUS, tag } from '../labels'

const auth = useAuthStore()
const router = useRouter()
const cases = ref([])
const showCreate = ref(false)
const saving = ref(false)
const error = ref('')

const today = '2026-11-20'
const form = reactive({
  case_no: '',
  building_address: '',
  accident_date: today,
  event_desc: '',
  escrow_account_name: '共有住宅维修资金专户',
  escrow_account_no: '',
  escrow_bank: '',
  freeze_roster: true,
  owners: [{ name: '', share_percent: '', username: '' }],
  components: [{ name: '', kind: 'roof', loss_amount: '' }],
})

const shareTotal = computed(() =>
  Math.round(form.owners.reduce((s, o) => s + (Number(o.share_percent) || 0), 0) * 10000) / 100,
)

function addOwner() { form.owners.push({ name: '', share_percent: '', username: '' }) }
function addComponent() { form.components.push({ name: '', kind: 'other', loss_amount: '' }) }
function fillDemo() {
  form.owners = [
    { name: '王大业主', share_percent: '40', username: 'owner_wang' },
    { name: '李二业主', share_percent: '30', username: 'owner_li' },
    { name: '张三业主', share_percent: '20', username: 'owner_zhang' },
    { name: '刘四业主', share_percent: '10', username: 'owner_liu' },
  ]
  form.components = [
    { name: '屋顶防水及结构修复', kind: 'roof', loss_amount: '12000' },
    { name: '外墙饰面及防渗修复', kind: 'exterior_wall', loss_amount: '8000' },
  ]
}

async function load() {
  const { data } = await api.get('/co/cases')
  cases.value = data
}

async function submit() {
  error.value = ''
  if (!form.building_address) { error.value = '请填写建筑地址'; return }
  saving.value = true
  try {
    const payload = {
      ...form,
      case_no: form.case_no || null,
      owners: form.owners.filter((o) => o.name && o.share_percent !== ''),
      components: form.components.filter((c) => c.name && c.loss_amount !== ''),
    }
    const { data } = await api.post('/co/cases', payload)
    router.push(`/co/${data.id}`)
  } catch (e) {
    error.value = e.message
  } finally {
    saving.value = false
  }
}

onMounted(load)
</script>
