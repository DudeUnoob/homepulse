import {processes} from './js/processes.js'
import {storage,networkView} from './js/resources.js'
import {logs,system} from './js/details.js'
import {point} from './js/metrics.js'
import {overview} from './js/overview.js'
import {$, api, node, duration, percent, periods, alertRows, titles} from './js/ui.js'

const links = [...document.querySelectorAll('nav a')]
const ranges = [...$('ranges').children]
let range = '1h'
let compare = true
try {
  const saved = localStorage.getItem('range')
  if (ranges.some(b => b.textContent === saved)) range = saved
  compare = localStorage.getItem('compare') !== 'false'
} catch {}

let state, page, update, historyData
let mounted = false, diskLayout
const views = {overview,processes,storage,network:networkView,logs,system}
function health() {
  const {sample,snapshot,uptime,alerts} = state
  const info = snapshot.info
  $('host').textContent = state.name || info?.hostname || '…'
  const count = alerts.filter(a=>a.phase==='firing').length
  const watching = [...state.pending.map(id=>titles[id] || id),...(state.stale || []).map(name=>name+' stale')]
  const icon = node('span',count || watching.length ? '!' : '✓','status')
  if (count) icon.classList.add('bad')
  else if (!watching.length) icon.classList.add('good')
  const verdict = count ? count+(count===1?' issue needs':' issues need')+' attention'
    : watching.length ? 'Watching: '+watching.join(', ') : 'All systems normal'
  $('verdict').className = !count && watching.length ? 'warn' : ''
  $('verdict').replaceChildren(icon,verdict)
  $('warnings').replaceChildren(...alertRows(state))
  const meta = ['Up '+(info ? duration(sample.ts-info.boot_time) : '—'),'Monitor '+duration(uptime.monitor_s),
    ...periods.map((p,i) => (i ? '' : 'Availability ')+percent(uptime[p])+' ('+p+')')]
  $('meta').replaceChildren(...meta.map(t => node('span',t)))
}

function navigate() {
  const active = links.find(a => a.hash === location.hash) || links[0]
  for (const link of links) link.removeAttribute('aria-current')
  active.setAttribute('aria-current','page')
  active.scrollIntoView({block:'nearest',inline:'center'})
  window.scrollTo(0,0)
  document.title = active.textContent+' · homepulse'
  page = active.hash.slice(1)
  $('view').replaceChildren(node('div',null,'panel skeleton'))
  mounted = false
  render('mount')
}

function controls() {
  for (const b of ranges) b.setAttribute('aria-pressed',b.textContent===range)
  $('compare').setAttribute('aria-checked',compare)
}

function choose(next, enabled) {
  range = next
  compare = enabled
  controls()
  try {
    localStorage.setItem('range',range)
    localStorage.setItem('compare',compare)
  } catch {}
  loadHistory()
}

function ready() {
  return state?.sample?.mem?.total && Array.isArray(state.sample.disks)
}

function render(change) {
  if (!ready()) return
  if (page==='overview' || page==='storage') {
    const layout = JSON.stringify(state.sample.disks.map(d=>[d.mount,d.label]))
    if (layout!==diskLayout) mounted = false
    diskLayout = layout
  }
  if (!mounted) {
    try {
      update = views[page](state,stop)
      update(state,historyData,'mount')
      mounted = true
    } catch {
      $('view').replaceChildren(node('p','Waiting for dashboard data…','panel'))
    }
    return
  }
  update(state,historyData,change)
}

let request = 0, historyLoading = false
async function loadHistory() {
  const id = ++request
  historyLoading = true
  const path = 'history?range='+range
  const data = {range,compare,current:[],previous:[]}
  if (historyData?.range!==range || historyData?.compare!==compare || historyData?.error) {
    historyData = {...data,loading:true}
    render('history')
  }
  try {
    const [current,previous] = await Promise.all([api(path),compare ? api(path+'&period=previous') : []])
    if (id!==request) return
    if (range==='1h') {
      const last = current.at(-1)?.ts ?? -Infinity
      current.push(...historyData.current.filter(row=>row.ts>last))
    }
    historyData = {...data,current,previous}
  } catch {
    if (id!==request) return
    historyData = {...data,error:true,retry:loadHistory}
  } finally {
    if (id===request) historyLoading = false
  }
  render('history')
}

function connection(online) {
  $('live').textContent = online ? 'Live' : 'Reconnecting…'
  $('live').className = 'dot '+(online ? 'good' : 'warn')
}

let stateRequest = 0, stateLoading = false
let latestSample, snapshotChanges = {}
async function refresh() {
  const id = ++stateRequest
  stateLoading = true
  snapshotChanges = {}
  let next
  try {
    next = await api('state')
  } catch {
    return
  } finally {
    if (id===stateRequest) stateLoading = false
  }
  if (stopped || id!==stateRequest) return
  if (next.sample?.ts >= (latestSample?.ts ?? -Infinity)) latestSample = next.sample
  else if (latestSample) next.sample = latestSample
  Object.assign(next.snapshot,snapshotChanges)
  state = next
  if (state.sample?.mem && state.sample.disks) health()
  if (!historyData) loadHistory()
  render('state')
}

for (const button of ranges) button.onclick = () => choose(button.textContent,compare)
$('compare').onclick = () => choose(range,!compare)
window.onhashchange = navigate
controls()
navigate()

let events, reconnectTimer, watchdog
let delay = 1000
let stopped = false
function sampleDeadline() {
  return Math.max(15000,(latestSample?.interval || 1)*3000)
}

function connect() {
  if (stopped) return
  clearTimeout(reconnectTimer)
  clearTimeout(watchdog)
  connection(false)
  watchdog = setTimeout(connect,sampleDeadline())
  events?.close()
  events = new EventSource('/api/stream')
  events.onopen = () => {
    delay = 1000
    refresh()
  }
  events.onerror = () => {
    events.close()
    clearTimeout(watchdog)
    connection(false)
    reconnectTimer = setTimeout(connect,delay)
    delay = Math.min(delay*2,30000)
  }
  events.addEventListener('sample',sample)
  events.addEventListener('sample',() => {
    if (state?.stale?.length && !stateLoading) refresh()
  },{once:true})
  events.addEventListener('snapshot',snapshot)
  events.addEventListener('alert',refresh)
}

function sample(e) {
  latestSample = JSON.parse(e.data)
  connection(true)
  clearTimeout(watchdog)
  watchdog = setTimeout(connect,sampleDeadline())
  if (!state) return
  state.sample = latestSample
  if (!ready()) return
  if (!mounted) health()
  if (historyData?.range==='1h' && !historyData.error) {
    const rows = historyData.current
    rows.push(point(state.sample))
    while (rows[0].ts < state.sample.ts-3600) rows.shift()
    render('history')
  } else render('sample')
}

function snapshot(e) {
  const fields = JSON.parse(e.data)
  Object.assign(snapshotChanges,fields)
  if (!state) return
  Object.assign(state.snapshot,fields)
  render(Object.keys(fields)[0])
}

document.onvisibilitychange = () => {
  if (document.visibilityState==='visible') connect()
}
connect()
window.onresize = () => { if (state) render('resize') }
const theme = matchMedia('(prefers-color-scheme:dark)')
theme.onchange = window.onresize
const stateTimer = setInterval(() => { if (!stateLoading) refresh() },15000)
const historyTimer = setInterval(() => { if (!historyLoading) loadHistory() },60000)

function stop() {
  stopped = true
  request++
  clearTimeout(reconnectTimer)
  clearTimeout(watchdog)
  document.onvisibilitychange = null
  clearInterval(stateTimer)
  clearInterval(historyTimer)
  events.close()
  window.onhashchange = window.onresize = theme.onchange = null
  document.body.replaceChildren(node('main','Monitor is off. Run homepulse on in a terminal to turn it back on.','wrap panel'))
}
