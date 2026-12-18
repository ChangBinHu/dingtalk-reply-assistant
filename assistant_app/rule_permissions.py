"""Compile the same mode policy for the save dialog and the execution adapters."""
import re

from .action_rules import AUTO_MODES, fingerprint, validate_rules

# Persist the adapter fields understood by the installed executors. They are
# outputs of this compiler, never independent choices supplied by the form.
DERIVED = {'op_account','op_all_private','op_reply','op_group_mentions','op_link_only',
           'review_account','review_reply','review_keys'}
SUBJECTS = (
    ('order', r'上线单|上线工单|线上工单|OP\s*工单|op\.yukework\.com', '手动执行型 OP 上线单'),
    ('config', r'服务配置', '服务配置审核单'),
)
DENY = re.compile(r'只读|仅核查|仅查询|(?:不|别|禁止|无需|暂缓|勿|不得|不能|不可|拒绝|驳回|手动(?!执行)|人工|本人|确认后).{0,10}(?:审核|审批|通过|提交|写入|执行(?!发布|上线))|(?:人工|本人|手动|先让我)确认|仅在.{0,15}授权')
APPROVE = re.compile(r'(?:仅|自动|直接|提交|执行|允许|进行|后|^)(?:审核|审批)(?!状态|结果|进度|记录|详情|人|列表|建议|意见|流程|情况|时间|权限|是否)|(?:^|后|再|并|，|。|\s)(?:审核|审批)通过|通过审核')


def policy(r,old):
    active=r['enabled'] and r['mode'] in AUTO_MODES
    info=dict(reply=active,write='',lookup='',login='',link=False,keys=[])
    if not active or r['capability'] not in ('auto','context'):
        return info
    scene=' '.join([r['name'],r['description'],r['instructions']])
    subjects=[(key,label) for key,pattern,label in SUBJECTS if re.search(pattern,scene,re.I)]
    if len(subjects)!=1 or not re.search('审核|审批',scene):
        return info
    key,label=subjects[0]
    info.update(lookup=key,label=label)
    if key=='config':
        named=re.findall(r'服务配置[ \t：:「“"]*([a-zA-Z_][a-zA-Z0-9_.-]{0,127})(?![a-zA-Z0-9_.-])',scene)
        prior=old.get('review_keys',[])
        info['keys']=list(dict.fromkeys(named)) or prior or ['*']
        if prior and prior!=['*'] and not set(info['keys']).issubset(prior):
            raise ValueError('配置键与原授权不一致，请为新范围单独创建规则')
    steps=r['instructions'].strip()
    if (r['mode']!='auto' or DENY.search(scene) or re.search('禁止审批|不自动审批|禁止审核|不得提交|仅生成草稿',r['completion']) or not APPROVE.search(steps)
            or re.search(r'是否|预览|模拟|查询.{0,10}(?:审核|审批)通过|(?:审批|审核)通过(?:后|情况|状态|时间|记录|结果)',steps)
            and not re.search('自动审批|自动审核|直接审批|直接审核',steps)):
        return info
    info.update(write=key,login=old.get('op_account' if key=='order' else 'review_account',''))
    if key=='order' and r['kind']!='private':
        info['link']=bool(re.search(r'@.{0,25}(?:加|仅发|只发|只附|附上|外加|[+＋]).{0,18}链接',scene) and not re.search(r'(?:不能|禁止|不允许|不要|不可).{0,20}链接|链接.{0,6}(?:还需|并且|同时|必须)',scene))
    return info


def compile_rules(rules,projects,previous):
    if not isinstance(projects,list) or any(not isinstance(p,dict) or 'id' not in p for p in projects):
        raise ValueError('请核对项目列表')
    if not isinstance(rules,list) or any(not isinstance(r,dict) for r in rules):
        raise ValueError('请核对规则')
    old={r['id']:r for r in previous}
    clean=[]
    for row in rules:
        r={k:v for k,v in row.items() if k not in DERIVED}
        r['auto_reply']=r.get('mode') in AUTO_MODES
        if not r['auto_reply']:
            r['continuous']=False
            r.pop('progress_recipients',None)
        clean.append(r)
    validate_rules(clean,projects)
    plans=[policy(r,old.get(r['id'],{})) for r in clean]
    for r,p in zip(clean,plans):
        if p['write'] and not p['login']:
            field='op_account' if p['write']=='order' else 'review_account'
            accounts={x[field] for x in previous if x.get(field) and x.get('account')==r['account']}
            if len(accounts)==1:p['login']=accounts.pop()
    return clean,dict(rows=plans,revision=fingerprint([clean,projects,previous,plans]))


def preview(rules,projects,previous):
    return compile_rules(rules,projects,previous)[1]


def confirm(rules,projects,previous,confirmation):
    clean,plan=compile_rules(rules,projects,previous)
    if (not isinstance(confirmation,dict) or confirmation.get('revision')!=plan['revision']
            or not isinstance(confirmation.get('logins'),dict)):
        raise ValueError('规则或权限已变化，请重新保存确认')
    for r,p in zip(clean,plan['rows']):
        login=confirmation['logins'].get(r['id'],'') if p['write'] else ''
        if p['write'] and (not isinstance(login,str) or not re.fullmatch(r'[a-zA-Z0-9_.-]{2,64}',login)):
            raise ValueError('请核对审核登录名')
        if p['lookup']=='config':
            r.update(review_keys=p['keys'],review_account=login,review_reply=True)
        elif p['write']=='order':
            r.update(op_account=login,op_reply=True)
            if r['kind']!='private':
                r['op_group_mentions']=True
                if p['link']:r['op_link_only']=True
            elif not r['target']:r['op_all_private']=True
    return validate_rules(clean,projects)
