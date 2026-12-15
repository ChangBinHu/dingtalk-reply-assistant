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
