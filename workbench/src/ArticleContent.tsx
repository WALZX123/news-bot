import { useEffect, useState } from 'react';
import { api } from './workspace';

type Body = {kind:'content'|'summary'; text:string; truncated:boolean};

export function ArticleContent({id, summary}:{id:number; summary:string}) {
  const [body,setBody] = useState<Body|null>();
  const [error,setError] = useState('');
  const path = 'news/'+id+'/content';
  useEffect(()=>{
    const controller = new AbortController();
    api<Body|null>(path,{signal:controller.signal}).then(data=>{
      if(!controller.signal.aborted) setBody(data);
    }).catch(e=>{ if(!controller.signal.aborted) setError(e.message); });
    const clear = () => { controller.abort(); setBody(null); setError(''); };
    window.addEventListener(path, clear);
    return () => { controller.abort(); window.removeEventListener(path, clear); };
  },[path]);
  async function expire() {
    if(!window.confirm('确认原文链接已失效？将清除此条本地长文本并阻止再次补入，保留新闻和摘录。')) return;
    try {
      await api(path,{method:'DELETE',headers:{'Content-Type':'application/json'},body:'{}'});
      window.dispatchEvent(new Event(path));
    } catch(e) { setError((e as Error).message); }
  }
  return <section className="article-content">
    <small>{body ? (body.kind==='content'?'RSS 正文':'RSS 长摘录')+
      (body.truncated?' · 已截断':' · 完整性未核实') :
      summary ? '订阅源摘录'+(Array.from(summary).length===500?' · 可能截断':'') : '暂无摘录'}</small>
    <p className="article-summary">{body?.text || summary || '来源未提供摘录，请查看原文。'}</p>
    {body && <button className="button quiet" onClick={expire}>链接已失效，清除本地正文</button>}
    {error && <p role="alert">{error}</p>}
  </section>;
}
