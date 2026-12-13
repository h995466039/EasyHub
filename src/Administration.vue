<script setup lang="ts">
import { computed, ref } from 'vue'
import { Building2, ChevronRight, FolderTree, History, PencilLine, Search, ShieldCheck, Users, X } from 'lucide-vue-next'
import { team } from './data'
import { domains, parents, visibility } from './model'
import { directoryAssignments, impactFor, nameIssue, permissionNames, policies, roleIds, type RoleId, type Scope } from './access'
import { canAdmin, directory, hub, library, openDetail, rename, roleName, toast } from './store'
import AppIcon from './AppIcon.vue'
import OrgEditor from './OrgEditor.vue'
import { organization, isDemo } from './store'
import { orderedTeams } from './organization'

const tabs = ['组织架构','角色与权限','变动记录'] as const
const icons = [FolderTree,ShieldCheck,History]
const tab=ref<typeof tabs[number]>('组织架构')
const sub=ref<'成员'|'任职'|'资产'>('成员')
const department=ref<Scope>('全组织')
const query=ref('')
const needle=computed(()=>query.value.trim().toLowerCase())
const nodes = computed(()=>['全组织',...orderedTeams(organization.value).map(n=>n.name)])
const members=computed(()=>team.map((member,uid)=>({...member,uid})))
const assignments=computed(()=>directoryAssignments(team,new Set(hub.entries.map(e=>e.author))))
const within=(scope:Scope)=>department.value==='全组织'||scope===department.value
const roster=computed(()=>members.value.filter(m=>within(m.domain)))
const positions=computed(()=>assignments.value.filter(a=>within(a.scope)))
const assets=computed(()=>library.value.filter(e=>within(e.domain)))
const roleRows=computed(()=>roleIds.map(id=>({id,...impactFor(assignments.value,id)})))
const editing=ref<RoleId>('staff')
const proposed=ref('')
const original=ref('')
const revision=ref(0)
const busy=ref(false)
const failure=ref('')
const form=ref<HTMLDialogElement>()
const input=ref<HTMLInputElement>()
const impact=computed(()=>impactFor(assignments.value,editing.value))
const issue=computed(()=>nameIssue(directory.value,editing.value,proposed.value))
function edit(id:RoleId) {
  editing.value=id
  const current=directory.value.names[id]
  original.value=proposed.value=current.name
  revision.value=current.revision
  failure.value=''
  form.value?.showModal()
  input.value?.select()
}
async function confirm() {
  if (busy.value || issue.value) return
  busy.value=true
  try {
    await rename(editing.value,revision.value,proposed.value)
    form.value?.close();toast('角色名称已更新')
  } catch (error) {failure.value=error instanceof Error?error.message:'保存失败，请重试'}
  finally {busy.value=false}
}
</script>

<template>
  <main v-if="canAdmin" class="frame administration">
    <div class="row admin-title"><h1>系统管理</h1><small>全组织 · 本机演示</small></div>
    <div class="row tabs admin-tabs">
      <button v-for="(t,i) in tabs" :key="t" class="row" :class="{current:tab===t}" @click="tab=t"><component :is="icons[i]" :size="17"/>{{ t }}</button>
    </div>
    <div class="directory" v-if="tab==='组织架构'">
      <aside>
        <label class="row search-team"><Search :size="16"/><input v-model="query" type="search" aria-label="搜索团队" placeholder="搜索团队"/></label>
        <div class="tree">
          <button v-for="node in nodes.filter(n=>n.toLowerCase().includes(needle))" :key="node" class="row" :class="{child:node!=='全组织' && parents[node] && !needle}" :aria-pressed="department===node" @click="department=node">
            <component :is="node==='全组织'?Building2:Users" :size="16"/>{{ node }}<small>{{ node==='全组织'?team.length:team.filter(m=>m.domain===node).length }}</small>
          </button>
          <button v-if="!nodes.some(n=>n.includes(needle))" class="row" @click="query=''">未找到团队，清空搜索</button>
        </div>
      </aside>
      <section>
        <div class="path row"><template v-if="department!=='全组织'">全组织 <ChevronRight :size="14"/><template v-if="parents[department]">{{ parents[department] }}<ChevronRight :size="14"/></template></template><strong>{{ department }}</strong></div>
        <OrgEditor v-if="isDemo" :department="department" @select="department=$event;query='';sub='成员'"/>
        <div class="segments row">
          <button v-for="(count,name) in {成员:roster.length,任职:positions.length,资产:assets.length}" :key="name" :aria-pressed="sub===name" @click="sub=name">{{ name }} {{ count }}</button>
        </div>
        <div class="table-wrap" tabindex="0" :key="sub+department">
          <div v-if="sub==='成员' && !roster.length" class="empty">暂无直属成员</div>
          <table v-else-if="sub==='成员'">
            <thead><tr><th>成员</th><th>主属团队</th><th>角色</th></tr></thead>
            <tbody><tr v-for="m in roster" :key="m.uid"><td><div class="row user-cell"><img :src="m.face" alt=""/>{{ m.name }}</div></td><td>{{ m.domain }}</td>
              <td>{{ [...new Set(assignments.filter(a=>a.uid===m.uid).map(a=>roleName(a.roleId)))].join('、') }}</td></tr></tbody>
          </table>
          <table v-else-if="sub==='任职'">
            <thead><tr><th>任职人</th><th>角色</th><th>授权范围</th><th>任职 ID</th></tr></thead>
            <tbody><tr v-for="a in positions" :key="a.id"><td>{{ team[a.uid].name }}</td><td>{{ roleName(a.roleId) }}</td><td>{{ a.scope }}</td><td><code>{{ a.id }}</code></td></tr></tbody>
          </table>
          <table v-else-if="assets.length">
            <thead><tr><th>可见资产</th><th>所属团队</th><th>维护人</th><th>共享范围</th></tr></thead>
            <tbody><tr v-for="e in assets" :key="e.id"><td><button class="row user-cell" @click="openDetail(e)"><AppIcon :name="e.icon"/>{{ e.name }}</button></td><td>{{ e.domain }}</td><td>{{ team[e.author].name }}</td><td>{{ visibility(e) }}</td></tr></tbody>
          </table>
          <div v-else class="empty">暂无可见的上架资产</div>
        </div>
      </section>
    </div>
    <div v-else-if="tab==='角色与权限'" class="role-directory">
      <div class="role-heading"><span>角色名称</span><span>业务权限</span><span>使用范围</span><span>操作</span></div>
      <div class="role-row" v-for="r in roleRows" :key="r.id" :data-role="r.id">
        <div><strong>{{ roleName(r.id) }}</strong><small>{{ r.id }} · 修订 {{ directory.names[r.id].revision }}</small></div>
        <div>{{ policies[r.id].permissions.map(p=>permissionNames[p]).join('、') }}</div>
        <div>{{ r.departments }} 个范围 · {{ r.assignments.length }} 条任职</div>
        <button class="row edit-role" :aria-label="`修改${roleName(r.id)}的显示名称`" @click="edit(r.id)"><PencilLine :size="15"/>修改名称</button>
      </div>
    </div>
    <section class="audit-history" v-else>
      <div class="empty" v-if="!directory.log.length && !organization.history.length"><History/>暂无变动记录<button class="secondary" @click="tab='角色与权限'">查看角色目录</button></div>
      <div class="event" v-for="event in organization.history" :key="event.at"><small>{{ new Date(event.at).toLocaleString('zh-CN',{hour12:false}) }} · {{ event.actor }} · 组织变更</small><p>{{ event.text }}</p></div>
      <div v-for="entry in directory.log" :key="entry.roleId+entry.revision" class="event">
        <small>{{ new Date(entry.time).toLocaleString('zh-CN',{hour12:false}) }} · {{ entry.actor }} · {{ entry.roleId }} · 修订 {{ entry.revision }}</small>
        <p>{{ entry.before }} <ChevronRight :size="16"/> <strong>{{ entry.after }}</strong></p>
      </div>
    </section>
    <dialog ref="form" aria-labelledby="rename-title" @cancel="busy && $event.preventDefault()">
      <form class="dialog-wrap rename-form" @submit.prevent="confirm">
        <button type="button" class="icon-btn close" :disabled="busy" @click="form?.close()" aria-label="关闭改名窗口"><X :size="19"/></button>
        <h2 id="rename-title">修改显示名称</h2>
        <p>当前名称：<strong>{{ original }}</strong></p>
        <label>新名称<input ref="input" v-model="proposed" required aria-describedby="role-error" autocomplete="off"/></label>
        <small id="role-error" role="alert" v-if="failure || (issue && proposed!==original)" class="error">{{ failure || issue }}</small>
        <details><summary>影响 {{ impact.departments }} 个范围 · {{ impact.assignments.length }} 条任职</summary>
          <div v-for="a in impact.assignments" :key="a.id" class="affected row"><span>{{ team[a.uid].name }} · {{ a.scope }}</span><code>{{ a.id }}</code></div>
        </details>
        <div class="preview"><small>任职显示预览</small><p>{{ proposed.trim() || '—' }} · {{ impact.assignments[0]?.scope }}</p>
          <small>保持不变</small><p>{{ policies[editing].permissions.length }} 项权限、任职范围、驾驶舱及审批队列</p></div>
        <div class="row form-actions"><button class="secondary" type="button" @click="form?.close()" :disabled="busy">取消</button>
          <button class="primary" :disabled="busy || !!issue || !!failure"><ShieldCheck :size="16"/>确认改名</button></div>
      </form>
    </dialog>
  </main>
</template>

<style scoped>
.org-commands{margin-top:18px}.tree button{min-width:0;overflow-wrap:anywhere}.tree{grid-template-columns:minmax(0,1fr)}.directory .tree button{height:auto;min-height:37px}.path{flex-wrap:wrap}
.administration{padding:32px 0 56px;overflow-wrap:anywhere;animation:arrive .25s ease-out}.admin-title{gap:15px}.admin-title h1{font-size:26px}.admin-tabs{margin-top:10px;gap:34px}.admin-tabs button{gap:7px}
.directory,.role-directory,.audit-history{background:white;animation:arrive .22s ease-out}.directory{display:grid;grid-template-columns:232px minmax(0,1fr);min-height:530px}.directory aside{padding:22px 15px;border-right:1px solid var(--line)}
.search-team{color:#848e9e;gap:7px;border:1px solid #dfe3eb;border-radius:6px;padding:9px 10px}.search-team:focus-within{border-color:var(--orange)}.search-team input{border:0;outline:0;padding:0;min-width:0;width:100%}
.tree{display:grid;gap:3px;margin-top:16px}.tree button{height:40px;gap:9px;padding:0 10px;color:#505b6c;border-radius:6px}.tree button.child{margin-left:21px}.tree small{margin-left:auto}.tree button:hover,.tree button[aria-pressed=true]{background:#fff3eb;color:#d74b12}.tree button[aria-pressed=true]{font-weight:650}
.directory section{padding:24px;min-width:0}.path{gap:7px;font-size:13px;color:#727c8b}.path strong{color:#222936;font-size:17px}.segments{margin:18px 0 16px;background:#f4f5f8;gap:3px;padding:3px;border-radius:7px;width:max-content;max-width:100%}.segments button{padding:7px 14px;color:#636e7b;border-radius:5px}.segments [aria-pressed=true]{background:white;box-shadow:0 1px 4px #15233217;color:#d74810;font-weight:600}
.table-wrap{overflow:auto;animation:arrive .2s ease-out}table{border-collapse:collapse;width:100%;min-width:500px;text-align:left}th,td{font-size:14px;padding:13px 15px;border-bottom:1px solid #eff0f4;max-width:350px}th,.role-heading{font-size:13px;color:#737c89;background:#f7f8fa;font-weight:500}tbody tr:hover,.role-row:hover{background:#fcfcfd}.user-cell{gap:11px;--icon:31px;font-weight:550;text-align:left}.user-cell img{width:32px;height:32px;border-radius:50%}button.user-cell:hover{color:var(--orange)}code{color:#707987;font-size:13px}
.role-heading,.role-row{display:grid;align-items:center;grid-template-columns:1.25fr 1.9fr 1fr 92px;padding:15px 22px;gap:24px}.role-row{padding-block:20px;color:#576171;border-bottom:1px solid var(--line);line-height:1.65}.role-row small{display:block;margin-top:4px}.role-row strong{font-size:15px;color:var(--ink)}.edit-role{gap:6px;color:#d64a14;white-space:nowrap}.edit-role:hover{text-decoration:underline}.event{padding:20px 24px;border-bottom:1px solid var(--line)}.event p{margin-top:8px}.event svg{display:inline;vertical-align:middle;color:#808999}
.rename-form{display:grid;gap:17px}.rename-form p{color:#555d6b}.rename-form label{display:grid;gap:7px;font-weight:600}.error{color:#b33612}.rename-form summary{cursor:pointer;color:#b94311}.affected{justify-content:space-between;margin-top:8px;padding:7px 10px;border-bottom:1px solid var(--line)}.preview{background:#f6f7f9;padding:14px 16px;border-radius:7px}.preview p{margin-top:5px;line-height:1.6}.preview p+small{display:block;margin-top:12px}
@media(max-width:850px){.directory{grid-template-columns:180px minmax(0,1fr)}.directory section{padding:17px}.directory aside{padding:16px 10px}.role-heading,.role-row{gap:14px;padding:15px}.admin-tabs{gap:23px}}
@media(max-width:680px){.administration{padding-top:20px}.admin-title h1{font-size:21px}.admin-tabs{gap:0;justify-content:space-between;height:46px}.admin-tabs button{font-size:13px;gap:4px}.directory{grid-template-columns:minmax(0,1fr);display:block}.directory aside{border-right:0;border-bottom:1px solid var(--line);padding:13px}.tree{display:flex;flex-wrap:wrap;gap:4px;margin-top:8px}.tree button{font-size:12px;gap:4px;height:32px;padding:0 7px}.tree button.child{margin:0}.tree svg{display:none}.tree small{font-size:11px}.directory section{padding:15px 12px}.segments button{font-size:13px;padding:7px 10px}.role-heading{display:none}.role-row{grid-template-columns:minmax(0,1fr) auto;font-size:13px;gap:5px 12px}.role-row>div:not(:first-child){grid-column:1/-1}.edit-role{grid-area:1/2}.event{padding:15px}.path{font-size:12px}.path strong{font-size:15px}.rename-form{gap:13px}}
@media(max-width:360px){.admin-tabs svg{display:none}.segments button{padding-inline:8px}}
</style>
