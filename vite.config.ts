import { execSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'
import { viteSingleFile } from 'vite-plugin-singlefile'

function gitCommit(): string {
  try {
    return execSync('git rev-parse --short HEAD', { stdio: ['ignore', 'pipe', 'ignore'] }).toString().trim()
  } catch {
    return 'unknown'
  }
}

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  const pkg = JSON.parse(readFileSync(new URL('./package.json', import.meta.url), 'utf-8')) as { version?: string }
  const buildInfo = {
    mode,
    version: pkg.version || '0.0.0',
    commit: process.env.GITHUB_SHA?.slice(0, 7) || gitCommit(),
    builtAt: new Date().toISOString(),
  }
  return {
    plugins: [vue(), viteSingleFile()],
    base: './',
    define: {
      __BUILD_INFO__: JSON.stringify(buildInfo),
    },
    build: { target: 'es2022' },
    server: {
      proxy: {
        '/api': {
          target: env.VITE_API_PROXY || 'http://127.0.0.1:8000',
          changeOrigin: true,
        },
      },
    },
  }
})
