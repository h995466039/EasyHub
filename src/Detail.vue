<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { Bookmark, Check, Download, ExternalLink, Share2, Star, Archive, Send, LoaderCircle } from 'lucide-vue-next'
import { team } from './data'
import { FilePenLine, Plus, Pause, ArrowRightLeft } from 'lucide-vue-next'
import { businessArea, extraFields, visibility, reviewScope, canReview, date, number, safeUrl, saves, stars, uses, votes, type Entry, type Review } from './model'
import { hub, me, modal, toast, bookmark, notify, closeModal, publish, startNewVersion, openTransfer, showRatings, apiMode, apiMe, loadApi, submitReview, deleteEntryReview, refreshEntry } from './store'
import {
  downloadTool,
  getTool,
  openToolLink,
  getReviews,
  archiveTool,
  suspendTool,
  createTransfer,
  previewToolTransfer,
  listToolVersions,
  relistTool,
  listDepartmentOptions,
  listDepartmentMembers,
} from './api/client'
import type { ApiDepartment, ApiDepartmentMember, ApiPersonRef, ApiVersionListItem, ApiTransferPreview } from './api/types'
import { applyReviews, kindFromApi, reviewFromApi } from './api/adapters'
import AppIcon from './AppIcon.vue'
import SampleMerge from './SampleMerge.vue'
import { caseToolId } from './showcase'
import { isDemo,areaInfo } from './store'
const { item } = defineProps<{item:Entry}>()
const owner = computed(()=>item.author===hub.uid)
const canMaintain = computed(() => apiMode
  ? Boolean(item.api?.relations?.includes('maintainer') || item.api?.actions?.includes('versions.create'))
  : item.author === hub.uid)
const publishedSnapshot = {
  versionId: item.api?.versionId || '',
  version: item.version,
  name: item.name,
  desc: item.desc,
  instructions: item.instructions,
  tags: [...item.tags],
  manifest: item.manifest ? { ...item.manifest, fields: [...item.manifest.fields] } : undefined,
  kind: item.kind,
  source: { ...item.source },
  sourceUrl: item.api?.sourceUrl,
  checkSummary: item.api?.checkSummary ? { ...item.api.checkSummary } : undefined,
}
const hasPendingSubmission = computed(() => Boolean(item.api?.submissions?.some(s => s.state === 'PENDING')))
const hasEditableSubmission = computed(() => Boolean(item.api?.submissions?.some(s => ['DRAFT', 'RETURNED'].includes(s.state))))
const latestSubmission = computed(() => item.api?.submissions?.find(s => s.state === 'PENDING')
  || item.api?.submissions?.find(s => s.state === 'RETURNED')
  || item.api?.submissions?.[0])
const live = computed(()=>item.status==='已上架')
const statusLabel = computed(()=>{
  if (apiMode) {
    if (live.value && item.api?.pendingVersion) return '已上架 · 新版本待审核'
    if (live.value && item.api?.returnedReason) return '已上架 · 新版本已退回'
    if (item.api?.returnedReason) return '已退回'
    if (item.api?.pendingVersion) return '待审核'
  }
  return item.status
})
const hiddenReviews = computed(()=>apiMode ? Math.max(0, item.base.votes - item.reviews.length) : item.base.votes)
const saved = computed(()=>item.savers.includes(hub.uid))
const previous = computed(()=>item.reviews.find(r=>r.uid===hub.uid))
const hasActiveReview = computed(() => apiMode
  ? Boolean(previous.value || item.api?.myReviewState === 'ACTIVE')
  : Boolean(previous.value))
const canReviewAction = computed(() => apiMode
  ? Boolean(item.api?.actions?.includes('reviews.write'))
  : item.author !== hub.uid)
const canFavorite = computed(() => apiMode
  ? Boolean(item.api?.actions?.includes('favorites.write'))
  : item.author !== hub.uid)
const author = team[item.author]
const audit = computed(()=>modal.value==='review' && canReview(item,hub.uid))
const tab = ref(showRatings.value?'评价':'使用说明')
const rating = ref(previous.value?.score || 0)
const review = ref(previous.value?.text || '')
const reason = ref('')
const reject = ref(false)
const confirm = ref(false)
const share = ref(false)
const reviewsCursor = ref<string | null>(null)
const loadingMoreReviews = ref(false)
const actionBusy = ref(false)
const actionError = ref('')
const lifecycleReason = ref('')
const showTransferForm = ref(false)
const transferDepartments = ref<ApiDepartment[]>([])
const transferDeptId = ref('')
const transferMembers = ref<ApiDepartmentMember[]>([])
const transferRecipientId = ref('')
const transferReason = ref('')
const transferLoadingMembers = ref(false)
const transferAudienceMode = ref('OWNER_ONLY')
const transferAudienceDepartments = ref<string[]>([])
const transferPreview = ref<ApiTransferPreview | null>(null)
const transferPreviewLoading = ref(false)
const versions = ref<ApiVersionListItem[]>([])
const versionsLoading = ref(false)
const versionsError = ref('')
const versionReviewsLoading = ref(false)
const reviewsError = ref('')
const selectedVersionId = ref('')
const publishedVersionId = ref(item.api?.versionId || '')
const maintainer = ref<ApiPersonRef | null>(null)
const myReviewVersionId = ref('')
const myReviewVersionSemver = ref('')
let versionLoadSequence = 0
let reviewLoadSequence = 0

function contextFor(permission: string) {
  return (apiMe.value?.contexts || []).find(context => context.capabilities.includes(permission)) || null
}
const canArchive = computed(() => apiMode && Boolean(item.api?.actions?.includes('tools.archive')))
const canSuspend = computed(() => apiMode && Boolean(item.api?.actions?.includes('tools.suspend')))
const canTransfer = computed(() => apiMode && Boolean(item.api?.actions?.includes('tools.transfer')))
const canRelist = computed(() => apiMode && Boolean(item.api?.actions?.includes('tools.relist')) && ['已归档', '已暂停'].includes(item.status))
const selectedVersion = computed(() => {
  const versionId = selectedVersionId.value || publishedVersionId.value
  return versions.value.find(version => version.id === versionId) || null
})
const selectedVersionActions = computed(() => selectedVersion.value?.actions || [])
const reviewOnOtherVersion = computed(() => Boolean(
  apiMode
  && hasActiveReview.value
  && selectedVersionId.value
  && myReviewVersionId.value
  && myReviewVersionId.value !== selectedVersionId.value,
))
const myReviewVersionLabel = computed(() => {
  if (myReviewVersionSemver.value) return myReviewVersionSemver.value
  const matched = versions.value.find(version => version.id === myReviewVersionId.value)
  return matched?.semver || myReviewVersionId.value
})
const selectedVersionLabel = computed(() => selectedVersion.value?.semver || selectedVersionId.value)
const MANIFEST_EXTRA_KEYS: Record<string, string[]> = {
  SKILL: ['client', 'input_example', 'output_example'],
  MCP: ['transport', 'authorization', 'data_scope'],
  小工具: ['platform', 'entrypoint'],
  脚本: ['runtime', 'dependencies', 'change_scope'],
}

function manifestForVersion(version: ApiVersionListItem) {
  const source = (version.manifest || {}) as Record<string, unknown>
  const kind = kindFromApi(version.kind)
  return {
    environment: String(source.environment || ''),
    access: String(source.data_access || source.access || ''),
    fields: (MANIFEST_EXTRA_KEYS[kind] || []).map(key => String(source[key] || '')),
  }
}

const canOpenLink = computed(() => !apiMode || selectedVersionActions.value.includes('tools.open_link'))
const canDownload = computed(() => !apiMode || selectedVersionActions.value.includes('tools.download'))
const canAcquire = computed(() => !apiMode || Boolean(
  selectedVersion.value
  && selectedVersion.value.available !== false
  && selectedVersionActions.value.includes(item.source.kind === 'url' ? 'tools.open_link' : 'tools.download'),
))
const maintainerName = computed(() =>
  maintainer.value?.display_name
  || maintainer.value?.name
  || (maintainer.value?.id ? maintainer.value.id : '当前无有效维护关系（维护方信息未加载）'),
)

async function archiveCurrent() {
  if (!canArchive.value || actionBusy.value || !item.api?.etag) return
  const assignment = contextFor('tools.archive')
  if (!assignment) { actionError.value = '当前任职没有归档权限'; return }
  const reason = lifecycleReason.value.trim() || '维护人停止维护'
  actionBusy.value = true
  actionError.value = ''
  try {
    await archiveTool(item.id, assignment.assignment_id, item.api.etag, reason)
    toast('工具已归档，已退出现行检索与分发')
    await refreshEntry(item)
    await loadApi()
  } catch (error) {
    actionError.value = error instanceof Error ? error.message : '归档失败'
  } finally {
    actionBusy.value = false
  }
}

async function suspendCurrent() {
  if (!canSuspend.value || actionBusy.value || !item.api?.etag) return
  const assignment = contextFor('tools.suspend')
  if (!assignment) { actionError.value = '当前任职没有紧急暂停权限'; return }
  const reason = lifecycleReason.value.trim()
  if (!reason) { actionError.value = '紧急暂停必须填写原因'; return }
  actionBusy.value = true
  actionError.value = ''
  try {
    await suspendTool(item.id, assignment.assignment_id, item.api.etag, reason)
    toast('工具已紧急停止分发，未兑换下载引用已失效')
    await refreshEntry(item)
    await loadApi()
  } catch (error) {
    actionError.value = error instanceof Error ? error.message : '暂停失败'
  } finally {
    actionBusy.value = false
  }
}

async function relistCurrent() {
  if (!canRelist.value || actionBusy.value || !item.api?.etag) return
  const assignment = contextFor('tools.relist') || contextFor('tools.archive') || contextFor('tools.suspend')
  if (!assignment) { actionError.value = '当前任职没有复核恢复权限'; return }
  const reason = lifecycleReason.value.trim()
  if (!reason) { actionError.value = '恢复上架必须填写复核原因'; return }
  actionBusy.value = true
  actionError.value = ''
  try {
    const result = await relistTool(item.id, assignment.assignment_id, item.api.etag, reason)
    toast(result.state === 'UNASSIGNED' ? '恢复申请已提交，等待分派审核人' : '恢复申请已提交，等待独立审核')
    await refreshEntry(item)
    await loadApi()
  } catch (error) {
    actionError.value = error instanceof Error ? error.message : '恢复申请失败'
  } finally {
    actionBusy.value = false
  }
}

async function openTransferForm() {
  showTransferForm.value = true
  actionError.value = ''
  transferPreview.value = null
  transferAudienceDepartments.value = []
  if (!transferDepartments.value.length) {
    try {
      const page = await listDepartmentOptions()
      transferDepartments.value = page.items || []
    } catch (error) {
      actionError.value = error instanceof Error ? error.message : '部门列表加载失败'
    }
  }
}

async function loadTransferMembers() {
  transferMembers.value = []
  transferRecipientId.value = ''
  if (!transferDeptId.value) return
  transferLoadingMembers.value = true
  try {
    const directory = contextFor('directory.read') || contextFor('departments.read')
    if (!directory) throw new Error('没有可查询成员的目录任职')
    const page = await listDepartmentMembers(transferDeptId.value, directory.assignment_id, false)
    transferMembers.value = page.items || []
  } catch (error) {
    actionError.value = error instanceof Error ? error.message : '目标部门成员加载失败'
  } finally {
    transferLoadingMembers.value = false
  }
}

async function submitTransfer() {
  if (actionBusy.value) return
  const assignment = contextFor('tools.transfer')
  if (!assignment) { actionError.value = '当前任职没有移交权限'; return }
  if (!transferDeptId.value || !transferRecipientId.value) {
    actionError.value = '请选择接收部门与接收维护人'
    return
  }
  if (!transferReason.value.trim()) {
    actionError.value = '请填写移交原因'
    return
  }
  if (transferPreview.value) {
    actionBusy.value = true
    actionError.value = ''
    try {
      const created = await createTransfer(item.id, assignment.assignment_id, {
        new_department_id: transferDeptId.value,
        new_maintainer_id: transferRecipientId.value,
        audience: {
          mode: transferAudienceMode.value,
          department_ids: transferAudienceMode.value === 'SELECTED' ? transferAudienceDepartments.value : [],
        },
        reason: transferReason.value.trim(),
        preview_id: transferPreview.value.preview_id,
      })
      toast('移交申请已发起，等待交出方与接收方确认')
      showTransferForm.value = false
      transferPreview.value = null
      openTransfer(created.id)
    } catch (error) {
      actionError.value = error instanceof Error ? error.message : '移交申请创建失败，请重新预览'
      if (error && typeof error === 'object' && 'code' in error && (error as { code?: string }).code === 'PREVIEW_STALE') transferPreview.value = null
    } finally {
      actionBusy.value = false
    }
    return
  }
  transferPreviewLoading.value = true
  actionError.value = ''
  try {
    transferPreview.value = await previewToolTransfer(item.id, assignment.assignment_id, {
      new_department_id: transferDeptId.value,
      new_maintainer_id: transferRecipientId.value,
      audience: {
        mode: transferAudienceMode.value,
        department_ids: transferAudienceMode.value === 'SELECTED' ? transferAudienceDepartments.value : [],
      },
      reason: transferReason.value.trim(),
    })
    if (!transferPreview.value.can_submit || transferPreview.value.blockers?.length) actionError.value = '当前移交存在阻断项，请处理后重新预览'
    else toast('预览已生成，请核对读者范围后确认提交')
  } catch (error) {
    actionError.value = error instanceof Error ? error.message : '移交预览失败'
  } finally {
    transferPreviewLoading.value = false
  }
}

function applyVersionMetadata(version: ApiVersionListItem) {
  if (!item.api) item.api = {}
  item.api.versionId = version.id
  item.api.sourceUrl = version.source_url || undefined
  item.api.checkSummary = version.check_summary
  item.version = version.semver || item.version
  item.name = version.name || item.name
  item.desc = version.summary || item.desc
  item.instructions = version.instructions || item.instructions
  if (version.tags !== undefined) item.tags = [...version.tags]
  item.manifest = manifestForVersion(version)
  if (version.kind) item.kind = version.kind as Entry['kind']
  if (version.source_type === 'URL') {
    item.source = { kind: 'url', url: version.source_url || '' }
  } else if (version.source_type === 'FILE') {
    item.source = { kind: 'file', name: version.artifact?.filename || '已上传附件', data: '' }
  }
}

function restorePublishedVersion() {
  const published = versions.value.find(version => version.id === publishedVersionId.value)
  if (published) {
    applyVersionMetadata(published)
    return
  }
  if (!item.api) item.api = {}
  item.api.versionId = publishedVersionId.value || publishedSnapshot.versionId
  item.api.sourceUrl = publishedSnapshot.sourceUrl
  item.api.checkSummary = publishedSnapshot.checkSummary
  item.version = publishedSnapshot.version
  item.name = publishedSnapshot.name
  item.desc = publishedSnapshot.desc
  item.instructions = publishedSnapshot.instructions
  item.tags = [...publishedSnapshot.tags]
  item.manifest = publishedSnapshot.manifest
    ? { ...publishedSnapshot.manifest, fields: [...publishedSnapshot.manifest.fields] }
    : undefined
  item.kind = publishedSnapshot.kind
  item.source = { ...publishedSnapshot.source }
}

function restoreSelectedVersionMetadata() {
  if (!selectedVersionId.value) {
    restorePublishedVersion()
    return
  }
  const selected = versions.value.find(version => version.id === selectedVersionId.value)
  if (selected) applyVersionMetadata(selected)
}

async function loadVersionReviews(versionId?: string, preserveDraft = false) {
  if (!apiMode) return false
  const sequence = ++reviewLoadSequence
  const draftRating = rating.value
  const draftReview = review.value
  versionReviewsLoading.value = true
  reviewsError.value = ''
  try {
    const page = await getReviews(item.id, undefined, versionId || undefined)
    if (sequence !== reviewLoadSequence) return false
    const toolReview = page.my_review_any_version ?? null
    applyReviews(item, page.items || [], page, hub.uid)
    if (item.api) item.api.reviewsCursor = page.next_cursor || null
    myReviewVersionId.value = toolReview?.version_id || page.my_review_tool_version_id || ''
    myReviewVersionSemver.value = versions.value.find(version => version.id === myReviewVersionId.value)?.semver || ''
    const mine = item.reviews.find(entry => entry.uid === hub.uid)
    if (preserveDraft) {
      rating.value = draftRating
      review.value = draftReview
    } else if (mine) {
      rating.value = mine.score
      review.value = mine.text
    } else if (toolReview) {
      rating.value = toolReview.score
      review.value = toolReview.text
    } else {
      rating.value = 0
      review.value = ''
    }
    return true
  } catch (error) {
    if (sequence !== reviewLoadSequence) return false
    if (preserveDraft) {
      rating.value = draftRating
      review.value = draftReview
      toast(error instanceof Error ? error.message : '评价状态刷新失败，请稍后重试')
      return false
    }
    reviewsError.value = error instanceof Error ? error.message : '版本评价加载失败'
    item.reviews = []
    if (item.api) item.api.reviewsCursor = null
    return false
  } finally {
    if (sequence === reviewLoadSequence) versionReviewsLoading.value = false
  }
}

async function selectVersion(versionId: string) {
  versionsError.value = ''
  if (!versionId) {
    selectedVersionId.value = ''
    restorePublishedVersion()
    await loadVersionReviews()
    return
  }
  selectedVersionId.value = versionId
  const version = versions.value.find(row => row.id === versionId)
  if (!version) {
    versionsError.value = '指定版本不可用或已撤回，未自动切换其他版本'
    return
  }
  applyVersionMetadata(version)
  await loadVersionReviews(versionId)
}

async function loadVersions() {
  if (!apiMode) return
  const sequence = ++versionLoadSequence
  versionsLoading.value = true
  versionsError.value = ''
  try {
    const result = await listToolVersions(item.id)
    if (sequence !== versionLoadSequence) return
    versions.value = result.items || []
    let focusedVersion = ''
    try {
      const focusKey = `easyhub:focusVersion:${item.id}`
      focusedVersion = sessionStorage.getItem(focusKey) || ''
      if (focusedVersion) sessionStorage.removeItem(focusKey)
    } catch {
      focusedVersion = ''
    }
    const requestedVersion = focusedVersion || selectedVersionId.value || item.api?.versionId || versions.value[0]?.id || ''
    if (!requestedVersion) return
    const version = versions.value.find(row => row.id === requestedVersion)
    if (!version) {
      selectedVersionId.value = requestedVersion
      versionsError.value = '指定版本不可用或已撤回，未自动切换其他版本'
      return
    }
    selectedVersionId.value = requestedVersion
    applyVersionMetadata(version)
    await loadVersionReviews(requestedVersion)
  } catch (error) {
    if (sequence !== versionLoadSequence) return
    versionsError.value = error instanceof Error ? error.message : '版本列表加载失败'
  } finally {
    if (sequence === versionLoadSequence) versionsLoading.value = false
  }
}

async function loadMaintainer() {
  if (!apiMode) return
  try {
    const detail = await getTool(item.id)
    maintainer.value = detail.maintainer || null
    if (detail.current_version?.id) publishedVersionId.value = detail.current_version.id
    if (detail.actions) {
      item.api = { ...(item.api || {}), actions: detail.actions }
    }
  } catch {
    /* The main detail hydration still reports its own errors. */
  }
}

onMounted(() => { void loadVersions(); void loadMaintainer() })
const link = computed(()=>location.href.split('#')[0]+'#tool/'+item.id)
async function rate() {
  if (!rating.value || !canReviewAction.value || !live.value) return
  try {
    if (apiMode) {
      const wasExisting = hasActiveReview.value
      await submitReview(item, rating.value, review.value)
      await loadVersionReviews(selectedVersionId.value || undefined)
      toast(wasExisting ? '评价已保存' : '评价已发表')
      return
    }
    item.reviews = [{uid:hub.uid, time:Date.now(), text:review.value, score:rating.value}, ...item.reviews.filter(r=>r.uid!==hub.uid)]
    notify(item,`${me.value.name}评价了你的「${item.name}」`);toast('评价已保存')
  } catch (error) {
    const message = error instanceof Error ? error.message : '评价保存失败'
    if (apiMode && error && typeof error === 'object' && 'status' in error && [409, 412, 428].includes(Number((error as {status?: number}).status))) {
      await refreshEntry(item)
      restoreSelectedVersionMetadata()
      const refreshed = await loadVersionReviews(selectedVersionId.value || undefined, true)
      toast(refreshed
        ? '评价状态已更新，你的输入已保留，请核对后重试'
        : '评价状态可能已更新，你的输入已保留，请重试同步')
    } else {
      toast(message)
    }
  }
}
async function removeRating() {
  try {
    await deleteEntryReview(item)
    await loadVersionReviews(selectedVersionId.value || undefined)
    rating.value = 0
    review.value = ''
    toast('评价已撤销')
  } catch (error) {
    if (apiMode && error && typeof error === 'object' && 'status' in error && [409, 412, 428].includes(Number((error as {status?: number}).status))) {
      await refreshEntry(item)
      restoreSelectedVersionMetadata()
      await loadVersionReviews(selectedVersionId.value || undefined, true)
      toast('评价状态已更新，你的输入已保留，请核对后重试')
    } else {
      toast(error instanceof Error ? error.message : '撤销失败')
    }
  }
}
async function loadMoreReviews() {
  if (!apiMode || !item.api?.reviewsCursor || loadingMoreReviews.value) return
  const cursor = item.api.reviewsCursor
  const versionId = selectedVersionId.value
  const sequence = reviewLoadSequence
  loadingMoreReviews.value = true
  try {
    const page = await getReviews(item.id, cursor, versionId || undefined)
    if (sequence !== reviewLoadSequence || versionId !== selectedVersionId.value) return
    const existing = new Set(item.reviews.map(r => r.uid))
    for (const review of page.items || []) {
      const mapped = reviewFromApi(review)
      if (!existing.has(mapped.uid)) {
        item.reviews.push(mapped)
        existing.add(mapped.uid)
      }
    }
    item.api.reviewsCursor = page.next_cursor || null
  } catch (error) {
    toast(error instanceof Error ? error.message : '评价加载失败')
  } finally {
    loadingMoreReviews.value = false
  }
}
function decide(approve:boolean) {
  if (!audit.value || (!approve && !reason.value)) return
  item.status = approve?'已上架':'已退回'; item.reason=approve?'':reason.value; item.time=Date.now()
  notify(item,`「${item.name}」${item.status}`);closeModal(); toast(item.status)
}
async function copy() {
  try { await navigator.clipboard.writeText(link.value);toast('链接已复制') }
  catch {toast('请手动复制下方链接')}
}
async function acquire() {
  if (!live.value) return
  if (apiMode) {
    if (!canAcquire.value) {
      toast(item.source.kind === 'url' ? '当前任职没有访问该外链的权限' : '当前任职没有下载该版本的权限')
      return
    }
    const version = selectedVersion.value
    if (!version || version.available === false) {
      toast('所选版本当前不可分发，未自动切换其他版本')
      return
    }
    const versionId = version.id
    if (item.source.kind === 'url') {
      const popup = window.open('about:blank', '_blank')
      if (!popup) { toast('浏览器拦截了新窗口，请允许弹窗后重试'); return }
      popup.opener = null
      try {
        const opened = await openToolLink(item.id, versionId)
        const url = safeUrl(opened.https_url || item.api?.sourceUrl || item.source.url)
        if (!url) {
          popup.close()
          toast('链接无效')
          return
        }
        popup.location.replace(url)
      } catch (error) {
        popup.close()
        toast(error instanceof Error ? error.message : '外链打开失败')
        return
      }
    } else {
      try {
        const { blob, filename } = await downloadTool(item.id, versionId)
        const a = document.createElement('a')
        a.download = filename
        a.href = URL.createObjectURL(blob)
        a.click()
        setTimeout(() => URL.revokeObjectURL(a.href), 3000)
      } catch (error) {
        toast(error instanceof Error ? error.message : '下载失败')
        return
      }
    }
    if (!owner.value && !item.users.includes(hub.uid)) item.users.push(hub.uid)
    await refreshEntry(item)
    if (selectedVersionId.value) {
      const version = versions.value.find(row => row.id === selectedVersionId.value)
      if (version) applyVersionMetadata(version)
      await loadVersionReviews(selectedVersionId.value)
    } else {
      restorePublishedVersion()
      await loadVersionReviews()
    }
    return
  }
  if (item.source.kind==='url') {
    const url=safeUrl(item.source.url)
    if (!url) {toast('链接无效');return}
    window.open(url,'_blank','noopener,noreferrer')
  } else {
    const a=document.createElement('a')
    if (item.source.kind==='demo') {
      a.download=item.name+'-使用说明.txt'
      a.href=URL.createObjectURL(new Blob([item.name+' · Easy Hub 演示资源\n\n'+item.desc+'\n\n'+item.instructions],{type:'text/plain;charset=utf-8'}))
    } else {
      const binary=atob(item.source.data)
      a.download=item.source.name
      a.href=URL.createObjectURL(new Blob([Uint8Array.from(binary,ch=>ch.charCodeAt(0))],{type:'application/octet-stream'}))
    }
    a.click(); setTimeout(()=>URL.revokeObjectURL(a.href),3000)
  }
  if (!owner.value && !item.users.includes(hub.uid)) item.users.push(hub.uid)
}
</script>
<template>
  <section class="detail">
    <div class="row heading"><AppIcon :name="item.icon"/><div><h2 id="dialog-name">{{ item.name }}</h2>
      <div class="row minor"><span :class="'kind kind-'+item.kind">{{ item.kind }}</span> v{{ item.version }} · {{ statusLabel }}</div></div>
    </div>
    <div v-if="apiMode && (versions.length || versionsLoading || versionsError)" class="version-picker">
      <label>使用版本
        <select :value="selectedVersionId" :disabled="versionsLoading || versionReviewsLoading" aria-label="选择已批准版本" @change="selectVersion(($event.target as HTMLSelectElement).value)">
          <option value="">当前在架版本</option>
          <option v-for="version in versions" :key="version.id" :value="version.id">v{{ version.semver || '—' }} · {{ version.state === 'APPROVED' ? '已批准' : version.state }}{{ version.available === false ? ' · 当前不可分发' : ' · 可分发' }}</option>
        </select>
      </label>
      <p v-if="versionsLoading" class="minor" role="status">版本信息加载中…</p>
      <p v-else-if="versionReviewsLoading" class="minor" role="status">正在加载所选版本内容与评价…</p>
      <p v-if="versionsError" class="error lifecycle-error" role="alert">{{ versionsError }} <button type="button" class="secondary small-btn" @click="loadVersions">重试</button></p>
      <p v-else-if="selectedVersion?.unavailable_reason" class="minor">该版本当前不可分发：{{ selectedVersion.unavailable_reason }}</p>
      <p v-else-if="selectedVersion?.change_note" class="minor">更新说明：{{ selectedVersion.change_note }}</p>
    </div>
    <p>{{ item.desc }}</p>
    <div class="row byline"><img :src="author.face" alt=""/>{{ author.name }} · {{ item.domain }} · {{ date(item.time) }}</div>
    <div v-if="live" class="row metrics">
      <span class="metric"><Star class="star" :size="17"/>{{ stars(item) }} ({{ votes(item) }} 人评分)</span>
      <template v-if="item.source.kind==='url'">
        <span>{{ number(item.api?.linkOpens ?? item.base.uses) }} 次访问</span>
      </template>
      <template v-else>
        <span>{{ number(uses(item)) }} 次下载</span>
        <span>{{ number(item.api?.downloaders ?? item.base.adopters ?? 0) }} 人下载</span>
      </template>
      <span>{{ number(saves(item)) }} 收藏</span>
    </div>
    <div v-if="live" class="row tools">
      <button v-if="canAcquire" class="primary" :disabled="versionsLoading || versionReviewsLoading || !selectedVersion || selectedVersion.available === false" @click="acquire"><component :is="item.source.kind==='url'?ExternalLink:Download" :size="17"/>{{ item.source.kind==='demo'?'下载示例说明':item.source.kind==='url'?'访问工具':'下载工具' }}</button>
      <span v-else-if="apiMode && versionsLoading" class="minor">版本信息加载中…</span>
      <span v-else-if="apiMode && selectedVersion?.available === false" class="minor">所选版本当前不可分发，未自动切换其他版本；仅可查看说明</span>
      <span v-else-if="apiMode && selectedVersionId && !selectedVersion" class="minor">指定版本不可用，未自动切换其他版本；仅可查看说明</span>
      <span v-else-if="apiMode" class="minor">当前任职无下载/访问权限，仅可查看说明</span>
      <button class="secondary" v-if="canFavorite" :class="{accent:saved}" @click="bookmark(item)"><Bookmark :size="16" :fill="saved?'currentColor':'none'"/>{{ saved?'已收藏':'收藏' }}</button>
      <button class="secondary" @click="share=!share"><Share2 :size="16"/>分享</button>
    </div>
    <div v-if="share" class="sharing"><div class="row"><input :value="link" readonly aria-label="分享链接" @focus="($event.target as HTMLInputElement).select()"/><button class="secondary" @click="copy">复制链接</button></div><small>仅限有访问权限的同事{{ apiMode ? ' · 打开链接后需登录并具备访问权限' : ' · 本地原型的发布数据不跨浏览器同步' }}</small></div>
    <div class="tabs row" v-if="live"><button v-for="t in ['使用说明','评价']" :key="t" :class="{current:tab===t}" @click="tab=t">{{ t }}{{ t==='评价'?` (${apiMode ? votes(item) : item.reviews.length})`:'' }}</button></div>
    <SampleMerge v-if="isDemo && live && !owner && item.id===caseToolId && tab==='使用说明'" :item="item" @rate="tab='评价'"/>
    <div v-if="tab==='使用说明'" class="manual">
      <dl class="properties">
        <dt>业务领域</dt><dd>{{ areaInfo(businessArea(item)).title }}</dd>
        <dt>可见团队</dt><dd>{{ visibility(item) }}</dd>
        <template v-if="apiMode">
          <dt>当前维护人</dt><dd>{{ maintainerName }}<span v-if="!canMaintain" class="readonly-mark"> · 只读</span></dd>
        </template>
        <template v-if="!live"><dt>审核范围</dt><dd>{{ reviewScope(item) }} · 独立审核</dd></template>
        <dt>工具来源</dt><dd>{{ item.source.kind==='demo'?'演示说明（非可执行文件）':item.source.kind==='url'?item.source.url:item.source.name }}</dd>
        <template v-if="item.manifest">
          <dt>适用环境</dt><dd>{{ item.manifest.environment }}</dd>
          <dt>数据访问</dt><dd>{{ item.manifest.access }}</dd>
          <template v-for="(field,i) in extraFields[item.kind]" :key="field"><dt>{{ field }}</dt><dd>{{ item.manifest.fields?.[i] || '—' }}</dd></template>
        </template>
        <template v-if="apiMode && item.api?.checkSummary">
          <dt>附件检查</dt>
          <dd>
            {{ item.api.checkSummary.level === 'CONTENT' ? '内容检查' : '基础格式检查' }} ·
            {{ item.api.checkSummary.state === 'PASSED'
              ? (item.api.checkSummary.level === 'CONTENT' ? '已通过' : '通过（未做内容扫描）')
              : item.api.checkSummary.state === 'NOT_CONNECTED' ? '未接入内容检查'
              : item.api.checkSummary.state === 'FAILED' ? '未通过'
              : item.api.checkSummary.state === 'TIMEOUT' ? '超时' : '检查中' }}
          </dd>
        </template>
      </dl>
      <h3 v-if="!live">使用说明</h3>
      <p>{{ item.instructions }}</p>
      <div class="row tag-line"><span v-for="t in item.tags" :key="t"># {{ t }}</span></div>
    </div>
    <template v-else>
      <p v-if="versionReviewsLoading" class="minor" role="status">正在加载该版本评价…</p>
      <p v-else-if="reviewsError" class="error lifecycle-error" role="alert">
        {{ reviewsError }}
        <button type="button" class="secondary small-btn" @click="loadVersionReviews(selectedVersionId || undefined)">重试</button>
      </p>
      <template v-else>
        <form v-if="canReviewAction" @submit.prevent="rate">
          <div class="row rate">你的评分 <button v-for="i in 5" :key="i" type="button" :aria-label="`${i} 星`" :aria-pressed="rating===i" @click="rating=i"><Star :size="24" :class="{star:i<=rating}"/></button></div>
          <textarea v-model.trim="review" placeholder="分享使用场景或改进建议（选填，最多 500 字）" aria-label="评价内容" maxlength="500" rows="3"/>
          <p v-if="reviewOnOtherVersion" class="minor review-version-note">
            你的当前评价记录在版本 v{{ myReviewVersionLabel }}；提交后将更新为所选版本 v{{ selectedVersionLabel }}，仍只计一份评价。
          </p>
          <div class="row form-actions">
            <button v-if="hasActiveReview" class="secondary" type="button" @click="removeRating">撤销评价</button>
            <button class="primary" :disabled="!rating"><Send :size="15"/>{{ hasActiveReview ? '更新评价' : (item.api?.myReviewState === 'RETRACTED' ? '重新评价' : '发表评价') }}</button>
          </div>
        </form>
        <p v-else-if="apiMode" class="minor">作者与当前维护人不能评价或收藏该工具。</p>
        <div v-for="r in item.reviews" :key="r.uid" class="review">
          <div class="row">
            <img v-if="team[r.uid]?.face" :src="team[r.uid].face" alt=""/>
            <span v-else class="avatar-letter">{{ (team[r.uid]?.name || '同').slice(0,1) }}</span>
            {{ team[r.uid]?.name || '同事' }}<Star :size="14" class="star"/>{{ r.score }}<small>{{ date(r.time) }}</small>
          </div>
          <p v-if="r.text">{{ r.text }}</p>
        </div>
        <button v-if="apiMode && hiddenReviews > 0" type="button" class="secondary load-more" :disabled="loadingMoreReviews" @click="loadMoreReviews">
          {{ loadingMoreReviews ? '正在加载…' : `继续读取评价（还有 ${hiddenReviews} 条）` }}
        </button>
        <p class="minor" v-if="hiddenReviews > 0 && !apiMode">另有 {{ hiddenReviews }} 条历史评分</p>
        <p class="minor" v-if="apiMode ? !item.reviews.length && hiddenReviews === 0 : !votes(item)">暂无评价</p>
      </template>
    </template>
    <template v-if="!apiMode && audit">
      <textarea v-if="reject" placeholder="请填写退回原因" v-model.trim="reason" rows="2" maxlength="200"/>
      <div class="form-actions row" v-if="reject"><button class="secondary" @click="reject=false">取消</button><button :disabled="!reason" class="primary" @click="decide(false)">确认退回</button></div>
      <div class="form-actions row" v-else><button class="secondary" @click="reject=true">退回修改</button><button class="primary" @click="decide(true)"><Check :size="16"/>通过并上架</button></div>
    </template>
    <div class="owner" v-else-if="!apiMode && owner && tab==='使用说明'">
      <p class="minor" v-if="item.status==='待审核'">等待{{ reviewScope(item) }}范围的独立审核人处理</p>
      <template v-else-if="!live"><p v-if="item.reason">退回原因：{{ item.reason }}</p><button class="secondary" @click="publish(item)">编辑后重新提交</button></template>
      <button v-else-if="!confirm" class="row" @click="confirm=true"><Archive :size="16"/>归档工具</button>
      <div class="row form-actions" v-else><span>归档后将从集市和榜单移除</span><button @click="confirm=false">取消</button><button class="secondary" @click="item.status='已归档';closeModal();toast('工具已归档')">确认归档</button></div>
    </div>
    <div class="owner" v-else-if="apiMode && (canMaintain || canArchive || canSuspend || canTransfer) && tab==='使用说明'">
      <template v-if="canMaintain">
      <p class="minor" v-if="live && hasPendingSubmission">
        申报版本 v{{ latestSubmission?.semver }} 已提交，等待独立审核人处理；当前上架版本 v{{ item.version }} 继续可用。
      </p>
      <template v-else-if="hasEditableSubmission">
        <p v-if="latestSubmission?.state === 'RETURNED'" class="minor">
          申报版本 v{{ latestSubmission?.semver }} 被退回：{{ latestSubmission?.returned_reason || '请修改后重新提交' }}
        </p>
        <p v-else class="minor">申报版本 v{{ latestSubmission?.semver }} 草稿可继续编辑。</p>
        <button class="secondary" @click="publish(item)"><FilePenLine :size="15"/>继续修改</button>
      </template>
      <template v-else-if="item.status==='已归档'">
        <p class="minor">工具已归档并退出现行分发，发新版并通过审核后才可重新上架。</p>
        <button class="secondary" @click="startNewVersion(item)"><Plus :size="15"/>发新版重新提交</button>
      </template>
      <template v-else-if="live">
        <p class="minor">当前上架版本 v{{ item.version }} · 可作为维护人发布新版本，新版本经审批后才会替换在架内容。</p>
        <button class="secondary" @click="startNewVersion(item)"><Plus :size="15"/>发布新版本</button>
      </template>
      <p v-else-if="item.status==='已暂停'" class="minor">工具已被暂停，当前不可下载或访问，请联系平台运营处理。</p>
      <p v-else-if="item.status==='待审核'" class="minor">等待独立审核人处理。</p>
      </template>
      <div v-if="apiMode && (canArchive || canSuspend || canTransfer)" class="lifecycle-box">
        <strong>维护与生命周期</strong>
        <p class="minor">
          归档用于停止常规维护并退出检索/分发；紧急暂停立即停止分发；归属移交需交出方、接收方确认与独立审核后才生效。
        </p>
        <div v-if="canArchive || canSuspend" class="row lifecycle-row">
          <input v-model="lifecycleReason" maxlength="300" :placeholder="canSuspend ? '原因（紧急暂停必填）' : '原因（选填）'" aria-label="操作原因"/>
          <button v-if="canArchive && live" type="button" class="secondary small-btn" :disabled="actionBusy" @click="archiveCurrent"><Archive :size="14"/>归档停止维护</button>
          <button v-if="canSuspend" type="button" class="secondary danger-btn small-btn" :disabled="actionBusy || !lifecycleReason.trim()" @click="suspendCurrent"><Pause :size="14"/>紧急暂停分发</button>
          <button v-if="canRelist" type="button" class="secondary small-btn" :disabled="actionBusy || !lifecycleReason.trim()" @click="relistCurrent"><Send :size="14"/>申请复核恢复</button>
        </div>
        <div v-if="canTransfer && live" class="row lifecycle-row">
          <button v-if="!showTransferForm" type="button" class="secondary small-btn" @click="openTransferForm"><ArrowRightLeft :size="14"/>发起归属移交</button>
          <button v-else type="button" class="secondary small-btn" @click="showTransferForm = false">收起源移交表单</button>
        </div>
        <div v-if="showTransferForm" class="transfer-form">
          <label>接收部门
            <select v-model="transferDeptId" @change="loadTransferMembers">
              <option value="">请选择有效部门</option>
              <option v-for="dept in transferDepartments" :key="dept.id" :value="dept.id">{{ dept.name }}</option>
            </select>
          </label>
          <label>接收维护人
            <select v-model="transferRecipientId" :disabled="transferLoadingMembers || !transferMembers.length">
              <option value="">{{ transferLoadingMembers ? '正在加载成员…' : (transferMembers.length ? '请选择接收人' : '请先选择部门') }}</option>
              <option v-for="member in transferMembers" :key="member.person.id" :value="member.person.id">
                {{ member.person.display_name || member.person.name }} · {{ member.job_title || '员工' }}
              </option>
            </select>
          </label>
          <label>移交原因
            <input v-model="transferReason" maxlength="300" placeholder="说明移交背景与后续维护安排"/>
          </label>
          <label>拟共享范围
            <select v-model="transferAudienceMode">
              <option value="OWNER_ONLY">仅资产部门</option>
              <option value="OWNER_TREE">资产部门及下级</option>
              <option value="ORG">全组织</option>
              <option value="SELECTED">资产部门 + 指定部门（不含子级）</option>
            </select>
          </label>
          <div v-if="transferAudienceMode === 'SELECTED'" class="transfer-audience-checks">
            <small>显式选择共享部门</small>
            <label v-for="dept in transferDepartments" :key="`audience-${dept.id}`">
              <input v-model="transferAudienceDepartments" type="checkbox" :value="dept.id"/>{{ dept.name }}
            </label>
          </div>
          <div v-if="transferPreview" class="transfer-preview">
            <strong>读者范围变更预览</strong>
            <p>{{ transferPreview.reader_changes?.summary || '请核对新增、失去及保留的读者范围。' }}</p>
            <div v-if="transferPreview.reader_changes" class="reader-change-grid">
              <div><b>新增读者</b><span>{{ transferPreview.reader_changes.added?.map(dept => dept.path_label || dept.name).join('、') || '无' }}</span></div>
              <div><b>失去读者</b><span>{{ transferPreview.reader_changes.removed?.map(dept => dept.path_label || dept.name).join('、') || '无' }}</span></div>
              <div><b>保留读者</b><span>{{ transferPreview.reader_changes.retained?.map(dept => dept.path_label || dept.name).join('、') || '无' }}</span></div>
            </div>
            <p class="minor">当前范围：{{ transferPreview.current_audience?.summary?.direct_label || transferPreview.current_audience?.mode || '—' }}<template v-if="transferPreview.proposed_audience"> → 拟共享范围：{{ transferPreview.proposed_audience.summary?.direct_label || transferPreview.proposed_audience.mode || '—' }}</template></p>
            <small>审批范围：{{ transferPreview.approval_scope?.label || '—' }} · 有效至 {{ transferPreview.expires_at || '—' }}</small>
            <ul v-if="transferPreview.blockers?.length"><li v-for="blocker in transferPreview.blockers" :key="typeof blocker === 'string' ? blocker : `${blocker.code}:${blocker.path}`">{{ typeof blocker === 'string' ? blocker : blocker.message || blocker.code }}</li></ul>
          </div>
          <button type="button" class="primary small-btn" :disabled="actionBusy || transferPreviewLoading || !transferDeptId || !transferRecipientId || !transferReason.trim() || (transferAudienceMode === 'SELECTED' && !transferAudienceDepartments.length)" @click="submitTransfer">
            <LoaderCircle v-if="transferPreviewLoading || actionBusy" class="spin" :size="14"/><ArrowRightLeft v-else :size="14"/>{{ transferPreview ? '确认提交移交' : '生成移交预览' }}
          </button>
        </div>
        <p v-if="actionError" class="error lifecycle-error" role="alert">{{ actionError }}</p>
      </div>
    </div>
    <div class="owner" v-else-if="apiMode && !canMaintain && tab==='使用说明'">
      <p class="minor">
        <template v-if="item.api?.relations?.includes('creator')">你是历史贡献者；</template>
        当前维护方为 {{ maintainerName }}，{{ canAcquire ? '仅可查看公开署名及已获准内容，不能修改工具或发起版本。' : '当前仅可查看说明，不能修改、下载或访问，也不能发起版本。' }}
      </p>
    </div>
  </section>
</template>
<style scoped>
.properties{margin:17px 0;display:grid;grid-template-columns:88px minmax(0,1fr);background:#f7f8fa;padding:15px 18px;border-radius:8px;gap:9px 14px;line-height:1.6;font-size:13px}.properties dt{color:#717986}.properties dd{margin:0;color:#343c4a;white-space:pre-line}
@media(max-width:500px){.properties{padding:13px;grid-template-columns:73px minmax(0,1fr);gap:8px}.detail .tools{gap:6px}.detail .tools button{font-size:13px;padding:0 7px}.detail .heading{--icon:42px;gap:10px}.detail .heading .minor{flex-wrap:wrap}.detail .metrics{font-size:12px}}
.detail{overflow-wrap:anywhere}.lifecycle-box{margin-top:14px;padding:12px 14px;border:1px solid var(--line);border-radius:9px;background:#fafbfc;display:grid;gap:9px}.lifecycle-box strong{font-size:13px}.lifecycle-row{gap:8px;flex-wrap:wrap}.lifecycle-row input{flex:1;min-width:160px;height:32px;border:1px solid #dfe3ea;border-radius:7px;padding:0 8px;font-size:12px}.lifecycle-row select,.transfer-form select,.transfer-form input{height:32px;border:1px solid #dfe3ea;border-radius:7px;padding:0 8px;font-size:12px;background:#fff}.small-btn{height:30px;padding:0 9px;font-size:12px;border-radius:7px;gap:4px}.danger-btn{color:#b42318;border-color:#f3c4bf}.transfer-form{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;padding:10px;border-radius:8px;background:#fff;border:1px solid var(--line)}.transfer-form>label{display:grid;gap:4px;font-size:12px;color:#5d6675}.transfer-form>label:last-of-type{grid-column:1/-1}.transfer-form button{justify-self:start}.transfer-audience-checks,.transfer-preview{grid-column:1/-1;display:grid;gap:6px;padding:8px;border-radius:7px;background:#f7f8fa;font-size:12px}.transfer-audience-checks{grid-template-columns:repeat(auto-fit,minmax(130px,1fr));max-height:130px;overflow:auto}.transfer-audience-checks small{grid-column:1/-1}.transfer-audience-checks label{display:flex;align-items:center;gap:5px}.transfer-audience-checks input{width:14px;height:14px;margin:0}.reader-change-grid{display:grid;gap:5px}.reader-change-grid div{display:grid;grid-template-columns:68px minmax(0,1fr);gap:6px}.reader-change-grid b{font-weight:600}.transfer-preview p,.transfer-preview ul{margin:0}.lifecycle-error{background:#fff1ef;color:#9c3424;padding:7px 9px;border-radius:6px;font-size:12px}.heading{gap:15px;--icon:56px;padding-right:30px}.heading .minor{gap:8px;margin-top:5px}.detail p{line-height:1.8;color:#545b68;margin:16px 0;white-space:pre-line}.byline,.metrics,.review>div{font-size:13px;gap:8px;color:#626975}.byline img,.review img{width:25px;border-radius:50%}.avatar-letter{width:25px;height:25px;border-radius:50%;background:#fff1e7;color:#b84307;display:grid;place-items:center;font-size:12px;font-weight:650}.load-more{margin-top:10px}.rate button[aria-pressed=true]{color:#d97706}.metrics{gap:16px;flex-wrap:wrap;margin:18px 0}.tools{gap:10px;flex-wrap:wrap;margin-bottom:8px}.sharing{margin-top:15px}.sharing .row{gap:8px}.sharing small{display:block;margin-top:7px}.tabs{margin-top:20px}.manual{margin-top:18px}.tag-line{font-size:13px;color:#838996;gap:12px;flex-wrap:wrap;margin:18px 0}.owner{border-top:1px solid var(--line);margin-top:22px;padding-top:16px;color:var(--muted)}.owner .row{gap:6px}.owner button:hover{color:var(--orange)}.form-actions{margin-top:14px}.rate{gap:6px;font-weight:550}.rate button{color:#c3c6cd;display:flex}form{display:grid;gap:12px;margin:20px 0}form .primary{justify-self:end}.review{padding-top:15px}.review small{margin-left:auto}.review p{margin:9px 0 0}.review+.review{margin-top:16px;border-top:1px solid var(--line)}
.detail .version-picker{display:grid;gap:6px;margin:12px 0;padding:10px 12px;border:1px solid var(--line);border-radius:9px;background:#fafbfc}.version-picker label{display:flex;align-items:center;gap:8px;font-size:13px;color:#4d5563}.version-picker select{height:32px;min-width:0;flex:1;border:1px solid #dfe3ea;border-radius:7px;padding:0 8px;background:#fff;font-size:12px}.detail .version-picker p{margin:0;font-size:12px}.readonly-mark{color:#8a4b00;font-weight:600}.tools .minor{font-size:12px;line-height:1.5}
@media(max-width:490px){.tools{gap:7px}.tools button{padding:0 9px;font-size:13px}.metrics{gap:9px;font-size:12px}.heading{--icon:44px}.byline{font-size:12px}}
</style>
