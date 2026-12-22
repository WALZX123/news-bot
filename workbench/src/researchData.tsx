import { useEffect, useState } from 'react';

export type Story = {id:number; revision:string; title:string; summary:string; source:string; url:string|null; published_at:string|null; created_at:string};
export type Entry = {article:Story; origin:string; source_type:string; claim:string; quote:string; verdict:string};
export type Topic = {id?:number; revision:number; title:string; keyword:string; stage:string; notes:string; items:Entry[]};
export type Usage = {daily:number; monthly:number; today:string; rows:{day:string; operation:string; calls:number; actual:number; reserved:number}[]};
export type Request = <T>(path:string, options?:RequestInit)=>Promise<T>;
export function matchesEvidence(item:Entry, term:string) {
  const {article,origin,source_type,claim,quote,verdict} = item;
  return [article.title,article.source,article.summary,origin,source_type,claim,quote,verdict]
    .some(value=>value?.toLowerCase().includes(term));
}

export function useResearchQuery<T>(request:Request, path:string, version:number) {
  const [attempt,retry] = useState(0);
  const key = JSON.stringify([path,version,attempt]);
  const [result,setResult] = useState<{key:string; data?:T; error?:string}>();
  useEffect(()=>{
    const controller = new AbortController();
    const {signal} = controller;
    request<T>(path,{signal}).then(data=>{
      if (!signal.aborted) setResult({key,data});
    }).catch((error:Error)=>{
      if (!signal.aborted) setResult({key,error:error.message || '请求失败'});
    });
    return ()=>controller.abort();
  },[request,path,key]);
  const current = result?.key===key ? result : undefined;
  return {data:current?.data, error:current?.error, loading:!current, retry:()=>retry(n=>n+1)};
}

export function QueryNotice({label,query}:{label:string;query:{error?:string;loading:boolean;retry:()=>void}}) {
  if (query.loading) return <p role="status">{label}加载中…</p>;
  if (!query.error) return null;
  return <div className="operation-alert" role="alert">{label}加载失败 · {query.error}
    <button type="button" className="button secondary" onClick={query.retry}>重试{label}</button>
  </div>;
}
