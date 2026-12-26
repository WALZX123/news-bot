import { useEffect, useState } from 'react';
import { articleReferenceKey } from './workspace';

type Reference = { version:string; number:number };

function read(key:string):Reference|null {
  const raw = localStorage.getItem(key);
  if (raw === null) return null;
  const ref = JSON.parse(raw);
  if (typeof ref?.version !== 'string' || !/^[a-f0-9]{64}$/.test(ref.version) ||
      !Number.isSafeInteger(ref.number) || ref.number < 1) throw Error('invalid reference');
  return ref;
}

export function useParagraphReference(id:number) {
  const key = articleReferenceKey(id);
  const [ref,setRef] = useState<Reference|null>(null);
  const [warning,setWarning] = useState('');
  useEffect(()=>{
    function reload() {
      try { setRef(read(key)); setWarning(''); }
      catch { setRef(null); setWarning('本机段落引用读取失败，请检查浏览器存储。'); }
    }
    reload();
    window.addEventListener('storage',reload);
    window.addEventListener(key,reload);
    return ()=>{
      window.removeEventListener('storage',reload);
      window.removeEventListener(key,reload);
    };
  },[key]);
  function save(value:Reference|null) {
    try {
      if (value) localStorage.setItem(key,JSON.stringify(value));
      else localStorage.removeItem(key);
      window.dispatchEvent(new Event(key));
    } catch { setWarning('段落引用更新失败，请检查浏览器存储。'); }
  }
  return {ref,warning,save};
}

export function ParagraphReference({state,version,lines}:{
  state:ReturnType<typeof useParagraphReference>; version?:string; lines:string[];
}) {
  const {ref,warning,save} = state;
  return <>
    {warning && <p role="alert">{warning}</p>}
    {ref && <aside className="paragraph-reference">
      <small>本机引用 · 第 {ref.number} 段 · 版本 {ref.version.slice(0,12)}</small>
      {!version ? <p>正文不可用，无法核对引用。</p> :
        version !== ref.version || !lines[ref.number-1] ? <p>正文版本已变化，请重新核对并选择段落。</p> :
        <blockquote className="article-summary">{lines[ref.number-1]}</blockquote>}
      <button type="button" className="button quiet" onClick={()=>save(null)}>移除引用</button>
    </aside>}
  </>;
}
