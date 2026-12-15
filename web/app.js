'use strict';
const $ = sel => document.querySelector(sel), $$ = sel => [...document.querySelectorAll(sel)];
const esc = v => String(v ?? '').replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
const paths = {
  feed:'M4 6h16M4 12h10M4 18h8M18 13v8m-4-4h8', star:'M12 2l3 6.4 7 1-5 5 1.2 7L12 18l-6.2 3.4 1.2-7-5-5 7-1Z',
  library:'M4 4v16m4-16v16M12 6v14m3-15 5 14', pen:'m16 4 4 4M4 20l4-1 13-13-4-4L4 15Z',
  history:'M3 12a9 9 0 1 0 3-6.7L3 8m0-5v5h5m4-1v5l3 2',sliders:'M3 7h4m4 0h10M3 17h10m4 0h4M7 5h4v4H7Zm6 10h4v4h-4Z',
  right:'m9 6 6 6-6 6',down:'m6 9 6 6 6-6',plus:'M12 5v14M5 12h14',x:'M6 6l12 12M6 18 18 6',
  download:'M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5',menu:'M3 5h18M3 12h18M3 19h18',search:'M18 11a7 7 0 1 1-14 0 7 7 0 0 1 14 0Zm-2 5 5 5',
  sync:'M20.5 10A9 9 0 0 0 5 6L3 9m0-6v6h6M3.5 14A9 9 0 0 0 19 18l2-3m0 6v-6h-6',
  calendar:'M5 5h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V7q0-2 2-2Zm-2 5h18M8 3v4m8-4v4',
  doc:'M5 3h10l4 4v14H5Zm9 0v5h5M9 12h6m-6 4h6',link:'M13 4h7v7M20 4 10 14m9 0v5q0 1-1 1H5q-1 0-1-1V6q0-1 1-1h5',
  plug:'m8 8 8 8m-4-4 6-6M8 9l-4 4q-2 2 0 4l3 3q2 2 4 0l4-4m-9 3-3 3m10-15 4 4m-1-7 3 3 3-3M18 2l-2 2',
  compare:'M3 5h7v14H3Zm11 0h7v14h-7Z',book:'M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1Zm0 0v14',
  award:'M18 9a6 6 0 1 1-12 0 6 6 0 1 1 12 0ZM8 14l-1 7 5-3 5 3-1-7',
  open:'M7 11V8a5 5 0 0 1 10-1m-12 4h14v10H5ZM12 15v2',
  clock:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 7v5l3 2',
  flask:'M9 3h6m-5 0v7L4 19q-1 2 1 2h14q2 0 1-2l-6-9V3M8 14h8',
};
const icon = (n, cl='') => `<svg class="i ${cl}" viewBox="0 0 24 24" aria-hidden="true"><path d="${paths[n]}"/></svg>`;
$$('[data-icon]').forEach(b=>b.insertAdjacentHTML('afterbegin',icon(b.dataset.icon)));
const key = $('meta[name=radar-key]').content;
async function api(path, body) {
  const r=await fetch('/api/'+path,{method:body?'POST':'GET',headers:{'X-Radar-Key':key,'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined});
  if (!r.ok) throw Error((await r.json().catch(()=>null))?.error || '服务连接异常');
  return path==='report' ? r.text() : r.json();
}
const states = {unread:'未读',reading:'精读中',queued:'写作队列',read:'已读',hidden:'已隐藏'};
const runlabels = {ok:'已完成',partial:'部分完成',failed:'检索失败',running:'检索中',interrupted:'已中断',limited:'达到条数上限'};
let data, view='feed', topic='', tab='journals', timer, toastTimer, loading=false, pageSize=30;
const selected=new Set();
const menus = [['feed','feed','文献动态'],['library','library','全部文献'],['star','star','我的收藏'],['queue','pen','写作队列'],['compare','compare','调研对比']];
const paper = id => data.papers.find(p=>p.id===Number(id));
const available = p => p.state!=='hidden'&&!p.excluded;
const active = p => available(p)&&p.window;
const current = () => data.papers.filter(active);
const format = s => s?s.slice(0,16).replace('T',' '):'尚未运行';
const names = () => data.profile.topics.filter(t=>t.enabled).map(t=>t.name);
const topicTag = n => `<span class="tag t${names().indexOf(n)%3}">${esc(n)}</span>`;
const toast = str => {
  const el=$('#modal').open?$('#dialogHead'):document.body;
  el.append($('#toast'));$('#toast').hidden=false;$('#toast').textContent=str;
  clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('#toast').hidden=true,3500);
};
const dialog = (name,html,wide=false) => {
  $('#toast').hidden=true; $('#modalTitle').textContent=name;$('#modalBody').innerHTML=html;
  $('#modal').classList.toggle('wide',wide); if(!$('#modal').open) $('#modal').showModal();$('#modal').scrollTop=0;
};
function download(text,filename) {
  const a=document.createElement('a'); a.href=URL.createObjectURL(new Blob([text],{type:'text/markdown;charset=utf-8'})); a.download=filename;a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href),1500);
}
function chart(rows, color){
  const n=Math.min(10,data.profile.days), day=Date.parse(data.today+'T00:00:00Z');
  const values=Array.from({length:n},(_,i)=>{const d=new Date(day-86400000*(n-1-i)).toISOString().slice(0,10);return [d,rows.filter(p=>p.date===d).length]});
  const max=Math.max(1,...values.map(x=>x[1])), unit=96/n;
  return `<svg viewBox="0 0 100 42" role="img" aria-label="按发表日期统计"><title>${values.map(([d,k])=>d+' · '+k+' 篇').join(' / ')}</title>${values.map(([d,k],i)=>{
    const h=k?Math.max(3,35*k/max):1.5,w=Math.min(16,unit*.67);
    return `<rect rx="2" x="${(i+.5)*unit-w/2+2}" y="${39-h}" width="${w}" height="${h}" fill="${color}" opacity="${k?.68:.24}"/>`;
  }).join('')}</svg>`;
}
function render(){
  const a=current(), j=a.filter(p=>!p.preprint), run=data.runs[0], busy=data.busy||run?.status==='running', cfg=data.profile;
  const label=topic||menus.find(x=>x[0]===view)[2];
  $('#heading').textContent=$('#page').textContent=label;
  const cnt={feed:a.length,library:data.papers.filter(p=>!p.excluded).length,star:data.papers.filter(p=>p.star).length,queue:data.papers.filter(p=>p.state==='queued').length,compare:selected.size};
  $('#nav').innerHTML=menus.map(([k,i,t])=>`<button data-act="nav" data-key="${k}" class="${k===view&&!topic?'active':''}">${icon(i)}${t}<span class="count">${cnt[k]}</span></button>`).join('');
  $('#topics').innerHTML=names().map((n,i)=>`<button data-act="topic" data-key="${i}" class="${topic===n?'active':''}"><i class="dot c${i%3}"></i>${esc(n)}<span class="count">${a.filter(p=>p.hits[n]).length}</span></button>`).join('');
  $('#mcpstate').textContent=data.mcp?'SDK 已就绪':'未安装 SDK';
  $('#subtitle').textContent=view==='feed' ? `${data.today.replaceAll('-',' / ')}　·　${names().length} 个追踪主题　·　${busy?'正在同步 '+(run?.checks.length||0)+' 项已返回':run?'上次更新 '+format(run.finished):'等待首次检索'}` :
    ({library:'所有已收录文献，包含历史记录与已隐藏条目。',star:'已收藏的文献会跨日期保留。',queue:'从选题到公众号文章，先检查全文和主图。',compare:'勾选文献后，可以并排查看摘要与个人笔记。'})[view];
  $('#clock').innerHTML=cfg.enabled?`<i class="dot"></i>每日 ${cfg.at} 自动追踪 · 北京时间`:'自动追踪已暂停';
  $('#period').innerHTML=icon('calendar')+' 近 '+cfg.days+' 天 '+icon('down');
  $('#sync').disabled=busy;$('#sync').innerHTML=icon('sync',busy?'spin':'')+(busy?'追踪中…':'立即追踪');
  const warn=data.message||(run&&['failed','partial','interrupted'].includes(run.status)?'上次检索未完整完成。当前展示包含本地缓存，请在检索记录中查看失败来源。':'');
  $('#warning').hidden=!warn;$('#warning').textContent=warn;
  const stats=[['journals','doc','期刊候选',j,'#339475'],['priority','award','重点期刊',j.filter(p=>p.priority),'#d5993a'],['oa','open','开放获取',j.filter(p=>p.oa),'#6487cd'],['preprint','flask','预印本',a.filter(p=>p.preprint),'#9573cb']];
  $('#stats').hidden=view!=='feed'||!!topic;
  $('#stats').innerHTML=stats.map(([k,i,title,rows,color])=>`<button class="stat" data-act="stat" data-key="${k}"><span>${icon(i)}${title}</span><b>${rows.length}<em>篇</em></b>${chart(rows,color)}</button>`).join('');
  list();
}
function base(){
  return data.papers.filter(p=>({feed:active(p)&&(!topic||!!p.hits[topic]),library:!p.excluded,star:p.star&&!p.excluded,queue:p.state==='queued'&&!p.excluded,compare:selected.has(p.id)})[view]);
}
function list(){
  const all=base(), isFeed=view==='feed', q=$('#q').value.trim().toLowerCase();
  const tabs=isFeed?[['journals','期刊论文',p=>!p.preprint],['priority','重点期刊',p=>p.priority],['preprint','预印本',p=>p.preprint],['all','全部',()=>true]]:
    [['all','全部',()=>true],['unread','未读',p=>p.state==='unread'],['read','已读',p=>p.state==='read'],['notes','有笔记',p=>!!p.note]];
  if(!tabs.some(t=>t[0]===tab))tab=tabs[0][0];
  $('#tabs').innerHTML=tabs.map(([k,t,f])=>`<button data-act="tab" data-key="${k}" class="${tab===k?'active':''}">${t}<span>${all.filter(f).length}</span></button>`).join('');
  const f=tabs.find(t=>t[0]===tab)[2];
  const rows=all.filter(p=>f(p)&&(!$('#oa').checked||p.oa)&&(!q||[p.title,p.journal,p.doi,p.authors,p.note,...Object.values(p.hits).flat()].join(' ').toLowerCase().includes(q)));
  if($('#sort').value==='latest')rows.sort((a,b)=>b.date.localeCompare(a.date));
  if($('#sort').value==='found')rows.sort((a,b)=>b.first_seen.localeCompare(a.first_seen));
  $('#listnum').textContent=`共 ${rows.length} 篇${rows.length?'　·　勾选可对比':''}`;
  const empty=tab==='priority'?'当前窗口内没有新的重点期刊候选':!data.runs.length?'首次追踪还未开始':'没有符合条件的文献';
  $('#list').innerHTML=rows.slice(0,pageSize).map(card).join('')+(rows.length>pageSize?'<button class="soft" data-act="more">显示更多</button>':'')||
    `<div class="empty">${icon('book')}<b>${empty}</b>${view==='compare'?'在文献卡片左上角勾选要比较的论文。':view==='feed'?'可切换分类，或在追踪设置中调整主题与时间范围。':'这里还没有对应记录。'}</div>`;
  $('#comparebar').hidden=!selected.size;
  $('#comparebar').innerHTML=`已选 ${selected.size} 篇<button data-act="compare">${icon('compare')}调研对比</button><button data-act="clear">清空</button>`;
}
function card(p){
  const hits=Object.keys(p.hits), keywords=[...new Set(Object.values(p.hits).flat())];
  return `<article data-id="${p.id}"><div class="article-top"><div class="row"><input aria-label="对比文献 ${p.id}" type="checkbox" data-pick="${p.id}" ${selected.has(p.id)?'checked':''}>
    <span class="journal" title="${esc(p.journal)}">${esc(p.journal|| (p.preprint?'预印本':'期刊待核实'))}</span><span class="sep"></span><time>${p.date}</time>
    ${p.preprint?'<span class="badge pre">预印本</span>':''}${p.priority?'<span class="badge">重点期刊</span>':''}${p.oa?'<span class="badge">OA</span>':''}</div>
    <div class="icons"><button data-act="star" aria-label="收藏" title="收藏" class="${p.star?'starred':''}">${icon('star')}</button><a href="${esc(p.url)}" target="_blank" rel="noopener noreferrer" title="打开原文" aria-label="打开原文">${icon('link')}</a></div></div>
    <button class="title" data-act="detail">${esc(p.title)}</button><p class="abstract">${esc(p.abstract||p.authors||'请打开原文核对研究方法和结果。')}</p>
    <div class="article-bottom"><div class="tagline">${hits.map(topicTag).join('')}${keywords.slice(0,2).map(k=>`<span class="tag">${esc(k)}</span>`).join('')}${p.state!=='unread'?`<span class="state">${states[p.state]}</span>`:''}</div>
    <button class="state" data-act="detail">查看详情 ${icon('right')}</button></div></article>`;
}

function details(p){
  const record=`<div data-id="${p.id}"><div class="hint">${esc(p.journal||'待核实')} · ${p.date}（${esc(p.date_basis||'来源记录')}）</div>
  <h2>${esc(p.title)}</h2><p class="hint">${esc(p.authors||'作者信息待核实')}</p>
  <a target="_blank" rel="noopener noreferrer" href="${esc(p.url)}">${icon('link')} ${esc(p.doi||p.pmcid||p.pmid)}</a>
  <h3>入选依据</h3>${Object.entries(p.hits).map(([n,ws])=>`<div class="tagline">${topicTag(n)} ${esc(ws.join(' / '))}</div>`).join('')||'仅历史收录'}
  <p class="hint">来自 ${esc(p.sources.join('、'))} · ${p.preprint?'预印本，需与期刊论文区分':esc(p.kind||'发表类型待核实')} · ${p.oa?'来源标为开放获取':'开放状态未确认'}</p>
  <h3>原文摘要</h3><p>${esc(p.abstract||'当前数据源未附摘要，请打开原文核对。')}</p>
  <hr><h3>调研笔记</h3><textarea id="note" rows="4" maxlength="5000" placeholder="研究问题、设计与对照、核心结果、局限…">${esc(p.note)}</textarea>
  <label class="field">阅读状态<select id="state">${Object.entries(states).map(([k,n])=>`<option value="${k}" ${p.state===k?'selected':''}>${n}</option>`).join('')}</select></label>
  <div class="buttonrow"><button class="primary" data-act="save">保存笔记和状态</button><button class="soft" data-act="queue">${icon('pen')}加入写作队列</button>${p.pmcid?'<button class="secondary" data-act="prepare">准备全文与主图</button>':''}</div>
  <p id="prepareInfo" class="hint">${p.pmcid?'从 Europe PMC 获取全文与配图，保存在本机。':'当前记录没有 PMC 全文编号，可加入队列，后续核对原文。'}</p></div>`;
  dialog('文献详情',record);
}
function editorTopic(t={name:'',keywords:[],enabled:true}){
  const expanded=data.terms[t.name]||[], suggested=data.suggestions[t.name]||[];
  return `<fieldset><div class="row"><input type="checkbox" class="en" title="启用" aria-label="启用主题" ${t.enabled?'checked':''}><input class="tn" placeholder="研究方向，如空间转录组" value="${esc(t.name)}" maxlength="100"><button data-act="remove" title="移除主题" aria-label="移除主题">${icon('x')}</button></div>
  <label class="field">补充关键词（用逗号分隔，可留空）<input class="tw" placeholder="可输入英文短语" value="${esc(t.keywords.join(', '))}"></label>
  <div class="hint">${expanded.length?'当前检索词 · '+esc(expanded.join(' / ')):'保存后按内置词表扩展，未收录的方向会直接按原词或补充词查找。'}</div>
  ${suggested.length?`<div class="tagline">相关词建议 ${suggested.map(w=>`<button data-act="suggest" class="tag">${esc(w)}</button>`).join('')}</div>`:''}</fieldset>`;
}
function settings(){
  const p=data.profile;
  dialog('追踪设置',`<label class="check"><input type="checkbox" id="auto" ${p.enabled?'checked':''}>启用本地自动追踪</label>
    <div class="line"><label class="field">每日执行时间（北京）<input type="time" id="at" value="${p.at}"></label>
    <label class="field">回看天数（含今天）<input type="number" id="days" min="1" max="90" value="${p.days}"></label></div>
    <p class="hint">本地服务运行期间到点检索，错过时间会在下次启动后补查。外部调度器须另行设置唤醒时间。</p>
    <h3>追踪主题</h3><p class="hint">自动扩展已知方向。新方向建议添加英文检索词。取消勾选可暂停单个主题，历史记录会保留。</p>
    <div id="editTopics">${p.topics.map(editorTopic).join('')}</div>
    <button data-act="newtopic" class="secondary">${icon('plus')}添加主题</button>
    <details><summary>重点期刊清单 · ${p.journals.length} 本</summary><p class="hint">每行一本。按规范化期刊名匹配，不按影响因子排名。</p><textarea rows="7" id="journals">${esc(p.journals.join('\n'))}</textarea></details>
    <details><summary>排除以往选题 · ${data.excluded} 条</summary><p class="hint">每行一个 DOI，排除名单仅保存在本机。单独点击下方按钮导入。</p>
    <textarea rows="4" id="dois" placeholder="10.xxxx/…"></textarea><button class="soft" data-act="exclude">添加到排除清单</button></details>
    <div class="buttonrow"><button class="primary" data-act="configsync">保存并立即追踪</button><button class="soft" data-act="config">仅保存设置</button></div>`);
}
async function saveConfig(sync){
  const profile={enabled:$('#auto').checked,at:$('#at').value,days:Number($('#days').value),
    topics:$$('#editTopics fieldset').map(f=>({name:f.querySelector('.tn').value.trim(),keywords:f.querySelector('.tw').value.split(/[,，;；\n]/).map(w=>w.trim()).filter(Boolean),enabled:f.querySelector('.en').checked})),
    journals:$('#journals').value.split(/\n/).map(w=>w.trim()).filter(Boolean)};
  await api('config',profile);
  $('#modal').close();view='feed';topic='';tab='journals';
  if(sync)await api('sync',{});
  await load();toast(sync?'设置已保存，正在检索':'设置已保存');
}
function log(){
  dialog('检索记录',`<p class="hint">Europe PMC 按首次发表日期查询。Crossref 按相关性抽取标题候选，取可得的最早完整发表日期。每组命中数在跨库去重、历史排除和预印本分组前计算。</p>
  ${data.runs.map((r,i)=>`<details ${!i?'open':''}><summary>${format(r.started)}　${runlabels[r.status]||'待核实'}　·　入库 ${r.added} 篇</summary>
  <p>${r.start} 至 ${r.end}　·　合并 ${r.duplicates} 条　·　排除 ${r.excluded} 条</p>
  ${r.error?`<p class="warning">${esc(r.error)}</p>`:''}
  <div class="gridscroll"><table><thead><tr><th>来源</th><th>主题</th><th>返回 / 命中</th><th>状态</th></tr></thead><tbody>
  ${r.checks.map(x=>`<tr><td>${esc(x.source)} ${esc(x.transport||'')}</td><td>${esc(x.topic)}</td><td>${x.received} / ${x.hit}</td><td>${runlabels[x.status]} ${esc(x.error||'')} ${x.fallback?'已回退至 HTTPS':''}</td></tr>`).join('')}</tbody></table></div>
  <details><summary>查看检索式和实际查询日期</summary>${r.checks.map(x=>`<p>${esc(x.source)} · ${esc(x.topic)} · ${x.start} 至 ${x.end}</p><pre>${esc(x.query||'未返回检索式')}</pre>`).join('')}</details></details>`).join('')||'还没有运行记录。'}`);
}
function compare(){
  const ps=[...selected].map(paper).filter(Boolean);
  const fields=[['论文',p=>p.title],['期刊与日期',p=>[p.journal||'待核实',p.date].join(' · ')],['研究主题',p=>Object.keys(p.hits).join('、')],['匹配依据',p=>Object.values(p.hits).flat().join('、')],['摘要',p=>p.abstract||'未取得摘要'],['我的笔记',p=>p.note||'未记录']];
  dialog('调研对比 · '+ps.length+' 篇',`<p class="hint">对照原始摘要与笔记，核查研究设计、样本和证据边界。预印本另有标记。</p>
  <div class="gridscroll"><table><thead><tr><th>对比项</th>${ps.map((p,i)=>`<th><a href="${esc(p.url)}" target="_blank" rel="noopener noreferrer">论文 ${i+1} ${p.preprint?'· 预印本':''} ${icon('link')}</a></th>`).join('')}</tr></thead>
  <tbody>${fields.map(([f,fn])=>`<tr><th>${f}</th>${ps.map(p=>`<td class="note">${esc(fn(p))}</td>`).join('')}</tr>`).join('')}</tbody></table></div>
  <div class="buttonrow"><button class="primary" data-act="research">${icon('download')}导出调研笔记</button></div>`,true);
}
const md=s=>String(s).replace(/([<>\\*_[\]#|`])/g,'\\$1');
function research(){
  const lines=['# 文献调研 · '+data.today,''];
  for(const p of [...selected].map(paper).filter(Boolean)){
    lines.push('## '+md(p.title),'',md(p.journal||'期刊待核实')+' · '+p.date+(p.preprint?' · 预印本':'')+' · [原文](<'+p.url+'>)','',
    '匹配依据 · '+md(Object.values(p.hits).flat().join('、')),'','### 原文摘要','',md(p.abstract||'未取得摘要'),'','### 调研笔记','',md(p.note||'尚未填写'),'');
  }
  download(lines.join('\n'),'文献调研_'+data.today+'.md');
}
function tools(){
  dialog('MCP 工具',`<h3>数据来源</h3><div class="tagline">${data.sources.map(s=>`<span class="tag">${esc(s)}</span>`).join('')}</div>
    <p>${data.mcp?'已检测到 MCP SDK。Crossref 优先经本机 MCP 工具查询，失败时回退到直接连接。实际调用记录可在检索记录中查看。':'当前使用 HTTPS 直连。安装 SDK 可启用 MCP 工具。'}</p>
    <h3>让其他 AI 客户端查询本机文献库</h3><p>在项目目录执行以下命令，获取包含本机绝对路径的 stdio 配置。</p>
    <pre>${data.mcp?'':'python -m pip install -r requirements-mcp.txt\n'}python radar.py client-config</pre>
    <p class="hint">${esc(data.root)}</p><p>可用工具包括文献查询、追踪状态、开始检索、添加到写作队列、准备全文，以及两种数据源检索。</p>
    <h3>接入其他检索工具</h3><p>仅在本地配置可信的 stdio 程序和工具名。参数映射与返回字段详见项目中的 MCP.md。网页不接受可执行命令。</p>
    <button class="soft" data-act="log">查看实际检索记录</button>`);
}

function navigate(target,n=''){
  view=target;topic=n;tab=view==='feed'?(n&&!current().some(p=>p.hits[n]&&!p.preprint)?'all':'journals'):'all';
  $('#q').value='';$('#oa').checked=false;pageSize=30;document.body.classList.remove('open');render();window.scrollTo(0,0);
}
async function action(b){
  const k=b.dataset.key,id=Number(b.closest('[data-id]')?.dataset.id),p=paper(id),act=b.dataset.act;
  switch(act){
    case 'close': $('#modal').close();break;
    case 'menu':document.body.classList.toggle('open');break;
    case 'nav':navigate(k);break;
    case 'topic':navigate('feed',names()[Number(k)]);break;
    case 'stat':navigate('feed');tab=k==='oa'?'journals':k;$('#oa').checked=k==='oa';list();break;
    case 'tab':tab=k;pageSize=30;list();break;
    case 'more':pageSize+=30;list();break;
    case 'detail':details(p);break;
    case 'tools':tools();break;
    case 'settings':settings();break;
    case 'log':log();break;
    case 'newtopic':$('#editTopics').insertAdjacentHTML('beforeend',editorTopic());$$('.tn').at(-1).focus();break;
    case 'remove':b.closest('fieldset').remove();break;
    case 'suggest':{const el=b.closest('fieldset').querySelector('.tw');el.value=[el.value,b.textContent].filter(Boolean).join(', ');b.remove();break;}
    case 'config':case 'configsync':await saveConfig(act==='configsync');break;
    case 'exclude':{
      const dois=$('#dois').value.split(/\n/).map(s=>s.trim()).filter(Boolean);
      if(!dois.length)throw Error('请输入要排除的 DOI');
      const r=await api('exclude',{dois});$('#dois').value='';toast('已排除共 '+r.excluded+' 条');selected.clear();await load();break;}
    case 'sync':b.disabled=true;await api('sync',{});await load();break;
    case 'report':download(await api('report'),'文献追踪日报_'+(data.runs.find(r=>r.finished)?.end||data.today)+'.md');break;
    case 'star':await api('paper',{id,star:!p.star});await load();break;
    case 'save':case 'queue':{
      const state=act==='queue'?'queued':$('#state').value;
      await api('paper',{id,note:$('#note').value,state});$('#modal').close();await load();toast(state==='queued'?'已加入写作队列':'已保存');break;}
    case 'prepare':{
      b.disabled=true;const el=$('#prepareInfo');el.textContent='正在准备全文、图注与可取得的配图…';
      try{
        const r=await api('prepare',{id});
        el.textContent=`已准备 ${r.paragraphs} 条文本，识别 ${r.figures} 张图，缺图 ${r.missing} 张。请核对清单。目录 .radar/reading/${r.pmcid}`;
        if($('#state'))$('#state').value='queued';await load();
      }catch(e){el.textContent=e.message+'。可在出版方核对原文。';}finally{b.disabled=false;}break;}
    case 'clear':selected.clear();render();break;
    case 'compare':compare();break;
    case 'research':research();break;
  }
}
document.addEventListener('click',event=>{
  const b=event.target.closest('[data-act]');if(!b||!data)return;
  action(b).catch(err=>{toast(err.message);if(b.id==='sync')b.disabled=false;});
});
document.addEventListener('change',e=>{
  const v=e.target.dataset.pick;
  if(v){
    if(e.target.checked&&selected.size>=5){e.target.checked=false;toast('一次最多对比 5 篇');return;}
    if(e.target.checked)selected.add(Number(v));else selected.delete(Number(v));render();
  }
});
$('#q').oninput=$('#oa').onchange=$('#sort').onchange=()=>{pageSize=30;if(data)list()};
$('#modal').addEventListener('close',()=>{document.body.append($('#toast'));});
async function load(){
  const seq=++loading;
  clearTimeout(timer);
  try{
    const fresh=await api('library');if(seq!==loading)return;
    data=fresh;
    if(topic&&!names().includes(topic))topic='';
    render();
  }catch(e){
    $('#warning').hidden=false;$('#warning').textContent='本地服务连接失败，请检查追踪程序是否在运行。';
  }finally{
    if(seq===loading)timer=setTimeout(load,data?.busy||data?.runs[0]?.status==='running'?2200:45000);
  }
}
load();
