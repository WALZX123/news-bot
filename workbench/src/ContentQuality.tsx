export type QualityRow = { count: number; missing: number; at_limit: number; local_body: boolean };

export function ContentQuality({rows}: {rows: QualityRow[]}) {
  const totals = rows.reduce((a, r) => ({
    count: a.count + r.count,
    missing: a.missing + r.missing,
    limit: a.limit + r.at_limit,
    enabled: a.enabled + Number(r.local_body),
  }), {count: 0, missing: 0, limit: 0, enabled: 0});
  const percent = (n: number) => totals.count ? (100*n/totals.count).toFixed(1)+'%' : '—';
  return <section className="card" aria-label="摘录质量" style={{padding:16,marginBottom:12}}>
    <strong>摘录质量 · {totals.count} 条</strong>　长文保存已开启 {totals.enabled} / {rows.length} 路
    <div style={{display:'flex',gap:24,flexWrap:'wrap',marginTop:10}}>
      <span>有摘录　<strong>{percent(totals.count-totals.missing)}</strong></span>
      <span>缺少摘录　<strong>{totals.missing} 条</strong>　{percent(totals.missing)}</span>
      <span>可能截断　<strong>{totals.limit} 条</strong>　{percent(totals.limit)}</span>
    </div>
    <p className="operation-note">统计当前订阅源的全部未归档新闻。恰好 500 字符仅表示可能截断。长文保存开关不代表已取得许可。</p>
  </section>;
}
