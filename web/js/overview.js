import {$,node,duration,periods,percent} from './ui.js'
import {metrics,point,delta} from './metrics.js'
import {chart,spark} from './charts.js'

function availability({uptime}) {
  const days = []
  for (const {date,up,down,paused} of uptime.days) {
    const [year,month,number] = date.split('-').map(Number)
    const name = new Date(year,month-1,number).toLocaleDateString(undefined,{month:'short',day:'numeric'})
    const counts = {up,down,paused}
    const day = node('span',null,'day')
    const fields = []
    for (const [kind,minutes] of Object.entries(counts)) {
      fields.push(Math.round(minutes)+' min '+kind)
      if (!minutes) continue
      const slice = node('span',null,kind)
      slice.style.flexGrow = minutes
      day.append(slice)
    }
    const label = name+' · '+(day.children.length ? fields.join(' · ') : 'No data')
    day.tabIndex = 0
    day.setAttribute('aria-label',label)
    day.onpointerenter = day.onfocus = () => {
      $('day-tip').textContent = label
      $('day-tip').hidden = false
    }
    day.onpointerleave = day.onblur = () => $('day-tip').hidden = true
    days.push(day)
  }
  $('days').replaceChildren(...days)
  $('availability').replaceChildren(...periods.map(p=>node('span',percent(uptime[p])+' ('+p+')')))
}

function watched({snapshot,sample}) {
  const rows = (snapshot.watched || []).map(w => {
    const row = node('div',null,'service')
    row.append(node('strong',w.name),node('span',w.up?'Running':'Stopped','dot '+(w.up?'good':'bad')),
      node('span',w.up?'PID '+w.pid:'—','muted'),node('span',w.up?'up '+duration(sample.ts-w.since):'—','muted'))
    return row
  })
  if (!rows.length) rows.push(node('p','No watched processes configured.','muted'))
  $('services').replaceChildren(...rows)
}

export function overview(state) {
  $('view').innerHTML = `
    <section><h2>Key metrics</h2><div id="metrics"></div></section>
    <section class="panel"><h2 id="metric-title"></h2><div id="main-chart" class="skeleton"></div></section>
    <div class="pair">
      <section class="panel"><h2>Availability</h2>
        <div class="strip"><div id="days"></div><div class="tooltip" id="day-tip" hidden></div></div>
        <div class="spread muted"><span>30 days</span><span>Today</span></div>
        <div id="availability"></div>
      </section>
      <section class="panel"><h2>Watched services</h2><div id="services"></div></section>
    </div>
    <p class="muted" id="cost"></p>`
  let items = metrics(state.sample)
  const plot = chart($('main-chart'))
  let selected = 0
  let data
  const cards = items.map((metric,i) => {
    const card = node('button',null,'metric')
    const label = node('span',metric.label,'label')
    if (metric.free) label.append(node('span','! Low','low bad'))
    const tip = node('span',null,'tooltip')
    tip.hidden = true
    card.append(label,node('strong'),node('span',null,'delta'),tip,node('canvas'))
    card.onclick = () => { selected=i; draw() }
    $('metrics').append(card)
    return card
  })

  function draw() {
    $('metric-title').textContent = items[selected].label
    cards.forEach((card,i) => {
      card.setAttribute('aria-pressed',i===selected)
      if (data) spark(card.lastChild,data,items[i])
    })
    if (data) {
      $('main-chart').className = ''
      plot(items[selected],data)
    }
  }

  return (state,history,change) => {
    data = history
    const sample = state.sample
    items = metrics(sample)
    if (['mount','state'].includes(change)) availability(state)
    if (['mount','state','info'].includes(change)) watched(state)
    if (['mount','history','resize','state','sample'].includes(change)) draw()
    const row = point(sample)
    cards.forEach((card,i) => {
      const metric = items[i]
      if (metric.free) {
        const firing = state.alerts.some(a=>a.id==='disk_low:'+metric.mount && a.phase==='firing')
        card.querySelector('.low').hidden = !firing
      }
      const now = metric.get(row)
      const [,value,diff] = card.children
      value.textContent = now==null?'—':metric.format(now)
      diff.hidden = !data?.compare
      if (!diff.hidden) {
        const [text,cls] = delta(metric,now,data.previous)
        diff.className = 'delta '+cls
        diff.textContent = text
        diff.title = text==='—'?'No comparison available':'Change from previous period average'
      }
    })
    $('cost').textContent = 'homepulse itself: '+sample.self.cpu_pct.toFixed(1)+'% CPU · '+Math.round(sample.self.rss/1e6)+' MB'
  }
}
