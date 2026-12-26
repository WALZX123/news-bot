import { useEffect, useState } from 'react';
import { api } from './workspace';

type Body = {kind:'content'|'summary'; text:string; truncated:boolean; saved:string; version:string};

function LocalText({body}:{body:Body}) {
  const [query,setQuery] = useState('');
  const needle = query.trim().toLowerCase();
  const paragraphs = body.text.split(/\r?\n/).filter(line=>line.trim());
  const matches = paragraphs.map((line,index)=>({line,index}))
    .filter(({line})=>line.toLowerCase().includes(needle));
  return <>
    <details>
      <summary>本地版本 {body.version?.slice(0,12)} · {new Date(body.saved).toLocaleString()}</summary>
      <code style={{overflowWrap:'anywhere'}}>{body.version}</code>
    </details>
    <input type="search" aria-label="查找正文段落" placeholder="查找正文段落"
      maxLength={150} value={query} onChange={event=>setQuery(event.target.value)} />
    {needle ? <>
      <button className="button quiet" onClick={()=>setQuery('')}>清空查找</button>
      <small role="status">匹配 {matches.length} / {paragraphs.length} 段</small>
      {matches.map(({line,index})=><p key={index} className="article-summary">
        <small>第 {index+1} 段 </small>{line}
      </p>)}
    </> : <p className="article-summary">{body.text}</p>}
  </>;
}

export function ArticleContent({id, summary}:{id:number; summary:string}) {
  const [body,setBody] = useState<Body|null>();
  const [error,setError] = useState('');
  const [refresh,setRefresh] = useState(0);
  const path = 'news/'+id+'/content';
  useEffect(()=>{
    const controller = new AbortController();
    api<Body|null>(path,{signal:controller.signal}).then(data=>{
      if(!controller.signal.aborted) setBody(data);
    }).catch(e=>{ if(!controller.signal.aborted) setError(e.message); });
    const clear = () => { controller.abort(); setBody(null); setError(''); };
    window.addEventListener(path, clear);
    return () => { controller.abort(); window.removeEventListener(path, clear); };
  },[path,refresh]);
  async function expire() {
    if(!body?.version || !window.confirm('确认原文链接已失效？将清除此条本地长文本并阻止再次补入，保留新闻和摘录。')) return;
    try {
      await api(path,{method:'DELETE',headers:{'Content-Type':'application/json'},body:JSON.stringify({version:body.version})});
      window.dispatchEvent(new Event(path));
    } catch(e) { setError((e as Error).message); }
  }
  return <section className="article-content">
    <small>{body ? (body.kind==='content'?'RSS 正文':'RSS 长摘录')+
      (body.truncated?' · 已截断':' · 完整性未核实') :
      summary ? '订阅源摘录'+(Array.from(summary).length===500?' · 可能截断':'') : '暂无摘录'}</small>
    {body ? <LocalText key={body.version} body={body}/> : <p className="article-summary">{summary || '来源未提供摘录，请查看原文。'}</p>}
    {body?.version && <button className="button quiet" onClick={expire}>链接已失效，清除本地正文</button>}
    {error && <p role="alert">{error} <button className="button quiet" onClick={()=>{
      setError(''); setBody(undefined); setRefresh(value=>value+1);
    }}>重新读取</button></p>}
  </section>;
}
