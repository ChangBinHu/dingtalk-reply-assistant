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
        has_image=(m.get('messageType') or m.get('msgType')) in ('image','picture') or '[图片' in text or
                  any(isinstance(r,dict) and r.get('resourceIdType')=='mediaId' for r in m.get('resourceRefs') or []),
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
        batch = task.get('snapshot',{}).get('batch',[])
        if batch:
            from .message_batch import verified
            if current.get('senderId') != task['snapshot']['incoming_sender']:
                return dict(current=None,quotes=[],nearby=[],notes=['连续消息发送人不一致']), []
            earlier = []
            result['batch'] = []
            for part in batch[:-1]:
                child = dict(task,event_key=part['event_key'],text=part['text'],_batch_part=True)
                seen.add(part['event_key'].rsplit(':',1)[-1])
                try:
                    full = verified(child,cid)
                    result['batch'].append(projection(full['messages'][0],'同一问题的连续消息'))
                    earlier.append((child,full))
                except (ValueError,RuntimeError,OSError,KeyError,TypeError,subprocess.TimeoutExpired):
                    result['notes'].append('部分连续消息未能重新核实，未读取其中的图片')
            sources.extend(earlier)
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


def image_hint(text):
    return any(word in text for word in ('上面','上边','上述','前面','刚发','刚才发','截图','图片','看图','如图','图中','图里','配图','张图','附图','这图','照片'))


def related_sources(task, conversation, sources, followup, select):
    """Let the model request only IDs from independently verified conversation history."""
    current=conversation.get('current')
    if task.get('snapshot',{}).get('batch') and not image_hint(followup):
        return [],[]
    if not sources or not current or not current['sender_id']:
        return [],[]
    if any(m.get('has_image') for m in [current,*conversation['quotes']]) and not image_hint(followup):
        return [],[]
    fmt='%Y-%m-%d %H:%M:%S'
    candidates=[]
    for row in conversation['nearby']:
        if row['sender_id']!=current['sender_id'] or not row.get('has_image'):continue
        try:
            age=datetime.strptime(current['time'],fmt)-datetime.strptime(row['time'],fmt)
        except (ValueError,TypeError):continue
        if timedelta()<=age<=timedelta(minutes=30):candidates.append(row)
    if not candidates:return [],[]
    if len(candidates)==1 and (image_hint(task.get('text','')) or image_hint(followup)):
        chosen=candidates
    else:
        try:
            ids=select([m['message_id'] for m in candidates])
            chosen=[m for m in candidates if m['message_id'] in ids][-4:]
        except (ValueError,RuntimeError,TypeError,KeyError,OSError,subprocess.TimeoutExpired):
            return [],['关联图片判断失败，可重试']
    cid=sources[0][1]['messages'][0]['conversationId']
    found=[];warnings=[]
    for row in chosen:
        try:
            mid=row['message_id']
            child=dict(task,event_key=f"{task['profile']}:{cid}:{mid}",_nearby_image=True)
            data=details(child)
            messages=data.get('messages',[])
            if data.get('messagesComplete') is not True or len(messages)!=1:raise ValueError()
            m=messages[0]
            if (m.get('conversationId'),m.get('messageId'),m.get('senderId'),m.get('createTime'))!=(
                    cid,mid,row['sender_id'],row['time']):raise ValueError()
            found.append((child,data))
        except (ValueError,RuntimeError,OSError,KeyError,TypeError,subprocess.TimeoutExpired):
            warnings.append('关联图片来源无法核实，未读取')
    return found,warnings
