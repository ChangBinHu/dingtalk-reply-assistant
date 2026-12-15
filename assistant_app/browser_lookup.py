"""Bounded SOP lookups on accessible tables. Never accept selectors from a model."""
import re
from urllib.parse import urlsplit

from .chat_knowledge import SENSITIVE
from .sop import entrances

TERM = re.compile(r'[\w][\w .-]{1,79}')
KEY = re.compile(r'[a-zA-Z][a-zA-Z0-9_.-]{3,79}')
REF = r' \[ref=(e\d+)\]'
SEARCH = r'(?:变量名/业务key|业务key|关键词|关键字|搜索|名称|编号|订单号|请输入(?:关键词|关键字|名称|编号)|search|keyword)'
SUBMIT = r'查询|搜索|查找|search'
STATUS = r'审核中|待审核|审批中|待审批|待处理|进行中|pending'
OPTIONS = ('全部','所有','All','审核通过','已通过','已完成','审核驳回','已驳回','已拒绝','已取消','已关闭','Approved','Rejected')


def lookup_term(text):
    terms = re.findall(r'[「“"【]([^」”"】\n]+)[」”"】]',text)
    if not terms:
        terms = re.findall(r'(?:编号|订单号|工单号|名称|业务key|\bID)\s*[:：=]\s*([\w.-]+)',text,re.I)
    if len(set(terms)) == 1 and TERM.fullmatch(terms[0]) and not SENSITIVE.search(terms[0]):
        return terms[0]
    return ''


def controls(body,role,label):
    return re.findall(r'(?im)^ *- (?:'+role+r') "(?:'+label+r')"'+REF+
                      r'(?!(?:.*\[disabled\]|.*\[readonly\]))',body)


def rows(body,term):
    # Stop at the end of each row, including the last row before a toolbar/dialog.
    result=[]
    lines=body.splitlines()
    for i,line in enumerate(lines):
        m=re.match(r'^( *)- row(?: |:)',line)
        if not m:continue
        end=i+1
        while end<len(lines) and lines[end].startswith(m[1]+' '):
            end+=1
        block='\n'.join(lines[i+1:end])
        cells=re.findall(r'(?m)^ *- cell "([^"\n]{1,160})"',block)
        if term in cells:
            result.append((cells,block))
    return result


def describe(body,cells):
    labels=re.findall(r'(?m)^ *- columnheader "([^"\n]{1,40})"',body)
    return '，'.join((labels[i]+'：' if i<len(labels) else '')+value for i,value in enumerate(cells[:10]))


def siblings(url,pages):
    base=urlsplit(url)
    return sorted(p for p in set(pages) if p!=url and entrances(p)==[p]
                  and urlsplit(p).netloc==base.netloc and p.rsplit('/',1)[0]==url.rsplit('/',1)[0])[:2]


def lookup(url,term,pages,step,record):
    key=term
    proof=[]
    for other in siblings(url,pages):
        record('正在从同站已授权列表核对名称和标识…')
        body=step(other,'open')
        found=rows(body,term)
        if len(found)>1:return '同名记录不唯一，未确认目标。'
        if found:
            cells=found[0][0]
            headers=re.findall(r'(?m)^ *- columnheader "([^"\n]+)"',body)
            ids=[v for h,v in zip(headers,cells) if h.lower() in ('变量名','业务key','key','编码','标识') and KEY.fullmatch(v)]
            if not headers:ids=[v for v in cells if KEY.fullmatch(v) and v!=term]
            if len(ids)==1:
                proof.append(other+' 列表 '+describe(body,cells))
                key=ids[0]
    if len(proof)>1:return '多个来源命中，需确认唯一标识。'

    record('正在打开 SOP 入口，查找匹配记录…')
    body=step(url,'open')
    if rows(body,key):
        return verify_detail(body,key,term,proof,url,step,record)
    form=body.split('- table',1)[0]
    if re.search(r'(?m)^ *- columnheader ',body) and len(controls(form,'button',SUBMIT))==1:
        boxes=controls(form,'textbox|searchbox',SEARCH)
        if len(boxes)==1:
            record('正在按目标标识搜索…')
            body=step(url,'type',boxes[0],key)
        for page in search(body,url,step,record,len(boxes)==1):
            if rows(page,key):
                return verify_detail(page,key,term,proof,url,step,record)
    return '在本次只读查询范围内未能唯一核实目标，不能推断当前状态。'


def verify_detail(body,key,term,proof,url,step,record):
    found=rows(body,key)
    if len(found)!=1:return '匹配记录不唯一，需补充编号。'
    cells,block=found[0]
    detail=controls(block,'button','查看|详情|查看详情|View|Details')
    if len(detail)!=1:return '未找到唯一的只读详情入口，无法核验。'
    record('正在查看详情并核对列表和目标标识…')
    after=step(url,'click',detail[0])
    original=set(body.splitlines())
    exact=re.compile(r'(?<![\w.-])'+re.escape(term)+r'(?![\w.-])')
    extra=[line.strip() for line in after.splitlines() if line not in original
           and len(line)<200 and (exact.search(line) or key in line or
           re.search(r'(审核|审批|完成|更新)时间[：:]',line))]
    if not any(exact.search(line) for line in extra):
        return '详情未能交叉确认名称，暂不判断状态。'
    proof.append(url+' 查询结果 '+describe(body,cells))
    proof.extend(extra[:8])
    return re.sub(r' *\[ref=e\d+\]','','\n'.join(proof))[:6000]


def search(body,url,step,record,typed):
    """Only newly exposed filter options qualify. Never click an action named like a status."""
    remaining=[]
    for attempt in range(3):
        form=body.split('- table',1)[0]
        statuses=STATUS+'|'+'|'.join(OPTIONS)
        filters=re.findall(r'(?im)^ *- (?:textbox|combobox) "(?:请选择|状态|Status)"'+REF+
                           r'(?: \[cursor=pointer\])?: (?:'+statuses+r')\s*$',form)
        if len(filters)==1:
            record('正在切换列表状态筛选…')
            menu=step(url,'click',filters[0])
            choices={}
            for option in OPTIONS:
                ids=controls(menu,'option|listitem',option)
                if len(ids)==1 and not controls(body,'option|listitem',option):
                    choices[option]=ids[0]
            if not attempt:
                remaining=list(choices)
            if not remaining:return
            selected=remaining.pop(0)
            if selected not in choices:return
            if selected in OPTIONS[:3]:remaining.clear()
            body=step(url,'click',choices[selected])
        elif attempt or filters or not typed:
            return
        submit=controls(body.split('- table',1)[0],'button',SUBMIT)
        if len(submit)!=1:return
        body=step(url,'click',submit[0])
        seen=set()
        for page in range(4):
            if body in seen:return
            seen.add(body)
            yield body
            nxt=controls(body,'button','下一页|Next|Next page')
            if len(nxt)!=1 or page==3:break
            record('正在翻页查找目标记录…')
            body=step(url,'click',nxt[0])
        if not remaining:return
