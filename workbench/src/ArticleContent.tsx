import { useEffect, useState } from 'react';
import { ParagraphReference, useParagraphReference } from './ParagraphReference';
import { api, articleReferenceKey } from './workspace';

type Body = {kind:'content'|'summary'; text:string; truncated:boolean; saved:string; version:string};

function LocalText({body,paragraphs,state}:{body:Body; paragraphs:string[]; state:ReturnType<typeof useParagraphReference>}) {
  const [query,setQuery] = useState('');
  const needle = query.trim().toLowerCase();
  const [choosing,setChoosing] = useState(false);
  const matches = paragraphs.map((line,index)=>({line,index}))
    .filter(({line})=>line.toLowerCase().includes(needle));
  return <>
    <details>
      <summary>本地版本 {body.version?.slice(0,12)} · {new Date(body.saved).toLocaleString()}</summary>
      <code style={{overflowWrap:'anywhere'}}>{body.version}</code>
    </details>
    <input type="search" aria-label="查找正文段落" placeholder="查找正文段落"
      maxLength={150} value={query} onChange={event=>setQuery(event.target.value)} />
    {body.version && <button type="button" className="button quiet" onClick={()=>setChoosing(!choosing)}>
      {choosing?'退出段落选择':'选择引用段落'}
    </button>}
    {choosing && <small>每条新闻保留一个本机引用，重新选择会替换原引用。不会随选题导出。</small>}
    {needle || choosing ? <>
      {needle && <button type="button" className="button quiet" onClick={()=>setQuery('')}>清空查找</button>}
      <small role="status">匹配 {matches.length} / {paragraphs.length} 段</small>
      {matches.map(({line,index})=><p key={index} className="article-summary">
        <small>第 {index+1} 段 </small>{line}
        {choosing && <button type="button" className="button quiet" onClick={()=>{
          state.save({version:body.version,number:index+1}); setChoosing(false); setQuery('');
        }}>引用第 {index+1} 段</button>}
      </p>)}
    </> : <p className="article-summary">{body.text}</p>}
  </>;
}

export function ArticleContent({id, summary, expected}:{id:number; summary:string; expected?:string}) {
  const [body,setBody] = useState<Body|null>();
  const [error,setError] = useState('');
  const [refresh,setRefresh] = useState(0);
  const state = useParagraphReference(id);
  const paragraphs = body?.text.split(/\r?\n/).filter(line=>line.trim()) ?? [];
  const path = 'news/'+id+'/content';
  useEffect(()=>{
    const controller = new AbortController();
    api<Body|null>(expected ? path+"?expected="+expected : path,{signal:controller.signal}).then(data=>{
      if(!controller.signal.aborted) setBody(data);
    }).catch(e=>{ if(!controller.signal.aborted) setError(e.message); });
    const clear = () => { controller.abort(); setBody(null); setError(''); };
    const channel = typeof BroadcastChannel === 'function'
      ? new BroadcastChannel(articleReferenceKey(id)+':expired') : null;
    if (channel) channel.onmessage = clear;
    window.addEventListener(path, clear);
    return () => {
      controller.abort();
      channel?.close();
      window.removeEventListener(path, clear);
    };
  },[id,path,refresh,expected]);
  async function expire() {
    if(!body?.version || !window.confirm('确认原文链接已失效？将清除此条本地长文本并阻止再次补入，保留新闻和摘录。')) return;
    try {
      await api(path,{method:'DELETE',headers:{'Content-Type':'application/json'},body:JSON.stringify({version:body.version})});
      window.dispatchEvent(new Event(path));
      if (typeof BroadcastChannel === 'function') {
        const channel = new BroadcastChannel(articleReferenceKey(id)+':expired');
        channel.postMessage('expired');
        channel.close();
      }
    } catch(e) { setError((e as Error).message); }
  }
  return <section className="article-content">
    <small>{body ? (body.kind==='content'?'RSS 正文':'RSS 长摘录')+
      (body.truncated?' · 已截断':' · 完整性未核实') :
      summary ? '订阅源摘录'+(Array.from(summary).length===500?' · 可能截断':'') : expected ? (body===null?'暂无本地正文':'') : '暂无摘录'}</small>
    {body !== undefined && <ParagraphReference state={state} version={body?.version} lines={paragraphs}/>}
    {expected && !body ? null : body ? <LocalText key={body.version} body={body} paragraphs={paragraphs} state={state}/> : <p className="article-summary">{summary || '来源未提供摘录，请查看原文。'}</p>}
    {!expected && body?.version && <button className="button quiet" onClick={expire}>链接已失效，清除本地正文</button>}
    {error && <p role="alert">{error} <button className="button quiet" onClick={()=>{
      setError(''); setBody(undefined); setRefresh(value=>value+1);
    }}>重新读取</button></p>}
  </section>;
}
