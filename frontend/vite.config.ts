import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { defineConfig } from 'vite'

const allowedHosts = (process.env.POWERDECK_ALLOWED_HOSTS ?? '')
  .split(',')
  .map((host) => host.trim().toLowerCase())
  .filter(Boolean)

for (const host of allowedHosts) {
  if (host.length > 253 || !host.split('.').every((label) =>
    /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(label))) {
    throw new Error('POWERDECK_ALLOWED_HOSTS must contain explicit DNS hostnames without ports')
  }
}

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    allowedHosts,
    proxy: { '/api': process.env.API_PROXY_TARGET || 'http://localhost:8000' },
  },
})
