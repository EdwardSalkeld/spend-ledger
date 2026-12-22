import React, { useEffect, useMemo, useState } from 'react'
import { createRoot } from 'react-dom/client'
import './style.css'

type Evidence = { event_id: string, source_url: string | null }
type Meta = 'id' | 'version' | 'voided_at' | 'evidence'
type Entry = { id: number, merchant: string | null, description: string | null, amount: string | null, currency: string | null, date: string | null, category: string | null, card: string | null, source_url: string | null, needs_review: boolean, version: number, voided_at: string | null, evidence: Evidence[] }
const empty: Omit<Entry, Meta> = { merchant:'', description:'', amount:'', currency:'GBP', date:'', category:'', card:'', source_url:'', needs_review:false }
const fields = ['merchant','description','amount','currency','date','category','card','source_url','needs_review'] as const
type Form = Omit<Entry, Meta>
async function failure(action: string, response: Response) {
  const detail = await response.json().then(b=>b.detail,()=>null)
  if (response.status===409) return `Could not ${action}: ${detail||'the entry changed'}. Reload and try again.`
  return `Could not ${action} (${response.status})${detail?`: ${JSON.stringify(detail)}`:''}`
}
function displayAmount(amount: string) { const [whole,fraction=''] = amount.split('.'); return `${whole}.${fraction.replace(/0+$/,'').padEnd(2,'0')}` }
function totals(entries: Entry[]) {
  const amounts = new Map<string,bigint>()
  for (const e of entries) {
    if (!e.amount || !e.currency) continue
    const [whole, fractional=''] = e.amount.split('.')
    const value = BigInt(whole)*10000n + BigInt(fractional.padEnd(4,'0').slice(0,4))
    amounts.set(e.currency, (amounts.get(e.currency)||0n)+value)
  }
  return [...amounts].map(([currency, value])=>{const sign=value<0n?'-':'';const positive=value<0n?-value:value;return `${currency} ${sign}${positive/10000n}.${String(positive%10000n).padStart(4,'0').replace(/00$/, '')}`}).join(' · ')
}

function App() {
  const [allEntries,setEntries] = useState<Entry[]>([]), [view,setView] = useState<'payments'|'review'|'voided'>('payments')
  const entries = useMemo(()=>allEntries.filter(e=>!e.voided_at),[allEntries]), voided = useMemo(()=>allEntries.filter(e=>e.voided_at),[allEntries])
  const [query,setQuery] = useState(''), [month,setMonth] = useState(''), [category,setCategory] = useState('')
  const [editing,setEditing] = useState<Entry | 'new' | null>(null), [form,setForm] = useState<Form>(empty), [error,setError] = useState(''), [saving,setSaving] = useState(false)
  const [mergeSource,setMergeSource] = useState('')
  async function refresh() { const r=await fetch('/api/entries?include_voided=true'); if(!r.ok) throw new Error(`Could not load entries (${r.status})`); setEntries(await r.json()) }
  useEffect(()=>{
    refresh().catch(e=>setError(e.message))
    const linked = new URLSearchParams(window.location.search).get('entry')
    // The API follows merged entries, so an old link still opens the right one.
    if (linked && /^\d+$/.test(linked)) fetch(`/api/entries/${linked}`).then(async r=>{ if(!r.ok) throw new Error(`Could not open entry ${linked} (${r.status})`); open(await r.json()) }).catch(e=>setError(e.message))
  },[])
  const categories = [...new Set(entries.map(e=>e.category).filter((c): c is string=>!!c))].sort()
  const filtered = useMemo(()=>(view==='voided'?voided:entries).filter(e=>{
    return (view==='review'?e.needs_review:true) && (!month || (e.date || '').startsWith(month)) && (!category || e.category===category) && (!query || `${e.merchant||''} ${e.description||''}`.toLowerCase().includes(query.toLowerCase()))
  }),[entries,voided,view,month,category,query])
  function showInAddress(id: number | null) { window.history.replaceState(null,'',id===null?window.location.pathname:`?entry=${id}`) }
  function close() { setEditing(null); showInAddress(null) }
  function open(entry: Entry | 'new') { setError(''); showInAddress(entry==='new'?null:entry.id); setMergeSource(''); setEditing(entry); setForm(entry==='new'?{...empty}:Object.fromEntries(fields.map(k=>[k,entry[k]])) as Form) }
  async function mergeEntries() {
    if (!mergeSource || !editing || editing==='new' || !window.confirm('Merge this entry into the one you are editing? The source entry will be removed, and its email evidence kept.')) return
    try {
      const response=await fetch(`/api/entries/${editing.id}/merge`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({source_id:Number(mergeSource),expected_version:editing.version,expected_source_version:entries.find(e=>e.id===Number(mergeSource))?.version})})
      if(!response.ok) throw new Error(await failure('merge',response))
      const updated=await response.json(); await refresh(); open(updated)
    } catch(e) { setError(e instanceof Error?e.message:'Could not merge') }
  }
  async function setVoided(entry: Entry) {
    const action = entry.voided_at ? 'restore' : 'void'
    if (action==='void' && !window.confirm('Void this entry? It will leave your totals. You can restore it from the Voided view.')) return
    try {
      const response=await fetch(`/api/entries/${entry.id}/${action}`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({expected_version:entry.version})})
      if(!response.ok) throw new Error(await failure(action,response))
      close(); await refresh()
    } catch(e) { setError(e instanceof Error?e.message:`Could not ${action}`) }
  }
  async function save(e: React.FormEvent) {
    e.preventDefault(); setSaving(true); setError('')
    try {
      const normalise=(value: unknown)=> value === '' ? null : value
      const changed = Object.fromEntries(fields.filter(k=>editing==='new' || normalise(form[k])!==normalise((editing as Entry)[k])).map(k=>[k,normalise(form[k])]))
      const body = editing==='new' ? changed : {...changed,expected_version:(editing as Entry).version}
      const r=await fetch(editing==='new'?'/api/entries':`/api/entries/${(editing as Entry).id}`,{method:editing==='new'?'POST':'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
      if(!r.ok) throw new Error(await failure('save',r))
      close(); await refresh()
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
    <nav aria-label="Ledger views">{(['payments','review','voided'] as const).map(v=><button key={v} className={view===v?'active':''} onClick={()=>setView(v)}>{v==='review'?`Needs review (${entries.filter(e=>e.needs_review).length})`:v==='voided'?`Voided (${voided.length})`:'Payments'}</button>)}</nav>
    <section className="filters"><input aria-label="Search merchant or description" placeholder="Search merchant or description" value={query} onChange={e=>setQuery(e.target.value)}/><input aria-label="Filter month" type="month" value={month} onChange={e=>setMonth(e.target.value)}/><select aria-label="Filter category" value={category} onChange={e=>setCategory(e.target.value)}><option value="">All categories</option>{categories.map(c=><option key={c}>{c}</option>)}</select></section>
    {error && <p className="error" role="alert">{error}</p>}
    <section className="panel"><div className="panelhead"><div><h2>{view==='review'?'Needs review':view==='voided'?'Voided':'Payments'}</h2><small>{totals(filtered) ? `Total: ${totals(filtered)}` : 'No amounts to total'}</small></div><span>{filtered.length} {filtered.length===1?'entry':'entries'}</span></div><div className="tablewrap"><table><thead><tr><th>Date</th><th>Merchant / description</th><th>Category</th><th>Card</th><th className="amount">Amount</th><th></th></tr></thead><tbody>{filtered.map(e=><tr key={e.id}><td>{e.date||'—'}</td><td><strong>{e.merchant||'Unknown merchant'}</strong><small>{e.description||'No description'}</small></td><td>{e.category||'Uncategorised'}</td><td>{e.card||'—'}</td><td className="amount">{e.amount!==null&&e.currency?`${e.currency} ${displayAmount(e.amount)}`:'—'}</td><td><button className="edit" onClick={()=>open(e)}>Edit</button>{e.needs_review && !e.voided_at && <button className="edit" onClick={()=>markReviewed(e)}>Reviewed</button>}</td></tr>)}</tbody></table>{!filtered.length&&<p className="empty">Nothing here yet.</p>}</div></section>
    {editing!==null&&<div className="overlay"><section className="dialog" role="dialog" aria-modal="true" aria-labelledby="edit-title"><div className="panelhead"><h2 id="edit-title">{editing==='new'?'Add entry':'Edit entry'}</h2><button className="edit" onClick={close}>Close</button></div><form onSubmit={save}><div className="formgrid">{text('merchant','Merchant')}{text('description','Description')}{text('amount','Amount','number')}{text('currency','Currency')}{text('date','Date','date')}{text('category','Category')}{text('card','Card (label or last four)')}{text('source_url','Source email link','url')}</div><label className="check"><input type="checkbox" checked={form.needs_review} onChange={e=>setForm({...form,needs_review:e.target.checked})}/> Needs review</label>{editing!=='new'&&editing.evidence.length>0&&<div className="sources"><h3>Source emails</h3>{editing.evidence.map(s=><p key={s.event_id}>{s.source_url?<a href={s.source_url} target="_blank" rel="noreferrer">Open source email</a>:s.event_id}</p>)}</div>}{editing!=='new'&&!editing.voided_at&&entries.length>1&&<div className="sources"><h3>Merge duplicate</h3><p>Keep this entry and add another entry’s source emails to it. Save any edits above first.</p><select aria-label="Entry to merge" value={mergeSource} onChange={e=>setMergeSource(e.target.value)}><option value="">Choose an entry</option>{entries.filter(e=>e.id!==editing.id).map(e=><option key={e.id} value={e.id}>{e.merchant||'Unknown'} · {e.date||'No date'} · {e.currency||''} {e.amount||''} (#{e.id})</option>)}</select> <button type="button" className="edit" disabled={!mergeSource} onClick={mergeEntries}>Merge into this entry</button></div>}{error&&<p className="error" role="alert">{error}</p>}<div className="actions">{editing!=='new'&&<button type="button" className="edit" onClick={()=>setVoided(editing)}>{editing.voided_at?'Restore entry':'Void entry'}</button>}<button type="button" className="edit" onClick={close}>Cancel</button><button disabled={saving||(editing!=='new'&&!!editing.voided_at)}>{saving?'Saving…':'Save entry'}</button></div></form></section></div>}
  </main>
}
createRoot(document.getElementById('root')!).render(<App/>)
