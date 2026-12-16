const {test} = require('node:test');
const assert = require('node:assert/strict');
const source = require('node:fs').readFileSync(__dirname+'/../web/app.js','utf8');
const render = require('node:vm').runInNewContext(
  source.slice(source.indexOf('function renderAction('),source.indexOf('async function saveDraft('))+'\nrenderAction',
  {el:(_,cls,text)=>({children:[text],append(...nodes){this.children.push(...nodes)}}),chromeReview:()=>null}
);
for(const [workflow,label] of [
  [{trial:true},'自动只读核查'],
  [{},'本次由规则自动启动'],
  [{op_approval:true},'本轮已授权自动审批'],
]) test('处理详情 '+label,()=>{
  const plan={workflow,execution_mode:'auto',title:'示例'};
  let content;
  render({analysis:{action_plan:plan},status:'action_done',action:{summary:'核查结果'}},
         {append(node){content=JSON.stringify(node)}});
  assert.ok(content.includes(label));
  assert.ok(content.includes('核查结果'));
  if(workflow.trial)assert.ok(!content.includes('已授权自动审批'));
});

test('本人确认只携带当前版本和一次性凭据，取消和试运行不提交',async()=>{
  const nodes=[],calls=[];
  let confirmed=false;
  function el(tag,cls,text){
    const n={text,append(){},setAttribute(){}};
    nodes.push(n);
    return n;
  }
  const renderDiscussion=require('node:vm').runInNewContext(
    source.slice(source.indexOf('const discussionInputs='),source.indexOf('function renderAction('))+'\nrenderDiscussion',
    {el,field:()=>[el(),el()],Option:function(){},state:{config:{projects:[]}},dirty:false,
     confirm:()=>confirmed,action:fn=>fn,api:async(path,data)=>calls.push([path,data]),selected:null}
  );
  const t={id:'case',version:5,status:'action_blocked',source:'live',analysis:{action_plan:{workflow:{capability:'context'}}},
           action:{review_ticket:{nonce:'one',record:{id:532,account:'owner',key:'Key',submitter:'sender'}}}};
  renderDiscussion(t,el());
  const approve=nodes.find(n=>n.text==='确认通过 ID 532');
  await approve.onclick();
  assert.equal(calls.length,0);
  confirmed=true;
  await approve.onclick();
  assert.deepEqual(JSON.parse(JSON.stringify(calls)),[['/api/tasks/case/confirm-review',{version:5,nonce:'one'}]]);
  nodes.length=0;
  renderDiscussion({...t,source:'sample'},el());
  assert.equal(nodes.some(n=>n.text==='确认通过 ID 532'),false);
});

test('讨论确认绑定当前预览，重新核查不携带授权',async()=>{
  const calls=[],nodes=[];
  function el(tag,cls,text){
    const n={tag,text,append(){},setAttribute(){},querySelector(){return null},insertBefore(){}};
    nodes.push(n);
    return n;
  }
  const renderDiscussion=require('node:vm').runInNewContext(
    source.slice(source.indexOf('const discussionInputs='),source.indexOf('function renderAction('))+'\nrenderDiscussion',
    {el,field:()=>[el(),el()],Option:function(){},state:{config:{projects:[]}},dirty:false,
     time:()=>'',renderTrace(){},requestAnimationFrame(){},thinkingLine:()=>el(),
     action:fn=>fn,api:async(path,data)=>calls.push([path,data]),selected:null}
  );
  const t={id:'case',version:5,status:'action_blocked',source:'live',analysis:{action_plan:{workflow:{capability:'context'}}},
           discussion:[{role:'user',text:'https://crushieadmin.yukework.com/static/fe-crushie-admin/#/others/content-review'}],
           action:{review_ticket:{nonce:'one',record:{id:532,account:'owner',key:'Key',submitter:'sender'}}}};
  renderDiscussion(t,el());
  await nodes.find(n=>n.text==='重新核查审核单').onclick();
  assert.equal(calls[0][1].discussion_nonce,undefined);
  assert.equal(calls[0][1].text,'重新核查审核单');
  nodes.find(n=>n.tag==='textarea').value='确认没问题';
  await nodes.find(n=>n.text==='继续对话 & 执行').onclick();
  assert.equal(calls[1][0],'/api/tasks/case/discuss');
  assert.equal(calls[1][1].discussion_nonce,'one');
  assert.equal(calls[1][1].text,'确认没问题');
});
