import { useEffect, useState } from 'react'
import { filterDevices, type Device } from './devices'
import './App.css'

function App() {
  const [devices, setDevices] = useState<Device[]>([])
  const [status, setStatus] = useState<'loading' | 'ready' | 'error'>('loading')
  const [query, setQuery] = useState('')
  const [dark, setDark] = useState(false)
  const [collapsed, setCollapsed] = useState(false)

  useEffect(() => {
    const controller = new AbortController()
    fetch('/api/simulator/devices', { signal: controller.signal })
      .then((response) => {
        if (!response.ok) throw new Error('Unable to load simulated inventory')
        return response.json() as Promise<Device[]>
      })
      .then((data) => {
        setDevices(data)
        setStatus('ready')
      })
      .catch(() => {
        if (!controller.signal.aborted) setStatus('error')
      })
    return () => controller.abort()
  }, [])

  const filtered = filterDevices(devices, query)

  return (
    <div className={`app ${dark ? 'dark' : ''} ${collapsed ? 'collapsed' : ''}`}>
      <aside className="sidebar">
        <div className="brand"><span className="brand-mark">P</span><strong>Powerdeck</strong></div>
        <button className="nav-toggle" onClick={() => setCollapsed(!collapsed)} aria-expanded={!collapsed}>
          {collapsed ? 'Show navigation' : 'Hide navigation'}
        </button>
        {!collapsed && <nav aria-label="Main navigation">
          <a className="nav-active" href="#overview">Overview</a>
          <a href="#inventory">Simulated inventory</a>
          <span>UPS &amp; PDU management <small>Planned</small></span>
          <span>Alarms &amp; events <small>Planned</small></span>
          <span>Settings &amp; users <small>Planned</small></span>
        </nav>}
        <p className="sidebar-footer">Development preview<br />No hardware connected</p>
      </aside>
      <main id="overview">
        <header className="topbar">
          <span>Powerdeck / Overview</span>
          <button onClick={() => setDark(!dark)}>{dark ? 'Light theme' : 'Dark theme'}</button>
        </header>
        <div className="content">
          <div className="heading">
            <div><p className="eyebrow">DEVELOPMENT ENVIRONMENT</p><h1>Fleet overview</h1><p>Explore the application foundation with example devices.</p></div>
            <span className="badge">Simulation only</span>
          </div>
          <div className="notice"><strong>Not connected to physical devices.</strong> Authentication, discovery, monitoring, and device control are not implemented.</div>
          <div className="stats">
            <section><span>Example devices</span><strong>{status === 'ready' ? devices.length : '—'}</strong><small>Simulated inventory</small></section>
            <section><span>Physical devices</span><strong>—</strong><small>Not supported yet</small></section>
            <section><span>Active alarms</span><strong>—</strong><small>Not available yet</small></section>
          </div>
          <section className="panel" id="inventory">
            <div className="panel-heading"><div><h2>Simulated inventory</h2><p>Example data for development and testing.</p></div>
              <label>Search <input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search examples" /></label>
            </div>
            {status === 'loading' && <p className="message" role="status">Loading simulated devices…</p>}
            {status === 'error' && <p className="message" role="alert">Unable to load simulated devices. Check that the API is running.</p>}
            {status === 'ready' && (filtered.length === 0 ? <p className="message">No matching example devices.</p> :
              <div className="table-wrap"><table><thead><tr><th>Name</th><th>Type</th><th>Manufacturer</th><th>Model</th><th>Source</th></tr></thead>
                <tbody>{filtered.map((device) => <tr key={device.id}><td>{device.name}</td><td>{device.kind.toUpperCase()}</td><td>{device.manufacturer}</td><td>{device.model}</td><td><span className="source">Simulated</span></td></tr>)}</tbody>
              </table></div>)}
          </section>
        </div>
      </main>
    </div>
  )
}

export default App
