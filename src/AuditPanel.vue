<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { LoaderCircle, RefreshCw, ShieldCheck } from 'lucide-vue-next'
import { apiMe } from './store'
import { listAudits } from './api/client'
import type { ApiAudit } from './api/types'

const assignment = computed(() =>
  (apiMe.value?.contexts || []).find(context => context.capabilities.includes('audit.read')) || null,
)
const filters = ref({ action: '', object_type: '', object_id: '' })
const items = ref<ApiAudit[]>([])
const nextCursor = ref<string | null>(null)
const total = ref<number | null>(null)
const loading = ref(false)
const error = ref('')

async function load(reset = true) {
  const current = assignment.value
  if (!current || loading.value) return
  loading.value = true
  error.value = ''
  try {
    const page = await listAudits(current.assignment_id, {
      action: filters.value.action.trim() || undefined,
      object_type: filters.value.object_type.trim() || undefined,
      object_id: filters.value.object_id.trim() || undefined,
      cursor: reset ? undefined : nextCursor.value || undefined,
      limit: 30,
    })
    items.value = reset ? (page.items || []) : [...items.value, ...(page.items || [])]
    nextCursor.value = page.next_cursor || null
    total.value = typeof page.total === 'number' ? page.total : null
  } catch (err) {
    error.value = err instanceof Error ? err.message : '审计记录加载失败'
  } finally {
    loading.value = false
  }
}

function formatTime(value: string) {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN')
}

function actorName(row: ApiAudit) {
  const snapshot = row.actor_snapshot || {}
  return String(snapshot.display_name || snapshot.name || row.actor_id || '—')
}

function briefJson(value: unknown) {
  if (!value || (typeof value === 'object' && Object.keys(value as object).length === 0)) return ''
  try { return JSON.stringify(value, null, 2) } catch { return String(value) }
}

onMounted(() => { void load(true) })
</script>

<template>
  <section class="audit-panel">
    <div class="row heading">
      <div>
        <h2 id="dialog-name">操作审计</h2>
        <p class="minor" v-if="assignment">{{ assignment.display_name }} · {{ assignment.scope_label }} · 仅显示当前任职范围内记录</p>
      </div>
      <button type="button" class="secondary" :disabled="loading" @click="load(true)"><RefreshCw :size="15" :class="{ spin: loading }"/>刷新</button>
    </div>
    <div v-if="!assignment" class="error-banner" role="alert">当前账号没有审计查看任职（audit.read）。</div>
    <template v-else>
      <form class="filters" @submit.prevent="load(true)">
        <label>动作<input v-model="filters.action" placeholder="如 approval.approve"/></label>
        <label>对象类型<input v-model="filters.object_type" placeholder="如 tool / role / transfer"/></label>
        <label>对象 ID<input v-model="filters.object_id" placeholder="可选"/></label>
        <button type="submit" class="primary" :disabled="loading">查询</button>
      </form>
      <div v-if="error" class="error-banner" role="alert">{{ error }} <button type="button" class="secondary" @click="load(true)">重试</button></div>
      <div v-if="loading && !items.length" class="empty"><LoaderCircle class="spin" :size="18"/>正在加载审计…</div>
      <div v-else-if="items.length" class="table-wrap">
        <table>
          <thead><tr><th>时间</th><th>操作者 / 任职</th><th>动作</th><th>对象</th><th>原因</th><th>详情</th></tr></thead>
          <tbody>
            <tr v-for="row in items" :key="row.id">
              <td>{{ formatTime(row.occurred_at) }}<small class="block">{{ row.request_id }}</small></td>
              <td>{{ actorName(row) }}<small class="block">{{ row.assignment_id || '—' }} · {{ row.scope_kind }} {{ row.scope_id || '' }}</small></td>
              <td><code>{{ row.action }}</code></td>
              <td>{{ row.object_type }}<small class="block">{{ row.object_id }}</small></td>
              <td>{{ row.reason || '—' }}</td>
              <td>
                <details v-if="briefJson(row.before) || briefJson(row.after) || briefJson(row.object_snapshot)">
                  <summary>前后快照</summary>
                  <pre v-if="briefJson(row.object_snapshot)">{{ briefJson(row.object_snapshot) }}</pre>
                  <pre v-if="briefJson(row.before)">before: {{ briefJson(row.before) }}</pre>
                  <pre v-if="briefJson(row.after)">after: {{ briefJson(row.after) }}</pre>
                </details>
                <span v-else>—</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-else-if="!loading && !error" class="empty"><ShieldCheck :size="20"/>暂无审计记录</div>
      <div class="row footer">
        <span class="minor">共 {{ total ?? items.length }} 条</span>
        <button v-if="nextCursor" type="button" class="secondary" :disabled="loading" @click="load(false)">加载更多</button>
      </div>
    </template>
  </section>
</template>

<style scoped>
.audit-panel{display:grid;gap:12px}
.heading{justify-content:space-between;align-items:flex-start;gap:10px}.heading h2{margin:0 0 4px;font-size:20px}
.filters{display:grid;grid-template-columns:1fr 1fr 1fr auto;gap:8px;padding:12px;border-radius:10px;background:#f7f8fa;align-items:end}
.filters label{display:grid;gap:4px;font-size:12px;color:#5d6675}.filters input{height:34px;border:1px solid #dfe3ea;border-radius:8px;padding:0 8px;font-size:13px;min-width:0}.filters button{height:34px}
.error-banner{padding:10px 12px;border-radius:8px;background:#fff1ef;color:#9c3424;font-size:13px;display:flex;justify-content:space-between;gap:8px}
.table-wrap{overflow:auto;border:1px solid var(--line);border-radius:10px;max-height:420px}table{width:100%;border-collapse:collapse;font-size:12px}th,td{text-align:left;vertical-align:top;padding:8px 10px;border-bottom:1px solid #eef0f4}th{position:sticky;top:0;background:#f7f8fa;color:#626b78;z-index:1;white-space:nowrap}td small{color:#7a8290}.block{display:block;margin-top:2px}
details summary{cursor:pointer;color:#345}pre{margin:6px 0 0;padding:8px;background:#f7f8fa;border-radius:6px;max-width:420px;max-height:180px;overflow:auto;white-space:pre-wrap;word-break:break-word;font-size:11px}
.empty{padding:24px;text-align:center;color:var(--muted);display:grid;gap:8px;place-items:center}.footer{justify-content:space-between;align-items:center}.footer button{height:32px;font-size:12px}
.spin{animation:spin 1s linear infinite}@keyframes spin{to{transform:rotate(360deg)}}
</style>
