import {$,node,time,duration,alertRows} from './ui.js'
import {bytes,gib} from './metrics.js'
import {table} from './resources.js'

function facts(id,values) {
  const items = Object.entries(values).map(([name,value])=>{
    const item = node('div')
    item.append(node('dt',name),node('dd',value ?? 'Unavailable'))
    return item
  })
  $(id).replaceChildren(...items)
}

export function logs() {
  $('view').innerHTML = `
    <section class="panel"><h2>Current alerts</h2><div id="current"></div></section>
    <section class="panel"><h2>Alert history</h2><ol id="timeline"></ol></section>
    <section class="panel">
      <div class="spread"><h2>Journal errors</h2>
        <input type="search" id="search" placeholder="Search errors" aria-label="Search errors"></div>
      <div id="chips"></div><div id="errors"></div>
    </section>
    <section class="panel"><h2>Failed units and memory</h2><dl id="checks"></dl></section>`
  let unit = null, errors = []
  function filter() {
    const query = $('search').value.trim().toLowerCase()
    const rows = errors.filter(e=>(unit===null || unit===e.unit) &&
      (e.unit+' '+e.message).toLowerCase().includes(query))
    table('errors',['Time','Unit','Message'],rows.map(e=>[time(e.ts,true),e.unit || 'Unknown',node('span',e.message,'mono')]),
      errors.length?'No matching errors':'No journal errors')
  }
  $('search').oninput = filter
  function chips() {
    const counts = new Map()
    for (const e of errors) counts.set(e.unit,(counts.get(e.unit)||0)+1)
    const top = [...counts].sort((a,b)=>b[1]-a[1]).slice(0,5)
    if (!top.some(([name])=>name===unit)) unit = null
    $('chips').replaceChildren(...[[null,errors.length],...top].map(([name,count])=>{
      const label = name===null ? 'All' : name || 'Unknown'
      const button = node('button',label+' · '+count)
      button.setAttribute('aria-pressed',unit===name)
      button.onclick = () => {
        unit = name
        for (const chip of $('chips').children) chip.setAttribute('aria-pressed',chip===button)
        filter()
      }
      return button
    }))
  }
  return (state,history,change) => {
    if (!['mount','state'].includes(change)) return
    const alerts = alertRows(state)
    $('current').replaceChildren(...(alerts.length ? alerts : [node('span','✓ No active alerts','good')]))
    const timeline = state.history.map(e=>{
      const fired = e.kind==='alert_fire'
      const item = node('li')
      item.append(node('span',fired?'Fired':'Resolved','dot '+(fired?'bad':'good')),
        node('time',time(e.ts,true,true),'muted'),node('span',e.detail))
      return item
    })
    $('timeline').replaceChildren(...(timeline.length ? timeline : [node('li','No alerts recorded','muted')]))
    errors = state.errors.toReversed()
    chips()
    filter()
    const failed = state.snapshot.failed_units
    facts('checks',{'System units':failed?.system.join(', ') || 'None','User units':failed?.user.join(', ') || 'None',
      'OOM alerts in history':state.history.filter(e=>e.kind==='alert_fire' && e.detail.startsWith('Out of memory ·')).length})
  }
}

export function system(state,stop) {
  $('view').innerHTML = `
    <section class="panel"><h2>System</h2><dl id="machine"></dl></section>
    <section class="panel"><h2>Monitor</h2><dl id="monitor"></dl>
      <button class="danger" id="off">Turn off monitor</button>
      <dialog aria-labelledby="confirm-title">
        <h2 id="confirm-title">Turn off monitor?</h2>
        <p>This stops monitoring and alerts, disables startup, and removes the Tailscale URL. Your history stays on disk.</p>
        <p>To turn it back on, run <code>sysmon on</code> in a terminal.</p>
        <div class="actions"><button id="cancel" autofocus>Cancel</button><button id="confirm" class="danger">Turn off monitor</button></div>
        <p class="bad" role="alert" id="failure" hidden>Could not turn off the monitor.</p>
      </dialog>
    </section>`
  const dialog = document.querySelector('dialog')
  $('off').onclick = () => dialog.showModal()
  $('cancel').onclick = () => dialog.close()
  $('confirm').onclick = async () => {
    const confirm = $('confirm')
    confirm.disabled = true
    try {
      const response = await fetch('/api/off',{method:'POST',headers:{'X-Sysmon-Action':'off'}})
      if (response.status!==202) throw Error(response.status)
      stop()
    } catch {
      confirm.disabled = false
      $('failure').hidden = false
    }
  }
  return ({sample,snapshot},history,change) => {
    const info = snapshot.info
    if (info && !['history','sample'].includes(change)) {
      facts('machine',{Hostname:info.hostname,OS:info.os,Kernel:info.kernel,'CPU model':info.cpu_model,
        Cores:sample.cpu.per_core.length,RAM:gib(sample.mem.total),Swap:gib(sample.mem.swap_total),
        'Boot time':time(info.boot_time,true),'WSL uptime':duration(sample.ts-info.boot_time),
        IPs:info.ips.join(', '),'Tailscale IP':info.tailscale_ip,'Pending apt updates':snapshot.apt_upgradable,
        'Logged-in sessions':snapshot.sessions.join(', ') || 'None'})
    }
    facts('monitor',{State:$('live').textContent,'Sampling now':'1 s while viewing · 10 s idle',
      CPU:sample.self.cpu_pct.toFixed(1)+'%',RAM:bytes(sample.self.rss),'Resource caps':'5% CPU · 150 MB','Data kept':'48 h by minute · 60 days by hour'})
  }
}
