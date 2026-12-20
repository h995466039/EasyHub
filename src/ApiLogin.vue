<script setup lang="ts">
import { ref } from 'vue'
import { KeyRound, LoaderCircle, UserRound } from 'lucide-vue-next'
import { apiAuthError, loginApi, loginPending } from './store'
import { buildLabel } from './buildInfo'
import mark from './assets/easyhub-logo.png'

const username = ref('')
const password = ref('')

async function submit() {
  if (loginPending.value) return
  await loginApi(username.value.trim(), password.value)
  password.value = ''
}
</script>

<template>
  <main class="login-shell">
    <section class="login-card">
      <div class="brand"><img :src="mark" alt="" width="40" height="40"/><span>Easy Hub</span></div>
      <h1>登录工具集市</h1>
      <p class="lede">数据通信维护部 · 使用预置账号登录，登录后按目标深链、本人上次偏好或个人工作台进入。</p>

      <form @submit.prevent="submit">
        <label for="login-username" class="field-label"><UserRound :size="14"/>账号</label>
        <input id="login-username" v-model="username" type="text" autocomplete="username" placeholder="请输入账号" required/>
        <label for="login-password" class="field-label code-label"><KeyRound :size="14"/>密码</label>
        <input id="login-password" v-model="password" type="password" autocomplete="current-password" placeholder="请输入密码" required/>
        <button class="login-btn" type="submit" :disabled="loginPending || !username.trim() || !password">
          <LoaderCircle v-if="loginPending" class="spin" :size="17"/>
          <KeyRound v-else :size="17"/>
          {{ loginPending ? '正在登录…' : '登录' }}
        </button>
      </form>
      <p class="hint">账号由部门管理员统一开通，不开放自助注册。如需开通或重置密码，请联系数据通信维护部管理员。</p>
      <p v-if="apiAuthError" class="error" role="alert">{{ apiAuthError }}</p>

      <footer>Easy Hub · 数据通信维护部内部效率工具集市<br/><small class="build-stamp">{{ buildLabel() }}</small></footer>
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
.field-label{display:flex;align-items:center;gap:5px}
.code-label{margin-top:16px}
input{width:100%;height:44px;border:1px solid #dfe3ea;border-radius:9px;padding:0 12px;background:#fff;color:#263042;font-size:14px;outline:none;box-sizing:border-box}
input:focus{border-color:#f07a44;box-shadow:0 0 0 3px #ff651314}
.login-btn{width:100%;height:44px;margin-top:18px;border:0;border-radius:9px;background:#ee6f35;color:#fff;font-weight:650;display:flex;align-items:center;justify-content:center;gap:8px;cursor:pointer}
.login-btn:disabled{opacity:.65;cursor:wait}
.spin{animation:spin 1s linear infinite}
.hint{font-size:12px;line-height:1.7;color:#8a919e;margin:16px 0 0}
.error{margin:14px 0 0;padding:9px 11px;border-radius:8px;background:#fff1ef;color:#a03a26;font-size:13px}
footer{margin-top:26px;padding-top:15px;border-top:1px solid #eef0f4;text-align:center;color:#9aa1ad;font-size:11px}.build-stamp{font-size:10px;color:#a3aab5}
@keyframes spin{to{transform:rotate(360deg)}}
</style>
