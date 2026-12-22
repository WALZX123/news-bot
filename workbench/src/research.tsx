import { workspaceFetch } from './workspace';
import { useEffect, useState } from 'react';

type Story = {id:number; revision:string; title:string; summary:string; source:string; url:string|null; published_at:string|null; created_at:string};
type Entry = {article:Story; origin:string; source_type:string; claim:string; quote:string; verdict:string};
type Topic = {id?:number; revision:number; title:string; keyword:string; stage:string; notes:string; items:Entry[]};
type Usage = {daily:number; monthly:number; today:string; rows:{day:string; operation:string; calls:number; actual:number; reserved:number}[]};
type Request = <T>(path:string, options?:RequestInit)=>Promise<T>;
function matchesEvidence(item:Entry, term:string) {
  const {article,origin,source_type,claim,quote,verdict} = item;
  return [article.title,article.source,article.summary,origin,source_type,claim,quote,verdict]
    .some(value=>value?.toLowerCase().includes(term));
}
const stages = ['待观察','候选选题','调查中','资料齐备','创作中','已完成','已归档'];
const blank = ():Topic => ({revision:0,title:'',keyword:'',stage:stages[0],notes:'',items:[]});
const stamp = (a:Story) => a.published_at || a.created_at;
const date = (a:Story) => new Date(stamp(a)).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false});
const safe = (text:string) => text.replace(/[\\`*_{}[\]()<>#+!|~&]/g,'\\$&').replace(/[\r\n]+/g,' ');
function download(topic:Topic, json:boolean) {
  const lines = ['# '+safe(topic.title),topic.stage+' · '+safe(topic.keyword),'## 研究笔记',
    ...topic.notes.split('\n').map(safe),'## 事件时间线（北京时间）','摘录来自标题或 RSS，核实状态由编辑填写。'];
  for (const {article:a,claim,quote,verdict,origin,source_type} of topic.items) {
    lines.push('### '+date(a)+' · '+safe(a.source),safe(a.title),a.url ? '<'+encodeURI(a.url)+'>' : '无可用链接',
      '材料类型 '+source_type+' · 原始出处 '+safe(origin||'未确认'),
      '事实（'+verdict+'） '+safe(claim||'待整理'),'> '+safe(quote||'尚未摘录'),'新闻编号 '+a.id+' · 版本 '+a.revision);
  }
  const content = json ? JSON.stringify({format:'news-research-v1',...topic},null,2) : lines.join('\n\n');
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([content],{type:json?'application/json':'text/markdown;charset=utf-8'}));
  link.download = 'news-research-'+(topic.id || 'draft')+'-'+Date.now()+(json?'.json':'.md');
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),1000);
}

function Budget({usage:u}:{usage:Usage}) {
  const sum = (today:boolean) => u.rows.filter(r=>!today || r.day===u.today).reduce((n,r)=>n+r.actual+r.reserved,0);
  return <details className="card"><summary>模型用量 · 今日 {sum(true).toLocaleString()} / {u.daily||'不限'}　 本月 {sum(false).toLocaleString()} / {u.monthly||'不限'} Token</summary>
    <p>北京时间。含未取得回执的保守预留量。额度可在高级 YAML 的 ai 下设置 daily_token_budget 和 monthly_token_budget。</p>
    {u.rows.map(r=><p key={r.day+r.operation}>{r.day}　{r.operation}　{r.calls} 次 · 回执 {r.actual} · 预留 {r.reserved}</p>)}</details>;
}

export function Research({request,selected,version}:{request:Request;selected:Story[];version:number}) {
  const [topics,setTopics] = useState<Topic[]>([]);
  const [topic,setTopic] = useState<Topic>(blank);
  const [events,setEvents] = useState<Story[][]>([]);
  const [query,setQuery] = useState('');
  const [reload,setReload] = useState(0);
  const [term,setTerm] = useState('');
  const [message,setMessage] = useState('');
  const [dirty,setDirty] = useState(false);
  const [busy,setBusy] = useState(false);
  const [usage,setUsage] = useState<Usage>();
  const [loading,setLoading] = useState(false);
  const [evidence,setEvidence] = useState('');
  const [history,setHistory] = useState('');
  const [filter,setFilter] = useState('');
  useEffect(()=>{
    const ctl = new AbortController();
    const options = {signal:ctl.signal};
    const fail = (e:Error)=>{if(!ctl.signal.aborted)setMessage(e.message)};
    request<Topic[]>('research',options).then(setTopics).catch(fail);
    request<Usage>('research/usage',options).then(setUsage).catch(fail);
    return ()=>ctl.abort();
  },[version,request]);
  useEffect(()=>{
    const ctl = new AbortController();
    setLoading(true); setEvents([]);
    request<Story[][]>('research/events?q='+encodeURIComponent(term),{signal:ctl.signal})
      .then(setEvents).catch(e=>{if(!ctl.signal.aborted)setMessage(e.message)})
      .finally(()=>{if(!ctl.signal.aborted)setLoading(false)});
    return ()=>ctl.abort();
  },[term,version,request,reload]);
  useEffect(()=>{
    const warn = (e:BeforeUnloadEvent)=>{e.preventDefault();e.returnValue=true};
    if(dirty) window.addEventListener('beforeunload',warn);
    return ()=>window.removeEventListener('beforeunload',warn);
  },[dirty]);
  function change(patch:Partial<Topic>) {setDirty(true);setMessage('');setTopic({...topic,...patch})}
  function choose(next:Topic) {
    if(dirty && !confirm('放弃尚未保存的修改？')) return;
    setEvidence('');
    setTopic(next);setDirty(false);setMessage('');setQuery(next.keyword);setTerm(next.keyword);setReload(x=>x+1);
  }
  function add(rows:Story[]) {
    const fresh = rows.filter(r=>!topic.items.some(i=>i.article.id===r.id));
    if(!fresh.length) return setMessage('所选新闻已在时间线中');
    if(topic.items.length+fresh.length>30) return setMessage('单个选题最多收录 30 篇，请分组选取。');
    const items = topic.items.concat(fresh.map(article=>({article,claim:'',quote:'',verdict:'待核实',origin:'',source_type:'未知'})));
    items.sort((a,b)=>Date.parse(stamp(a.article))-Date.parse(stamp(b.article)));
    change({items,title:topic.title||fresh[0].title.slice(0,160)});
  }
  function update(entry:Entry,patch:Partial<Entry>) {
    change({items:topic.items.map(i=>i===entry?{...i,...patch}:i)});
  }
  async function exportSaved(kind:'docx'|'csv') {
    if(!topic.id || dirty) return;
    setBusy(true);
    try {
      const response = await workspaceFetch('/api/research/'+topic.id+'/export/'+kind+'?version='+topic.revision);
      if(!response.ok) throw new Error(response.status===409?'版本有变化，请刷新后重新选择。':'导出失败，请稍后重试。');
      const link = document.createElement('a');
      link.href = URL.createObjectURL(await response.blob());
      link.download = 'research-'+topic.id+'-v'+topic.revision+'.'+kind;
      link.click();
      setTimeout(()=>URL.revokeObjectURL(link.href),10000);
      setMessage('已生成第 '+topic.revision+' 版 '+kind.toUpperCase());
    } catch(e) {setMessage((e as Error).message)} finally {setBusy(false)}
  }
  async function save() {
    setBusy(true);setMessage('');
    try {
      const items = topic.items.map(({article,claim,quote,verdict,origin,source_type})=>({news_id:article.id,revision:article.revision,claim,quote,verdict,origin,source_type}));
      const data = await request<Topic>('research',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({...topic,items})});
      setTopic(data);setTopics(old=>[data,...old.filter(t=>t.id!==data.id)]);setDirty(false);setMessage('已保存到本机');
    } catch(e) {setMessage((e as Error).message)} finally {setBusy(false)}
  }
  const needle = history.trim().toLowerCase();
  const evidenceTerm = evidence.trim().toLowerCase();
  const visible = evidenceTerm ? topic.items.filter(item=>matchesEvidence(item,evidenceTerm)) : topic.items;
  const found = topics.filter(t=>(!filter||t.stage===filter) && (!needle ||
    [t.title,t.keyword,t.notes].some(value=>value.toLowerCase().includes(needle)) ||
    t.items.some(item=>matchesEvidence(item,needle))));
  return <div className="research">
    <header className="page-title"><div><h1>事件与选题</h1><p>追踪报道、核对引文，整理可交接的研究资料。</p></div>
      <button className="button secondary" disabled={busy} onClick={()=>choose(blank())}>新建选题</button></header>
    {usage && <Budget usage={usage}/>}
    <div className="research-grid">
      <aside>
        <section className="card"><h3>我的选题 · {topics.length}</h3>
          <input placeholder="搜选题、笔记、报道、出处或引文" aria-label="查找历史选题" value={history} onChange={e=>setHistory(e.target.value)}/>
          <select aria-label="筛选阶段" value={filter} onChange={e=>setFilter(e.target.value)}><option value="">全部阶段</option>{stages.map(s=><option key={s}>{s}</option>)}</select>
          {topics.length>0 && !found.length && <p role="status">没有匹配的选题，请调整关键词或进度。</p>}
          {found.map(t=><button disabled={busy} className="topic-link" key={t.id} onClick={()=>choose(t)}>{t.title}<small>{t.stage} · {t.items.length} 篇</small></button>)}
        </section>
        <section className="card"><h3>事件中心</h3>
          <form onSubmit={e=>{e.preventDefault();setTerm(query.trim());setReload(x=>x+1)}}><input aria-label="检索事件" maxLength={80} placeholder="搜索标题或 RSS 摘录" value={query} onChange={e=>setQuery(e.target.value)}/><button className="button secondary">检索</button></form>
          <p>最近入库的 100 篇匹配稿件，按 48 小时内的链接和标题线索分组。媒体数不代表独立信源数。</p>
          {loading?'检索中…':!events.length?'没有匹配报道':events.map(group=><details key={group[0].id}>
            <summary>{group[0].title}<small>{new Set(group.map(r=>r.source)).size} 家媒体 · {group.length} 篇 · {date(group[0])}{topic.id && term && topic.keyword===term && group.some(a=>!topic.items.some(i=>i.article.id===a.id))?' · 未收录':''}</small></summary>
            {group.map(r=><button className="topic-link" key={r.id} disabled={busy} onClick={()=>add([r])}>＋ {r.source} · {r.title}</button>)}
            {group.length>1 && <button className="button secondary" disabled={busy} onClick={()=>add(group)}>整组加入</button>}
          </details>)}
        </section>
      </aside>
      <fieldset className="card" disabled={busy}>
        <div className="research-bar"><button className="button primary" disabled={!topic.title.trim()} onClick={save}>保存选题</button>
          <button className="button secondary" onClick={()=>download(topic,false)}>导出 Markdown</button>
          <button className="button secondary" onClick={()=>download(topic,true)}>导出 JSON</button>
          {(['docx','csv'] as const).map(kind=><button key={kind} className="button secondary" data-export={kind}
            disabled={!topic.id || dirty} onClick={()=>exportSaved(kind)}>导出 {kind.toUpperCase()}</button>)}
          {(!topic.id || dirty) && <small>保存后可下载 DOCX 和 CSV</small>}
          <span role="status">{message||(dirty?'未保存':'')}</span></div>
        <label>选题名称<input maxLength={160} value={topic.title} onChange={e=>change({title:e.target.value})}/></label>
        <label>进度<select value={topic.stage} onChange={e=>change({stage:e.target.value})}>{stages.map(s=><option key={s}>{s}</option>)}</select></label>
        <label>追踪关键词<input maxLength={80} placeholder="打开选题时自动检索" value={topic.keyword} onChange={e=>change({keyword:e.target.value})}/></label>
        <label>研究笔记<textarea rows={5} maxLength={8000} value={topic.notes} onChange={e=>change({notes:e.target.value})} placeholder="核心问题、信息分歧、待核实事项…"/></label>
        <h3>报道时间线 · {topic.items.length} / 30</h3>
        <button className="button secondary" disabled={!selected.length} onClick={()=>add(selected)}>加入新闻库已选稿件（{selected.length}）</button>
        <p>按发布时间排列，缺失时使用入库时间。已保存的摘录保留首次收录版本。保存时核对引文是否逐字出现，事实判断由编辑负责。</p>
        {topic.items.length>0 && <p>已标注 {new Set(topic.items.map(i=>i.origin.trim()).filter(Boolean)).size} 个不同出处 · {topic.items.filter(i=>!i.origin.trim()).length} 篇待溯源 · {topic.items.filter(i=>i.verdict==='存在争议').length} 条有争议</p>}
        {(topic.items.length>0 || evidence) && <>
          <label>筛选选题证据<input aria-label="筛选选题证据" type="search" maxLength={120} value={evidence}
            placeholder="标题、摘要、来源、事实、引文或核实状态"
            onChange={e=>setEvidence(e.target.value)}/></label>
          {evidenceTerm && <div role="status">匹配 {visible.length} / {topic.items.length} 篇，保存和导出仍包含全部材料。
            <button type="button" className="button secondary" onClick={()=>setEvidence('')}>显示全部</button></div>}
        </>}
        {visible.map(i=><article key={i.article.id}>
          <small>{date(i.article)} · {i.article.source}</small>
          <h3>{i.article.url?<a href={i.article.url} target="_blank" rel="noreferrer">{i.article.title}</a>:i.article.title}</h3>
          <p>{i.article.summary}</p>
          <small>新闻 #{i.article.id} · 版本 {i.article.revision}</small>
          <select aria-label="材料类型" value={i.source_type} onChange={e=>update(i,{source_type:e.target.value})}>{['未知','原始文件','原创报道','转载','评论'].map(s=><option key={s}>{s}</option>)}</select>
          <input placeholder="原始出处（机构、文号或原始链接）" aria-label="原始出处" maxLength={240} value={i.origin} onChange={e=>update(i,{origin:e.target.value})}/>
          <input placeholder="待验证的事实" aria-label="事实" maxLength={500} value={i.claim} onChange={e=>update(i,{claim:e.target.value})}/>
          <textarea placeholder="从标题或 RSS 摘录复制原句" aria-label="证据" maxLength={500} value={i.quote} onChange={e=>update(i,{quote:e.target.value})}/>
          <select aria-label="核实状态" value={i.verdict} onChange={e=>update(i,{verdict:e.target.value})}>{['待核实','原文支持','存在争议','已更正'].map(s=><option key={s}>{s}</option>)}</select>
          <button className="button secondary" onClick={()=>change({items:topic.items.filter(x=>x!==i)})}>移出选题</button>
        </article>)}
      </fieldset>
    </div>
  </div>;
}
