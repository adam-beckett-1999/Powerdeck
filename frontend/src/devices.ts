export type Device = {
  id: string
  name: string
  kind: 'ups' | 'pdu'
  manufacturer: string
  model: string
}

export function filterDevices(devices: Device[], query: string): Device[] {
  const term = query.trim().toLowerCase()
  return devices.filter((device) =>
    [device.name, device.kind, device.manufacturer, device.model].some((value) =>
      value.toLowerCase().includes(term),
    ),
  )
}
