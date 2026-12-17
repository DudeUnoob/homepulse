import {node,time} from './ui.js'

const styles = getComputedStyle(document.documentElement)
const color = name => styles.getPropertyValue('--'+name).trim()

function canvasContext(canvas) {
  const scale = window.devicePixelRatio
  canvas.width = canvas.clientWidth*scale
  canvas.height = canvas.clientHeight*scale
  const ctx = canvas.getContext('2d')
  ctx.scale(scale,scale)
  ctx.lineJoin = ctx.lineCap = 'round'
  ctx.font = '13px Geist, sans-serif'
  ctx.textBaseline = 'middle'
  return ctx
}

function line(ctx, points, ink, fill, dotted=false) {
  ctx.strokeStyle = color(ink)
  ctx.lineWidth = 2
  ctx.setLineDash(dotted ? [1,5] : [])
  ctx.beginPath()
  for (const [x,y] of points) ctx.lineTo(x,y)
  ctx.stroke()
  if (fill && points.length) {
    ctx.lineTo(points.at(-1)[0],fill)
    ctx.lineTo(points[0][0],fill)
    ctx.fillStyle = color(ink)+'14'
    ctx.fill()
  }
  if (points.length===1) {
    ctx.fillStyle = color(ink)
    ctx.beginPath()
    ctx.arc(...points[0],4,0,Math.PI*2)
    ctx.fill()
  }
  ctx.setLineDash([])
}

function trace(ctx,samples,path,spacing,ink,fill,dotted) {
  let start = 0
  for (let i=1;i<samples.length;i++) {
    if (samples[i].ts-samples[i-1].ts <= 1.5*(samples[i-1].spacing ?? spacing)) continue
    line(ctx,path.slice(start,i),ink,fill,dotted)
    start = i
  }
  line(ctx,path.slice(start),ink,fill,dotted)
}

const spacing = {'1h':4,'24h':120,'7d':3600,'30d':3600}

function interval(range, series) {
  return range==='1h' && series.ink==='prev' ? 60 : spacing[range]
}

export function spark(canvas,{current:rows,range},metric) {
  const ctx = canvasContext(canvas)
  const samples = rows.filter(r=>Number.isFinite(metric.get(r)))
  const tip = canvas.previousSibling
  tip.hidden = true
  canvas.onpointermove = canvas.onpointerleave = null
  if (!samples.length) return
  const values = samples.map(metric.get)
  const low = Math.min(...values)
  const span = Math.max(...values)-low
  const duration = Math.max(1,rows.at(-1).ts-rows[0].ts)
  const path = values.map((v,i) => [2+(canvas.clientWidth-4)*(samples[i].ts-rows[0].ts)/duration,
    2+(canvas.clientHeight-4)*(span ? 1-(v-low)/span : .5)])
  const ink = canvas.parentNode.ariaPressed==='true' ? 'accent' : 'prev'
  const draw = index => {
    ctx.clearRect(0,0,canvas.clientWidth,canvas.clientHeight)
    trace(ctx,samples,path,spacing[range],ink)
    tip.hidden = index<0
    if (index<0) return
    ctx.fillStyle = color('muted')
    ctx.fillRect(path[index][0],0,1,canvas.clientHeight)
    tip.textContent = time(samples[index].ts,true)+' · '+metric.format(values[index])
  }
  canvas.onpointermove = e => {
    draw(nearest(path,e.offsetX,p=>p[0]))
  }
  canvas.onpointerleave = () => draw(-1)
  draw(-1)
}

function nearest(rows,ts,key=p=>p.ts) {
  let lo=0, hi=rows.length-1
  while (lo<hi) {
    const mid = (lo+hi)>>1
    if (key(rows[mid]) < ts) lo=mid+1
    else hi=mid
  }
  return lo && ts-key(rows[lo-1]) < key(rows[lo])-ts ? lo-1 : lo
}

function seriesFor(metric,history) {
  if (metric.parts) return metric.parts.map(([label,key],i) => ({
    label, ink:i?'orange':'accent', data:history.current.map(r => ({ts:r.ts,spacing:r.spacing,v:r[key]}))
  }))
  const reading = r => ({ts:r.ts,spacing:r.spacing,v:metric.get(r)})
  const series = [{label:'This period',ink:'accent',data:history.current.map(reading)}]
  if (history.compare) series.push({label:'Previous period',ink:'prev',data:history.previous.map(reading)})
  return series
}

export function chart(container) {
  container.innerHTML = `
    <div class="plot"><canvas tabindex="-1"></canvas><div class="tooltip" role="status" hidden></div>
      <div class="empty" hidden></div></div>
    <div class="records" hidden></div>
    <div class="chart-foot"><div class="legend"></div><button class="link" disabled>View as table</button></div>`
  const [plot,records,foot] = container.children
  const [canvas,tip,empty] = plot.children
  const [legend,toggle] = foot.children
  let metric, series, ticks, history, index = -1
  const stamps = new Map()
  const stamp = ts => time(ts,history.range!=='1h',history.range==='1h')
  const value = (s,ts) => {
    const p = s.data[nearest(s.data,ts)]
    if (!p || !Number.isFinite(p.v) || Math.abs(p.ts-ts)>(p.spacing ?? interval(history.range,s))/2) return '—'
    return metric.format(p.v)
  }

  function table() {
    const table = node('table')
    if (metric.free) table.append(node('caption','Alert at 10%'))
    const header = table.createTHead().insertRow()
    for (const label of ['Time',...series.map(s=>s.label)]) header.append(node('th',label))
    const body = table.createTBody()
    for (const ts of ticks.toReversed()) {
      const row = body.insertRow()
      if (!stamps.has(ts)) stamps.set(ts,stamp(ts))
      row.insertCell().textContent = stamps.get(ts)
      for (const s of series) row.insertCell().textContent = value(s,ts)
    }
    records.replaceChildren(table)
  }

  function draw() {
    if (!canvas.clientWidth || !ticks?.length) return
    const ctx = canvasContext(canvas)
    const h = canvas.clientHeight-40, w = canvas.clientWidth
    const values = series.flatMap(s => s.data.map(p=>p.v)).filter(Number.isFinite)
    if (metric.free) values.push(10)
    const min = Math.min(...values), max = Math.max(...values)
    const span = Math.max(max-min,max*.06,.01)
    const base = 10**Math.floor(Math.log10(span/3))
    const step = [1,2,2.5,5,10].map(n=>n*base).find(n=>n*3>=span)
    const floor = Math.max(0,Math.floor(min/step)*step)
    const low = metric.percent ? Math.min(floor,100-step) : floor
    const ceiling = low + step*(max>low+3*step ? 4 : 3)
    const high = metric.percent ? Math.min(100,ceiling) : ceiling
    const intervals = Math.ceil((high-low)/step)
    const tick = (high-low)/intervals
    const labels = Array.from({length:intervals+1},(_,i)=>metric.axis(low+i*tick,tick))
    const right = w-Math.max(...labels.map(l=>ctx.measureText(l).width))-16
    const x = ts => 4+(right-4)*(ts-ticks[0])/Math.max(1,ticks.at(-1)-ticks[0])
    const y = v => 12+h*(high-v)/(high-low)
    ctx.fillStyle = color('faint')
    ctx.textAlign = 'right'
    labels.forEach((label,i) => {
      const top = Math.round(y(low+i*tick))+.5
      ctx.strokeStyle = color('line')
      ctx.beginPath()
      ctx.moveTo(0,top)
      ctx.lineTo(right,top)
      ctx.stroke()
      ctx.fillText(label,w,top)
    })
    const date = ts => {
      if (history.range==='1h') return time(ts)
      if (history.range==='24h') return time(ts,w>=360)
      return new Date(ts*1000).toLocaleDateString(undefined,{month:'short',day:'numeric'})
    }
    ctx.fillText(date(ticks.at(-1)),right,h+32)
    ctx.textAlign = 'left'
    if (ticks.length>1) ctx.fillText(date(ticks[0]),0,h+32)
    if (metric.free) {
      ctx.strokeStyle = color('bad')
      ctx.lineWidth = 1.5
      ctx.setLineDash([6,4])
      ctx.beginPath()
      ctx.moveTo(0,y(10))
      ctx.lineTo(right,y(10))
      ctx.stroke()
      ctx.fillStyle = color('muted')
      ctx.fillText('Alert at 10%',0,y(10)+(y(10)<24?14:-12))
    }
    for (const s of series.toReversed()) {
      const samples = s.data.filter(p=>Number.isFinite(p.v))
      const path = samples.map(p=>[x(p.ts),y(p.v)])
      trace(ctx,samples,path,interval(history.range,s),s.ink,!metric.parts && s.ink==='accent' && h+12,s.ink==='prev')
    }
    if (metric.parts) {
      const ends = series.map(s=>y(s.data.at(-1).v))
      const crowded = Math.abs(ends[0]-ends[1])<24
      const center = Math.max(24,Math.min(h,(ends[0]+ends[1])/2))
      series.forEach(({label,ink},i) => {
        const top = crowded ? center+(i ? 12 : -12) : ends[i]
        const left = right-ctx.measureText(label).width-16
        ctx.fillStyle = color('surface')
        ctx.fillRect(left-4,top-10,right-left+4,20)
        ctx.fillStyle = color('ink')
        ctx.fillText(label,left,top)
        ctx.fillStyle = color(ink)
        ctx.fillRect(right-10,top-1,10,2)
      })
    }
    canvas.onpointermove = canvas.onpointerdown = e => inspect(nearest(ticks,
      ticks[0]+(e.offsetX-4)/(right-4)*(ticks.at(-1)-ticks[0]),t=>t))
    if (index<0) return
    const ts = ticks[index]
    const left = x(ts)
    ctx.fillStyle = color('muted')
    ctx.fillRect(left,8,1,h+8)
    tip.replaceChildren(node('strong',stamp(ts)))
    for (const s of series) {
      const row = node('div',null,'key '+s.ink)
      row.append(node('strong',value(s,ts)),node('span',s.label))
      tip.append(row)
    }
    if (metric.free) tip.append(node('span','Alert at 10%'))
    tip.hidden = false
    tip.style.left = Math.max(0,Math.min(w-tip.offsetWidth,left+tip.offsetWidth+12>w?left-tip.offsetWidth-12:left+12))+'px'
  }

  function inspect(i) {
    if (i===index) return
    index = i
    tip.hidden = true
    draw()
  }
  canvas.onfocus = () => { if (ticks?.length && index<0) inspect(ticks.length-1) }
  canvas.onblur = canvas.onpointerleave = () => inspect(-1)
  function keydown(e) {
    if (e.key==='Escape') inspect(-1)
    if (e.key==='ArrowLeft') inspect(Math.max(0,index-1))
    if (e.key==='ArrowRight') inspect(Math.min(ticks.length-1,index+1))
  }
  toggle.onclick = () => {
    plot.hidden = !plot.hidden
    records.hidden = !plot.hidden
    toggle.textContent = plot.hidden ? 'View as chart' : 'View as table'
    if (plot.hidden) table()
    else draw()
  }

  return (next,data) => {
    if (!data) return
    if (metric?.label!==next.label || history.range!==data.range) {
      index = -1
      stamps.clear()
    }
    if (stamps.size>2000) stamps.clear()
    metric = next
    history = data
    series = seriesFor(metric,history)
    const times = series.flatMap(s=>s.data.filter(p=>Number.isFinite(p.v)).map(p=>p.ts))
    ticks = [...new Set(times)].sort((a,b)=>a-b)
    index = Math.min(index,ticks.length-1)
    if (index<0) tip.hidden = true
    canvas.setAttribute('aria-label',metric.label+'. Use arrow keys to explore.')
    empty.hidden = Boolean(ticks.length)
    toggle.disabled = !ticks.length
    canvas.tabIndex = ticks.length ? 0 : -1
    canvas.onkeydown = ticks.length ? keydown : null
    canvas.hidden = toggle.hidden = !ticks.length
    if (!ticks.length) {
      records.replaceChildren()
      canvas.onpointermove = canvas.onpointerdown = null
      if (history.error) {
        const retry = node('button','Retry','link')
        retry.onclick = history.retry
        empty.replaceChildren("Couldn't load "+history.range+" history ",retry)
      } else {
        empty.textContent = history.loading ? 'Loading '+history.range+' history…' : 'Collecting data for '+history.range
      }
      plot.hidden = false
      records.hidden = true
      toggle.textContent = 'View as table'
    }
    legend.replaceChildren(...series.map(s=>{
      const label = s.ink==='prev' && !s.data.length ? s.label+' (no data)' : s.label
      return node('span',label,'key '+s.ink)
    }))
    if (plot.hidden) table()
    else draw()
  }
}
