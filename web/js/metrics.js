import {percent} from './ui.js'

const units = ['B','KiB','MiB','GiB','TiB']
export function bytes(v,rate=false) {
  const i = Math.max(0,Math.min(4,Math.floor(Math.log(v || 1)/Math.log(1024))))
  const n = v/1024**i
  return +n.toFixed(n>=100 || !i ? 0 : 1)+' '+units[i]+(rate?'/s':'')
}
export const rate = v => bytes(v,true)
export const gib = v => (v/1024**3).toFixed(1)+' GiB'

export function point(s) {
  const sum = (rows,key) => rows.reduce((n,row)=>n+row[key],0)
  return {ts:s.ts,spacing:s.interval,cpu_avg:s.cpu.total,mem_used_avg:s.mem.used,swap_used_avg:s.mem.swap_used,load1:s.load[0],
    disks:Object.fromEntries(s.disks.map(d=>[d.mount,d])),
    net_rx_bps:sum(s.net,'rx_bps'),net_tx_bps:sum(s.net,'tx_bps'),
    disk_r_bps:sum(s.diskio,'read_bps'),disk_w_bps:sum(s.diskio,'write_bps')}
}

function ratio(label,key,total,free=false) {
  return {label,free,percent:true,get:r=>r[key]==null || !total ? null : r[key]*100/total,
    format:percent,axis:(v,step)=>+v.toFixed(step>=1?1:3)+'%'}
}

function throughput(label,parts) {
  return {label,parts,neutral:true,format:rate,axis:rate,get:r=>r[parts[0][1]]+r[parts[1][1]]}
}
export const network = throughput('Throughput',[['Receive','net_rx_bps'],['Send','net_tx_bps']])
export const io = throughput('Disk I/O',[['Read','disk_r_bps'],['Write','disk_w_bps']])

export function metrics({mem,disks}) {
  return [
    ratio('CPU','cpu_avg',100),ratio('Memory','mem_used_avg',mem.total),ratio('Swap','swap_used_avg',mem.swap_total),
    {label:'Load (1m)',get:r=>r.load1,format:v=>v.toFixed(2),axis:v=>String(+v.toFixed(3))},
    {...network,label:'Network',parts:null},{...io,parts:null},
    ...disks.map(({mount,label,total})=>({
      ...ratio(label+' free',mount,total,true),mount,
      get(row) {
        const disk = row.disks?.[mount]
        const capacity = disk?.total ?? total
        return disk?.free==null || !capacity ? null : disk.free*100/capacity
      }
    }))
  ]
}

export function delta(metric,now,previous) {
  let sum = 0, count = 0
  for (const row of previous) {
    const value = metric.get(row)
    if (!Number.isFinite(value)) continue
    const weight = row.minutes ?? 1
    sum += value*weight
    count += weight
  }
  if (!count || now==null) return ['—','']
  const mean = sum/count
  if (!metric.percent && !mean && now) return ['—','']
  const diff = metric.percent ? now-mean : mean ? (now/mean-1)*100 : 0
  const n = +Math.abs(diff).toFixed(1)
  if (!n) return ['→ 0'+(metric.percent?' pts':'%'),'']
  if (metric.neutral) return [(diff>0?'↑ +':'↓ −')+n.toLocaleString(undefined,{notation:'compact'})+'%','']
  const good = metric.free ? diff>0 : diff<0
  return [(diff>0?'↑ +':'↓ −')+n.toLocaleString(undefined,{notation:'compact'})+(metric.percent?' pts':'%'),good?'good':'bad']
}
