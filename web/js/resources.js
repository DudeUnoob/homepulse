import {$,node,percent} from './ui.js'
import {metrics,network,io,gib,rate} from './metrics.js'
import {chart} from './charts.js'

export function storage() {
  $('view').innerHTML = `
    <div class="pair" id="capacity"></div>
    <section class="panel"><h2>Disk I/O</h2><div id="io"></div></section>
    <section class="panel"><h2>Devices</h2><div id="devices"></div></section>`
  const disks = ['/mnt/c','/'].map((mount,i)=>{
    const panel = node('section',null,'panel')
    panel.innerHTML = `<h2></h2><p class="capacity"></p><div class="track"><div></div></div>
      <div class="spread muted"></div><div></div>`
    const [title,amount,track,stats,container] = panel.children
    title.textContent = i ? 'Linux' : 'Windows C:'
    $('capacity').append(panel)
    const plot = chart(container)
    return (sample,history,change,free) => {
      const disk = sample.disks.find(d=>d.mount===mount)
      track.hidden = !disk?.total
      if (disk?.total) {
        const used = disk.used*100/disk.total
        amount.replaceChildren(node('strong',gib(disk.free)+' free'),' of '+gib(disk.total))
        track.firstChild.style.width = used+'%'
        stats.replaceChildren(node('span',percent(used)+' used'),node('span',percent(disk.free*100/disk.total)+' free'))
      } else {
        amount.textContent = 'Unavailable'
        stats.replaceChildren()
      }
      if (['history','mount','resize','state','sample'].includes(change)) plot(free[i],history)
    }
  })
  const plot = chart($('io'))
  return ({sample},history,change) => {
    const free = metrics(sample).filter(m=>m.free)
    for (const disk of disks) disk(sample,history,change,free)
    if (['history','mount','resize'].includes(change)) plot(io,history)
    table('devices',['Device','Read/s','Write/s'],sample.diskio.map(d=>[d.dev,rate(d.read_bps),rate(d.write_bps)]))
  }
}

export function networkView() {
  $('view').innerHTML = `
    <section class="panel"><h2>Throughput</h2><div id="throughput"></div></section>
    <section class="panel"><h2>Interfaces</h2><div id="interfaces"></div></section>
    <section class="panel"><h2>Listening ports</h2><div id="ports"></div></section>`
  const plot = chart($('throughput'))
  return ({sample,snapshot},history,change) => {
    if (['history','mount','resize'].includes(change)) plot(network,history)
    const ips = {lo:'127.0.0.1',tailscale0:snapshot.info?.tailscale_ip}
    table('interfaces',['Interface','IP','Rx/s','Tx/s','Errors','Drops'],sample.net.map(n=>[
      n.iface,node('span',ips[n.iface] || '—',n.iface==='tailscale0'?'highlight':''),
      rate(n.rx_bps),rate(n.tx_bps),n.rx_err+n.tx_err,n.drops]))
    if (['mount','state','listening'].includes(change)) {
      table('ports',['Protocol','Address','Port','Process'],snapshot.listening.map(p=>[p.proto,p.addr,p.port,p.process || '—']))
    }
  }
}

export function table(id,headers,rows,empty='No data') {
  if (!rows.length) return $(id).replaceChildren(node('p',empty,'empty'))
  const grid = node('table',null,'responsive')
  const head = grid.createTHead().insertRow()
  for (const label of headers) head.append(node('th',label))
  const body = grid.createTBody()
  for (const values of rows) {
    const row = body.insertRow()
    values.forEach((v,i)=>{
      const cell = row.insertCell()
      cell.dataset.label = headers[i]
      cell.append(v)
    })
  }
  $(id).replaceChildren(grid)
}
