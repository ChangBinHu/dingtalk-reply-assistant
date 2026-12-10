"""Bounded, same-conversation reply-chain context; no inferred quote links."""
import subprocess,json
from datetime import datetime, timedelta
from urllib.parse import parse_qs,urlsplit
from .message_images import details
from .dingtalk import prefix,conversation_link


def projection(m,relation):
    from .chat_knowledge import SENSITIVE
    text=str(m.get('text',''))
    if SENSITIVE.search(text):text='[敏感内容已省略]'
    return dict(message_id=m.get('messageId',''),sender_id=m.get('senderId',''),sender=m.get('sender',''),
        time=m.get('createTime',''),text=text[:1200],relation=relation,
        quoted_id=(m.get('quotedMessage') or {}).get('messageId',''))

def nearby(task,current):
    stamp=current.get('createTime','')
    datetime.strptime(stamp,'%Y-%m-%d %H:%M:%S')
    flag='--group' if task['kind']=='group' else '--open-dingtalk-id'
    r=subprocess.run(prefix(task['profile'])+['chat','+chat-messages',flag,task['target'],'--time',stamp,
        '--direction','older','--limit','20','--no-reactions','--format','json'],capture_output=True,text=True,timeout=25)
    if r.returncode:raise ValueError('无法读取邻近消息')
    data=json.loads(r.stdout)
    if data.get('failedCount') or not isinstance(data.get('messages'),list):raise ValueError('邻近消息不完整')
    return data['messages']

def load_context(task):
    result=dict(current=None,quotes=[],nearby=[],notes=[])
    sources=[]
    if task.get('source')!='live':return result,sources
    try:
        data=details(task);mid=task['event_key'].rsplit(':',1)[-1]
        ms=data.get('messages',[])
        if data.get('messagesComplete') is not True or len(ms)!=1 or ms[0].get('messageId')!=mid:raise ValueError('当前消息未核实')
        current=ms[0];cid=current.get('conversationId')
        expected=task['target'] if task['kind']=='group' else parse_qs(urlsplit(conversation_link(task)['url']).query).get('openConversationId',[''])[0]
        if not cid or cid!=expected:raise ValueError('会话不匹配')
        sources.append((task,data));result['current']=projection(current,'当前消息')
        seen={mid};node=current
        for depth in range(3):
            quoted=node.get('quotedMessage') or {};qid=quoted.get('messageId')
            if not qid:break
            if qid in seen:result['notes'].append('引用链存在循环，已停止');break
            if quoted.get('conversationId') and quoted['conversationId']!=cid:
                result['notes'].append('引用指向其他会话，未使用');break
            seen.add(qid)
            child=dict(task,event_key=f"{task['profile']}:{cid}:{qid}")
            try:
                full=details(child);rows=full.get('messages',[])
                if full.get('messagesComplete') is not True or len(rows)!=1 or rows[0].get('messageId')!=qid or rows[0].get('conversationId')!=cid:raise ValueError('引用未核实')
                node=rows[0];result['quotes'].append(projection(node,'显式引用'+str(depth+1)))
                sources.append((child,full))
            except (ValueError,RuntimeError,OSError,subprocess.TimeoutExpired):
                if quoted.get('conversationId')==cid:result['quotes'].append(projection(quoted,'原消息携带的引用片段'))
                result['notes'].append('引用详情暂不可读取，仅使用已提供的片段');break
        if len(result['quotes'])==3 and node.get('quotedMessage'):result['notes'].append('引用链超过3层，未继续追溯')
        try:
            rows=nearby(task,current)
            for m in sorted(rows,key=lambda x:x.get('createTime','')):
                if m.get('conversationId')!=cid or m.get('messageId') in seen:continue
                if not m.get('createTime') or m['createTime']>current.get('createTime',''):continue
                # Include both sides of private chats and group candidates; routing selects the topic.
                try:
                    if datetime.strptime(current['createTime'],'%Y-%m-%d %H:%M:%S')-datetime.strptime(m['createTime'],'%Y-%m-%d %H:%M:%S')>timedelta(hours=24):continue
                except ValueError:continue
                if not m.get('messageId'):continue
                seen.add(m['messageId'])
                result['nearby'].append(projection(m,'邻近候选，非确定回复关系'))
            result['nearby']=result['nearby'][-12:]
        except (ValueError,RuntimeError,OSError,subprocess.TimeoutExpired):result['notes'].append('邻近消息暂不可读取')
    except (ValueError,RuntimeError,OSError,KeyError,TypeError,subprocess.TimeoutExpired):
        result['notes'].append('未能核实当前会话上下文，不据此推断回复关系')
    return result,sources


def select_context(conversation, planning):
    """Only model-selected, known IDs survive; explicit quotes always retain priority."""
    selected=planning.get('context_message_ids',[])
    selected={x for x in selected if isinstance(x,str)} if isinstance(selected,list) else set()
    return dict(conversation,nearby=[m for m in conversation['nearby'] if m['message_id'] in selected][:8])


def retrieval_query(text, conversation, planning):
    """Expand using verbatim terms only, never model-invented entities or facts."""
    corpus='\n'.join(m['text'] for m in conversation['quotes']+conversation['nearby'])
    terms=planning.get('knowledge_terms',[])
    terms=terms if isinstance(terms,list) else []
    grounded=[]
    for term in terms[:12]:
        if isinstance(term,str) and 2<=len(term.strip())<=80 and term.strip().casefold() in corpus.casefold():
            if term.strip() not in grounded:grounded.append(term.strip())
    return text[:4000]+('\n上下文检索线索：'+' '.join(grounded) if grounded else '')
