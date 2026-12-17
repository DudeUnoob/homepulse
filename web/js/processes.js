import {$,node} from './ui.js'
import {bytes} from './metrics.js'

const columns = {name:'Process',pid:'PID',user:'User',cpu_pct:'CPU %',rss:'Memory',cmdline:'Command'}

function meter(number,maximum,display) {
  const cell = node('td',display)
  const bar = node('span',null,'meter')
  bar.style.width = (maximum ? number/maximum*100 : 0)+'%'
  cell.append(bar)
  return cell
}

export function processes() {
  $('view').innerHTML = `
    <section class="panel">
      <div class="spread"><h2>Processes</h2><span class="muted">Updates every 3 s while you're watching</span></div>
      <table class="processes"><thead><tr></tr></thead><tbody></tbody></table>
      <p class="empty" id="waiting">Collecting processes…</p>
    </section>`
  const head = document.querySelector('.processes thead tr')
  const body = document.querySelector('.processes tbody')
  let sort = 'cpu_pct', direction = -1, rows = []
  const expanded = new Set()

  for (const [key,label] of Object.entries(columns)) {
    const cell = node('th')
    const button = node('button',label)
    button.onclick = () => {
      direction = sort===key ? -direction : ['rss','cpu_pct'].includes(key) ? -1 : 1
      sort = key
      draw()
    }
    cell.append(button)
    head.append(cell)
  }

  function draw() {
    const focus = document.activeElement.dataset.pid
    for (const [i,key] of Object.keys(columns).entries()) {
      const cell = head.children[i]
      cell.setAttribute('aria-sort',sort!==key?'none':direction===1?'ascending':'descending')
    }
    rows.sort((a,b) => direction*(typeof a[sort]==='number' ? a[sort]-b[sort] : a[sort].localeCompare(b[sort])))
    const cpu = Math.max(...rows.map(p=>p.cpu_pct))
    const memory = Math.max(...rows.map(p=>p.rss))
    $('waiting').hidden = !!rows.length
    body.replaceChildren()
    for (const p of rows) {
      const row = body.insertRow()
      const button = node('button',p.name)
      button.dataset.pid = p.pid
      const open = expanded.has(p.pid)
      button.setAttribute('aria-expanded',open)
      row.insertCell().append(button)
      row.insertCell().textContent = p.pid
      row.insertCell().textContent = p.user
      row.append(meter(p.cpu_pct,cpu,p.cpu_pct.toFixed(1)+'%'),meter(p.rss,memory,bytes(p.rss)))
      const cmd = row.insertCell()
      cmd.textContent = p.cmdline || '—'
      cmd.className = 'mono'
      if (open) {
        row.className = 'expanded'
        const detail = body.insertRow()
        detail.className = 'detail'
        const cell = detail.insertCell()
        cell.colSpan = 3
        cell.append(node('div','PID '+p.pid+' · '+p.user),node('div',cmd.textContent,'mono'))
      }
      row.onclick = () => {
        if (open) expanded.delete(p.pid)
        else expanded.add(p.pid)
        draw()
      }
    }
    if (focus) body.querySelector('[data-pid="'+focus+'"]')?.focus({preventScroll:true})
  }

  return ({snapshot},history,change) => {
    if (!['mount','state','procs_top_cpu'].includes(change)) return
    const all = [...snapshot.procs_top_cpu,...snapshot.procs_top_mem]
    rows = [...new Map(all.map(p=>[p.pid,p])).values()]
    draw()
  }
}
