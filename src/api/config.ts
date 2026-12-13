export const apiMode = import.meta.env.VITE_API_MODE === 'true'
export const apiBase = (import.meta.env.VITE_API_BASE_URL || '/api/v1').replace(/\/$/, '')
export const devPerson = import.meta.env.VITE_DEV_PERSON || 'p_lin'
