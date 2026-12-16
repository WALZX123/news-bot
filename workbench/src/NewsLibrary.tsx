import { useEffect, useState } from 'react';
import { ChevronDown, ChevronLeft, ChevronRight, ListFilter, Newspaper, Plus, Rss, Search, Send } from 'lucide-react';
import { api } from './workspace';
import { ArticleContent } from './ArticleContent';
import { type Article, useData, PageTitle, Failure, Empty, fmt, digits, external, statusFor, canEditNews } from './libraryShared';

type NewsPage = { items: Article[]; total: number; page: number; size: number };

export function NewsLibrary({ research, query, setQuery, source, setSource, selected, toggle, open, create, addNews, publish, version, retry }: {
  research: () => void; query: string; setQuery: (value: string) => void; source: string; setSource: (value: string) => void;
  selected: Map<number, Article>; toggle: (row: Article) => void;
  open: (row: Article) => void; create: () => void; addNews: () => void; publish: () => void; version: number; retry: () => void;
}) {
  const [large,setLarge] = useState(()=>{
    try { return localStorage.getItem('reader-large')==='1'; } catch { return false; }
  });
  const [unread,setUnread] = useState(false);
  const [favorites,setFavorites] = useState(false);
  const [active,setActive] = useState<number>();
  const [changes,setChanges] = useState(0);
  const [saving,setSaving] = useState(false);
  const [error,setError] = useState('');
  const cleanQuery = query.trim();
  const [{ query: effectiveQuery, page }, setSearchPage] = useState({ query: cleanQuery, page: 1 });
  const [state, setState] = useState('all');
  useEffect(() => {
    const timer = setTimeout(() => {
      setSearchPage(current => current.query === cleanQuery ? current : { query: cleanQuery, page: 1 });
    }, 260);
    return () => clearTimeout(timer);
  }, [cleanQuery]);
  const setPage = (page: number) => setSearchPage({ query: effectiveQuery, page });
  const search = new URLSearchParams({ q: effectiveQuery, state, source, favorites:String(favorites), unread:String(unread), page: String(page) });
  const { value, setValue, busy: loading, problem } = useData<NewsPage>('news?' + search, version + changes);
  const busy = loading || effectiveQuery !== cleanQuery;
  const sources = useData<{name: string}[]>('sources?include_counts=false', version);
  const rows = effectiveQuery === cleanQuery ? value?.items || [] : [];
  const index = rows.findIndex(row=>row.id===active);
  const current = rows[index];
  async function mark(ids:number[],field:'favorite'|'seen',next:boolean) {
    setSaving(true);
    setError('');
    try {
      await api('reading',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({ids,field,value:next})});
      if((favorites && field==='favorite' && !next) || (unread && field==='seen')) setChanges(n=>n+1);
      else setValue(old=>old && {...old, items:old.items.map(r=>ids.includes(r.id)?{...r,[field]:next}:r)});
    } catch(e) { setError((e as Error).message); }
    finally { setSaving(false); }
  }
  function read(row:Article) {
    setActive(row.id);
    if(!unread && !row.seen) void mark([row.id],'seen',true);
  }
  useEffect(()=>{
    if(!busy && !problem && page>1 && value && !rows.length) setPage(Math.max(1,Math.ceil(value.total/value.size)));
  },[busy,problem,page,value]);
  const totalPages = Math.max(1, Math.ceil((value?.total || 0) / (value?.size || 12)));
  return <>
    <PageTitle title="新闻库" detail="筛选新闻、查看原文，把选中的稿件整理成简报。"
      actions={<div className="editorial-actions"><button className="button secondary" onClick={addNews}><Plus size={16} />录入新闻</button>
        <button className="button secondary" onClick={create}>建草稿</button>
        <button className="button primary" onClick={publish}><Send size={16} />到发布台{selected.size > 0 && ' · ' + selected.size}</button></div>} />
    {problem && <Failure message={problem} retry={retry} />}
    <section className="card listing">
      <div className="filters">
        <label className="filter-search"><Search size={17} /><input aria-label="筛选新闻" placeholder="搜索标题或摘要" maxLength={150} value={query} onChange={e => setQuery(e.target.value)} /></label>
        <label className="select-control"><ListFilter size={16} /><select aria-label="新闻状态" value={state} onChange={e => { setState(e.target.value); setPage(1); }}><option value="all">全部状态</option><option value="fresh_pending">新鲜待处理</option><option value="expired">已过期</option>{['pending','batched','sent','skipped'].map(s => <option key={s} value={s}>{statusFor(s)[0]}</option>)}<option value="archived">回收站</option></select><ChevronDown size={14} /></label>
        <label className="select-control"><Rss size={15} /><select aria-label="新闻来源" value={source} onChange={e => { setSource(e.target.value); setPage(1); }}><option value="">全部来源</option>
          {source && !sources.value?.some(item => item.name === source) && <option>{source}</option>}
          {sources.value?.map(s => <option key={s.name}>{s.name}</option>)}</select><ChevronDown size={14} /></label>
        <span className="filter-total">{busy ? '读取中…' : '共 ' + digits(value?.total) + ' 条'}</span>
      </div>
      <div className="reader-tools">
        <button className="button secondary" aria-pressed={favorites} onClick={()=>{setFavorites(!favorites);setPage(1)}}>{favorites?'★ 仅看收藏':'☆ 仅看收藏'}</button>
        <button className="button secondary" aria-pressed={unread} data-filter="unread" disabled={saving}
          onClick={()=>{setUnread(!unread);setPage(1)}}>仅看未读</button>
        <button className="button secondary" disabled={saving||busy||!!problem||!rows.some(r=>!r.seen)} onClick={()=>mark(rows.map(r=>r.id),'seen',true)}>本页标为已读</button>
        <button className="button secondary" disabled={!selected.size} onClick={research}>带选稿去选题 · {selected.size}</button>
        {unread && <small>预览保留未读，点击「标为已读」后移出列表。</small>}
        {error && <span role="alert">{error}</span>}
      </div>
      {problem ? null : rows.length ? <div className="reader-grid">
        <ul className="news-rows" aria-label="新闻阅读列表">{rows.map(row=><li key={row.id} className={row.id===active?'reading-now':''}>
          <input type="checkbox" aria-label={'选择 '+row.title} checked={selected.has(row.id)}
            disabled={!selected.has(row.id)&&!canEditNews(row)} onChange={()=>toggle(row)}/>
          <button className="news-open" aria-current={row.id===active} aria-disabled={saving||busy} onClick={()=>{if(!saving&&!busy) read(row)}}
            onKeyDown={e=>{
              if(saving||busy) return;
              if(e.key!=='ArrowDown'&&e.key!=='ArrowUp') return;
              e.preventDefault();
              const li=e.currentTarget.closest('li');
              const next=e.key==='ArrowDown'?li?.nextElementSibling:li?.previousElementSibling;
              const button=next?.querySelector<HTMLButtonElement>('.news-open');
              button?.focus(); button?.click();
            }}>
            <span className="news-title" data-unread={!row.seen}>{row.title}</span>
            <span className="news-meta">{row.seen?'已读':'未读'} · {row.source} · {fmt(row.published_at||row.created_at,true)} · {statusFor(row.processing_state)[0]}</span>
          </button>
          <button className="icon-button" aria-label={'收藏 '+row.title} aria-pressed={!!row.favorite} disabled={saving||busy}
            onClick={()=>mark([row.id],'favorite',!row.favorite)}>{row.favorite?'★':'☆'}</button>
        </li>)}</ul>
        <article key={active} className="reader-preview" data-large={large}>{current ? <>
          <div className="reader-tools">
            <button className="button secondary" aria-pressed={large} onClick={()=>{
              setLarge(!large);
              try { localStorage.setItem('reader-large',large?'0':'1'); } catch { /* session only */ }
            }}>大字阅读</button>
            <button className="button secondary" onClick={()=>open(current)}>详情与同事件</button>
            <button className="button secondary" disabled={saving||busy} onClick={()=>mark([current.id],'seen',!current.seen)}>{current.seen?'标为未读':'标为已读'}</button>
          </div>
          <h3>{current.title}</h3>
          <p>{current.source} · {fmt(current.published_at||current.created_at,true)}</p>
          <ArticleContent key={current.id} id={current.id} summary={current.summary}/>
          {external(current.url)&&<a className="button secondary" href={external(current.url)} target="_blank" rel="noreferrer">查看原文</a>}
        </>:<><Newspaper size={42} aria-hidden="true"/><Empty title="选择新闻开始阅读" text="聚焦标题后可用上下方向键切换。"/></>}</article>
      </div>
        : <Empty title={busy ? '正在读取新闻' : '没有符合条件的新闻'} text={busy ? undefined : '可以更换关键词或清除筛选条件。'}
          action={(unread || favorites || query || state !== 'all' || source) ? <button className="button secondary" onClick={() => { setUnread(false); setFavorites(false); setQuery(''); setState('all'); setSource(''); setPage(1); }}>清除筛选</button> : undefined} />}
      <footer className="pages"><span>{selected.size ? '已选 ' + selected.size + ' 条' : '每页 12 条'}</span><div><button className="icon-button" aria-label="上一页" disabled={page <= 1 || busy} onClick={() => setPage(page - 1)}><ChevronLeft size={17} /></button><span>{page} / {totalPages}</span><button className="icon-button" aria-label="下一页" disabled={page >= totalPages || busy} onClick={() => setPage(page + 1)}><ChevronRight size={17} /></button></div></footer>
    </section>
  </>;
}
