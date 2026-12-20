export type BuildInfo = {
  mode: string
  version: string
  commit: string
  builtAt: string
}

declare const __BUILD_INFO__: BuildInfo

export const buildInfo: BuildInfo = typeof __BUILD_INFO__ !== 'undefined'
  ? __BUILD_INFO__
  : { mode: 'development', version: 'dev', commit: 'local', builtAt: new Date().toISOString() }

export function buildLabel() {
  const time = buildInfo.builtAt.replace('T', ' ').slice(0, 16)
  return `${buildInfo.mode} · v${buildInfo.version} · ${buildInfo.commit} · ${time}`
}
