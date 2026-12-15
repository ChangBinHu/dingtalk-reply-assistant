"""One narrow write operation, separate from LLM tools and message sending."""
import re
from contextlib import contextmanager
import tempfile
import time

from . import browser_review as browser
from .action_rules import candidates, fingerprint
from .auto_reply import monitored, page_failure

PREFIX='https://op.yukework.com/static/odin/index.html#/cm/order/detail/'
LINK=re.compile(re.escape(PREFIX)+r'(CM[0-9]{5,16})')
REQUEST=re.compile(r'(?:小助[,，]?)?(?:请)?(?:帮我|帮忙)?审批(?:一下|下)?(?:这个|这张)?上线单[。！!]?')


def order(text):
    links=LINK.findall(text)
    if len(links)==1 and REQUEST.fullmatch(re.sub(r'\s+','',LINK.sub('',text))):
        return links[0]


def authorized(task,cfg,decision):
    if (task['source']!='live' or task['kind']!='private' or not task['target']
            or task['target']!=task['snapshot'].get('incoming_sender') or not monitored(cfg,task)
            or not 0<=time.time()-task['created']<600
            or decision.get('revision')!=fingerprint(cfg['action_rules'])):
        return None
    number=order(task['text'])
    if not number or browser.target(task['text'],cfg['browser_pages'])!=PREFIX+number:return None
    for rule in candidates(task,cfg['action_rules']):
        if (rule['id']==decision.get('approval_rule') and rule.get('op_account')
                and rule['kind']=='private' and rule['mode']=='auto'
                and (rule['target']==task['target'] or (rule.get('op_all_private') is True and rule['target']==''))):
            return number,rule['op_account']


def private_workflow(task,cfg):
    """Explicit all-private authorization only covers the fixed approval command."""
    if task['version']!=1 or task['kind']!='private' or not order(task['text']):return
    rules=cfg['action_rules']
    revision=fingerprint(rules)
    if task['snapshot'].get('incoming_revision')!=revision:return
    rule=private_grant(task,rules)
    if not rule:return
    decision=dict(approval_rule=rule['id'],revision=revision)
    if not authorized(task,cfg,decision):return
    return dict(decision,mode='auto',rule_ids=[rule['id']],rule_names=[rule['name']],
                capability='context',operations=[dict(capability='context',project_id='')],project_id='',
                auto_pending=True,op_approval=True,op_all_private=True,op_reply=rule.get('op_reply',False),handoff=True,
                reason='所有私聊已授权 OP 上线单审批，核验通过后提交一次',
                instructions='核对原消息、账号、单号、待审批节点和手动执行方式，不执行发布。',
                completion='仅回读确认通过后才可回复。状态不明时转人工，不重试。')


def private_grant(task,rules):
    eligible=candidates(task,rules)
    grants=[r for r in eligible if r.get('op_account')]
    if len(grants)==1 and grants[0].get('op_all_private') and all(r['mode']=='auto' for r in eligible):
        return grants[0]


def field(body,name):
    values=re.findall(r'(?m)^ *- rowheader "(?:'+name+r')"[^\n]*\n *- cell "([^"\n]+)"',body)
    if len(values)!=1:raise ValueError('未能唯一核对工单字段，请人工核查')
    return values[0].strip()


class ApprovalStatus(ValueError):
    def __init__(self,code,reason):
        super().__init__(reason)
        self.code=code


def inspect_order(session,number,account,preflight=None):
    url=PREFIX+number
    def read():
        body=browser.extract(session.call('browser_snapshot',{}),url,refs=True)
        issue=page_failure(body)
        if issue:raise ApprovalStatus(issue,'页面显示无访问权限' if issue=='denied' else '工单详情未加载')
        if re.search(r'Network Error|加载失败|无权限|自动执行|自动发布|自动上线|通过后.*(?:发布|执行|上线)',body,re.I):
            raise ValueError('页面异常或存在自动执行风险')
        if '管控单ID' in body:
            if field(body,'管控单ID')!=number or re.findall(r'(?m)^ *- button "你好 ([^"]+)"',body)!=[account]:
                raise ValueError('账号或管控单编号不匹配')
            if '容器-上线单' not in body or '发单审批' not in body:
                raise ValueError('未找到上线单发单审批')
            section=body.split('发单审批',1)[1].split('变更状态',1)[0]
            if re.search(r'(?m)^ *- text: 已审批 *$',section) and '研发复核' in section and '审批通过' in section and not re.search('待审批|驳回|拒绝|审批不通过',section):
                return body,'已通过'
            if field(body,'执行方式') not in ('手动执行','手动'):
                raise ApprovalStatus('pending','未核实手动执行方式')
            if ('待审批' not in section or '研发复核' not in section
                    or re.search('已审批|驳回|拒绝|审批不通过|撤销|终止',section)):
                raise ValueError('无法核实待审批节点')
            return body,'待审批'
        if (re.findall(r'(?m)^ *- button "你好 ([^"]+)"',body)!=[account]
                or field(body,'工单编号|工单号')!=number or field(body,'工单类型')!='上线单'
                or field(body,'执行方式') not in ('手动执行','手动')
                or field(body,'变更内容|变更工单详情') in ('','-','暂无数据')):
            raise ValueError('账号、工单或手动执行方式未通过核对')
        return body,field(body,'工单状态|审批状态')

    time.sleep(3)
    before,status=read()
    if status in ('已通过','审批通过','已审批通过'):
        if read()!=(before,status):raise ValueError('工单页面已变化')
        raise ApprovalStatus('already','页面显示已审批，不重复操作')
    buttons=re.findall(r'(?m)^ *- button "审批通过" \[ref=(e\d+)\](?: \[cursor=pointer\])? *$',before)
    if '管控单ID' in before:
        section=before.split('发单审批',1)[1].split('变更状态',1)[0]
        if len(buttons)!=1 or '[ref='+buttons[0]+']' not in section:
            raise ApprovalStatus('pending','未找到唯一的发单审批按钮')
        field(before,'发单人')
        field(before,'创建时间')
    if status not in ('待审批','审批中') or len(buttons)!=1:
        raise ValueError('未找到唯一的待审批操作')
    if preflight:preflight()
    if read()[0]!=before:raise ValueError('工单页面已变化')
    return read,before,buttons[0]


def execute(session,number,reserve,account,preflight=None):
    read,before,button=inspect_order(session,number,account,preflight)
    reserve()
    session.call('browser_click',dict(target=button))
    for _ in range(4):
        time.sleep(1)
        after,status=read()
        fields=['发单人','创建时间'] if '管控单ID' in before else ['变更内容|变更工单详情']
        if status in ('已通过','审批通过','已审批通过') and all(field(after,f)==field(before,f) for f in fields):
            return True
    return False


def process(service,task,decision,runner):
    attempted=False
    def check():
        if not decision.get('op_approval') or decision.get('preparation_only'):raise ValueError('未授权审批')
        cfg=service.config.get()
        grant=authorized(task,cfg,decision)
        current=service.store.get(task['id'])
        if (not grant or runner.cancelled or service.stop_event.is_set()
                or current['version']!=task['version'] or current['status']!='action_running'
                or service.knowledge_profile(fresh=True)!=task['profile']):
            raise ValueError('审批授权、账号或任务已变化')
        return grant

    def preflight():
        if decision.get('op_all_private') or decision.get('op_reply'):
            if not service.latest_unanswered(task):raise ValueError('未核实原请求仍有效')
        if check()!=(number,account):raise ValueError('授权已变化')

    def reserve():
        nonlocal attempted
        if (runner.cancelled or service.stop_event.is_set()
                or authorized(task,service.config.get(),decision)!=(number,account)):
            raise ValueError('已取消或授权变化')
        with service.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE IF NOT EXISTS op_attempts (number TEXT PRIMARY KEY, task TEXT, created REAL, verified INTEGER)')
            result=db.execute('INSERT OR IGNORE INTO op_attempts VALUES (?,?,?,0)',(number,task['id'],time.time()))
            if result.rowcount!=1:raise ValueError('工单已尝试审批，请人工核实，不重复提交')
        attempted=True

    try:
        number,account=check()
        runner.record('正在核对 OP 账号、工单和执行方式…')
        with order_page(number,service.config.get()['browser_pages'],runner) as session:
            if execute(session,number,reserve,account,preflight):
                with service.store.db() as db:
                    db.execute('UPDATE op_attempts SET verified=1 WHERE number=?',(number,))
                return dict(blocked=False,summary=f'上线单 {number} 审批通过，已回读工单状态',reply='done' if decision.get('op_reply') else f'上线单 {number} 审批已通过。')
    except Exception as exc:
        if not attempted:
            reason=str(exc) if isinstance(exc,ValueError) else '连接或校验失败'
            code=exc.code if isinstance(exc,ApprovalStatus) else ''
            if isinstance(exc,PermissionError):code='denied'
            elif isinstance(exc,(browser.BrowserError,OSError,TimeoutError,RuntimeError)):code='page'
            if code=='already':
                return dict(blocked=False,summary=reason,feedback=code,reply='这个工单已经审批通过了。')
            return dict(blocked=True,summary='未提交审批，'+reason,feedback=code,reply='')
    return dict(blocked=True,feedback='unknown',summary='已尝试审批，结果未知，请在 OP 核实，禁止自动重试',reply='')


@contextmanager
def order_page(number,pages,runner):
    url=PREFIX+number
    args=[browser.node(),str(browser.CLI),'--extension','--session-name','钉小助',
          *browser.network_args(url,pages),'--timeout-navigation','20000']
    with browser.LOCK,tempfile.TemporaryDirectory() as directory:
        with browser.Session(args+['--output-dir',directory],directory,lambda:runner.cancelled) as session:
            browser.check_page(session.call('browser_tabs',dict(action='new',url=url)),url)
            yield session


def preview(task,cfg,runner):
    if task['source']!='sample':raise ValueError('仅适用于试运行')
    rule=private_grant(dict(task,source='live',target=''),cfg['action_rules'])
    number=order(task['text'])
    if not rule or not number:raise ValueError('模拟规则或工单已变化')
    runner.record('只读核对 OP 账号、工单和执行方式…')
    try:
        if browser.target(task['text'],cfg['browser_pages'])!=PREFIX+number:
            raise ValueError('未授权访问工单页面')
        with order_page(number,cfg['browser_pages'],runner) as session:
            inspect_order(session,number,rule['op_account'])
        return dict(blocked=False,summary=f'模拟结果 · {number} 待审批，页面核验通过',
                    findings='真实私聊还需核对最新消息和重复提交记录。满足条件才会尝试审批，回读成功后才能确认通过。',
                    reply='（仅在回读确认通过后）done' if rule.get('op_reply') else '（仅在回读确认通过后）工单已审批通过。')
    except ApprovalStatus as exc:
        if exc.code=='already':
            return dict(blocked=False,summary=f'模拟结果 · {number} 已审批，不重复操作',reply='这个工单已经审批通过了。')
        reason=str(exc)
    except (ValueError,OSError,RuntimeError,TimeoutError,browser.BrowserError) as exc:
        reason=str(exc) if isinstance(exc,ValueError) else '无法连接工单页面'
    return dict(blocked=True,summary='模拟结果 · 无法确认可审批，转人工核查',findings=reason,
                reply='这张上线单的审批状态还没核实，麻烦确认下工单详情。')
