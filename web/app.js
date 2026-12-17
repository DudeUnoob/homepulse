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

let state, page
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
  active.scrollIntoView({block:'nearest',inline:'nearest'})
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
  if (state) render('range')
}

function render(change) {
  if (change === 'mount') $('view').replaceChildren(node('h2',document.title.split(' · ')[0]))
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
  const first = !state
  try {
    state = await api('state')
  } catch {
    connection(false)
    return
  }
  health()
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
  render('sample')
})
events.addEventListener('snapshot',e => {
  if (!state) return
  const fields = JSON.parse(e.data)
  Object.assign(state.snapshot,fields)
  render(Object.keys(fields)[0])
})
events.addEventListener('alert',refresh)
setInterval(refresh,15000)
