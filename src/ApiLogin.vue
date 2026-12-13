<script setup lang="ts">
import { ref } from 'vue'
import { KeyRound, LoaderCircle, ShieldCheck } from 'lucide-vue-next'
import { apiAuthError, loginApi, loginPending } from './store'
import { devLoginAvailable } from './api/client'
import mark from './assets/easyhub-logo.png'

const accounts = [
  { id: 'p_lin', name: '林岚', role: '员工 · 研发部' },
  { id: 'p_zhou', name: '周禾', role: '部门管理员 · 运营部' },
  { id: 'p_shen', name: '沈佳宁', role: '管理员 · 全组织' },
  { id: 'p_liang', name: '梁晨', role: '创作者 · 研发工具组' },
  { id: 'p_sun', name: '孙悦', role: '员工 · 财务部' },
]
const selected = ref('p_lin')
const accessCode = ref('')

async function submit() {
  if (!devLoginAvailable || loginPending.value) return
  await loginApi(selected.value, accessCode.value.trim())
}
</script>

<template>
  <main class="login-shell">
    <section class="login-card">
      <div class="brand"><img :src="mark" alt="" width="40" height="40"/><span>Easy Hub</span></div>
      <h1>登录工具集市</h1>
      <p class="lede">登录后查看你有权访问的工具、收藏和评价。</p>

      <template v-if="devLoginAvailable">
        <form @submit.prevent="submit">
          <label for="demo-account">演示账号</label>
          <select id="demo-account" v-model="selected" autocomplete="username">
            <option v-for="account in accounts" :key="account.id" :value="account.id">
              {{ account.name }} · {{ account.role }}
            </option>
          </select>
          <label for="access-code" class="code-label"><ShieldCheck :size="14"/>访问码</label>
          <input id="access-code" v-model="accessCode" type="password" autocomplete="current-{{PASSWORD_q6fnbnpo}}" placeholder="请输入测试访问码"/>
          <button class="login-btn" type="submit" :disabled="loginPending">
            <LoaderCircle v-if="loginPending" class="spin" :size="17"/>
            <KeyRound v-else :size="17"/>
            {{ loginPending ? '正在登录…' : '进入工作台' }}
          </button>
        </form>
        <p class="hint">当前为页面演示登录，访问码由管理员设置。公司内部署时替换为统一身份认证（SSO），页面结构和会话机制保持不变。</p>
        <p v-if="apiAuthError" class="error" role="alert">{{ apiAuthError }}</p>
      </template>

      <template v-else>
        <div class="sso-note">
          <KeyRound :size="18"/>
          <div><strong>请通过公司统一身份认证登录</strong><p>当前构建未启用演示登录。</p></div>
        </div>
      </template>

      <footer>Easy Hub · 内部效率工具集市</footer>
    </section>
  </main>
</template>

<style scoped>
.login-shell{min-height:100vh;display:grid;place-items:center;padding:32px 18px;background:radial-gradient(circle at 20% 10%,#fff2e7 0,#f7f8fa 45%,#eef5ff 100%)}
.login-card{width:min(430px,100%);background:#fff;border:1px solid #e9ecf2;border-radius:18px;padding:34px 32px 24px;box-shadow:0 24px 60px -32px #26324a55}
.brand{display:flex;align-items:center;gap:10px;font-weight:800;font-size:20px;color:#202838;margin-bottom:26px}
.brand img{border-radius:10px}
h1{font-size:26px;margin:0 0 8px;color:#1f2633}
.lede{color:#6b7483;font-size:14px;margin:0 0 24px;line-height:1.7}
label{display:block;font-size:13px;font-weight:600;color:#4b5565;margin-bottom:7px}
select{width:100%;height:44px;border:1px solid #dfe3ea;border-radius:9px;padding:0 12px;background:#fff;color:#263042;font-size:14px;outline:none}
select:focus{border-color:#f07a44;box-shadow:0 0 0 3px #ff651314}
.code-label{margin-top:16px;display:flex;align-items:center;gap:5px}
input[type=password]{width:100%;height:44px;border:1px solid #dfe3ea;border-radius:9px;padding:0 12px;background:#fff;color:#263042;font-size:14px;outline:none}
input[type={{PASSWORD_q6fnbnpo}}]:focus{border-color:#f07a44;box-shadow:0 0 0 3px #ff651314}
.login-btn{width:100%;height:44px;margin-top:18px;border:0;border-radius:9px;background:#ee6f35;color:#fff;font-weight:650;display:flex;align-items:center;justify-content:center;gap:8px;cursor:pointer}
.login-btn:disabled{opacity:.65;cursor:wait}
.spin{animation:spin 1s linear infinite}
.hint{font-size:12px;line-height:1.7;color:#8a919e;margin:16px 0 0}
.error{margin:14px 0 0;padding:9px 11px;border-radius:8px;background:#fff1ef;color:#a03a26;font-size:13px}
.sso-note{display:flex;gap:10px;padding:14px;border:1px solid #e2e8f0;border-radius:10px;color:#4d5868;background:#f8fafc}
.sso-note p{margin:3px 0 0;font-size:12px;color:#7b8492}
footer{margin-top:26px;padding-top:15px;border-top:1px solid #eef0f4;text-align:center;color:#9aa1ad;font-size:11px}
@keyframes spin{to{transform:rotate(360deg)}}
</style>
