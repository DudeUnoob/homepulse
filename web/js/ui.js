export async function api(path, options, expected) {
  const controller = new AbortController()
  const timeout = setTimeout(() => controller.abort(),10000)
  try {
    const response = await fetch('/api/'+path,{...options,signal:controller.signal})
    if (!response.ok || (expected && response.status!==expected)) throw Error(response.status)
    return await response.json()
  } finally {
    clearTimeout(timeout)
  }
}

export const $ = id => document.getElementById(id)
export function node(tag, text, cls) {
  const el = document.createElement(tag)
  if (text != null) el.textContent = text
  if (cls) el.className = cls
  return el
}

export function duration(seconds) {
  const minutes = Math.floor(Math.max(0, seconds)/60)
  return minutes < 60 ? minutes+'m' : Math.floor(minutes/60)+'h '+String(minutes%60).padStart(2,'0')+'m'
}

export function time(ts, day = false, seconds = false) {
  return new Date(ts*1000).toLocaleString(undefined, {
    month: day ? 'short' : undefined, day: day ? 'numeric' : undefined,
    hour:'numeric', minute:'2-digit', second: seconds ? '2-digit' : undefined
  })
}

export const percent = v => v == null ? '—' : +v.toFixed(1)+'%'
export const periods = ['24h','7d','30d']
export const titles = {mem_high:'Memory high', swap_high:'Swap high', cpu_high:'CPU high',
  watched_down:'Process missing', failed_units:'Failed units'}

export function alertRows({alerts,pending,sample}) {
  const rows = alerts.map(a => {
    const row = node('div',null,'alert')
    const recovering = a.phase==='clearing'
    row.append(node('strong',(recovering?'Recovering · ':'⚠ ')+a.title,recovering?'warn':'bad'),node('span',a.detail),
      node('span','Since '+time(a.since)+' · for '+duration(sample.ts-a.since),'muted'))
    return row
  })
  for (const id of pending) rows.push(node('div','⚠ Watching: '+(titles[id] || id),'alert warn'))
  return rows
}
