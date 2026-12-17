import {processes} from './js/processes.js'
import {storage,networkView} from './js/resources.js'
import {logs,system} from './js/details.js'
import {point} from './js/metrics.js'
import {overview} from './js/overview.js'
import {$, node, duration, percent, periods, alertRows} from './js/ui.js'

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
let mounted = false
const views = {overview,processes,storage,network:networkView,logs,system}
function health() {
  const {sample,snapshot,uptime,alerts} = state
  const info = snapshot.info
  $('host').textContent = info?.hostname || 'WSL'
  const count = alerts.filter(a=>a.phase==='firing').length
  const status = count ? 'bad' : 'good'
  const icon = node('span',count ? '!' : '✓','status '+status)
  $('verdict').className = ''
  $('verdict').replaceChildren(icon,count ? count+(count===1?' issue needs':' issues need')+' attention' : 'All systems normal')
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

function render(change) {
  if (!state?.sample?.mem || !state.sample.disks) return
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

const tolerances = {'1h':60,'24h':120,'7d':3600,'30d':3600}
let request = 0
async function loadHistory() {
  const id = ++request
  const path = 'history?range='+range
  const data = {range,compare,tolerance:tolerances[range],current:[],previous:[]}
  if (historyData?.range!==range || historyData?.compare!==compare || historyData?.error) {
    historyData = {...data,loading:true}
    render('history')
  }
  try {
    const [current,previous] = await Promise.all([api(path),compare ? api(path+'&period=previous') : []])
    if (id!==request) return
    historyData = {...data,current,previous}
  } catch {
    if (id!==request) return
    historyData = {...data,error:true,retry:loadHistory}
  }
  render('history')
}

function connection(online) {
  $('live').textContent = online ? 'Live' : 'Reconnecting…'
  $('live').className = 'dot '+(online ? 'good' : 'warn')
}

async function api(path) {
  const response = await fetch('/api/'+path)
  if (!response.ok) throw Error(response.status)
  return response.json()
}

let stateRequest = 0
async function refresh() {
  const id = ++stateRequest
  let next
  try {
    next = await api('state')
  } catch {
    if (!stopped && id===stateRequest) connection(false)
    return
  }
  if (stopped || id!==stateRequest) return
  state = next
  connection(events.readyState===EventSource.OPEN)
  if (state.sample?.mem && state.sample.disks) health()
  if (!historyData) loadHistory()
  render('state')
}

for (const button of ranges) button.onclick = () => choose(button.textContent,compare)
$('compare').onclick = () => choose(range,!compare)
window.onhashchange = navigate
controls()
navigate()

let events, reconnectTimer
let delay = 1000
let stopped = false
function connect() {
  if (stopped) return
  clearTimeout(reconnectTimer)
  events?.close()
  events = new EventSource('/api/stream')
  events.onopen = () => {
    delay = 1000
    connection(true)
    refresh()
  }
  events.onerror = () => {
    events.close()
    connection(false)
    reconnectTimer = setTimeout(connect,delay)
    delay = Math.min(delay*2,30000)
  }
  events.addEventListener('sample',sample)
  events.addEventListener('snapshot',snapshot)
  events.addEventListener('alert',refresh)
}

function sample(e) {
  if (!state) return
  state.sample = JSON.parse(e.data)
  if (!state.sample.mem || !state.sample.disks) return
  if (!mounted) health()
  if (historyData?.range==='1h' && !historyData.loading && !historyData.error) {
    const rows = historyData.current
    rows.push(point(state.sample))
    while (rows[0].ts < state.sample.ts-3600) rows.shift()
    render('history')
  } else render('sample')
}

function snapshot(e) {
  if (!state) return
  const fields = JSON.parse(e.data)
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
const stateTimer = setInterval(refresh,15000)
const historyTimer = setInterval(loadHistory,60000)

function stop() {
  stopped = true
  request++
  clearTimeout(reconnectTimer)
  document.onvisibilitychange = null
  clearInterval(stateTimer)
  clearInterval(historyTimer)
  events.close()
  window.onhashchange = window.onresize = theme.onchange = null
  document.body.replaceChildren(node('main','Monitor is off. Run sysmon on in a terminal to turn it back on.','wrap panel'))
}
