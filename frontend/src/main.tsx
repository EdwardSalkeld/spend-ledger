import React, { useEffect, useMemo, useState } from 'react'
import { createRoot } from 'react-dom/client'
import './style.css'

type Evidence = { event_id: string, source_url: string | null }
type Entry = { id: number, merchant: string | null, description: string | null, amount: string | null, currency: string | null, date: string | null, category: string | null, card: string | null, status: string, kind: string, source_url: string | null, needs_review: boolean, evidence: Evidence[] }
const empty: Omit<Entry, 'id' | 'evidence'> = { merchant:'', description:'', amount:'', currency:'GBP', date:'', category:'', card:'', status:'unknown', kind:'payment', source_url:'', needs_review:false }
const fields = ['merchant','description','amount','currency','date','category','card','status','kind','source_url','needs_review'] as const
type Form = Omit<Entry, 'id' | 'evidence'>
function displayAmount(amount: string) { const [whole,fraction=''] = amount.split('.'); return `${whole}.${fraction.replace(/0+$/,'').padEnd(2,'0')}` }
function totals(entries: Entry[], upcoming: boolean) {
  const amounts = new Map<string,bigint>()
  for (const e of entries) {
    if (!e.amount || !e.currency || (!upcoming && (e.status!=='paid' || e.kind==='refund'))) continue
    const [whole, fractional=''] = e.amount.split('.')
    const value = BigInt(whole)*10000n + BigInt(fractional.padEnd(4,'0').slice(0,4))
    amounts.set(e.currency, (amounts.get(e.currency)||0n)+value)
  }
  return [...amounts].map(([currency, value])=>{const sign=value<0n?'-':'';const positive=value<0n?-value:value;return `${currency} ${sign}${positive/10000n}.${String(positive%10000n).padStart(4,'0').replace(/00$/, '')}`}).join(' · ')
}

function App() {
  const [entries,setEntries] = useState<Entry[]>([]), [view,setView] = useState<'payments'|'upcoming'|'review'>('payments')
  const [query,setQuery] = useState(''), [month,setMonth] = useState(''), [category,setCategory] = useState('')
  const [editing,setEditing] = useState<Entry | 'new' | null>(null), [form,setForm] = useState<Form>(empty), [error,setError] = useState(''), [saving,setSaving] = useState(false)
  const [mergeSource,setMergeSource] = useState('')
  async function refresh() { const r=await fetch('/api/entries'); if(!r.ok) throw new Error(`Could not load entries (${r.status})`); setEntries(await r.json()) }
  useEffect(()=>{refresh().catch(e=>setError(e.message))},[])
  const categories = [...new Set(entries.map(e=>e.category).filter((c): c is string=>!!c))].sort()
  const filtered = useMemo(()=>entries.filter(e=>{
    const upcoming=e.status==='expected'
    return (view==='review'?e.needs_review:view==='upcoming'?upcoming:!upcoming) && (!month || (e.date || '').startsWith(month)) && (!category || e.category===category) && (!query || `${e.merchant||''} ${e.description||''}`.toLowerCase().includes(query.toLowerCase()))
  }),[entries,view,month,category,query])
  function open(entry: Entry | 'new') { setError(''); setMergeSource(''); setEditing(entry); setForm(entry==='new'?{...empty}:Object.fromEntries(fields.map(k=>[k,entry[k]])) as Form) }
  async function mergeEntries() {
    if (!mergeSource || !editing || editing==='new' || !window.confirm('Merge this entry into the one you are editing? The source entry will be removed, and its email evidence kept.')) return
    try {
      const response=await fetch(`/api/entries/${editing.id}/merge`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({source_id:Number(mergeSource)})})
      if(!response.ok) throw new Error(`Could not merge (${response.status})`)
      const updated=await response.json(); await refresh(); open(updated)
    } catch(e) { setError(e instanceof Error?e.message:'Could not merge') }
  }
  async function save(e: React.FormEvent) {
    e.preventDefault(); setSaving(true); setError('')
    try {
      const normalise=(value: unknown)=> value === '' ? null : value
      const body = Object.fromEntries(fields.filter(k=>editing==='new' || normalise(form[k])!==normalise((editing as Entry)[k])).map(k=>[k,normalise(form[k])]))
      const r=await fetch(editing==='new'?'/api/entries':`/api/entries/${(editing as Entry).id}`,{method:editing==='new'?'POST':'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
      if(!r.ok) throw new Error(`Could not save (${r.status}): ${JSON.stringify(await r.json())}`)
      setEditing(null); await refresh()
    } catch(e) { setError(e instanceof Error?e.message:'Could not save') } finally { setSaving(false) }
  }
  async function markReviewed(entry: Entry) {
    setError('')
    try {
      const response = await fetch('/api/entries/' + entry.id, {method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({needs_review:false})})
      if (!response.ok) throw new Error('Could not mark reviewed (' + response.status + ')')
      await refresh()
    } catch (e) { setError(e instanceof Error ? e.message : 'Could not mark reviewed') }
  }
  function text(key: keyof Form, label: string, type='text') { return <label>{label}<input type={type} step={type==='number'?'any':undefined} value={(form[key] as string | null) ?? ''} onChange={e=>setForm({...form,[key]:e.target.value})}/></label> }
  return <main><header><div><div className="eyebrow">PERSONAL FINANCES</div><h1>Spend ledger</h1></div><button onClick={()=>open('new')}>+ Add</button></header>
    <nav aria-label="Ledger views">{(['payments','upcoming','review'] as const).map(v=><button key={v} className={view===v?'active':''} onClick={()=>setView(v)}>{v==='review'?`Needs review (${entries.filter(e=>e.needs_review).length})`:v[0].toUpperCase()+v.slice(1)}</button>)}</nav>
    <section className="filters"><input aria-label="Search merchant or description" placeholder="Search merchant or description" value={query} onChange={e=>setQuery(e.target.value)}/><input aria-label="Filter month" type="month" value={month} onChange={e=>setMonth(e.target.value)}/><select aria-label="Filter category" value={category} onChange={e=>setCategory(e.target.value)}><option value="">All categories</option>{categories.map(c=><option key={c}>{c}</option>)}</select></section>
    {error && <p className="error" role="alert">{error}</p>}
    <section className="panel"><div className="panelhead"><div><h2>{view==='upcoming'?'Upcoming':view==='review'?'Needs review':'Payments'}</h2><small>{totals(filtered,view==='upcoming') ? `${view==='upcoming'?'Expected':'Paid entries (refunds excluded)'}: ${totals(filtered,view==='upcoming')}` : 'No amounts to total'}</small></div><span>{filtered.length} {filtered.length===1?'entry':'entries'}</span></div><div className="tablewrap"><table><thead><tr><th>Date</th><th>Merchant / description</th><th>Category</th><th>Card</th><th>Status</th><th className="amount">Amount</th><th></th></tr></thead><tbody>{filtered.map(e=><tr key={e.id}><td>{e.date||'—'}</td><td><strong>{e.merchant||'Unknown merchant'}</strong><small>{e.description||'No description'}</small></td><td>{e.category||'Uncategorised'}</td><td>{e.card||'—'}</td><td><span className="badge">{e.status}</span>{e.needs_review&&<small>Needs review</small>}</td><td className="amount">{e.amount!==null&&e.currency?`${e.currency} ${displayAmount(e.amount)}`:'—'}</td><td><button className="edit" onClick={()=>open(e)}>Edit</button>{e.needs_review && <button className="edit" onClick={()=>markReviewed(e)}>Reviewed</button>}</td></tr>)}</tbody></table>{!filtered.length&&<p className="empty">Nothing here yet.</p>}</div></section>
    {editing!==null&&<div className="overlay"><section className="dialog" role="dialog" aria-modal="true" aria-labelledby="edit-title"><div className="panelhead"><h2 id="edit-title">{editing==='new'?'Add entry':'Edit entry'}</h2><button className="edit" onClick={()=>setEditing(null)}>Close</button></div><form onSubmit={save}><div className="formgrid">{text('merchant','Merchant')}{text('description','Description')}{text('amount','Amount','number')}{text('currency','Currency')}{text('date','Date','date')}{text('category','Category')}{text('card','Card (label or last four)')}{text('source_url','Source email link','url')}<label>Status<select value={form.status} onChange={e=>setForm({...form,status:e.target.value})}>{['unknown','expected','ordered','paid','cancelled','refunded','failed'].map(s=><option key={s}>{s}</option>)}</select></label><label>Type<select value={form.kind} onChange={e=>setForm({...form,kind:e.target.value})}>{['payment','refund','commitment'].map(s=><option key={s}>{s}</option>)}</select></label></div><label className="check"><input type="checkbox" checked={form.needs_review} onChange={e=>setForm({...form,needs_review:e.target.checked})}/> Needs review</label>{editing!=='new'&&editing.evidence.length>0&&<div className="sources"><h3>Source emails</h3>{editing.evidence.map(s=><p key={s.event_id}>{s.source_url?<a href={s.source_url} target="_blank" rel="noreferrer">Open source email</a>:s.event_id}</p>)}</div>}{editing!=='new'&&entries.length>1&&<div className="sources"><h3>Merge duplicate</h3><p>Keep this entry and add another entry’s source emails to it. Save any edits above first.</p><select aria-label="Entry to merge" value={mergeSource} onChange={e=>setMergeSource(e.target.value)}><option value="">Choose an entry</option>{entries.filter(e=>e.id!==editing.id).map(e=><option key={e.id} value={e.id}>{e.merchant||'Unknown'} · {e.date||'No date'} · {e.currency||''} {e.amount||''} (#{e.id})</option>)}</select> <button type="button" className="edit" disabled={!mergeSource} onClick={mergeEntries}>Merge into this entry</button></div>}{error&&<p className="error" role="alert">{error}</p>}<div className="actions"><button type="button" className="edit" onClick={()=>setEditing(null)}>Cancel</button><button disabled={saving}>{saving?'Saving…':'Save entry'}</button></div></form></section></div>}
  </main>
}
createRoot(document.getElementById('root')!).render(<App/>)
