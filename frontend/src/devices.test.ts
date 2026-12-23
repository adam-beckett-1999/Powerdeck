import { describe, expect, it } from 'vitest'
import { filterDevices, type Device } from './devices'

const devices: Device[] = [
  { id: '1', name: 'Example UPS', kind: 'ups', manufacturer: 'Simulated', model: 'Virtual UPS' },
  { id: '2', name: 'Example PDU', kind: 'pdu', manufacturer: 'Simulated', model: 'Virtual PDU' },
]

describe('filterDevices', () => {
  it('matches case-insensitively across device fields', () => {
    expect(filterDevices(devices, ' pDu ')).toEqual([devices[1]])
    expect(filterDevices(devices, 'simulated')).toEqual(devices)
  })

  it('handles empty searches and no matches', () => {
    expect(filterDevices(devices, '')).toEqual(devices)
    expect(filterDevices(devices, 'missing')).toEqual([])
  })
})
