import { useLayoutEffect, useState } from 'react';
import { Sun, Moon, Monitor } from 'lucide-react';

type Theme = 'light' | 'dark' | 'system';
function initialTheme(): Theme {
  try {
    const saved = localStorage.getItem('news-theme');
    if(saved==='dark'||saved==='light') return saved;
  } catch { /* Storage can be disabled. */ }
  return 'system';
}

export function ThemePicker() {
  const [theme,setTheme] = useState(initialTheme);
  useLayoutEffect(() => {
    document.documentElement.dataset.theme = theme;
  }, [theme]);
  const Icon = theme==='dark' ? Moon : theme==='light' ? Sun : Monitor;
  function choose(next:Theme) {
    setTheme(next);
    try { localStorage.setItem('news-theme',next); } catch { /* Session only. */ }
  }
  return <label className="theme-picker"><Icon size={17} aria-hidden="true"/>
    <select aria-label="显示主题" value={theme} onChange={e=>choose(e.target.value as Theme)}>
      <option value="system">跟随系统</option><option value="light">浅色</option><option value="dark">深色</option>
    </select>
  </label>;
}
