import { useEffect, useState } from 'react';
import { QueryNotice, useResearchQuery } from './researchData';
import type { Request, Topic } from './researchData';

type Page = {topics:Topic[]; next:string|null; invalid:number[]; skipped:number};
type Props = {
  request:Request; version:number; saved:number; busy:boolean;
  choose:(topic:Topic)=>void; stages:string[];
};

export function TopicHistory({request,version,saved,busy,choose,stages}:Props) {
  const [text,setText] = useState('');
  const [keyword,setKeyword] = useState('');
  const [stage,setStage] = useState('');
  const [pages,setPages] = useState<string[]>(['']);
  useEffect(()=>{
    const timer = setTimeout(()=>setKeyword(text.trim()),250);
    return ()=>clearTimeout(timer);
  },[text]);
  useEffect(()=>setPages(['']),[saved,version]);
  const params = new URLSearchParams({limit:'20',q:keyword,stage,cursor:pages[pages.length-1]});
  const query = useResearchQuery<Page>(request,'research?'+params,version+saved);
  const pending = text.trim()!==keyword;
  const page = pending ? undefined : query.data;
  return <section className="card">
    <h3>我的选题 · 第 {pages.length} 页</h3>
    <input placeholder="搜选题、笔记、报道、出处或引文" aria-label="查找历史选题"
      maxLength={120} value={text} onChange={e=>{setText(e.target.value);setPages([''])}}/>
    <select aria-label="筛选阶段" value={stage} onChange={e=>{setStage(e.target.value);setPages([''])}}>
      <option value="">全部阶段</option>{stages.map(s=><option key={s}>{s}</option>)}
    </select>
    {pending ? <p role="status">检索中…</p> : <QueryNotice label="历史选题" query={query}/>}
    {page && page.skipped>0 && <p role="alert">本次扫描跳过 {page.skipped} 条损坏快照，原数据已保留。
      research.snapshot_invalid #{page.invalid.join('、#')}{page.skipped>10?' 等':''}</p>}
    {page && !page.topics.length && <p role="status">本页没有匹配的选题。</p>}
    {page?.topics.map(t=><button disabled={busy} className="topic-link" key={t.id} onClick={()=>choose(t)}>
      {t.title}<small>{t.stage} · {t.items.length} 篇</small>
    </button>)}
    {pages.length>1 && <button className="button secondary" onClick={()=>setPages(pages.slice(0,-1))}>上一页</button>}
    {page?.next && <button className="button secondary" onClick={()=>setPages([...pages,page.next!])}>下一页</button>}
  </section>;
}
