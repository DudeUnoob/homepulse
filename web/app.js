const $ = id => document.getElementById(id)
const node = (tag, text, cls) => {
  const el = document.createElement(tag)
  if (text !== undefined) el.textContent = text
  if (cls) el.className = cls
  return el
}
const color = name => getComputedStyle(document.documentElement).getPropertyValue('--'+name)
const bytes = n => {
  if (n == null) return 'Unavailable'
  const i = Math.min(4, Math.floor(Math.log2(Math.max(1,n))/10))
  return (n / 1024**i).toFixed(i ? 1 : 0)+' '+['B','KiB','MiB','GiB','TiB'][i]
}
const pct = x => x.toFixed(1)+'%'
const date = ts => new Date(ts*1000).toLocaleString()
const duration = n => n>=86400 ? Math.floor(n/86400)+'d '+Math.floor(n/3600%24)+'h'
  : n>=3600 ? Math.floor(n/3600)+'h '+Math.floor(n/60%60)+'m' : Math.floor(n/60)+'m '+Math.floor(n%60)+'s'
const sum = (rows,key) => rows.reduce((n,r)=>n+r[key],0)
const field = (label,value) => {
  const el = node('div',undefined,'field')
  el.append(node('b',label),node('span',value))
  return el
}
const list = (id,items,empty='None') => $(id).replaceChildren(...(items.length ? items : [node('small',empty)]))
const api = async path => (await fetch('/api/'+path)).json()
let state, samples=[], points=[], range='1h', tab='CPU'

function plot(canvas,values,tint,large=false) {
  const w=canvas.clientWidth, h=canvas.clientHeight, d=devicePixelRatio
  canvas.width=w*d
  canvas.height=h*d
  const ctx=canvas.getContext('2d')
  ctx.scale(d,d)
  if (large) {
    ctx.fillStyle=color('line')
    for(let i=0;i<4;i++) ctx.fillRect(0,6+(h-12)*i/3,w,1)
  }
  if (!values.length) return
  if (values.length===1) values=values.concat(values)
  const lo=Math.min(...values), hi=Math.max(...values)
  const span=Math.max(hi-lo,hi*.03,.01)
  const gradient=ctx.createLinearGradient(0,0,0,h)
  gradient.addColorStop(0,color(tint).trim()+'45')
  gradient.addColorStop(1,color(tint).trim()+'02')
  ctx.beginPath()
  values.forEach((v,i)=>ctx.lineTo(i*w/(values.length-1),h/2-(v-(hi+lo)/2)/span*(h-12)))
  ctx.lineWidth=1.8
  ctx.strokeStyle=color(tint)
  ctx.stroke()
  ctx.lineTo(w,h)
  ctx.lineTo(0,h)
  ctx.fillStyle=gradient
  ctx.fill()
}

function renderSample(s) {
  state.sample=s
  const fresh = !points.length || s.ts>points.at(-1).ts
  const m=s.mem, net=s.net, io=s.diskio
  const tiles=[]
  function tile(label,value,detail,tint,n) {
    const el=node('article',undefined,tint==='red'?'risk':'')
    const canvas=node('canvas')
    el.append(node('h3',label),node('strong',value),canvas,node('small',detail))
    tiles.push({el,canvas,tint,n})
  }
  tile('CPU',pct(s.cpu.total),s.cpu.per_core.length+' cores · '+pct(s.cpu.iowait)+' I/O wait','blue',s.cpu.total)
  tile('Memory',pct(100*m.used/m.total),bytes(m.used)+' of '+bytes(m.total),'purple',m.used)
  tile('Swap',m.swap_total?pct(100*m.swap_used/m.swap_total):'Off',bytes(m.swap_used)+' of '+bytes(m.swap_total),'amber',m.swap_used)
  tile('Load average',s.load[0].toFixed(2),s.load.map(x=>x.toFixed(2)).join(' / ')+' · 1, 5, 15m','green',s.load[0])
  for (const mount of ['/','/mnt/c']) {
    const disk=s.disks.find(d=>d.mount===mount)
    if (!disk) tile(mount==='/'?'Linux':'Windows C:','Unavailable','Not mounted','amber',0)
    else tile(disk.label,pct(100*disk.used/disk.total),bytes(disk.free)+' free of '+bytes(disk.total),
      disk.free<disk.total*.1?'red':'blue',disk.total-disk.free)
  }
  const rx=sum(net,'rx_bps'), tx=sum(net,'tx_bps'), read=sum(io,'read_bps'), write=sum(io,'write_bps')
  tile('Network',bytes(rx+tx)+'/s','↓ '+bytes(rx)+'/s  ↑ '+bytes(tx)+'/s','green',rx+tx)
  tile('Disk I/O',bytes(read+write)+'/s','R '+bytes(read)+'/s  W '+bytes(write)+'/s','blue',read+write)
  const psi=Object.values(s.psi)
  tile('Pressure · 10s',psi.every(x=>x==null)?'Unavailable':pct(Math.max(...psi)),
    'CPU / RAM / IO · '+psi.map(x=>x==null?'–':pct(x)).join(' / '),'purple',Math.max(...psi))
  if (fresh && range==='1h' && points.length) {
    points.push({ts:s.ts,cpu_avg:s.cpu.total,mem_used_avg:m.used,net_rx_bps:rx,net_tx_bps:tx,disk_r_bps:read,disk_w_bps:write})
    if(points.length>900) points.shift()
    renderCharts()
  }
  samples.push(tiles.map(t=>t.n))
  if (samples.length>90) samples.shift()
  $('tiles').replaceChildren(...tiles.map(t=>t.el))
  tiles.forEach((t,i)=>plot(t.canvas,samples.map(r=>r[i]).filter(x=>x!=null),t.tint))
  $('cost').textContent='sysmon  ·  '+s.self.cpu_pct.toFixed(2)+'% CPU  ·  '+bytes(s.self.rss)+' RAM'
}

function renderCharts() {
  $('charts').replaceChildren()
  for (const [title,fn,format,tint] of [
    ['CPU',r=>r.cpu_avg,pct,'blue'],['Memory',r=>r.mem_used_avg,bytes,'purple'],
    ['Network',r=>r.net_rx_bps+r.net_tx_bps,x=>bytes(x)+'/s','green'],
    ['Disk I/O',r=>r.disk_r_bps+r.disk_w_bps,x=>bytes(x)+'/s','amber']]) {
    const figure=node('figure'), caption=node('figcaption'), canvas=node('canvas')
    const values=points.map(fn)
    caption.append(node('b',title),node('span',values.length?'Peak '+format(Math.max(...values)):''))
    figure.append(caption,canvas)
    $('charts').append(figure)
    plot(canvas,values,tint,true)
  }
  $('period').textContent=points.length ? date(points[0].ts)+' – '+date(points.at(-1).ts)+' · '+points.length+' points' : 'Waiting for a completed minute'
}

async function history() {
  const requested=range
  const data=await api('history?range='+range)
  if(requested===range) { points=data; renderCharts() }
}

function processes() {
  const rows=state.snapshot[tab==='CPU'?'procs_top_cpu':'procs_top_mem']
  const open=new Set([...$('procs').querySelectorAll('details[open]')].map(el=>el.dataset.pid))
  list('procs',rows.map(p=>{
    const el=node('details'), summary=node('summary')
    el.dataset.pid=p.pid
    el.open=open.has(String(p.pid))
    summary.append(node('span',pct(p.cpu_pct)+' · '+bytes(p.rss)),p.name+' · '+p.pid)
    el.append(summary,node('code',p.user+'  '+p.cmdline))
    return el
  }),'Sampling processes…')
}

function snapshot(data) {
  const s=Object.assign(state.snapshot,data)
  if(data.procs_top_cpu) processes()
  if(data.watched) list('watched',s.watched.map(w=>field(w.name,w.up?'Running · '+w.pid+' · since '+date(w.since):'Down')))
  if(data.failed_units || 'apt_upgradable' in data) {
    list('checks',[field('Pending updates',s.apt_upgradable??'Unavailable'),
      ...Object.entries(s.failed_units||{}).map(([k,v])=>field('Failed '+k+' units',v.join(', ')||'None'))])
  }
  if(data.listening) list('ports',s.listening.map(p=>field(p.proto+' '+p.addr+':'+p.port,p.process||'—')))
  if(data.sessions) list('sessions',s.sessions.map(x=>node('div',x)),'No active sessions')
  if(data.info) {
    const i=s.info
    $('host').textContent=i.hostname
    list('info',[field('OS',i.os),field('Kernel',i.kernel),field('CPU',i.cpu_model),
      field('Addresses',i.ips.join(', ')),field('Tailscale',i.tailscale_ip||'Unavailable'),
      field('Booted',date(i.boot_time)),field('Sensors','Unavailable')])
  }
}

function errors() {
  const query=$('filter').value.toLowerCase()
  list('errors',state.errors.slice().reverse().filter(r=>(r.unit+' '+r.message).toLowerCase().includes(query))
    .map(r=>field(date(r.ts)+' '+r.unit,r.message)),'No matching errors')
}

async function refresh() {
  state=await api('state')
  const {alerts,pending,uptime:u,sample}=state
  $('status').className=alerts.length?'bad':pending.length?'pending':'good'
  $('status').textContent=alerts.length?alerts.length+' firing':pending.length?'Pending':'Healthy'
  $('warnings').replaceChildren(...alerts.map(a=>node('div',a.title+' · '+a.detail,'warning')))
  $('summary').replaceChildren(...[['Monitor',duration(u.monitor_s)],['WSL',duration(state.snapshot.info?.uptime_s||0)],
    ...['24h','7d','30d'].map(k=>[k+' up',u[k]==null?'—':pct(u[k])])].map(([key,value])=>{
      const el=node('small',key)
      el.append(node('b',value))
      return el
    }))
  $('strip').replaceChildren(...u.segments.map(s=>{
    const el=node('div',undefined,s.kind)
    el.style.flexGrow=s.end-s.start
    el.title=s.kind+' · '+date(s.start)+' – '+date(s.end)
    return el
  }))
  list('history',state.history.map(r=>field(date(r.ts),(r.kind==='alert_fire'?'Fired':'Resolved')+' · '+r.detail)),'No alerts recorded')
  errors()
  snapshot(state.snapshot)
  if(sample.ts) renderSample(sample)
}

function switcher(id,fn) {
  $(id).onclick=e=>{
    if(e.target.tagName!=='BUTTON') return
    $(id).querySelector('.active').classList.remove('active')
    e.target.classList.add('active')
    fn(e.target.textContent)
  }
}
switcher('ranges',value=>{range=value;history()})
switcher('tabs',value=>{tab=value;processes()})
$('filter').oninput=errors
window.onresize=renderCharts

async function start() {
  await refresh()
  await history()
  samples=points.slice(-90).map(r=>[r.cpu_avg,r.mem_used_avg,r.swap_used_avg,r.load1,
    (state.sample.disks.find(d=>d.mount==='/')?.total||0)-r.root_free,
    (state.sample.disks.find(d=>d.mount==='/mnt/c')?.total||0)-r.c_free,
    r.net_rx_bps+r.net_tx_bps,r.disk_r_bps+r.disk_w_bps,null])
  const events=new EventSource('/api/stream')
  events.onopen=()=>{ $('live').textContent='Live'; $('live').className='good' }
  events.onerror=()=>{ $('live').textContent='Reconnecting…'; $('live').className='pending' }
  events.addEventListener('sample',e=>renderSample(JSON.parse(e.data)))
  events.addEventListener('snapshot',e=>snapshot(JSON.parse(e.data)))
  events.addEventListener('alert',refresh)
  const timer=setInterval(()=>{refresh();history()},15000)
  $('off').onclick=async()=>{
    if(!confirm('Turn off monitoring and remove the Tailscale URL? You will need a terminal to restart it.')) return
    const response=await fetch('/api/off',{method:'POST',headers:{'X-Sysmon-Action':'off'}})
    if(response.status!==202) return alert('Could not turn off the monitor.')
    clearInterval(timer)
    events.close()
    document.body.replaceChildren(node('main','Monitor is off. Run sysmon on in a terminal to turn it back on.','wrap panel'))
  }
}
start().catch(()=>{$('live').textContent='Unavailable'})
