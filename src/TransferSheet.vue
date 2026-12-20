<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { Check, CircleAlert, LoaderCircle, RefreshCw, ShieldCheck } from 'lucide-vue-next'
import { confirmTransfer, getTransfer } from './api/client'
import type { ApiTransfer } from './api/types'
import { apiHasReview, closeModal, loadApi, navigate, pendingApprovalId, toast } from './store'
import { transferAudienceView } from './publishApi'

const props = defineProps<{ transferId: string }>()
const transfer = ref<ApiTransfer | null>(null)
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const audienceView = computed(() => transferAudienceView(transfer.value || {}))

const stateLabels: Record<string, string> = {
  PENDING_CONFIRM: '待交出方与接收方确认',
  PENDING_APPROVAL: '待独立审核',
  EFFECTIVE: '已生效',
  RETURNED: '已退回',
}

async function load() {
  if (!props.transferId) return
  loading.value = true
  error.value = ''
  try {
    transfer.value = await getTransfer(props.transferId)
  } catch (err) {
    error.value = err instanceof Error ? err.message : '交接申请加载失败'
    transfer.value = null
  } finally {
    loading.value = false
  }
}

async function confirm() {
  if (!transfer.value || busy.value) return
  if (!transfer.value.etag) {
    error.value = '移交单版本缺失，请刷新后重试'
    return
  }
  busy.value = true
  error.value = ''
  try {
    const action = transfer.value.actions?.[0]
    const result = await confirmTransfer(transfer.value.id, transfer.value.etag)
    toast(action === 'transfer.confirm_sender' ? '已确认交出' : '已确认接收')
    if (result.state === 'PENDING_APPROVAL') {
      toast(result.approval?.state === 'UNASSIGNED' ? '双方已确认，等待分派审核人' : '双方已确认，已提交独立审核')
    }
    await load()
    await loadApi()
  } catch (err) {
    error.value = err instanceof Error ? err.message : '确认失败，请重试'
  } finally {
    busy.value = false
  }
}

function goApproval() {
  if (!transfer.value?.approval_id) return
  pendingApprovalId.value = transfer.value.approval_id
  closeModal()
  navigate('审核中心')
}

onMounted(load)
watch(() => props.transferId, load)
</script>

<template>
  <section class="transfer-sheet">
    <div class="row heading">
      <div>
        <h2 id="dialog-name">归属移交确认</h2>
        <p class="minor" v-if="transfer">{{ transfer.tool?.name || '工具' }} · {{ stateLabels[transfer.state] || transfer.state }}</p>
      </div>
      <button type="button" class="icon-btn" aria-label="刷新" :disabled="loading" @click="load"><RefreshCw :size="16" :class="{ spin: loading }"/></button>
    </div>
    <div v-if="loading && !transfer" class="empty"><LoaderCircle class="spin" :size="20"/>正在加载交接单…</div>
    <div v-else-if="error && !transfer" class="error-banner" role="alert">{{ error }} <button type="button" class="secondary" @click="load">重试</button></div>
    <template v-else-if="transfer">
      <div v-if="error" class="error-banner" role="alert">{{ error }}</div>
      <div class="steps row" aria-label="交接进度">
        <span :class="{ done: transfer.sender_confirmed }"><Check v-if="transfer.sender_confirmed" :size="13"/>交出方确认</span>
        <i/>
        <span :class="{ done: transfer.receiver_confirmed }"><Check v-if="transfer.receiver_confirmed" :size="13"/>接收方确认</span>
        <i/>
        <span :class="{ done: transfer.state === 'EFFECTIVE' }"><ShieldCheck :size="13"/>独立审核</span>
      </div>
      <dl class="properties">
        <dt>原归属部门</dt><dd>{{ transfer.from_department?.name || '—' }}</dd>
        <dt>接收部门</dt><dd>{{ transfer.to_department?.name || '—' }}</dd>
        <dt>原维护人</dt><dd>{{ transfer.from_maintainer?.display_name || '—' }}</dd>
        <dt>新维护人</dt><dd>{{ transfer.to_maintainer?.display_name || '—' }}</dd>
        <dt>当前共享范围</dt><dd>{{ audienceView.current }}</dd>
        <dt>拟共享范围</dt><dd>{{ audienceView.proposed }}</dd>
        <dt>读者变化</dt>
        <dd>
          <span>{{ audienceView.readerChanges.summary }}</span>
          <div v-if="audienceView.readerChanges.listsAvailable" class="reader-change-grid">
            <div><b>新增读者</b><span>{{ audienceView.readerChanges.added.join('、') || '无' }}</span></div>
            <div><b>失去读者</b><span>{{ audienceView.readerChanges.removed.join('、') || '无' }}</span></div>
            <div><b>保留读者</b><span>{{ audienceView.readerChanges.retained.join('、') || '无' }}</span></div>
          </div>
        </dd>
        <dt>移交说明</dt><dd>{{ transfer.reason || '—' }}</dd>
        <template v-if="transfer.approval_state">
          <dt>审批状态</dt>
          <dd>{{ transfer.approval_state === 'OPEN' ? '待审核' : transfer.approval_state === 'UNASSIGNED' ? '待分派审核人' : transfer.approval_state === 'APPROVED' ? '已通过' : '已退回' }}</dd>
        </template>
      </dl>
      <div v-if="transfer.state === 'RETURNED'" class="returned">
        <CircleAlert :size="16"/>
        <div>
          <strong>移交申请已退回</strong>
          <p>{{ transfer.returned_reason || '未填写退回原因' }}</p>
        </div>
      </div>
      <p v-if="transfer.state === 'EFFECTIVE'" class="minor">归属已切换为 {{ transfer.to_department?.name }}，历史事件与已发积分归属保持不变。</p>
      <p v-else-if="transfer.state === 'PENDING_APPROVAL'" class="minor">双方已确认，最终归属与共享范围在独立审核通过前保持原状。</p>
      <p v-else-if="transfer.state === 'PENDING_CONFIRM'" class="minor">双方确认与最终审核都完成前，工具仍按原归属和原共享范围分发。</p>
      <div class="row actions">
        <button
          v-if="transfer.actions?.length"
          type="button"
          class="primary"
          :disabled="busy"
          @click="confirm"
        >
          <LoaderCircle v-if="busy" class="spin" :size="15"/><Check v-else :size="15"/>
          {{ transfer.actions[0] === 'transfer.confirm_sender' ? '确认交出' : '确认接收' }}
        </button>
        <button v-if="transfer.state === 'PENDING_APPROVAL' && transfer.approval_id && apiHasReview" type="button" class="secondary" @click="goApproval">
          <ShieldCheck :size="15"/>查看审批任务
        </button>
        <button type="button" class="secondary" @click="closeModal">关闭</button>
      </div>
    </template>
  </section>
</template>

<style scoped>
.transfer-sheet{display:grid;gap:14px}
.heading{justify-content:space-between;align-items:flex-start;gap:10px}.heading h2{margin:0 0 4px;font-size:20px}
.empty{display:grid;place-items:center;gap:8px;padding:28px 0;color:var(--muted)}
.error-banner{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:10px 12px;border-radius:8px;background:#fff1ef;color:#9c3424;font-size:13px}
.steps{gap:8px;flex-wrap:wrap;font-size:12px;color:var(--muted)}.steps span{display:flex;align-items:center;gap:4px;padding:5px 9px;border-radius:999px;background:#f3f5f8}.steps span.done{background:#e8f6ee;color:#166534}.steps i{flex:1;min-width:16px;height:1px;background:#dfe3e8}
.properties{margin:0;display:grid;grid-template-columns:96px minmax(0,1fr);background:#f7f8fa;padding:14px 16px;border-radius:8px;gap:9px 14px;font-size:13px;line-height:1.6}.properties dt{color:#717986}.properties dd{margin:0;color:#343c4a;white-space:pre-line;overflow-wrap:anywhere}
.reader-change-grid{display:grid;gap:5px;margin-top:6px}.reader-change-grid div{display:grid;grid-template-columns:68px minmax(0,1fr);gap:6px}.reader-change-grid b{font-weight:600}
.returned{display:flex;gap:10px;padding:12px 14px;border-radius:8px;background:#fff4ed;color:#9a3412;font-size:13px}.returned p{margin:4px 0 0}
.actions{justify-content:flex-end;gap:8px;flex-wrap:wrap}
.spin{animation:spin 1s linear infinite}@keyframes spin{to{transform:rotate(360deg)}}
</style>
