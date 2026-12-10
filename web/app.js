'use strict';
const $ = id => document.getElementById(id);
const labels = {queued:'排队中',analyzing:'分析中',needs_project:'待选资料',review:'待审核',sent:'已发送',sending:'发送中',send_unknown:'待核实发送',failed:'分析失败',dismissed:'已忽略',resolved:'已处理'};
let state, tasks = [], current = null, selected = null, filter = 'pending', view = 'inbox', dirty = false, prepared = null, polling = false;
function el(tag, className, text) { const node = document.createElement(tag); if(className) node.className = className; if(text !== undefined) node.textContent = text; return node; }
function toast(text) { $('toast').textContent = text; $('toast').hidden = false; clearTimeout(toast.timer); toast.timer = setTimeout(() => $('toast').hidden = true, 5000); }
async function api(path, body) {
  const options = body === undefined ? {} : {method:'POST',headers:{'Content-Type':'application/json','X-Assistant-Token':state.token},body:JSON.stringify(body)};
  const response = await fetch(path, options); const value = await response.json();
  if(!response.ok) throw new Error(value.error || '请求失败'); return value;
}
function action(fn) { return async event => { const button = event.currentTarget; button.disabled = true; try { await fn(event); } catch(e) { toast(e.message); } finally { button.disabled = false; } }; }
function badge(status) { return el('span','badge '+status,labels[status] || status); }
function time(value) { return new Date(value*1000).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}); }
function setView(next) {
  view = next; $('knowledge-view').hidden=next!=='knowledge';$('nav-knowledge').classList.toggle('active',next==='knowledge'); $('inbox-view').hidden = next !== 'inbox'; $('settings-view').hidden = next !== 'settings';
  $('nav-inbox').classList.toggle('active',next==='inbox'); $('nav-settings').classList.toggle('active',next==='settings');
  $('page-title').textContent = next==='inbox' ? '回复审核' : '资料与监听';
  $('page-subtitle').textContent = next==='inbox' ? '让资料提供依据，让你掌握最后一句话。' : '把消息与本地代码、知识文档连接起来。';
  if(next==='knowledge') { $('page-title').textContent='聊天知识库';$('page-subtitle').textContent='本机保存，按需检索，来源可追溯。';$('setup-guide').hidden=true;renderKnowledge().catch(e=>toast(e.message)); }
  if(next==='settings') {renderSetup().catch(e=>toast(e.message));renderSettings();renderMemory().catch(e=>toast(e.message));}
}
function renderStatus() {
  const status = state.status, identity = status.identity;
  $('account-name').textContent = identity.user_name || '个人工作空间';
  const errors = status.listeners.filter(x=>x.error).map(x=>x.error);
  const connecting = status.listeners.some(x=>x.state!=='listening');
  const at=status.listeners.find(x=>x.name==='全部群 @我');
  const atAll=status.listeners.find(x=>x.name==='全部群 @所有人');
  const priv=status.listeners.filter(x=>!x.name.startsWith('全部群 @'));
  $('coverage').textContent='群 @我：'+(at?.state==='listening'?'监听中':state.config.listen_at?'等待连接':'已关闭')+' · @所有人：'+(atAll?.state==='listening'?'监听中':state.config.listen_at?'等待连接':'已关闭')+' · 私聊：'+({all:'任何人',contacts:'指定联系人',off:'已关闭'}[state.config.private_mode])+(state.config.private_mode==='off'?'':priv.length&&priv.every(x=>x.state==='listening')?'（监听中）':'（未就绪）');
  const banner = status.connection_error || errors[0] || (connecting ? '正在连接钉钉消息流，请稍候…' : '');
  $('connection-banner').textContent = banner; $('connection-banner').hidden = !banner;
  $('listeners').replaceChildren(...status.listeners.map(item => {
    const row=el('div','listener',item.name); row.append(el('b','',item.state==='listening'?'监听中':item.state==='stopped'?'已停止':'连接中'));
    if(item.received) row.append(document.createTextNode(' · 已接收 '+item.received+' 条')); return row;
  }));
}
function renderList() {
  $('count-review').textContent = tasks.filter(t=>t.status==='review').length;
  $('count-working').textContent = tasks.filter(t=>['queued','analyzing'].includes(t.status)).length;
  $('count-sent').textContent = tasks.filter(t=>t.status==='sent').length;
  $('nav-count').textContent = tasks.filter(t=>!['sent','dismissed','resolved'].includes(t.status)).length;
  const shown = tasks.filter(t=>filter==='all'||(filter==='sent'?t.status==='sent':!['sent','dismissed','resolved'].includes(t.status)));
  $('task-list').replaceChildren(...shown.map(task=> {
    const button=el('button','task'+(selected===task.id?' selected':''));
    const top=el('div','task-top'); top.append(el('span','task-name',task.sender),badge(task.status));
    const bottom=el('div','task-bottom'); bottom.append(el('span','',task.source==='sample'?'本地试运行':task.kind==='group'?'群提醒':'私聊'),el('span','',time(task.created)));
    button.append(top,el('div','task-text',task.text),bottom);
    button.onclick=action(async()=>{if(dirty&&!confirm('当前草稿尚未保存，切换后放弃修改？'))return; dirty=false; await selectTask(task.id);}); return button;
  }));
  if(!shown.length) { const empty=el('div','empty-state'); empty.append(el('p','','暂时没有待处理消息')); $('task-list').append(empty); }
}
async function selectTask(id) { current=await api('/api/tasks/'+id); selected=id; dirty=false; renderList(); renderDetail(); }
function section(label, content) { const node=el('div'); node.append(el('div','section-label',label),content); return node; }
function renderDetail() {
  if(!current)return;
  const t=current, detail=$('detail'); detail.replaceChildren();
  const head=el('div','detail-header'), title=el('div'); title.append(el('h2','',t.sender),el('small','',(t.source==='sample'?'本地试运行 · 不会发送':t.kind==='group'?'群提醒':'私聊')+' · '+time(t.created))); head.append(title,badge(t.status));
  const body=el('div','detail-body'); body.append(section('原始问题',el('div','original',t.text)));
  if(t.error)body.append(el('div','notice',t.error));
  const project=state.config.projects.find(p=>p.id===t.project_id);
  if(t.status==='analyzing'||t.status==='queued')body.append(el('p','muted','正在匹配资料来源并分析本地内容，通常需要 1～3 分钟。你可以离开页面，任务会继续处理。'));
  if(t.analysis.summary) {
    body.append(section('分析结论'+(project?' · '+project.name:''),el('h3','',t.analysis.summary)));
    body.append(el('div','analysis-text',t.analysis.analysis||''));
    const refs=el('div','evidence-list');
    for(const ref of t.analysis.evidence||[]) { const item=el('div','evidence-item'); item.append(el('code','',ref.path+':'+ref.line),el('p','',ref.reason)); refs.append(item); }
    body.append(refs);
    if(t.analysis.uncertainties?.length) body.append(el('div','uncertainties','仍需核实：\n'+t.analysis.uncertainties.join('\n')));
    const snap=t.snapshot;
    if(snap.conversation_context) {
      const c=snap.conversation_context;const box=el('details');box.append(el('summary','','本次采用的会话上下文'));
      for(const m of [c.current,...(c.quotes||[]),...(c.nearby||[])].filter(Boolean))box.append(el('p','muted',m.relation+' · '+m.sender+' · '+m.time),el('pre','',m.text));
      if(snap.knowledge_query)box.append(el('p','muted','本次知识检索问题'),el('pre','',snap.knowledge_query));
      for(const note of c.notes||[])box.append(el('p','muted',note));body.append(box);
    }
    if(t.analysis.needs_reply===false)body.append(el('p','muted','根据本次分析，无需继续回复。'));
    if(snap.images && snap.images.status!=='none')body.append(el('p',snap.images.status==='ready'?'muted':'uncertainties',snap.images.note));
    if(snap.chat_knowledge?.length) {const k=el('details');k.append(el('summary','','本次交给 Codex 的历史知识片段'));for(const item of snap.chat_knowledge)k.append(el('p','muted',(item.sender||'历史来源')+' · '+item.timestamp),el('pre','',item.body));body.append(k);}
    if(snap.path) {
    for(const source of snap.sources||[snap])body.append(el('p','muted',(source.name?source.name+' · ':'')+(source.kind==='knowledge'?'本地知识库 · '+source.basis:'本地代码 · '+(source.branch||'未知分支')+' · '+(source.commit?.slice(0,9)||'无提交信息')+(source.dirty===null?' · 修改状态未知':source.dirty?' · 含未提交改动':'')+'。不代表线上部署版本。')));
    const excerpts=el('details'); excerpts.append(el('summary','','查看检索到的资料片段'));
    for(const x of snap.excerpts||[])excerpts.append(el('h3','',x.path),el('pre','',x.code)); body.append(excerpts);
    } else { body.append(el('p','muted',snap.basis||'未检索代码')); }
  }
  if(t.draft) {
    const area=el('div','draft-area'); area.append(el('div','section-label','回复草稿 · 可修改后发送'));
    const input=el('textarea'); input.id='draft-input'; input.value=t.draft; input.setAttribute('aria-label','回复草稿'); input.disabled=t.status!=='review'; input.oninput=()=>dirty=true; area.append(input);
    const actions=el('div','actions');
    if(t.status==='review') {
      const save=el('button','secondary push-left','保存草稿'); save.onclick=action(saveDraft);
      const send=el('button','primary',t.source==='sample'?'试运行不可发送':'审核并发送'); send.disabled=t.source==='sample';
      send.onclick=action(async()=>{ await saveDraft(); prepared={id:current.id,version:current.version}; $('send-target').textContent=(current.kind==='group'?'群聊':'私聊')+' · '+current.sender+' · 目标 '+current.target; $('send-preview').textContent=current.draft; $('send-dialog').showModal(); }); actions.append(save,send);
    }
    area.append(actions); body.append(area);
  }
  if(['review','failed','needs_project','queued','resolved'].includes(t.status)) {
    const row=el('div','actions'), select=el('select'); select.setAttribute('aria-label','选择分析项目');
    const automatic=el('option','','自动匹配资料来源'); automatic.value=''; select.append(automatic);
    for(const p of state.config.projects){const option=el('option','',p.name);option.value=p.id;select.append(option);}select.value=t.project_id;
    const analyze=el('button','secondary','重新分析'); analyze.onclick=action(async()=>{if(dirty&&!confirm('重新分析将覆盖未保存的草稿，继续？'))return;current=await api('/api/tasks/'+t.id+'/analyze',{version:t.version,project_id:select.value});dirty=false;renderDetail();await refresh();}); row.append(select,analyze);body.append(row);
  }
  if(['review','failed','needs_project','queued','analyzing'].includes(t.status)) {
    const actions=el('div','actions'), dismiss=el('button','danger','忽略这条消息'); dismiss.onclick=action(async()=>{current=await api('/api/tasks/'+t.id+'/dismiss',{version:t.version});dirty=false;renderDetail();await refresh();});actions.append(dismiss);body.append(actions);
  }
  detail.append(head,body);
}
async function saveDraft() {
  const text=$('draft-input').value;
  if(text!==current.draft)current=await api('/api/tasks/'+current.id+'/draft',{version:current.version,text});
  dirty=false;
  renderDetail();
}
function field(label,value,kind='input') {const wrap=el('label','',label), input=el(kind);input.value=value||'';if(kind==='textarea')input.rows=2;wrap.append(input);return [wrap,input];}
function projectCard(project) {
  const card=el('div','project-card');card.dataset.id=project.id;
  const top=el('div','config-row-head wide');top.append(el('h3','',project.name||'新资料来源'));
  const remove=el('button','danger','移除');remove.onclick=()=>card.remove();top.append(remove);card.append(top);
  const typeLabel=el('label','','资料类型'), type=el('select');type.dataset.key='kind';
  for(const [value,label] of [['code','代码仓库'],['knowledge','本地知识库']]){const option=el('option','',label);option.value=value;type.append(option);}type.value=project.kind||'code';typeLabel.append(type);card.append(typeLabel);
  const hint=el('p','muted wide');const updateHint=()=>hint.textContent=type.value==='knowledge'?'检索文件夹及子目录中的 Markdown、TXT 文档，无需 Git。暂不解析 PDF、Word 或图片。':'检索本地代码与相关说明，记录 Git 分支和提交信息。';type.onchange=updateHint;updateHint();card.append(hint);
  for(const [key,title,kind] of [['name','来源名称','input'],['path','本地文件夹','input'],['description','业务描述','textarea'],['keywords','匹配关键词（用逗号分隔）','input']]) {
    const [wrap,input]=field(title,key==='keywords'?(project.keywords||[]).join('，'):project[key],kind);input.dataset.key=key;
    if(key==='path') {
      const row=el('div','directory-field'), pick=el('button','secondary','选择目录');pick.type='button';
      pick.onclick=action(async()=>{const result=await api('/api/directories/select',{initial:input.value});if(result.path&&input.isConnected){input.value=result.path;toast('目录已填入，点击保存配置后生效');}});
      row.append(input,pick);wrap.append(row);
    }
    if(key==='description'||key==='keywords')wrap.classList.add('wide');card.append(wrap);
  }return card;
}
function contactRow(contact) {const row=el('div','contact-row');for(const [key,title] of [['name','联系人名称'],['user_id','钉钉 userId']]){const [wrap,input]=field(title,contact[key]);input.dataset.key=key;row.append(wrap);}const remove=el('button','danger','移除');remove.onclick=()=>{row.remove();$('no-contacts').hidden=!!$('contacts').children.length;};row.append(remove);return row;}
function renderSettings() {
  const c=state.config;$('memory-enabled').checked=c.memory_enabled;$('private-mode').value=c.private_mode;$('contacts-card').hidden=c.private_mode!=='contacts';$('listen-at').checked=c.listen_at;$('notifications').checked=c.notifications;$('assistant-avatar').checked=c.assistant_avatar;$('profile').value=c.profile;$('model').value=c.model;
  $('projects').replaceChildren(...c.projects.map(projectCard));$('contacts').replaceChildren(...c.contacts.map(contactRow));$('no-contacts').hidden=!!c.contacts.length;renderStatus();
}
async function refresh() {
  if(polling)return;polling=true;
  try {
    const [next,list]=await Promise.all([api('/api/state'),api('/api/tasks')]);state=next;tasks=list;renderStatus();renderList();
    const changed=selected&&tasks.find(t=>t.id===selected);
    if(changed&&current&&changed.version!==current.version&&!dirty&&!$('send-dialog').open)await selectTask(selected);
  }finally{polling=false;}
}
$('nav-inbox').onclick=()=>setView('inbox');$('nav-settings').onclick=()=>setView('settings');
$('filter').onchange=()=>{filter=$('filter').value;renderList();};
$('sample-open').onclick=()=>$('sample-dialog').showModal();$('sample-cancel').onclick=()=>$('sample-dialog').close();
$('sample-form').onsubmit=async event=>{event.preventDefault();const button=event.submitter;button.disabled=true;try{const task=await api('/api/sample',{text:$('sample-text').value});$('sample-dialog').close();setView('inbox');await refresh();await selectTask(task.id);}catch(e){toast(e.message);}finally{button.disabled=false;}};
$('send-cancel').onclick=()=>$('send-dialog').close();
$('send-confirm').onclick=action(async()=>{if(!prepared)return;current=await api('/api/tasks/'+prepared.id+'/send',{version:prepared.version,confirmed:true});prepared=null;$('send-dialog').close();renderDetail();await refresh();toast(current.status==='sent'?'回复已发送':'发送结果需到钉钉核实，请勿重复发送');});
$('add-project').onclick=()=>$('projects').append(projectCard({id:'project_'+Date.now(),keywords:[]}));
$('private-mode').onchange=()=>{$('contacts-card').hidden=$('private-mode').value!=='contacts';};
$('add-contact').onclick=()=>{$('contacts').append(contactRow({}));$('no-contacts').hidden=true;};
$('save-settings').onclick=action(async()=>{
  const projects=[...$('projects').children].map(card=>{const p={id:card.dataset.id};for(const input of card.querySelectorAll('[data-key]'))p[input.dataset.key]=input.dataset.key==='keywords'?input.value.split(/[,，]/).map(s=>s.trim()).filter(Boolean):input.value.trim();return p;});
  const contacts=[...$('contacts').children].map(row=>Object.fromEntries([...row.querySelectorAll('[data-key]')].map(input=>[input.dataset.key,input.value.trim()])));
  state.config=await api('/api/config',{...state.config,projects,contacts,memory_enabled:$('memory-enabled').checked,private_mode:$('private-mode').value,profile:$('profile').value.trim(),model:$('model').value.trim(),listen_at:$('listen-at').checked,notifications:$('notifications').checked,assistant_avatar:$('assistant-avatar').checked});toast('配置已保存，提醒设置立即生效');
});
$('reconnect').onclick=action(async()=>{await api('/api/reconnect',{});toast('正在重新连接钉钉');});
async function openLinkedTask() {
  const id=location.hash.slice(1);
  if(!/^[0-9a-f-]{36}$/.test(id))return;
  if(dirty&&!confirm('当前草稿尚未保存，打开提醒任务后放弃修改？'))return;
  setView('inbox');await selectTask(id);
}
window.addEventListener('hashchange',()=>{
  if(location.hash==='#setup') {setView('settings');renderSetup().catch(e=>toast(e.message));}
  else openLinkedTask().catch(e=>toast(e.message));
});
async function renderSetup() {
  const setup=await api('/api/setup');
  renderAuth(setup.auth);
  renderCodexAuth(setup.codex_auth);
  $('setup-guide').hidden=view==='knowledge' || view!=='settings' && setup.dependencies_ready && state.config.projects.length>0 && location.hash!=='#setup';
  $('setup-dependencies').textContent=setup.dependencies.map(x=>x.name+'：'+(x.installed?(x.bundled?'已内置':'已找到命令'):(x.optional?'可选，未安装也可使用':'未安装或安装包不完整'))).join(' · ');
}
function renderAuth(auth) {
  $('dws-auth-status').textContent=auth.message+(auth.account.user_name?' 当前账号：'+auth.account.user_name+' · '+(auth.account.corp_name||''): '');
  $('dws-login').disabled=auth.busy||auth.status==='pending';$('dws-check').disabled=auth.busy||auth.status==='pending';
  $('dws-cancel').hidden=auth.status!=='pending';
  $('dws-login').textContent=auth.status==='pending'?'等待授权…':auth.status==='authenticated'?'重新登录钉钉':auth.status==='unchecked'?'登录钉钉':'重新登录 / 重试';
  $('dws-listener-status').textContent=state.status.connection_error?'监听尚未就绪：'+state.status.connection_error:'账号授权和监听状态独立；请在资料与监听中保存范围，并查看连接状态。';
  clearTimeout(renderAuth.timer);
  if(auth.busy||auth.status==='pending')renderAuth.timer=setTimeout(()=>renderSetup().catch(e=>toast(e.message)),1500);
}
async function startDwsAuth(actionName) {
  try {renderAuth(await api('/api/auth',{action:actionName}));}
  catch(e) {toast(e.message);await renderSetup();}
}
$('dws-login').onclick=()=>startDwsAuth('login');
$('dws-check').onclick=()=>startDwsAuth('check');
$('dws-cancel').onclick=()=>startDwsAuth('cancel');
function renderCodexAuth(auth) {
  $('codex-auth-status').textContent=auth.message;
  const busy=auth.busy||auth.status==='pending';
  $('codex-login').disabled=busy;$('codex-check').disabled=busy;
  const checking=busy&&auth.action==='check';
  const authenticated=auth.status==='authenticated';
  $('codex-cancel').hidden=auth.status!=='pending'||checking;
  $('codex-login').hidden=checking||auth.status==='unchecked';
  $('codex-login').textContent=busy?'等待登录…':authenticated?'切换账号':'登录 / 重试';
  $('codex-login').className=authenticated?'secondary':'primary';
  $('codex-check').textContent=checking?'正在检查本机登录…':'重新检查登录';
  clearTimeout(renderCodexAuth.timer);
  if(busy)renderCodexAuth.timer=setTimeout(()=>renderSetup().catch(e=>toast(e.message)),1500);
}
async function startCodexAuth(actionName) {
  try {renderCodexAuth(await api('/api/codex-auth',{action:actionName}));}
  catch(e) {toast(e.message);await renderSetup();}
}
$('codex-login').onclick=()=>startCodexAuth('login');
$('codex-check').onclick=()=>startCodexAuth('check');
$('codex-cancel').onclick=()=>startCodexAuth('cancel');
$('setup-refresh').onclick=action(renderSetup);
$('setup-settings').onclick=()=>{
  setView('settings');
  requestAnimationFrame(()=>$('settings-view').scrollIntoView({
    behavior:window.matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth',
    block:'start'
  }));
};
refresh().then(async()=>{await renderSetup();if(location.hash!=='#setup')await openLinkedTask();else setView('settings');}).catch(e=>toast(e.message));setInterval(()=>refresh().catch(()=>{$('connection-banner').textContent='本地服务暂时无法连接，请检查后台服务是否运行。';$('connection-banner').hidden=false;}),4000);

let styleDirty=false,styleVersion=0,styleProfile='';
$('style-summary').oninput=()=>{styleDirty=true;};
async function renderMemory() {
  const data=await api('/api/memory');
  const style=data.style||{};
  const history=data.style_history||{};
  const historyBusy=history.status==='running';
  $('style-history-init').disabled=historyBusy||data.style_updating||!data.style_enabled;
  $('style-history-retry').disabled=!['failed','paused'].includes(history.status)||!data.style_enabled;
  $('style-history-status').textContent=history.status?({running:'正在读取历史',complete:'历史筛选完成',failed:'初始化未完成',paused:'初始化已暂停'}[history.status]||history.status)+'：已扫描 '+(history.scanned||0)+' 条，选取 '+(history.accepted||0)+' 条。'+(history.limit_reached?'已达到本轮读取或样本上限。':'')+(history.error||''):'';

  if(styleProfile!==data.style_profile){styleDirty=false;styleProfile=data.style_profile||'';}
  if(!styleDirty){$('style-summary').value=style.summary||'';styleVersion=style.updated||0;}
  $('style-status').textContent=(!data.style_enabled?'学习已暂停。 ':data.style_updating?'正在更新… ':style.error||'')+' 每24小时检查，有新增样本才更新。'+(style.updated?' 最近更新：'+new Date(style.updated*1000).toLocaleString():'');
  $('style-update').disabled=!!data.style_updating||!data.style_enabled;

  const learned=data.samples.filter(s=>['learned','historical'].includes(s.status)).length;
  $('memory-status').textContent=data.status+' 已学习 '+learned+' 条，待确认 '+(data.samples.length-learned)+' 条（最多展示最近 200 条）。';
  $('memory-samples').replaceChildren(...data.samples.map(sample=>{
    const card=el('div','original');
    card.append(el('h3','',(sample.kind==='group'?'群聊':'私聊')+' · '+sample.sender+' · '+(sample.status==='historical'?'历史风格样本':sample.status==='learned'?'已学习':'待确认回复关系')),
      el('p','','原消息：'+sample.question),el('p','','我的回复：'+sample.reply));
    const row=el('div','actions');
    if(sample.status==='pending') {
      const confirm=el('button','secondary','确实是在回复此消息，加入学习');
      confirm.onclick=action(async()=>{await api('/api/memory',{action:'confirm',id:sample.id});await renderMemory();});row.append(confirm);
    }
    const remove=el('button','danger','删除样本');remove.onclick=action(async()=>{await api('/api/memory',{action:'remove',id:sample.id});await renderMemory();});row.append(remove);card.append(row);return card;
  }));
  if(!data.samples.length)$('memory-samples').append(el('p','muted','尚无样本。开启后会从新发送的相关回复开始学习，未发送草稿不会纳入。'));
}
$('style-history-init').onclick=action(async()=>{await api('/api/memory',{action:'initialize_style',start:$('style-history-start').value});await renderMemory();});
$('style-history-retry').onclick=action(async()=>{await api('/api/memory',{action:'retry_style'});await renderMemory();});
$('style-save').onclick=action(async()=>{const text=$('style-summary').value;const saved=await api('/api/memory',{action:'save_style',text,updated:styleVersion,profile:styleProfile});styleDirty=$('style-summary').value!==text;styleVersion=saved.style.updated;await renderMemory();toast('回复风格已保存');});
$('style-update').onclick=action(async()=>{await api('/api/memory',{action:'summarize'});toast('已请求更新风格，完成后自动展示');await renderMemory();});
$('memory-refresh').onclick=action(renderMemory);
$('memory-sync').onclick=action(async()=>{await api('/api/memory',{action:'sync'});toast('已开始检查，稍后刷新样本');});
$('memory-clear').onclick=action(async()=>{if(!confirm('清空所有回复样本？将从现在重新积累，不恢复旧样本。'))return;await api('/api/memory',{action:'clear'});await renderMemory();});

function knowledgeDuration(seconds) {
  if(!Number.isFinite(seconds))return '暂不可用';
  const n=Math.max(0,Math.ceil(seconds));
  if(n<60)return n+' 秒';
  if(n<3600)return Math.ceil(n/60)+' 分钟';
  return Math.floor(n/3600)+' 小时 '+Math.ceil(n%3600/60)+' 分钟';
}
function knowledgeBar(title, metric={}, status='running', note='', complete=false) {
  const row=el('div','knowledge-progress-row');
  const known=Number.isFinite(metric.total)&&metric.total>0;
  const done=metric.done||0;
  const pct=complete?100:known?Math.min(100,done/metric.total*100):null;
  row.append(el('strong','',title),el('span','knowledge-progress-count',known?done+' / '+metric.total+' 条 · '+pct.toFixed(1)+'%':'已处理 '+done+' 条 · '+(complete?'阶段完成':'总量尚未确定')));
  const bar=el('progress');bar.max=100;bar.setAttribute('aria-label',title);
  if(pct!==null)bar.value=pct;else if(status!=='running')bar.value=0;
  row.append(bar);
  let eta=complete?'阶段完成':status==='paused'?'已暂停，恢复后重新估算':status==='failed'?'等待重试，暂不估算':status==='waiting'?'等待开始 / 授权，暂不估算':status==='retry'?'正在重试，暂不估算':!known?'剩余时间暂无法估算（总量未知）':Number.isFinite(metric.eta_seconds)?'预计剩余约 '+knowledgeDuration(metric.eta_seconds):'剩余时间估算中';
  const speed=metric.rate_per_minute&&status==='running'?'约 '+Math.round(metric.rate_per_minute)+' 条 / 分钟 · ':'';
  row.append(el('p','muted',speed+eta+(note?' · '+note:'')));return row;
}
let knowledgeOffset=0, knowledgeRows=[], knowledgeDirty=false, knowledgeLoading=false;
for(const id of ['knowledge-enabled','knowledge-share'])$(id).onchange=()=>{knowledgeDirty=true;};
$('nav-knowledge').onclick=()=>setView('knowledge');
async function renderKnowledge(){
  if(knowledgeLoading)return;
  knowledgeLoading=true;
  try {
  const data=await api('/api/chat-knowledge?q='+encodeURIComponent($('knowledge-search').value)+'&offset='+knowledgeOffset);
  if(!knowledgeDirty){$('knowledge-enabled').checked=data.enabled;$('knowledge-share').checked=data.share;}
  $('knowledge-storage').textContent='已保存 '+data.stats.count+' 条 · 数据库 '+(data.stats.bytes/1024/1024).toFixed(2)+' MB · 本机目录：'+data.stats.path+' · '+data.incremental;
  const j=data.job, names={idle:'尚未初始化',running:'导入中',paused:'已暂停，可继续',failed:'导入未完成，可重试',complete:'已完成所选范围内接口返回的数据'};
  const retrySeconds=Math.max(0,Math.ceil((j.next_retry_at||0)-Date.now()/1000));
  const retry=j.status==='running'&&j.next_retry_at ? '正在重试 '+j.retry_attempt+'/'+j.retry_limit+(retrySeconds ? '，约 '+retrySeconds+' 秒后重试当前页' : '，正在重新读取当前页') : '';
  $('knowledge-progress').textContent=(retry||names[j.status]||j.status)+'；已扫描 '+(j.scanned||0)+' 条，保存 '+(j.stored||0)+' 条，过滤 '+(j.filtered||0)+' 条，重复 '+(j.duplicates||0)+' 条，无可读正文跳过 '+(j.skipped_no_text||0)+' 条。'+(j.error||'');
  $('knowledge-init').disabled=j.status==='running';
  $('knowledge-pause').disabled=j.status!=='running';
  $('knowledge-resume').disabled=!['paused','failed'].includes(j.status);
  const ts=data.topic_status||{};
  $('knowledge-topic-status').textContent='已整理 '+(ts.count||0)+' 个问题 · '+(ts.pending||0)+' 条业务上下文待总结 · '+(!data.share?'未开启 Codex 引用，仅本地保存':ts.active?'正在聚类总结':ts.error||'自动分批整理')+'。';
  $('knowledge-summarize').disabled=!data.share||ts.active;
  const rb=data.rebuild||{}, rebuilding=['running','paused','failed'].includes(rb.status);
  $('knowledge-rebuild-status').textContent='当前策略 '+(rb.current_version||'')+' · 已应用 '+(rb.applied_version||'')+' · '+(rb.needs_rebuild?'可按最新策略重建':'已使用最新策略')+'。'+({idle:'尚未重建',running:'重建中，旧库仍可使用',paused:'已暂停',failed:'重建中断',complete:'重建完成，已切换'}[rb.status]||'')+'；'+({replay:'正在筛选本地来源',summarize:'正在 AI 聚类与证据检查',complete:'新知识已切换'}[rb.phase]||'')+'。'+(rb.error||'');
  const elapsed=(job)=>job.started?'历时 '+knowledgeDuration((job.finished||Date.now()/1000)-job.started)+'（含暂停与等待）':job.status==='idle'?'尚未开始':'旧任务未记录开始时间';
  const importStatus=retry?'retry':j.status==='idle'?'waiting':j.status;
  const summaryStatus=!data.share||rebuilding?'waiting':ts.error?'retry':'running';
  $('knowledge-import-bars').replaceChildren(
    knowledgeBar('1. 读取历史与筛选入库',j.progress||{done:j.scanned||0},importStatus,elapsed(j),j.status==='complete'),
    knowledgeBar('2. AI 聚类与证据检查',ts.progress||{},summaryStatus,rebuilding?'当前由独立重建任务处理':'按当前已发现上下文统计，后续消息会增加总量',j.status==='complete'&&!ts.pending&&!ts.active&&!rebuilding)
  );
  const rbStatus=rb.status==='idle'?'waiting':!data.share&&rb.status==='running'?'waiting':rb.error||rb.retry_at>Date.now()/1000?'retry':rb.status;
  $('knowledge-rebuild-bars').replaceChildren(
    knowledgeBar('1. 来源重放与筛选',rb.progress||{done:rb.processed||0,total:rb.total},rbStatus,elapsed(rb),rb.status==='complete'||rb.phase==='summarize'&&rb.processed>=rb.total),
    knowledgeBar('2. AI 聚类与证据检查',rb.summary_progress||{},rb.phase==='replay'?'waiting':rbStatus,rb.phase==='replay'?'来源尚在处理，当前数量不是最终总量':'预计时间仅对应本阶段，全部完成后切换',rb.status==='complete')
  );
  $('knowledge-rebuild').disabled=!data.share||(rebuilding&&rb.version===rb.current_version);
  $('knowledge-rebuild-pause').disabled=rb.status!=='running';
  $('knowledge-rebuild-resume').disabled=!data.share||!['paused','failed'].includes(rb.status);
  const byTopic=$('knowledge-mode').value==='topics';
  knowledgeRows=byTopic?(data.topics||[]):data.entries;
  if(byTopic){
    $('knowledge-items').replaceChildren(...knowledgeRows.map(item=>{
      const card=el('article','settings-card');card.append(el('p','muted',({confirmed:'有原文支持的历史结论',tentative:'待验证推测，不用于直接回答',open:'尚未解决，不用于直接回答',noise:'非知识内容'}[item.knowledge_type]||'待重新检查证据')),el('h3','',item.title),el('p','muted','会话 '+item.target+' · '+item.sources.length+' 条来源 · 更新 '+item.timestamp));
      for(const [key,label] of [['background','问题背景'],['conclusion','当前历史结论'],['unresolved','待核实事项'],['changes','结论变化']])if(item[key])card.append(el('h4','',label),el('pre','',item[key]));
      if(item.facts?.length){const facts=el('details');facts.append(el('summary','','查看结论依据'));for(const fact of item.facts){facts.append(el('p','',fact.text));for(const e of fact.evidence)facts.append(el('p','muted','消息 '+e.message_id),el('pre','',e.quote));}card.append(facts);}
      const sources=el('details');sources.append(el('summary','','查看原消息来源'));
      for(const source of item.sources)sources.append(el('p','muted',(source.sender||'聊天来源')+' · '+source.timestamp+' · 消息 '+source.key),el('pre','',source.text));
      card.append(sources);
      if(item.related?.length){card.append(el('h4','','其他会话相关问题（候选，未合并）'));for(const related of item.related){const link=el('button','secondary',related.title);link.onclick=action(async()=>{$('knowledge-search').value=related.title;knowledgeOffset=0;await renderKnowledge();});card.append(link);}}
      const remove=el('button','danger','删除问题知识');remove.onclick=action(async()=>{if(!confirm('删除此问题及其已关联的知识来源？重新导入这些消息不会恢复。'))return;await api('/api/chat-knowledge',{action:'remove',id:item.id});await renderKnowledge();});card.append(remove);return card;
    }));
    if(!knowledgeRows.length)$('knowledge-items').append(el('p','muted','暂无匹配的问题总结，可查看原知识片段；待总结消息会在后台分批整理。'));
    $('knowledge-prev').disabled=knowledgeOffset===0;$('knowledge-next').disabled=knowledgeRows.length<50;
    return;
  }
  $('knowledge-items').replaceChildren(...data.entries.map(item=>{
    const card=el('article','settings-card');card.append(el('h3','',item.sender||'聊天来源'),el('p','muted',(item.kind==='group'?'群聊':'私聊')+' · '+item.timestamp+' · 会话 '+item.target+' · 消息 '+item.message_id),el('pre','',item.body));
    const remove=el('button','danger','删除知识');remove.onclick=action(async()=>{if(!confirm('删除此知识片段？再次导入同一消息不会恢复。'))return;await api('/api/chat-knowledge',{action:'remove',id:item.id});await renderKnowledge();});card.append(remove);return card;
  }));
  if(!data.entries.length)$('knowledge-items').append(el('p','muted','没有匹配的知识条目。'));
  $('knowledge-prev').disabled=knowledgeOffset===0;$('knowledge-next').disabled=data.entries.length<50;
  } finally {knowledgeLoading=false;}
}
$('knowledge-save').onclick=action(async()=>{state.config=await api('/api/config',{...state.config,knowledge_enabled:$('knowledge-enabled').checked,knowledge_share:$('knowledge-share').checked});knowledgeDirty=false;toast('知识库设置已保存');await renderKnowledge();});
$('knowledge-refresh').onclick=action(renderKnowledge);
$('knowledge-mode').onchange=action(async()=>{knowledgeOffset=0;await renderKnowledge();});
$('knowledge-summarize').onclick=action(async()=>{await api('/api/chat-knowledge',{action:'summarize'});await renderKnowledge();});
$('knowledge-find').onclick=action(async()=>{knowledgeOffset=0;await renderKnowledge();});
$('knowledge-prev').onclick=action(async()=>{knowledgeOffset=Math.max(0,knowledgeOffset-50);await renderKnowledge();});
$('knowledge-next').onclick=action(async()=>{knowledgeOffset+=50;await renderKnowledge();});
for(const [id,command] of [['knowledge-init','initialize'],['knowledge-pause','pause'],['knowledge-resume','resume']])$(id).onclick=action(async()=>{await api('/api/chat-knowledge',{action:command,start:$('knowledge-start').value});await renderKnowledge();});
$('knowledge-export').onclick=()=>{const blob=new Blob([JSON.stringify(knowledgeRows,null,2)],{type:'application/json'}),url=URL.createObjectURL(blob),a=el('a');a.href=url;a.download='chat-knowledge.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);};
setInterval(()=>{if(view==='knowledge')renderKnowledge().catch(()=>{});},3000);

setInterval(()=>{if(view==='settings')renderMemory().catch(()=>{});},10000);

for(const [id,command] of [['knowledge-rebuild','rebuild'],['knowledge-rebuild-pause','rebuild_pause'],['knowledge-rebuild-resume','rebuild_resume']])$(id).onclick=action(async()=>{await api('/api/chat-knowledge',{action:command});await renderKnowledge();});
