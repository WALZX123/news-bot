import {once} from 'node:events';
import {setTimeout as sleep} from 'node:timers/promises';
const [, , port, base] = process.argv;
let page;
for (let i=0; i<80 && !page; i++) {
  const pages = await fetch('http://127.0.0.1:'+port+'/json/list').then(r=>r.json());
  page = pages.find(p=>p.url.startsWith(base+'/'));
  if (!page) await sleep(100);
}
const socket = new WebSocket(page.webSocketDebuggerUrl);
await once(socket,'open');
let seq=0;
async function send(method,params={}) {
  socket.send(JSON.stringify({id:++seq,method,params}));
  while(true){
    const [message]=await once(socket,'message');
    const value=JSON.parse(message.data);
    if(value.id===seq) { if(value.error) console.warn(value.error.message); return value.result; }
  }
}
async function until(expression) {
  for(let i=0;i<60;i++){
    const response=await send('Runtime.evaluate',{expression,returnByValue:true});
    if(response?.result?.value) return;
    await sleep(100);
  }
  const state=await send('Runtime.evaluate',{expression:'document.body.innerText.slice(-650)'});
  throw Error(expression+' '+state.result.value);
}
async function checkText(selector) {
  await until(`(() => {
    const el = document.querySelector('${selector}');
    if (!el) return false;
    const luminance = color => color.match(/\\d+/g).slice(0,3).map(n=>n/255)
      .map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4)
      .reduce((sum,v,i)=>sum+v*[.2126,.7152,.0722][i],0);
    let parent = el;
    while (parent && getComputedStyle(parent).backgroundColor==='rgba(0, 0, 0, 0)') parent=parent.parentElement;
    const fg=luminance(getComputedStyle(el).color);
    const bg=luminance(getComputedStyle(parent).backgroundColor);
    return (Math.max(fg,bg)+.05)/(Math.min(fg,bg)+.05)>=4.5;
  })()`);
}
async function theme(value) {
  await until(`(()=>{const el=document.querySelector('.theme-picker select');if(!el)return false;
    el.value='${value}';el.dispatchEvent(new Event('change',{bubbles:true}));return true})()`);
}
async function checkPalette(dark) {
  const bg=dark?'rgb(16, 24, 36)':'rgb(245, 247, 250)';
  await until(`getComputedStyle(document.documentElement).backgroundColor==='${bg}'`);
}
try {
  await verifyThemeAndResearch();
  await verifyEvidence();
  await verifyReading();
  await verifySourceAndLayout();
  for (const [route,label] of Object.entries({
    home:'工作台',news:'新闻库',research:'事件与选题',publish:'发布台',sources:'来源管理',
    drafts:'简报草稿',batches:'推送批次',reports:'周期报告',automation:'自动化运行',settings:'系统设置'
  })) {
    await until("(location.hash='"+route+"',true)");
    await until("document.querySelector('.open-tab span')?.textContent==='"+label+"'");
  }
  await until("(location.hash='automation',true)");
  await until("document.body.innerText.includes('上次未记录完整退出过程')");
  await until("document.querySelector('.operations-history article')?.innerText.includes('结果待核对') && !document.querySelector('.operations-history article:first-of-type .run-counts')");
  await until("document.querySelector('.run-diagnostics summary') && (document.querySelector('.run-diagnostics summary').click(),true)");
  await until("document.body.innerText.includes('新闻 #42 · 当日剩余') && document.body.innerText.includes('新闻 #43 · 引文')");
  console.log('All ten navigation labels and per-article diagnostics OK');
  console.log('Chrome: event selection, topic save and reload OK');
} finally {
  socket.send(JSON.stringify({id:++seq,method:'Browser.close'}));
  await sleep(400);
  socket.close();
}

async function verifyThemeAndResearch() {
  await send('Emulation.setEmulatedMedia',{features:[{name:'prefers-color-scheme',value:'dark'}]});
  await checkPalette(true);
  await theme('light');
  await checkPalette(false);
  await theme('system');
  await checkPalette(true);
  await send('Emulation.setEmulatedMedia',{features:[{name:'prefers-color-scheme',value:'light'}]});
  await checkPalette(false);
  await theme('dark');
  await checkPalette(true);
  await send("Browser.setDownloadBehavior",{behavior:"allow",downloadPath:process.argv[4]});
  await until("document.querySelector('.research aside details summary') && (document.querySelector('.research aside details summary').click(),true)");
  await until("document.querySelector('.research aside details button') && (document.querySelector('.research aside details button').click(),true)");
  await until("document.querySelector('.research article') && (document.querySelector('.research-bar button').click(),true)");
  await until("document.body.innerText.includes('已保存到本机')");
  await until("document.querySelector('.research-bar button:nth-child(3)') && (document.querySelector('.research-bar button:nth-child(3)').click(),true)");
  await until("document.querySelector('.research-bar button:nth-child(2)') && (document.querySelector('.research-bar button:nth-child(2)').click(),true)");
  for(const kind of ['docx','csv']){
    await until(`document.querySelector('[data-export="${kind}"]:enabled') && (document.querySelector('[data-export="${kind}"]').click(),true)`);
    await until(`document.querySelector('.research-bar [role=status]').textContent.includes('${kind.toUpperCase()}')`);
  }
  await checkText('.research textarea');
  await until(`(() => {
    const snapshot = JSON.stringify([{id:1,title:'foreign'}]);
    localStorage.setItem('news-editorial-selection', snapshot);
    localStorage.setItem('news-editorial-selection:'+'0'.repeat(64), snapshot);
    return true;
  })()`);
  await sleep(800);
  await send('Page.reload');
  await sleep(600);
  await checkPalette(true);
  await until("document.querySelector('.theme-picker select')?.value==='dark'");
  console.log('System theme, overrides and saved preference OK');
  await until("document.querySelector('.research section button.topic-link')?.textContent.includes('Fixture')");
}

async function verifyEvidence() {
  await until("(document.querySelector('.research section button.topic-link').click(),true)");
  for (const term of ['no-match-xyz','fixture','']) {
    await until(`(() => {
      const input=document.querySelector('[aria-label="筛选选题证据"]');
      if (!input) return false;
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(input,'${term}');
      input.dispatchEvent(new Event('input',{bubbles:true}));
      return true;
    })()`);
    await until(term==='no-match-xyz' ? "!document.querySelector('.research article')" :
      "document.querySelector('.research article')?.innerText.includes('Fixture')");
  }
  await until("document.querySelector('.research article details summary') && (document.querySelector('.research article details summary').click(),true)");
  await until("document.querySelector('.research article .article-summary')?.textContent.includes('Second evidence')");
  await until("!document.querySelector('.research article .article-content').innerText.includes('清除本地正文')");
  await until("(document.querySelector('.research article details summary').click(),true)");
  const claim = `document.querySelector('[aria-label="事实"]')`;
  const search = `document.querySelector('[aria-label="筛选选题证据"]')`;
  await until('('+claim+'.focus(),true)');
  await send('Input.insertText',{text:'uniqueMarker'});
  await until('('+search+'.focus(),true)');
  await send('Input.insertText',{text:'uniqueMarker'});
  await until('('+claim+'.select(),true)');
  await send('Input.insertText',{text:'new'});
  await send('Input.insertText',{text:' facts'});
  await until('document.activeElement==='+claim+' && '+claim+'.value==="new facts"');
  await until('('+search+'.focus(),true)');
  await until("!document.querySelector('.research article')");
  await until("(document.querySelector('.research-bar button').click(),true)");
  await until("document.body.innerText.includes('已保存到本机')");
  await send('Page.reload');
  await sleep(600);
  await until("document.querySelector('.research section button.topic-link') && (document.querySelector('.research section button.topic-link').click(),true)");
  await until(claim+'?.value==="new facts"');
  await until("Array.from(document.querySelectorAll('.research aside button')).some(b=>b.textContent==='下一页' && (b.click(),true))");
  await until("document.body.innerText.includes('Archive-1') && document.body.innerText.includes('research.snapshot_invalid')");
  await until("Array.from(document.querySelectorAll('.research aside button')).some(b=>b.textContent==='上一页' && (b.click(),true))");
  await until("document.querySelector('.research section button.topic-link')?.textContent.includes('Fixture')");
  console.log('Filtered edit, reload, pagination and damaged snapshot isolation OK');
}

async function verifyReading() {
  await until("(location.hash='news',true)");
  await until("document.querySelector('.reader-grid input')?.checked===false && document.body.innerText.includes('带选稿去选题 · 0')");
  async function search(value) {
    const response=await send('Runtime.evaluate',{expression:`(() => {
      const input=document.querySelector('[aria-label="筛选新闻"]');
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(input,${JSON.stringify(value)});
      input.dispatchEvent(new Event('input',{bubbles:true}));
      return !document.querySelector('.reader-grid input');
    })()`,returnByValue:true});
    if (!response.result?.value) throw Error('Old selection still available during search debounce');
  }
  await search('no-match');
  await until("document.body.innerText.includes('没有符合条件的新闻')");
  await search('');
  await until("document.querySelector('.reader-grid .news-open') && (document.querySelector('.reader-grid .news-open').click(),true)");
  await until("document.querySelector('.reader-preview')?.innerText.includes('标为未读')");
  await until("document.querySelector('.reader-preview .article-summary')?.textContent.length>500");
  await checkText('.reader-preview .article-summary');
  await until("document.querySelector('.reader-preview details code')?.textContent.length===64");
  await send('Runtime.evaluate',{expression:`(() => {
    const input=document.querySelector('.reader-preview [aria-label="查找正文段落"]');
    const sample='second evidence';
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(input,sample);
    input.dispatchEvent(new Event('input',{bubbles:true}));
  })()`});
  await until("document.querySelector('.reader-preview .article-summary')?.textContent.trim()==='第 2 段 Second evidence' && document.querySelector('.reader-preview .article-content [role=status]').textContent==='匹配 1 / 2 段'");
  const clickReader = label => until(`(() => {
    const button = [...document.querySelectorAll('.reader-preview .article-content button')]
      .find(node=>node.textContent===${JSON.stringify(label)});
    if (!button) return false;
    button.click(); return true;
  })()`);
  await clickReader('选择引用段落');
  await clickReader('引用第 2 段');
  await until("document.querySelector('.reader-preview .paragraph-reference blockquote')?.textContent==='Second evidence'");
  await send('Runtime.evaluate',{expression:`(() => {
    const key=Object.keys(localStorage).find(k=>k.startsWith('news-paragraph:'));
    const saved=JSON.parse(localStorage.getItem(key));
    if (saved.number!==2 || saved.version.length!==64 || Object.keys(saved).length!==2) return;
    localStorage.setItem(key,JSON.stringify({number:2,version:'0'.repeat(64)}));
    window.dispatchEvent(new Event('storage'));
  })()`});
  await until("document.querySelector('.reader-preview .paragraph-reference')?.innerText.includes('正文版本已变化') && !document.querySelector('.paragraph-reference blockquote')");
  await send('Runtime.evaluate',{expression:`(() => {
    const key=Object.keys(localStorage).find(k=>k.startsWith('news-paragraph:'));
    const channel=new BroadcastChannel(key+':expired');
    channel.postMessage('expired'); channel.close();
  })()`});
  await until("document.querySelector('.reader-preview .paragraph-reference')?.innerText.includes('正文不可用') && !document.querySelector('.reader-preview .article-content input')");
  await clickReader('移除引用');
  await until("!document.querySelector('.reader-preview .paragraph-reference')");
  await until("document.querySelector('.reader-preview button[aria-pressed=false]') && (document.querySelector('.reader-preview button[aria-pressed=false]').click(),true)");
  await until("getComputedStyle(document.querySelector('.reader-preview .article-summary')).fontSize==='20px'");
  await until("document.querySelector('.reader-grid .icon-button:enabled') && (document.querySelector('.reader-grid .icon-button').click(),true)");
  await until("!!document.querySelector('.reader-grid li .icon-button[aria-pressed=true]')");
  await send('Page.reload');
  await sleep(600);
  await until("!!document.querySelector('.reader-grid li .icon-button[aria-pressed=true]')");
  await until("document.querySelector('.reader-tools button') && (document.querySelector('.reader-tools button').click(),true)");
  await until("document.querySelectorAll('.reader-grid li').length===1 && document.querySelector('.reader-grid .news-meta').innerText.includes('已读')");
  await until("document.querySelector('[data-filter=unread]') && (document.querySelector('[data-filter=unread]').click(),true)");
  await until("document.body.innerText.includes('没有符合条件的新闻')");
  console.log('Reading state, favorite and unread filters OK');
}

async function verifySourceAndLayout() {
  await until("(location.hash='sources',true)");
  await until("document.querySelector('[aria-label=摘录质量]')?.innerText.includes('可能截断') && document.body.innerText.includes('已开启长文保存')");
  await until("document.querySelector('[aria-label=健康统计周期]') && document.body.innerText.includes('wire')");
  await until("(location.hash='home',true)");
  await until("document.querySelector('.hero') && document.querySelector('.gate-stats button:nth-child(3)') && (document.querySelector('.gate-stats button:nth-child(3)').click(),true)");
  await until("document.querySelector('.gate-panel details[open] .gate-line')?.innerText.includes('wire')");
  await until("(location.hash='home',true)");
  await until("!!document.querySelector('.hero .atlas') && !!document.querySelector('.recent .news-title')");
  await sleep(400);
  await send('Emulation.setDeviceMetricsOverride',{width:1440,height:900,deviceScaleFactor:1,mobile:false});
  await until("document.documentElement.scrollWidth<=innerWidth && !!document.querySelector('.hero .atlas')");
  if(process.env.NEWS_UI_PREVIEW) {
    const {writeFile}=await import('node:fs/promises');
    const shot=await send('Page.captureScreenshot',{format:'jpeg',quality:85});
    await writeFile(process.env.NEWS_UI_PREVIEW,Buffer.from(shot.data,'base64'));
  }
  await until("document.querySelector('.recent .news-open') && (document.querySelector('.recent .news-open').click(),true)");
  await until("!!document.querySelector('.drawer') && getComputedStyle(document.querySelector('.drawer')).backgroundColor==='rgb(24, 36, 53)'");
  await checkText('.drawer h3');
  await send('Input.dispatchKeyEvent',{type:'keyDown',key:'Escape',code:'Escape',windowsVirtualKeyCode:27});
  await until("!document.querySelector('.drawer')");
  await send('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});
  await until("document.querySelector('.gate-panel').scrollWidth <= document.querySelector('.gate-panel').clientWidth");
  await until("document.documentElement.scrollWidth<=innerWidth && document.querySelector('.hero-actions').getBoundingClientRect().right<=innerWidth");
  console.log('Source health, home filters and compact access panel OK');
}
