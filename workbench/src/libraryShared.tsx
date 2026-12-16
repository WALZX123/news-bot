import React, { useEffect, useState, useRef } from 'react';
import { CircleAlert, Inbox, type LucideIcon } from 'lucide-react';
import { api } from './workspace';

export type Article = { seen?: boolean; favorite?: boolean; id: number; title: string; summary: string; source: string; url: string | null; processing_state: string; skip_reason: string; published_at: string | null; created_at: string; revision: string };
const statusNames: Record<string, [string, string]> = {
  manual_ready: ['手动待发送', 'amber'], manual_send_failed: ['手动发送失败', 'red'],
  pending: ['待处理', 'blue'], batched: ['已组批', 'blue'], sent: ['所属批次已确认', 'green'],
  skipped: ['已筛除', 'neutral'], analyzing: ['分析中', 'blue'], analysis_failed: ['分析失败', 'red'],
  ready: ['待发送', 'blue'], sending: ['发送中', 'blue'], send_failed: ['发送失败', 'red'],
  unknown: ['待核验', 'amber'], canceled: ['已取消', 'neutral'], succeeded: ['成功', 'green'],
  failed: ['失败', 'red'], started: ['进行中', 'blue'], reconciled_sent: ['人工确认送达', 'green'],
  reconciled_not_sent: ['人工确认未送达', 'amber'],
};
export function fmt(value: string | null | undefined, time = false) {
  if (!value) return '—';
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return '—';
  return new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit',
    ...(time ? { hour: '2-digit', minute: '2-digit', hour12: false } : {}),
  }).format(date);
}
export const digits = (number: number | undefined) => number == null ? '—' : number.toLocaleString('zh-CN');
export const statusFor = (status: string) => statusNames[status] || [status || '未归类', 'neutral'];
export function external(url?: string | null) {
  if (!url) return undefined;
  try { const parsed = new URL(url); return ['http:', 'https:'].includes(parsed.protocol) ? parsed.href : undefined; }
  catch { return undefined; }
}

export function useData<T>(path: string | null, refresh: number) {
  const [value, setValue] = useState<T>();
  const [problem, setProblem] = useState('');
  const [busy, setBusy] = useState(true);
  const [loadedPath, setLoadedPath] = useState<string>();
  const previousRefresh = useRef(refresh);
  useEffect(() => {
    const manualRefresh = previousRefresh.current !== refresh;
    previousRefresh.current = refresh;
    if (!path) {
      setBusy(false);
      return;
    }
    const abort = new AbortController();
    setBusy(true);
    setProblem('');
    const request = manualRefresh && (path === 'summary' || path === 'sources') ? path + '?refresh=1' : path;
    api<T>(request, { signal: abort.signal }).then(data => {
      if (!abort.signal.aborted) { setValue(data); setLoadedPath(path); }
    }).catch(error => {
      if (!abort.signal.aborted) setProblem(error.message);
    }).finally(() => {
      if (!abort.signal.aborted) setBusy(false);
    });
    return () => abort.abort();
  }, [path, refresh]);
  return { value: loadedPath === path ? value : undefined, problem, busy, setValue };
}
export function Empty({ icon: Icon = Inbox, title, text, action }: { icon?: LucideIcon; title: string; text?: string; action?: React.ReactNode }) {
  return <div className="empty"><div className="empty-icon"><Icon size={22} /></div><strong>{title}</strong>{text && <p>{text}</p>}{action}</div>;
}
export function Failure({ message, retry }: { message: string; retry: () => void }) {
  return <div className="failure" role="alert"><CircleAlert size={18} /><span>{message}</span><button className="text-button" onClick={retry}>重试</button></div>;
}
export function PageTitle({ title, detail, actions }: { title: string; detail: string; actions?: React.ReactNode }) {
  return <header className="page-title"><div><h1>{title}</h1><p>{detail}</p></div>{actions}</header>;
}
export const isArchived = (article: Article) => article.skip_reason?.startsWith('operator_archived:');
export const canEditNews = (article: Article) => !isArchived(article) && ['pending','skipped'].includes(article.processing_state);
