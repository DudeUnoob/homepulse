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
const views = {overview,processes,storage,network:networkView,logs,system}
function health() {
  const {sample,snapshot,uptime,alerts,pending} = state
  const info = snapshot.info
  $('host').textContent = info?.hostname || 'WSL'
  const count = alerts.length + pending.length
  const status = alerts.length ? 'bad' : pending.length ? 'warn' : 'good'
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
  if (state) render('mount')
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
  if (change==='mount') update = views[page](state,stop)
  update?.(state,historyData,change)
}

const tolerances = {'1h':60,'24h':96,'7d':672,'30d':2880}
let request = 0
async function loadHistory() {
  const id = ++request
  const path = 'history?range='+range
  if (historyData?.range!==range) $('view').classList.add('loading')
  let current,previous
  try {
    [current,previous] = await Promise.all([api(path),compare ? api(path+'&period=previous') : []])
  } catch {
    if (id===request) connection(false)
    return
  } finally {
    if (id===request) $('view').classList.remove('loading')
  }
  if (id!==request) return
  historyData = {range,compare,current,previous,tolerance:tolerances[range]}
  if (state) render('history')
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

async function refresh() {
  let next
  try {
    next = await api('state')
  } catch {
    connection(false)
    return
  }
  if (stopped) return
  const first = !state
  state = next
  connection(events.readyState===EventSource.OPEN)
  health()
  if (first || !historyData) loadHistory()
  render(first ? 'mount' : 'state')
}

for (const button of ranges) button.onclick = () => choose(button.textContent,compare)
$('compare').onclick = () => choose(range,!compare)
window.onhashchange = navigate
controls()
navigate()

const events = new EventSource('/api/stream')
events.onopen = () => { connection(true); refresh() }
events.onerror = () => connection(false)
events.addEventListener('sample',e => {
  if (!state) return
  state.sample = JSON.parse(e.data)
  if (historyData?.range==='1h') {
    const rows = historyData.current
    rows.push(point(state.sample))
    while (rows[0].ts < state.sample.ts-3600) rows.shift()
    render('history')
  } else render('sample')
})
events.addEventListener('snapshot',e => {
  if (!state) return
  const fields = JSON.parse(e.data)
  Object.assign(state.snapshot,fields)
  render(Object.keys(fields)[0])
})
events.addEventListener('alert',refresh)
window.onresize = () => { if (state) render('resize') }
const theme = matchMedia('(prefers-color-scheme:dark)')
theme.onchange = window.onresize
const stateTimer = setInterval(refresh,15000)
const historyTimer = setInterval(loadHistory,60000)

let stopped = false
function stop() {
  stopped = true
  request++
  clearInterval(stateTimer)
  clearInterval(historyTimer)
  events.close()
  window.onhashchange = window.onresize = theme.onchange = null
  document.body.replaceChildren(node('main','Monitor is off. Run sysmon on in a terminal to turn it back on.','wrap panel'))
}
