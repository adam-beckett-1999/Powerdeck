import { afterEach, expect, it, vi } from 'vitest'
import { loadConfigFromFile } from 'vite'

afterEach(() => vi.unstubAllEnvs())

it('allows only explicitly configured proxy hostnames', async () => {
  vi.stubEnv('RACKFUSE_ALLOWED_HOSTS', 'rackfuse.example.test, other.example.test')
  const result = await loadConfigFromFile({ command: 'serve', mode: 'development' }, 'vite.config.ts')
  expect(result?.config.server?.allowedHosts).toEqual(['rackfuse.example.test', 'other.example.test'])
})

it('rejects wildcard and malformed proxy hostnames', async () => {
  vi.stubEnv('RACKFUSE_ALLOWED_HOSTS', '*')
  await expect(loadConfigFromFile({ command: 'serve', mode: 'development' }, 'vite.config.ts')).rejects.toThrow(
    'RACKFUSE_ALLOWED_HOSTS must contain explicit DNS hostnames without ports',
  )
})
