import { afterEach, expect, it, vi } from 'vitest'
import { loadConfigFromFile } from 'vite'

afterEach(() => vi.unstubAllEnvs())

it('allows only explicitly configured proxy hostnames', async () => {
  vi.stubEnv('POWERDECK_ALLOWED_HOSTS', 'powerdeck.example.test, other.example.test')
  const result = await loadConfigFromFile({ command: 'serve', mode: 'development' }, 'vite.config.ts')
  expect(result?.config.server?.allowedHosts).toEqual(['powerdeck.example.test', 'other.example.test'])
})

it('rejects wildcard and malformed proxy hostnames', async () => {
  vi.stubEnv('POWERDECK_ALLOWED_HOSTS', '*')
  await expect(loadConfigFromFile({ command: 'serve', mode: 'development' }, 'vite.config.ts')).rejects.toThrow(
    'POWERDECK_ALLOWED_HOSTS must contain explicit DNS hostnames without ports',
  )
})
