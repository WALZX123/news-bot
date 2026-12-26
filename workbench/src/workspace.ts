import { useEffect, useState } from 'react';

let workspace: string;

export async function connectWorkspace() {
  const response = await fetch('/api/workspace', {cache:'no-store'});
  if (!response.ok) throw new Error('工作区不可用');
  const {id} = await response.json();
  if (typeof id !== 'string' || !/^[a-f0-9]{64}$/.test(id)) throw new Error('工作区标识无效');
  workspace = id;
}

export function articleReferenceKey(id:number) {
  return 'news-paragraph:' + workspace + ':' + id;
}

export function workspaceFetch(url: string, options?: RequestInit) {
  const headers = new Headers(options?.headers);
  headers.set('X-News-Workspace', workspace);
  return fetch(url, {...options, headers});
}

export async function api<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await workspaceFetch('/api/' + path, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : '请求未完成，请检查输入或稍后重试。');
  return data as T;
}
export function useSelection<Article extends {id:number}>() {
  const key = 'news-editorial-selection:' + workspace;
  const [selected, setSelected] = useState(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(key) || '[]') as Article[];
      return new Map(saved.slice(0, 20).map(row => [row.id, row]));
    } catch { return new Map<number, Article>(); }
  });
  useEffect(() => {
    try { localStorage.setItem(key, JSON.stringify([...selected.values()])); } catch { /* optional browser storage */ }
  }, [key, selected]);
  return [selected, setSelected] as const;
}
