'use strict';
const $ = id => document.getElementById(id);
const labels = {action_ready:'待开始处理',action_running:'处理中',action_done:'处理完成 · 待审阅',action_blocked:'需要补充',action_replied:'已回复 · 待继续',action_failed:'处理未完成',queued:'排队中',analyzing:'分析中',needs_project:'待选资料',review:'待审核',sent:'已发送',sending:'发送中',send_unknown:'待核实发送',failed:'分析失败',dismissed:'已忽略',resolved:'已处理'};
let capabilityData=null;
let state, tasks = [], current = null, selected = null, filter = 'pending', view = 'inbox', dirty = false, prepared = null, polling = false;
function el(tag, className, text) { const node = document.createElement(tag); if(className) node.className = className; if(text !== undefined) node.textContent = text; return node; }
function toast(text) { $('toast').textContent = text; $('toast').hidden = false; clearTimeout(toast.timer); toast.timer = setTimeout(() => $('toast').hidden = true, 5000); }
async function api(path, body) {
  const options = body === undefined ? {} : {method:'POST',headers:{'Content-Type':'application/json','X-Assistant-Token':state.token},body:JSON.stringify(body)};
  const response = await fetch(path, options); const value = await response.json();
  if(!response.ok) throw new Error(value.error || '请求失败'); return value;
}
function action(fn) { return async event => { const button = event.currentTarget; button.disabled = true; try { await fn(event); } catch(e) { toast(e.message); } finally { button.disabled = false; } }; }
function taskBadge(task) {
  const node=badge(task.status);
  if(task.scheduling)node.textContent=task.scheduling;
  return node;
}
function badge(status) { return el('span','badge '+status,labels[status] || status); }
function time(value) { return new Date(value*1000).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}); }
function setView(next, updateRoute=true) {
  if(!['inbox','settings','knowledge','capabilities'].includes(next))next='inbox';
  if(updateRoute && location.hash!=='#'+next)history.pushState(null,'','#'+next);
  $('capabilities-view').hidden=next!=='capabilities';$('nav-capabilities').classList.toggle('active',next==='capabilities');
  view = next; $('knowledge-view').hidden=next!=='knowledge';$('nav-knowledge').classList.toggle('active',next==='knowledge'); $('inbox-view').hidden = next !== 'inbox'; $('settings-view').hidden = next !== 'settings';
  $('nav-inbox').classList.toggle('active',next==='inbox'); $('nav-settings').classList.toggle('active',next==='settings');
  $('page-title').textContent = next==='inbox' ? '回复审核' : '资料与监听';
  $('page-subtitle').textContent = next==='inbox' ? '让资料提供依据，让你掌握最后一句话。' : '把消息与本地代码、知识文档连接起来。';
  if(next==='knowledge') { $('page-title').textContent='聊天知识库';$('page-subtitle').textContent='本机保存，按需检索，来源可追溯。';$('setup-guide').hidden=true;renderKnowledge().catch(e=>toast(e.message)); }
  if(next==='capabilities') { $('page-title').textContent='能力管理';$('page-subtitle').textContent='读取本机 Codex 配置，无需重复维护工具连接。';$('setup-guide').hidden=true;loadCapabilities().catch(e=>toast(e.message)); }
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
  $('count-review').textContent = tasks.filter(t=>['review','action_ready','action_done','action_failed','action_blocked'].includes(t.status)).length;
  $('count-working').textContent = tasks.filter(t=>['queued','analyzing','action_running'].includes(t.status)).length;
  $('count-sent').textContent = tasks.reduce((n,t)=>n+(t.reply_count||0)+Number(t.status==='sent'),0);
  $('nav-count').textContent = tasks.filter(t=>!['sent','dismissed','resolved'].includes(t.status)).length;
  const shown = tasks.filter(t=>filter==='all'||(filter==='sent'?(t.status==='sent'||t.reply_count>0):!['sent','dismissed','resolved'].includes(t.status)));
  $('task-list').replaceChildren(...shown.map(task=> {
    const button=el('button','task'+(selected===task.id?' selected':''));
    const top=el('div','task-top'); top.append(el('span','task-name',task.sender),taskBadge(task));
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
  const head=el('div','detail-header'), title=el('div'); title.append(el('h2','',t.sender),el('small','',(t.source==='sample'?'本地试运行 · 不会发送':t.kind==='group'?'群提醒':'私聊')+' · '+time(t.created))); head.append(title,taskBadge(t));
  const body=el('div','detail-body'); const parts=t.snapshot?.batch;
  if(parts?.length) {
    const messages=el('div','original');
    for(const part of parts)messages.append(el('div','',time(part.created)+'  '+part.text));
    body.append(section('原始问题 · 已合并 '+parts.length+' 条连续消息',messages));
  } else body.append(section('原始问题',el('div','original',t.text)));
  const decision=t.snapshot?.rule_decision;
  const preview=t.source==='sample'&&t.snapshot?.rule_preview;
  if(preview)body.append(el('p','notice','私聊模拟 · '+preview.name+' · '+(preview.inquiry?'审批意图不明确，仅核查并生成草稿':preview.reply?'可模拟自动回复，实际发送仍需校验':'无自动回复授权')+'。仅只读核查，不提交审批或发送消息。'));
  else if(t.analysis?.action_plan?.owner_review_stage==='check')body.append(el('p','muted','服务配置直查 · 只读核对审核列表和详情，不提交或发送消息'));
  else if(t.analysis?.action_plan?.owner_review_stage)body.append(el('p','muted','本轮由本人发起服务配置审核 · 仅处理当前申请，不发布或代发回复'));
  else if(decision)body.append(el('p','notice','处理规则：'+({auto:'自动处理',answer:'自动应答',ignore:'直接忽略',manual:'人工确认'}[decision.mode]||'人工确认')+' · '+decision.reason));
  const timing=t.snapshot?.rule_timing;
  if(timing?.events?.length){
    const log=el('details');
    log.append(el('summary','muted','匹配前 '+timing.before+' 秒 · 规则匹配 '+timing.seconds+' 秒'+(t.snapshot.reused_rule_goal?' · 已复用处理目标':'')));
    for(const step of timing.events)log.append(el('p','muted','第 '+step.at+' 秒 · '+step.stage));
    body.append(log);
  }
  const delivery=t.snapshot?.automatic_delivery;
  if(t.status==='action_replied'&&delivery?.send_uuid&&delivery.send_uuid===t.reply_history?.at(-1)?.send_uuid)
    body.append(el('p','notice',delivery.kind==='clarification'?'已自动追问 · 等待补充':'已自动回复已核实的部分 · 待办保留'));
  else if(delivery&&t.status==='sent')body.append(el('p','notice',t.snapshot.previous_turn?'连续对话 · 已自动回复':'免审核规则 · 已自动回复'));
  else if(decision?.auto_reply&&decision.question_rule&&['action_ready','action_running'].includes(t.status)&&t.analysis.action_plan?.execution_mode!=='manual')
    body.append(el('p','notice','正在只读核查。缺少必要信息时可自动追问，业务操作仍需人工确认。'));
  else if(decision?.auto_reply&&['action_ready','action_running'].includes(t.status)&&t.analysis.action_plan?.execution_mode!=='manual')body.append(el('p','notice','免审核自动回复已开启，核查通过后将直接回复原会话。'));
  if(t.error&&t.status!=='action_failed')body.append(el('div','notice',t.error));
  if(t.analysis.action_plan)renderAction(t,body);
  const project=state.config.projects.find(p=>p.id===t.project_id);
  if(t.status==='analyzing'||t.status==='queued')body.append(el('p','muted',t.scheduling || (t.status==='queued'?'等待空闲处理位。':'正在分析消息与关联资料。')));
  if(t.analysis.summary&&!t.analysis.action_plan) {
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
    if(t.analysis.needs_reply===false&&!t.analysis.action_plan)body.append(el('p','muted','根据本次分析，无需继续回复。'));
    if(snap.images && snap.images.status!=='none')body.append(el('p',snap.images.status==='ready'?'muted':'uncertainties',snap.images.note));
    if(snap.chat_knowledge?.length) {const k=el('details');k.append(el('summary','','本次交给 Codex 的历史知识片段'));for(const item of snap.chat_knowledge)k.append(el('p','muted',(item.sender||'历史来源')+' · '+item.timestamp),el('pre','',item.body));body.append(k);}
    if(snap.path) {
    for(const source of snap.sources||[snap])body.append(el('p','muted',(source.name?source.name+' · ':'')+(source.kind==='knowledge'?'本地知识库 · '+source.basis:'本地代码 · '+(source.branch||'未知分支')+' · '+(source.commit?.slice(0,9)||'无提交信息')+(source.dirty===null?' · 修改状态未知':source.dirty?' · 含未提交改动':'')+'。不代表线上部署版本。')));
    const excerpts=el('details'); excerpts.append(el('summary','','查看检索到的资料片段'));
    for(const x of snap.excerpts||[])excerpts.append(el('h3','',x.path),el('pre','',x.code)); body.append(excerpts);
    } else { body.append(el('p','muted',snap.basis||'未检索代码')); }
  }
  renderDiscussion(t,body);
  if(t.action?.sop_name)body.append(el('p','muted','本轮参考 SOP · '+t.action.sop_name));
  if(t.profile&&t.action?.summary&&['action_done','action_blocked','action_replied','sent','resolved'].includes(t.status)){
    const row=el('div','actions sop-save'),button=el('button','secondary','保存为 SOP');
    button.onclick=()=>previewSop(t);
    row.append(el('span','muted','由 Codex 总结本次讨论和处理结果，预览编辑后保存到本机。'),button);
    body.append(row);
  }
  for(const sent of t.reply_history||[])body.append(section('已发送的回复 · '+time(sent.at),el('pre','reply-preview',sent.text)));
  if(t.draft) {
    const area=el('div','draft-area'); area.append(el('div','section-label',t.source==='sample'?'预计回复 · 仅预览，不发送':'回复草稿 · 可修改后发送'));
    const input=el('textarea'); input.id='draft-input'; input.value=t.draft; input.setAttribute('aria-label','回复草稿'); input.disabled=!['review','action_done','action_blocked'].includes(t.status); input.oninput=()=>dirty=true; area.append(input);
    const actions=el('div','actions');
    if(['review','action_done','action_blocked'].includes(t.status)) {
      const save=el('button','secondary push-left','保存草稿'); save.onclick=action(saveDraft);
      const send=el('button','primary',t.source==='sample'?'试运行不可发送':'审核并发送'); send.disabled=t.source==='sample';
      send.onclick=action(async()=>{ await saveDraft(); prepared={id:current.id,version:current.version}; $('send-target').textContent=(current.kind==='group'?'群聊':'私聊')+' · '+current.sender+' · 目标 '+current.target; $('send-preview').textContent=current.draft; $('send-dialog').showModal(); }); actions.append(save,send);
    }
    if(t.status==='action_blocked'&&t.source==='live')area.append(el('p','muted','仅发送回复，待办将保留，可稍后继续处理。'));
    area.append(actions); body.append(area);
  }
  if(['review','failed','needs_project','queued','resolved','action_ready','action_failed','action_blocked','action_replied','action_done'].includes(t.status)) {
    const row=el('div','actions'), select=el('select'); select.setAttribute('aria-label','选择分析项目');
    const automatic=el('option','','自动匹配资料来源'); automatic.value=''; select.append(automatic);
    for(const p of state.config.projects){const option=el('option','',p.name);option.value=p.id;select.append(option);}select.value=t.project_id;
    const analyze=el('button','secondary','重新分析'); analyze.onclick=action(async()=>{if(dirty&&!confirm('重新分析将覆盖未保存的草稿，继续？'))return;current=await api('/api/tasks/'+t.id+'/analyze',{version:t.version,project_id:select.value});dirty=false;renderDetail();await refresh();}); if(t.analysis.action_plan?.workflow?.capability!=='context')row.append(select);else select.value='';row.append(analyze);
    const planDetails=body.querySelector('.task-plan');
    if(planDetails){analyze.textContent='从原消息重新分析';planDetails.append(row);}
    else body.append(row);
  }
  if(['review','failed','needs_project','queued','analyzing','action_ready','action_failed','action_blocked','action_replied','action_done'].includes(t.status)) {
    const actions=el('div','actions'), dismiss=el('button','danger','忽略这条消息'); dismiss.onclick=action(async()=>{current=await api('/api/tasks/'+t.id+'/dismiss',{version:t.version});dirty=false;renderDetail();await refresh();});actions.append(dismiss);body.append(actions);
  }
  detail.append(head,body);
}
function chromeReview(initial) {
  const details=el('details','capability-card');
  const summary=el('summary','','用 Codex 桌面端的 Chrome 插件核查');
  const [wrap,input]=field('只读核查目标（请核对网址并移除敏感内容）',initial,'textarea');
  input.maxLength=2000;
  const open=el('button','secondary','在 Codex 中预填核查请求');
  open.type='button';
  open.onclick=action(async()=>{
    const {url}=await api('/api/capabilities/chrome',{goal:input.value});
    if (!url.startsWith('codex://new?prompt=')) throw Error('无法打开 Codex');
    window.location.assign(url);
  });
  details.append(summary,el('p','muted','仅将下方内容带到桌面端新对话。请在 Codex 中确认后开始，结果需手动带回。不会自动审批或发送钉钉消息。'),wrap,open);
  return details;
}
function formatRunTime(seconds) {
  const n=Math.max(0,Math.floor(seconds));
  return n<60?n+'s':Math.floor(n/60)+'分 '+String(n%60).padStart(2,'0')+'秒';
}
function renderTrace(box,events,live=false) {
  if(!events?.length)return;
  let log=box.querySelector(':scope > .run-log');
  if(!log){
    log=el('details','run-log');
    log.append(el('summary'),el('ol'));box.append(log);
  }
  const last=events.at(-1);
  if(log.dataset.last===String(last.at))return;
  log.dataset.last=last.at;
  log.firstChild.textContent='处理记录 · '+events.length+' 项'+(live?'':' · 用时 '+formatRunTime(last.at-events[0].at));
  log.lastChild.replaceChildren(...events.map(event=>{
    const li=el('li');
    li.append(el('span','',event.label),el('time','',new Date(event.at*1000).toTimeString().slice(0,8)));
    return li;
  }));
}
function thinkingLine(label,started) {
  const line=el('div','discussion-progress'),text=el('span','thinking-label',label);
  const clock=el('time','thinking-clock',formatRunTime(Date.now()/1000-started));
  clock.dataset.started=started;
  text.setAttribute('role','status');line.append(text,clock);
  return line;
}
setInterval(()=>{
  if(document.hidden||view!=='inbox')return;
  for(const clock of $('detail').querySelectorAll('.thinking-clock')){
    const elapsed=formatRunTime(Date.now()/1000-Number(clock.dataset.started));
    if(clock.textContent!==elapsed)clock.textContent=elapsed;
  }
},250);
let progressRequest=false;
async function tickDiscussion() {
  if(document.hidden||view!=='inbox')return;
  const t=current,box=$('detail').querySelector('.live-turn');
  if(progressRequest||!box||t?.status!=='action_running')return;
  progressRequest=true;
  try {
    const events=await api('/api/tasks/'+t.id+'/progress');
    if(current!==t||!box.isConnected)return;
    if(!events.length){await refresh();return;}
    const text=box.querySelector('.thinking-label');
    if(text.textContent!==events.at(-1).label)text.textContent=events.at(-1).label;
    renderTrace(box,events,true);
  }catch{
    if(box.isConnected)box.querySelector('.thinking-label').textContent='暂时无法获取进度，正在重新连接…';
  }finally{progressRequest=false;}
}
setInterval(tickDiscussion,1000);

const discussionInputs=new Map();
function renderDiscussion(t,body) {
  const entries=t.discussion||[];
  const plan=t.analysis.action_plan;
  const first=t.status==='action_ready';
  const enabled=plan&&['action_ready','action_failed','action_blocked','action_replied','action_done'].includes(t.status);
  if(!entries.length&&!enabled&&t.status!=='action_running')return;
  const panel=el('section','discussion');
  panel.append(el('h3','','与钉小助讨论'));
  if(entries.length) {
    const history=el('div','discussion-log');
    for(const item of entries) {
      const mine=item.role==='user';
      const turn=el('div',mine?'turn mine':'turn');
      turn.append(el('small','',(mine?'我':'钉小助')+' · '+time(item.at)));
      if(item.role==='failure')turn.append(el('p','notice',item.text));
      else if(mine)turn.append(el('div','analysis-text',item.text));
      else {
        const r=item.result;
        const more=el('details');
        more.append(el('summary','',r.summary||'上轮分析'),el('div','analysis-text',r.findings||''));
        for(const step of r.handling_plan||[])more.append(el('p','',step));
        if(r.uncertainties?.length)more.append(el('p','muted','待核实 · '+r.uncertainties.join('；')));
        if(item.draft)more.append(section('当时的草稿',el('pre','',item.draft)));
        if(r.patch)more.append(el('pre','action-patch',r.patch));
        turn.append(more);
      }
      renderTrace(turn,item.trace||item.result?.trace);
      history.append(turn);
    }
    panel.append(history);
    requestAnimationFrame(()=>{history.scrollTop=history.scrollHeight;});
  }
  if(t.status==='action_running') {
    const live=el('div','turn live-turn');
    live.append(thinkingLine(t.trace?.at(-1)?.label||t.progress||'正在思考…',t.updated));
    renderTrace(live,t.trace,true);
    panel.append(live);
    requestAnimationFrame(tickDiscussion);
  }else if(t.action?.trace?.length||(entries.length&&t.action?.summary)){
    const result=el('div','turn run-result');
    if(t.action?.summary)result.append(el('div','analysis-text','钉小助 · '+t.action.summary+'（详见上方最新结果）'));
    renderTrace(result,t.action?.trace);
    panel.append(result);
  }
  if(enabled) {
    const capability=plan.workflow?.capability;
    const [projectWrap,select]=field('本地资料来源','','select');
    select.setAttribute('aria-label','待办代码项目');
    select.append(new Option('请选择资料来源',''));
    for(const p of state.config.projects.filter(p=>capability==='local'||p.kind!=='knowledge'))select.append(new Option(p.name,p.id));
    select.value=t.project_id;
    const chooseProject=!['auto','context','external'].includes(capability) && !(plan.workflow?.operations?.length>1);
    if(chooseProject)panel.append(projectWrap);
    if(plan.missing?.length)panel.append(el('p','notice','请在下方补充：'+plan.missing.join('；')));
    const input=el('textarea');
    input.rows=3;input.maxLength=4000;input.setAttribute('aria-label','补充信息或继续提问');
    input.placeholder=first?'可以补充要求，或按原目标开始处理':'补充信息、调整目标或要求重新检查，例如「只对比 base 环境的支付回调配置」';
    input.value=discussionInputs.get(t.id)||'';
    input.oninput=()=>discussionInputs.set(t.id,input.value);
    if(capability==='context'&&state.config.browser_pages?.length){
      if(state.config.browser_pages[0]==='*')panel.append(el('p','muted','已允许只读核查网页。无法定位时，可补充一个完整网址。'));
      else {
        const [label,pages]=field('用 Playwright 核查已授权页面','','select');
        pages.append(new Option('选择网址插入对话',''));
        for(const url of state.config.browser_pages)pages.append(new Option(url,url));
        pages.onchange=()=>{
          if(pages.value&&!input.value.includes(pages.value))input.value=[input.value.trim(),pages.value].filter(Boolean).join('\n');
          input.oninput();pages.value='';
        };
        panel.append(label);
      }
    }
    const row=el('div','actions'),submit=el('button','primary',first?'开始处理':'继续对话 & 执行');
    const reviewUrl='https://crushieadmin.yukework.com/static/fe-crushie-admin/#/others/content-review';
    const reviewContext=t.source==='live'&&(t.action?.business_operation==='owner_review'||entries.some(e=>e.role==='user'&&e.text.includes(reviewUrl)));
    const ticket=t.action?.review_ticket;
    if(t.source==='live'&&ticket&&t.status==='action_blocked'){
      const r=ticket.record;
      const approve=el('button','primary','确认通过 ID '+r.id);
      const link=el('a','','在后台核对变更');
      link.href=reviewUrl;link.target='_blank';link.rel='noopener noreferrer';
      const controls=el('div','actions');
      controls.append(link,approve);
      panel.append(el('p','notice',t.action.findings+' 核查后 5 分钟内，表示同意处理（如「可以处理」「确认没问题」）即直接通过此单。过期后仅重新核查。'),controls);
      approve.onclick=action(async()=>{
        if(input.value.trim()||dirty){toast('请先处理未提交的输入或草稿');return;}
        if(!confirm('使用 '+r.account+' 通过 '+r.submitter+' 提交的 '+r.key+'（ID '+r.id+'）？仅审核一次，不发布。后台会触发审核通知，钉小助不代发回复。'))return;
        approve.disabled=true;
        try{
          const updated=await api('/api/tasks/'+t.id+'/confirm-review',{version:t.version,nonce:ticket.nonce});
          if(selected===t.id){current=updated;renderDetail();await refresh();}
        }finally{approve.disabled=false;}
      });
    }
    if(reviewContext&&t.status!=='action_done'){
      const check=el('button','secondary',ticket?'重新核查审核单':'核查服务配置审核单');
      check.onclick=action(()=>{if(input.value.trim()){input.focus();return;}input.value='重新核查审核单';return run();});
      row.append(check);
    }
    row.append(el('span','muted push-left',ticket?
      '表示同意处理将直接提交 ID '+ticket.record.id+' · '+ticket.record.key+'。仅查看状态请点「重新核查审核单」。':t.source==='live'?
      '讨论默认只核查。提供 Crushie 内容审核地址并输入「直接审核吧」，核对申请后可确认通过。钉小助不发布、不代发回复。':
      '试运行仅核查，不提交审核或发送消息。'));
    async function run(retry=false){
      const text=retry?'':input.value.trim();
      if(!text&&!retry&&(!first||plan.missing?.length||!plan.goal)){input.focus();toast('请先填写补充信息或问题');return;}
      if(dirty&&!confirm('本次处理会替换未保存的回复草稿，确定继续？'))return;
      const project_id=chooseProject&&!retry?select.value:t.project_id;
      input.disabled=true;submit.disabled=true;
      const retryButton=panel.querySelector('.retry-discussion');
      if(retryButton)retryButton.disabled=true;
      const pending=thinkingLine('正在提交，核对账号和任务状态…',Date.now()/1000);
      panel.insertBefore(pending,input);
      try {
        const updated=await api('/api/tasks/'+t.id+(text?'/discuss':'/start-action'),{version:t.version,project_id,text,discussion_nonce:text&&text!=='重新核查审核单'?ticket?.nonce:undefined});
        if(!retry)discussionInputs.delete(t.id);
        if(selected!==t.id)return;
        current=updated;dirty=false;renderDetail();await refresh();
      }catch(e){
        pending.className='notice';pending.textContent=e.message;
        panel.querySelectorAll('.submit-error').forEach(n=>n.remove());pending.classList.add('submit-error');
      }finally{input.disabled=false;submit.disabled=false;if(retryButton)retryButton.disabled=false;}
    }
    if(t.status==='action_failed'){
      const retry=el('button','secondary','重试');
      retry.title='沿用上一次指令，不提交输入框中的新内容';
      retry.classList.add('retry-discussion');
      const failure=el('div','discussion-failure notice');
      failure.setAttribute('role','alert');
      failure.append(el('span','',t.error||'本轮处理失败，未取得结果'),retry);
      panel.insertBefore(failure,panel.querySelector('label'));
      retry.onclick=action(()=>run(true));
    }
    submit.onclick=action(()=>run());
    row.append(submit);panel.append(input,row);
  }
  body.append(panel);
}

function renderAction(t,body) {
  const plan=t.analysis.action_plan, box=el('section','action-task');
  const trial=plan.workflow?.trial;
  if(trial)box.append(el('p','muted','试运行 · 自动只读核查，不生成补丁或发送消息。'));
  if(!trial&&t.status==='action_ready'&&t.snapshot?.rule_decision?.auto_pending)box.append(el('p','notice',(t.snapshot.rule_decision.preparation_only?'条件待确认，已安排自动分析方案':t.snapshot.rule_decision.default_action?'未命中规则，已自动选择处理能力':'已明确命中自动处理规则')+'，等待空闲后执行；开始前仍会核对规则和账号。'));
  if(!plan.owner_review_stage&&plan.workflow?.preparation_only&&!t.action?.selected_operations&&t.action?.business_operation!=='owner_review')box.append(el('p','notice','仅自动分析并准备方案：'+plan.workflow.preparation_reason+'；未执行原业务操作。'));
  if(plan.workflow?.op_approval&&plan.execution_mode==='auto')box.append(el('p','notice','本轮已授权自动审批 OP 上线单，不执行发布。'+(plan.workflow.op_reply?'回读确认通过后回复 done，受阻时反馈原因。':'仅保留回复草稿。')));
  else if(!trial&&plan.execution_mode==='auto')box.append(el('p','muted',(plan.workflow?.preparation_only?'本次自动分析并准备方案 · ':plan.workflow?.default_action?'本次未命中规则，自动选择能力并启动 · ':'本次由规则自动启动 · ')+(plan.allow_patch?'可生成修复补丁':'仅检查，不生成补丁')));
  box.append(el('h3','','待办 · '+(plan.title||'处理任务')));
  if(!trial&&t.status==='action_ready'&&!t.snapshot?.rule_decision?.auto_pending)box.append(el('p','muted','点击开始处理后按配置步骤核对资料并展示结果。补丁不会自动应用，消息不会自动发送，也不会上线。'));
  const details=el('details','task-plan');
  details.append(el('summary','','处理详情 · 原始目标、步骤和完成标准'),el('h4','','原始目标'),el('pre','',plan.goal||'待补充'));
  if(plan.workflow?.operations?.length)details.append(el('p','muted','已选择能力：'+plan.workflow.operations.map(op=>({context:t.snapshot?.rule_preview?.operation==='order'?'浏览器只读核查':trial?'本机 Codex 只读工具':'聊天知识与本机只读工具',local:'本地资料',inspect:'代码检查',patch:'补丁建议'}[op.capability]||op.capability)+(op.project_id?' · '+(state.config.projects.find(p=>p.id===op.project_id)?.name||op.project_id):'')).join('；')));
  if(plan.workflow?.instructions)details.append(el('h4','','处理步骤'),el('pre','',plan.workflow.instructions),el('h4','','完成标准'),el('pre','',plan.workflow.completion));
  if(['action_ready','action_failed','action_blocked','action_replied','action_done'].includes(t.status))details.append(chromeReview(plan.goal||''));
  box.append(details);
  if(t.status==='action_running') {
    const confirming=plan.owner_review_stage==='confirm'||plan.owner_review_stage==='intent';
    box.append(el('p','notice',plan.owner_review_stage==='intent'?'正在识别本轮指令，确认同意后复核并提交。':confirming?'已收到确认，正在复核并提交审核。请勿重复操作。':plan.owner_review_stage?'正在核查审核单，尚未提交。':'正在按处理步骤核对资料，可离开页面等待结果。'));
    const cancel=el('button','secondary','取消处理');cancel.disabled=confirming;cancel.onclick=action(async()=>{current=await api('/api/tasks/'+t.id+'/cancel-action',{version:t.version});renderDetail();await refresh();});box.append(cancel);
  }
  const context=t.snapshot?.conversation_context;
  if(context) {
    const source=el('details');source.append(el('summary','','识别待办时采用的聊天上下文'));
    for(const m of [context.current,...(context.quotes||[]),...(context.nearby||[])].filter(Boolean))source.append(el('p','muted',(m.sender||'')+' · '+(m.time||'')),el('pre','',m.text));
    for(const note of context.notes||[])source.append(el('p','muted',note));box.append(source);
  }
  const result=t.action||{};
  if(result.images)box.append(el('p',result.images.status==='ready'?'muted':'uncertainties',result.images.note));
  if(result.selected_operations?.length){
    const names={context:'聊天知识与只读工具',local:'本地资料',inspect:'代码检查'};
    box.append(el('p','muted','本轮重新选择 · '+result.selected_operations.map(op=>names[op.capability]+(op.project_id?' · '+(state.config.projects.find(p=>p.id===op.project_id)?.name||op.project_id):'')).join('、')));
  }
  if(result.tool_calls?.length){
    box.append(el('h4','','MCP 实际调用记录'));
    for(const call of result.tool_calls)box.append(el('p','',call.server+' / '+call.tool+' · '+(call.success?'成功':'失败或被拒绝')+(call.elapsed_ms==null?'':' · '+(call.elapsed_ms/1000).toFixed(2)+' 秒')));
  }else if(trial&&result.summary&&t.snapshot?.rule_preview?.operation!=='order')box.append(el('p','muted','本次未记录到 MCP 工具调用。'));
  if(result.summary) {
    box.append(el('h3','',result.summary),el('p','analysis-text',result.findings||''));
    if(result.handling_plan?.length){box.append(el('h4','','建议处理方案'));const steps=el('ol');for(const step of result.handling_plan)steps.append(el('li','',step));box.append(steps);}
    for(const ref of result.evidence||[])box.append(el('p','',ref.path+':'+ref.line+' · '+ref.reason));
    for(const check of result.checks||[])box.append(el('p','muted',check));
    if(result.uncertainties?.length)box.append(el('p','notice','仍需核实：'+result.uncertainties.join('；')));
    if(result.suggested_checks?.length)box.append(el('p','notice','尚未执行的验证：'+result.suggested_checks.join('；')));
    if(result.patch) {
      const diff=el('details');diff.append(el('summary','','查看修复补丁（未应用）'),el('pre','action-patch',result.patch));box.append(diff);
      const download=el('button','secondary','下载修复补丁');download.onclick=()=>{const url=URL.createObjectURL(new Blob([result.patch],{type:'text/plain;charset=utf-8'}));const a=el('a');a.href=url;a.download='dingxiaozhu-'+t.id+'.patch';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);};box.append(download);
    } else if(t.status==='action_done')box.append(el('p','muted','本次检查未生成文件改动，请核对上方检查结论。'));
  }
  body.append(box);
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
function actionRuleCard(rule) {
  const card=el('div','project-card');card.dataset.id=rule.id;card.dataset.account=rule.account||'';
  const head=el('div','panel-head'),enabled=el('input');enabled.type='checkbox';enabled.checked=!!rule.enabled;enabled.dataset.ruleKey='enabled';
  const label=el('label','check');label.append(enabled,document.createTextNode('启用规则'));head.append(label);
  const remove=el('button','rule-delete','删除规则');remove.type='button';remove.title='删除后点击保存配置生效';remove.onclick=()=>{card.remove();$('no-action-rules').hidden=!!$('action-rules').children.length;toast('规则已移除，点击保存配置后生效');};head.classList.add('wide');head.append(remove);card.append(head);
  function input(key,title,value) {const [wrap,node]=field(title,value);node.dataset.ruleKey=key;card.append(wrap);return node;}
  function choice(key,title,items,value) {const [wrap,node]=field(title,'','select');node.dataset.ruleKey=key;for(const [v,name] of items){const option=el('option','',name);option.value=v;node.append(option);}node.value=value;card.append(wrap);return node;}
  input('name','规则名称',rule.name);input('description','适用场景（描述何时使用这条规则）',rule.description);
  const mode=choice('mode','处理方式',[['auto','自动处理'],['answer','自动应答'],['manual','人工确认'],['ignore','直接忽略']],rule.mode||'manual');
  const modeHint=el('small','muted');mode.parentElement.append(modeHint);
  choice('kind','会话范围',[['all','全部私聊和群聊'],['private','仅私聊'],['group','仅群聊']],rule.kind||'all');
  input('target','指定会话 ID（留空为上述全部会话）',rule.target);
  input('keywords','必含关键词（选填，填写后须全部出现）',(rule.keywords||[]).join('，'));
  input('exclude','排除词（选填，出现任意一项则不匹配）',(rule.exclude||[]).join('，'));
  const projects=[['','无需资料来源 / 请选择'],...state.config.projects.map(p=>[p.id,p.name])];
  if(rule.project_id&&!projects.some(p=>p[0]===rule.project_id))projects.push([rule.project_id,'项目已移除，请重新选择']);
  const project=choice('project_id','使用的本地资料来源（按能力选择）',projects,rule.project_id||'');
  const cap=choice('capability','可用能力（高级选项，默认自动选择）',[['auto','自动选择（根据步骤和消息，可组合能力）'],['context','聊天知识与本机只读工具（MCP、Skills）'],['local','本地资料核对与总结'],['inspect','代码检查和问题定位'],['patch','生成修复补丁建议（不应用）'],['external','业务工具操作（尚未接入，转人工）']],rule.capability||'auto');
  const [stepsWrap,steps]=field('处理步骤（明确查什么、核对什么、如何处理）',rule.instructions||'','textarea');steps.dataset.ruleKey='instructions';stepsWrap.classList.add('wide');card.append(stepsWrap);
  const [doneWrap,done]=field('完成标准与转人工条件',rule.completion||'','textarea');done.dataset.ruleKey='completion';doneWrap.classList.add('wide');card.append(doneWrap);
  const panel=el('div','rule-replies wide');
  function option(key,title,value) {
    const label=el('label','check'), node=el('input');
    node.type='checkbox';node.checked=value;node.dataset.ruleKey=key;
    label.append(node,document.createTextNode(title));panel.append(label);
    return node;
  }
  const reply=option('auto_reply','免审核自动回复',!!rule.auto_reply);
  const continuous=option('continuous','连续对话 · 10 分钟',!!rule.continuous);
  const handoff=option('handoff','失败转人工',rule.handoff!==false);
  const info=el('small','muted');panel.append(info);card.append(panel);
  const recipients=input('progress_recipients','允许接收非敏感项目进度汇总的私聊 ID（选填，逗号分隔，不含具体需求和人员明细）',(rule.progress_recipients||[]).join('，'));
  function markRequired(node,required) {
    node.required=required;node.setAttribute('aria-required',String(required));
    let star=node.parentElement.querySelector('.required-mark');
    if(!star){const title=el('span');const text=node.parentElement.firstChild;node.parentElement.insertBefore(title,text);title.append(text);star=el('span','required-mark',' *');star.setAttribute('aria-hidden','true');title.append(star);}
    star.hidden=!required;
  }
  let ordinaryReply=rule.mode==='auto'&&!!rule.auto_reply;
  function toggleRule(){
    const ignored=mode.value==='ignore',answer=mode.value==='answer',automatic=answer||mode.value==='auto',auto=enabled.checked&&automatic;
    modeHint.textContent={
      auto:'可读取资料并执行已接入、保存时确认的写入。回复可选。',
      answer:'只读查询，核实后自动回复。不能审批、修改配置或生成补丁。',
      manual:'先准备方案和草稿，由你确认后再处理和发送。',
      ignore:'命中后直接忽略，不执行任务或发送回复。'
    }[mode.value];
    panel.hidden=!automatic;
    reply.parentElement.hidden=answer;
    reply.checked=answer||(automatic&&ordinaryReply);
    for(const option of cap.options)option.disabled=answer&&['external','patch'].includes(option.value);
    if(answer&&['external','patch'].includes(cap.value))cap.value='auto';
    if(!reply.checked)continuous.checked=false;
    continuous.disabled=handoff.disabled=!reply.checked;
    recipients.parentElement.hidden=!reply.checked;
    info.textContent=answer?'自动应答只查询并回复。缺少必要信息会追问，核查失败时仅反馈处理状态。':reply.checked?
      '保存后，监听范围内符合规则的新消息可直接以你的身份回复到原会话。已核实的部分回答和必要的非敏感追问也可自动发送，待办保留。建议指定会话 ID。连续对话仅限同一人在同一会话的相关追问，10 分钟内可省略关键词。失败不重发，关闭转人工后只在后台保留记录，送达不明仍提醒。':
      '普通回复默认保留草稿。业务写入和处理结果反馈在保存时单独确认。';
    cap.parentElement.hidden=stepsWrap.hidden=doneWrap.hidden=ignored;
    project.parentElement.hidden=ignored||['auto','context','external'].includes(cap.value);
    for(const key of ['name','mode','kind'])markRequired(card.querySelector('[data-rule-key="'+key+'"]'),true);
    markRequired(card.querySelector('[data-rule-key="description"]'),enabled.checked);
    markRequired(cap,!ignored);markRequired(steps,auto);markRequired(done,auto);
    markRequired(project,auto&&['local','inspect','patch'].includes(cap.value));
  }
  reply.onchange=()=>{ordinaryReply=reply.checked;toggleRule();};
  enabled.onchange=mode.onchange=cap.onchange=toggleRule;toggleRule();
  if(['auto','answer'].includes(rule.mode)&&!rule.instructions)card.append(el('p','notice','请补充处理步骤和完成标准，再启用规则。'));
  card.append(el('p','muted',rule.account?'所属账号：'+rule.account:'启用并保存时绑定当前钉钉账号'));
  return card;
}

function renderSettings() {
  const c=state.config;$('action-rules').replaceChildren(...(c.action_rules||[]).map(actionRuleCard));$('no-action-rules').hidden=!!c.action_rules?.length;$('memory-enabled').checked=c.memory_enabled;$('private-mode').value=c.private_mode;$('contacts-card').hidden=c.private_mode!=='contacts';$('listen-at').checked=c.listen_at;$('notifications').checked=c.notifications;$('assistant-avatar').checked=c.assistant_avatar;$('profile').value=c.profile;$('model').value=c.model;
  $('projects').replaceChildren(...c.projects.map(projectCard));$('contacts').replaceChildren(...c.contacts.map(contactRow));$('no-contacts').hidden=!!c.contacts.length;renderStatus();
}
async function refresh() {
  if(polling)return;polling=true;
  try {
    const [next,list]=await Promise.all([api('/api/state'),api('/api/tasks')]);state=next;tasks=list;renderStatus();renderList();
    const changed=selected&&tasks.find(t=>t.id===selected);
    if(changed&&current&&(changed.version!==current.version||changed.scheduling!==current.scheduling)&&!dirty&&!$('send-dialog').open)await selectTask(selected);
  }finally{polling=false;}
}
$('nav-inbox').onclick=()=>setView('inbox');$('nav-settings').onclick=()=>setView('settings');
$('filter').onchange=()=>{filter=$('filter').value;renderList();};
$('sample-open').onclick=()=>$('sample-dialog').showModal();$('sample-cancel').onclick=()=>$('sample-dialog').close();
$('sample-form').onsubmit=async event=>{event.preventDefault();const button=event.submitter;button.disabled=true;try{const task=await api('/api/sample',{text:$('sample-text').value});$('sample-dialog').close();setView('inbox');await refresh();await selectTask(task.id);}catch(e){toast(e.message);}finally{button.disabled=false;}};
$('send-cancel').onclick=()=>$('send-dialog').close();
$('send-confirm').onclick=action(async()=>{if(!prepared)return;current=await api('/api/tasks/'+prepared.id+'/send',{version:prepared.version,confirmed:true});prepared=null;$('send-dialog').close();renderDetail();await refresh();toast(current.status==='action_replied'?'回复已发送，待办已保留':current.status==='sent'?'回复已发送':'发送结果需到钉钉核实，请勿重复发送');});
$('add-action-rule').onclick=()=>{$('action-rules').append(actionRuleCard({id:'rule_'+Date.now(),enabled:false,keywords:[],exclude:[]}));$('no-action-rules').hidden=true;};
$('add-project').onclick=()=>$('projects').append(projectCard({id:'project_'+Date.now(),keywords:[]}));
$('private-mode').onchange=()=>{$('contacts-card').hidden=$('private-mode').value!=='contacts';};
$('add-contact').onclick=()=>{$('contacts').append(contactRow({}));$('no-contacts').hidden=true;};
function reviewRulePermissions(rules,projects,previous) {
  if(!rules.length&&!previous.length)return true;
  const dialog=el('dialog','sop-dialog permission-review');
  dialog.id='rule-permissions';
  dialog.setAttribute('aria-labelledby','permissions-title');
  const heading=el('h2','','确认规则权限');heading.id='permissions-title';
  dialog.append(heading,el('p','muted','请核对每条规则的范围和实际权限。处理步骤用于识别候选操作，未授权的写入只生成建议。'));
  const checks=[];
  for(const r of rules){
    const old=previous.find(item=>item.id===r.id);
    const card=el('section','permission-row');
    dialog.append(card);
    const scope={private:'全部监听私聊',group:'全部监听群聊',all:'所有监听会话'}[r.kind];
    card.append(el('strong','',(r.name||'未命名规则')+' · '+({auto:'自动处理',answer:'自动应答',manual:'人工确认',ignore:'直接忽略'})[r.mode]),el('p','muted',
      (r.target?({private:'私聊',group:'群聊',all:'指定会话'}[r.kind]+' · '+r.target):scope)+' · '+(r.keywords.length?'须包含 '+r.keywords.join('、'):'按适用场景判断')+(r.exclude.length?' · 排除 '+r.exclude.join('、'):'')));
    if(r.description)card.append(el('p','',r.description));
    const sameScope=old&&old.kind===r.kind&&old.target===r.target;
    if(!r.enabled||!['auto','answer'].includes(r.mode)){
      card.append(el('p','muted',!r.enabled?'未启用，不执行操作':r.mode==='ignore'?'仅识别并忽略，不写入或回复':'转人工确认，不自动写入或回复'));
      if(!r.enabled&&r.mode==='auto'&&sameScope&&old?.op_account&&['auto','context'].includes(r.capability)){
        for(const k of ['op_account','op_all_private','op_reply','op_group_mentions','op_link_only'])if(k in old)r[k]=old[k];
      }else if(old?.op_account)card.append(el('p','notice','保存后撤销原审批授权。'));
      continue;
    }
    const project=projects.find(p=>p.id===r.project_id);
    const read={context:'聊天上下文、授权知识与只读工具',local:'本地资料',inspect:'项目代码',patch:'项目代码，可生成补丁建议，不应用',auto:'按需选择聊天知识、只读工具及已配置的资料或代码',external:'业务工具未接入，转人工'}[r.capability];
    card.append(el('p','','读取 · '+read+(project?' · '+project.name:'')+(['context','auto'].includes(r.capability)&&state.config.browser_pages?.length?' · '+(state.config.browser_pages[0]==='*'?'允许任意网站':'已授权网页'):'')));
    const text=[r.name,r.description,r.instructions,r.completion].join(' ');
    const approval=/上线单|上线工单|线上工单|op\.yukework\.com/i.test(text)&&/审批|审核|复核/.test(text);
    const eligible=r.mode==='auto'&&['private','group','all'].includes(r.kind)&&['auto','context'].includes(r.capability);
    const reply=el('p'),write=el('p');
    const general=r.auto_reply?'以你的身份自动回复原会话，含必要追问和失败反馈'+(r.continuous?'，10 分钟内支持连续追问':'')+(r.progress_recipients?.length?' · 进度汇总接收人 '+r.progress_recipients.join('、'):''):'仅保留草稿';
    reply.textContent='回复 · '+general;
    write.textContent=r.mode==='answer'?'写入 · 自动应答只读，不修改业务数据':'写入 · 不修改业务数据';
    card.append(write,reply);
    if(!eligible||(!approval&&!old?.op_account)){
      if(old?.op_account)card.append(el('p','notice','当前范围或能力不支持审批，保存后撤销原授权。'));
      else if(approval&&r.mode==='auto')card.append(el('p','muted','上线单审批请选择自动或聊天能力。'));
      continue;
    }
    const [label,choice]=field('业务写入权限','','select');
    for(const [value,title] of [['none','不允许写入'],['approve','通过 OP 上线单'],['ack','通过 OP 上线单并反馈处理结果']])choice.append(new Option(title,value));
    if(r.kind!=='private')choice.append(new Option('通过并反馈，群里直接 @ 我加唯一工单链接即可触发','link_ack'));
    const [loginLabel,login]=field('业务登录名（需与 OP 登录账号一致）',old?.op_account);
    login.autocomplete='off';
    const warning=el('p','notice');
    card.append(label,loginLabel,warning);
    const unchanged=sameScope&&['instructions','completion','description','capability','keywords','exclude'].every(k=>JSON.stringify(old[k])===JSON.stringify(r[k]));
    choice.value=old?.op_account&&unchanged?(old.op_link_only?'link_ack':old.op_reply?'ack':'approve'):'none';
    function update(){
      const allow=choice.value!=='none',ack=['ack','link_ack'].includes(choice.value);
      loginLabel.hidden=!allow;
      write.textContent='写入 · '+(allow?'无需逐单确认，通过手动执行型 OP 上线单，不执行发布':'不修改业务数据');
      reply.textContent='回复 · '+(allow?(ack?'本次审批回读通过后回复 done，已审批或处理受阻时反馈状态':'审批仅保留草稿')+'。其他请求'+general:general);
      warning.hidden=!allow&&!old?.op_account;
      warning.textContent=allow?(r.target?'仅限指定会话':scope)+(r.kind==='private'?'':'。群聊仅响应直接 @ 你的消息，群成员可触发审批，反馈将发到原群（开启回执时）')+(choice.value==='link_ack'?'。群里仅 @ 你并附一个工单链接就会申请通过，无需审批文字。私聊仍需明确请求':'')+'。核对账号与工单字段，不评估代码风险或执行文字中的额外检查。':'保存后撤销原审批授权。';
    }
    choice.onchange=update;update();
    checks.push(()=>{
      for(const k of ['op_account','op_all_private','op_reply','op_group_mentions','op_link_only'])delete r[k];
      if(choice.value==='none')return true;
      if(!/^[a-zA-Z0-9_.-]{2,64}$/.test(login.value.trim())){
        login.setCustomValidity('请填写正确的业务登录名');login.reportValidity();return false;
      }
      r.op_account=login.value.trim();
      if(r.kind!=='private')r.op_group_mentions=true;
      else if(!r.target)r.op_all_private=true;
      if(['ack','link_ack'].includes(choice.value))r.op_reply=true;
      if(choice.value==='link_ack')r.op_link_only=true;
      return true;
    });
    login.oninput=()=>login.setCustomValidity('');
  }
  for(const old of previous)if(!rules.some(r=>r.id===old.id))dialog.append(el('p','notice','删除规则并撤销授权 · '+old.name));
  const actions=el('div','actions'),cancel=el('button','secondary','取消'),save=el('button','primary','确认并保存');
  actions.append(cancel,save);dialog.append(actions);document.body.append(dialog);
  return new Promise(resolve=>{
    cancel.onclick=()=>dialog.close();
    save.onclick=()=>{if(checks.every(check=>check()))dialog.close('save');};
    dialog.onclose=()=>{dialog.remove();resolve(dialog.returnValue==='save');};
    dialog.showModal();cancel.focus({preventScroll:true});dialog.scrollTop=0;
  });
}
$('save-settings').onclick=action(async()=>{
  const projects=[...$('projects').children].map(card=>{const p={id:card.dataset.id};for(const input of card.querySelectorAll('[data-key]'))p[input.dataset.key]=input.dataset.key==='keywords'?input.value.split(/[,，]/).map(s=>s.trim()).filter(Boolean):input.value.trim();return p;});
  const contacts=[...$('contacts').children].map(row=>Object.fromEntries([...row.querySelectorAll('[data-key]')].map(input=>[input.dataset.key,input.value.trim()])));
  const action_rules=[...$('action-rules').children].map(card=>{const r={id:card.dataset.id,account:card.dataset.account};for(const input of card.querySelectorAll('[data-rule-key]')){const k=input.dataset.ruleKey;r[k]=input.type==='checkbox'?input.checked:['keywords','exclude','progress_recipients'].includes(k)?input.value.split(/[,，]/).map(x=>x.trim()).filter(Boolean):input.value.trim();}if(!r.auto_reply||!r.progress_recipients?.length)delete r.progress_recipients;return r;});
  const previous=state.config.action_rules||[];
  if(!await reviewRulePermissions(action_rules,projects,previous))return;
  if(JSON.stringify(previous)!==JSON.stringify(state.config.action_rules||[]))throw Error('规则已变化，请刷新后重新确认');
  state.config=await api('/api/config',{...state.config,projects,contacts,action_rules,memory_enabled:$('memory-enabled').checked,private_mode:$('private-mode').value,profile:$('profile').value.trim(),model:$('model').value.trim(),listen_at:$('listen-at').checked,notifications:$('notifications').checked,assistant_avatar:$('assistant-avatar').checked});$('action-rules').replaceChildren(...state.config.action_rules.map(actionRuleCard));$('no-action-rules').hidden=!!state.config.action_rules.length;toast('配置已保存，提醒与规则设置立即生效');
});
$('save-action-rules').onclick=$('save-settings').onclick;
$('reconnect').onclick=action(async()=>{await api('/api/reconnect',{});toast('正在重新连接钉钉');});
async function openLinkedTask() {
  const id=location.hash.slice(1);
  if(!/^[0-9a-f-]{36}$/.test(id))return;
  if(dirty&&!confirm('当前草稿尚未保存，打开提醒任务后放弃修改？'))return;
  setView('inbox',false);await selectTask(id);
}
async function restoreRoute() {
  if(!state)return;
  const route=location.hash.slice(1);
  if(/^[0-9a-f-]{36}$/.test(route)){await openLinkedTask();return;}
  setView(route==='setup'?'settings':route,false);
}
window.addEventListener('hashchange',()=>restoreRoute().catch(e=>toast(e.message)));
async function renderSetup() {
  const setup=await api('/api/setup');
  renderAuth(setup.auth);
  renderCodexAuth(setup.codex_auth);
  $('setup-guide').hidden=['knowledge','capabilities'].includes(view) || view!=='settings' && setup.dependencies_ready && state.config.projects.length>0 && location.hash!=='#setup';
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
refresh().then(async()=>{await restoreRoute();await renderSetup();}).catch(e=>toast(e.message));setInterval(()=>refresh().catch(()=>{$('connection-banner').textContent='本地服务暂时无法连接，请检查后台服务是否运行。';$('connection-banner').hidden=false;}),4000);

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
  $('memory-status').textContent=data.status+' 已学习 '+learned+' 条（最多展示最近 200 条）。关系不明确的回复已自动跳过。';
  $('memory-samples').replaceChildren(...data.samples.map(sample=>{
    const card=el('div','original');
    card.append(el('h3','',(sample.kind==='group'?'群聊':'私聊')+' · '+sample.sender+' · '+(sample.status==='historical'?'历史风格样本':sample.status==='learned'?'已学习':'待确认回复关系')),
      el('p','','原消息：'+sample.question),el('p','','我的回复：'+sample.reply));
    const row=el('div','actions');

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
for(const id of ['knowledge-enabled','knowledge-share','knowledge-concurrency'])$(id).onchange=()=>{knowledgeDirty=true;};
$('nav-knowledge').onclick=()=>setView('knowledge');
async function renderKnowledge(){
  if(knowledgeLoading)return;
  knowledgeLoading=true;
  try {
  const data=await api('/api/chat-knowledge?q='+encodeURIComponent($('knowledge-search').value)+'&offset='+knowledgeOffset);
  if(!knowledgeDirty){$('knowledge-enabled').checked=data.enabled;$('knowledge-share').checked=data.share;$('knowledge-concurrency').value=String(data.concurrency??4);}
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
$('knowledge-save').onclick=action(async()=>{state.config=await api('/api/config',{...state.config,knowledge_enabled:$('knowledge-enabled').checked,knowledge_share:$('knowledge-share').checked,knowledge_concurrency:Number($('knowledge-concurrency').value)});knowledgeDirty=false;toast('知识库设置已保存');await renderKnowledge();});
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

async function loadCapabilities(){
  const data=await api('/api/capabilities');capabilityData=data;
  $('local-codex-source').textContent='配置来源：'+data.config_path+(data.config_exists?'':'（尚未找到配置文件）')+' · 无需在钉小助中另行保存';
  const list=$('capability-list');list.replaceChildren();
  const browser=el('article','capability-card');
  const status=el('p','muted',data.playwright?.remembered?'已记住授权，使用本机钥匙串自动连接。':data.playwright?.installed?'已找到本机服务，未记住授权时请在 Chrome 中允许使用新空白页。':'请安装 Node.js 和 Playwright MCP。');
  const extension=el('a','','安装官方 Chrome 扩展');
  extension.href='https://chromewebstore.google.com/detail/playwright-extension/mmlmfjhmonkocbjadbfplnigmagldckm';
  extension.target='_blank';extension.rel='noopener noreferrer';
  const remember=el('button','primary','连接并记住授权');
  const forget=el('button','secondary','解除授权');
  const test=el('button','secondary','测试连接');
  remember.disabled=!data.playwright?.installed;
  forget.hidden=!data.playwright?.remembered;
  const authorization=async operation=>{
    status.textContent=operation==='remember'?'请在 macOS 授权框中粘贴扩展令牌，等待验证…':'正在清除本机授权…';
    try{
      const result=await api('/api/capabilities/playwright',{operation});
      forget.hidden=!result.remembered;
      data.playwright.remembered=result.remembered;
      status.textContent=result.message;
    }catch(e){status.textContent=e.message;}
  };
  remember.onclick=action(()=>authorization('remember'));
  forget.onclick=action(()=>authorization('forget'));
  test.disabled=!data.playwright?.installed;
  test.onclick=action(async()=>{
    status.textContent=data.playwright?.remembered?'正在使用钥匙串测试连接…':'等待 Chrome 授权，请勿勾选已有标签页…';
    try{status.textContent=(await api('/api/capabilities/playwright',{})).message+'，业务页面仍需单独核查。';}
    catch(e){status.textContent=e.message;}
  });
  const all=el('input');all.type='checkbox';all.checked=state.config.browser_pages?.[0]==='*';
  const toggle=el('label','check');toggle.append(all,'允许任意网站（使用 Chrome 登录态读取页面）');
  const [label,pages]=field('允许自动核查的完整 HTTPS 页面（每行一个）',all.checked?'':(state.config.browser_pages||[]).join('\n'),'textarea');
  label.hidden=all.checked;all.onchange=()=>{label.hidden=all.checked;};
  pages.placeholder='https://admin.example.com/#/settings';
  const save=el('button','primary','保存页面授权');
  save.onclick=action(async()=>{
    const browser_pages=all.checked?['*']:[...new Set(pages.value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean))];
    if(!all.checked&&browser_pages.includes('*'))throw Error('请使用上方开关授权任意网站');
    state.config=await api('/api/capabilities/browser-pages',{browser_pages});
    if(!all.checked)pages.value=state.config.browser_pages.join('\n');toast('页面授权已保存');
  });
  const buttons=el('div','actions');buttons.append(extension,remember,test,forget,save);
  browser.append(el('h3','','Playwright MCP · Chrome 只读核查'),status,
    el('p','muted','在 Chrome 打开 Playwright Extension → Manage clients，复制 Token 整行。点击「连接并记住授权」，仅在系统弹框中粘贴。此令牌可访问浏览器登录会话，不要发给他人。解除授权会删除钉小助保存的令牌。'),
    toggle,el('p','muted','开启后，工具类待办原文或手动目标中的单个 HTTP(S) 网页会使用登录态打开，Chrome 可按自身安全策略加载跨域接口、脚本和图片等资源。页面文字节选会交给 Codex。链接可能来自其他人，请留意访问风险。未记住授权时连接可能需要确认。匹配已保存 SOP 时，可在授权页面搜索、筛选、翻页、查看详情及交叉核验。不会点击审批、发布或发送。请仅授权可信查询页。关闭并清空地址后停止读取。'),
    label,buttons);
  list.append(browser);
  list.append(el('h3','','Chrome · Codex 桌面插件'),el('p','muted',data.chrome?.available?'已发现并启用 · 需在桌面端确认核查，尚未验证网页访问权限':'请在 Codex 桌面端安装并启用 Chrome 插件后刷新'));
  if(data.chrome?.available)list.append(chromeReview('检查 Chrome 插件连接，只返回是否连接成功，不列出标签信息。'));
  list.append(el('p',data.cli_available?'muted':'notice',data.cli_available?'本机 CLI：'+data.cli_path:'未找到完整 Codex CLI，请先安装并登录；暂不能复用本机工具。'));
  const head=el('h3','',`MCP 服务（${data.servers.length}）`);list.append(head);
  if(!data.servers.length)list.append(el('p','muted','暂无本机 MCP 配置。请先在 Codex 中安装或配置工具，然后刷新。'));
  for(const server of data.servers){const row=el('article','capability-card');row.append(el('strong','',server.name),el('p','muted',(server.enabled?'本机已启用 · 待实际调用核验':'本机已停用')+' · '+server.transport));list.append(row);}
  const details=el('details'),summary=el('summary','',`用户 Skills（${data.skills.length}）`);details.append(summary);
  for(const skill of data.skills){const row=el('div','capability-tool');row.append(el('strong','',skill.name),el('p','muted',skill.path));details.append(row);}list.append(details);
  list.append(el('p','muted','这些列表是配置发现结果，不代表所有工具已成功连接。权限不足、登录失效或功能不兼容时，待办会说明未完成的部分。'));
}
$('nav-capabilities').onclick=()=>setView('capabilities');
$('capability-refresh').onclick=action(async()=>{await loadCapabilities();toast('已重新读取本机 Codex 配置');});

const sopFields = [
  ['name','流程名称',60,1],['scene','适用场景',300,2],['prerequisites','前置条件与工具',400,2],
  ['entrances','业务入口（选填，每行一个通用 HTTPS 页面，保存前请核对）',2003,2],['steps','处理步骤',1600,6],['exceptions','异常处理',600,3],
  ['completion','完成标准',400,2],['reply','回复方式',300,2]
];
function sopDialog(title) {
  const dlg=el('dialog','sop-dialog'), head=el('div','panel-head'), close=el('button','secondary small','关闭');
  close.type='button'; close.onclick=()=>dlg.close();
  head.append(el('h2','',title),close);
  const content=el('div','sop-content'), status=el('p','muted');
  status.setAttribute('role','status');
  dlg.append(head,status,content);
  document.body.append(dlg);
  dlg.onclose=()=>dlg.remove();
  dlg.showModal();
  async function run(fn) {
    const buttons=[...content.querySelectorAll('button')];
    buttons.forEach(b=>b.disabled=true);
    try {await fn();} catch(e) {status.textContent=e.message; status.className='notice';dlg.scrollTop=0;}
    finally {buttons.forEach(b=>b.disabled=false);}
  }
  return {dlg,content,status,run};
}
function sopEditor(ui,profile,doc,original,done) {
  const {content,status,run}=ui, form=el('form','sop-form');
  if(original) {
    const compare=el('details');
    compare.append(el('summary','','查看已保存版本 · '+original.doc.name));
    for(const [k,label] of sopFields)compare.append(el('strong','',label),el('pre','',original.doc[k]||'—'));
    form.append(compare);
  }
  for(const [key,label,limit,rows] of sopFields) {
    const field=el('label','',label), input=el(rows===1?'input':'textarea');
    input.name=key; input.maxLength=limit; input.required=key!=='entrances'; input.value=doc[key]||'';input.rows=rows;
    field.append(input);form.append(field);
  }
  const save=el('button','primary',original?'确认更新 SOP':'确认保存 SOP');
  form.append(save);
  form.onsubmit=e=>{
    e.preventDefault();
    run(async()=>{
      const data=Object.fromEntries(new FormData(form));
      await api('/api/sops/save',{profile,doc:data,id:original?.id,version:original?.version});
      toast('SOP 已保存在本机');done();
    });
  };
  status.className='muted';
  status.textContent='保存前请核对步骤并移除人员、编号和敏感信息。相似待办会参考流程，原有权限不变。';
  content.append(form);
}
function previewSop(t) {
  const ui=sopDialog('保存为 SOP'), {dlg,status,content,run}=ui;
  function generate(original) {
    run(async()=>{
      status.className='muted';status.textContent=original?'正在合并已有流程…':'Codex 正在总结原消息、讨论与处理结果，请稍候…';
      const preview=await api('/api/sops/preview',{task:t.id,taskVersion:t.version,id:original?.id,version:original?.version});
      if(!dlg.open)return;
      content.replaceChildren();
      if(!original&&preview.similar.length) {
        content.append(el('strong','','发现相似 SOP，可合并后再确认'));
        for(const item of preview.similar) {
          const merge=el('button','secondary','合并预览 · '+item.doc.name);
          merge.onclick=()=>{if(!content.querySelector('form')?.dataset.edited||confirm('重新总结会替换当前未保存的编辑，继续吗？'))generate(item);};
          content.append(merge);
        }
      }
      if(original) {
        const back=el('button','secondary','放弃合并，重新生成独立流程');
        back.onclick=()=>generate();content.append(back);
      }
      sopEditor(ui,preview.profile,preview.doc,original,()=>dlg.close());
      const form=content.querySelector('form');form.oninput=()=>form.dataset.edited='1';
      dlg.scrollTop=0;
    });
  }
  generate();
}
$('manage-sops').onclick=()=>{
  const ui=sopDialog('本机 SOP'), {dlg,status,content,run}=ui;
  function list() {
    run(async()=>{
      status.textContent='正在读取当前账号的 SOP…';
      const {profile,items}=await api('/api/sops/list',{});
      content.replaceChildren();
      status.textContent=items.length?'唯一匹配的流程会供 Codex 参考。删除后不再用于新任务。':'在有处理结果的待办中点击「保存为 SOP」即可创建。';
      for(const item of items) {
        const row=el('div','sop-item'),edit=el('button','secondary','查看与编辑'),remove=el('button','danger','删除');
        edit.onclick=()=>{content.replaceChildren();sopEditor(ui,profile,item.doc,item,list);};
        remove.onclick=()=>{if(confirm('确定删除「'+item.doc.name+'」？'))run(async()=>{
          await api('/api/sops/delete',{profile,id:item.id,version:item.version}); list();
        });};
        row.append(el('strong','',item.doc.name),el('p','muted',item.doc.scene),edit,remove);content.append(row);
      }
    });
  }
  list();
};
