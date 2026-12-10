"""Evidence gates shared by history import, incremental ingestion and retrieval."""
import re

ACK = re.compile(r'^(收到|好的|好|了解|明白|谢谢|感谢|嗯|嗯嗯|嗯是的|ok|没问题)[。.!！\s]*$',re.I)
SELF_MEMORY = re.compile(r'已经牢牢记下|已写进.*持久记忆|下次.*一定.*(记住|优先|不会)|每个会话都会自动注入')
REQUEST = re.compile(r'^(请|麻烦|方便|能否).*(提供|补充).*(地址|版本|报错|日志|信息|现象)')
PROMISE = re.compile(r'^(收到|好的|了解)[，,。\s]*(我会|会尽快|会第一时间)')


def boilerplate(text):
    text=text.strip()
    return bool(ACK.fullmatch(text) or (len(text)<200 and (SELF_MEMORY.search(text) or REQUEST.search(text) or PROMISE.search(text))))


def concrete(text):
    text=text.strip()
    if len(text)<8 or boilerplate(text):return False
    if text.endswith(('?','？')) or re.search(r'吗[。！!\s]*$',text):return False
    if re.search(r'^(请问|为什么|如何|谁知道)|可能是|推测|尚未确认|待核实|需要进一步确认',text):return False
    return True


def topic_usable(value):
    return value.get('knowledge_type')=='confirmed' and bool(value.get('facts'))


def validate_facts(group,sources):
    kind=group.get('knowledge_type');facts=group.get('facts')
    if kind not in ('confirmed','tentative','open','noise') or not isinstance(facts,list) or len(facts)>8:
        raise ValueError('invalid knowledge quality')
    source_map={s['key']:s for s in sources}
    for fact in facts:
        if not isinstance(fact,dict) or not isinstance(fact.get('text'),str) or not 1<=len(fact['text'])<=600:raise ValueError('invalid fact')
        evidence=fact.get('evidence')
        if not isinstance(evidence,list) or not 1<=len(evidence)<=4:raise ValueError('fact needs evidence')
        substantive=False
        for item in evidence:
            if not isinstance(item,dict):raise ValueError('invalid evidence')
            source=source_map.get(item.get('message_id'));quote=item.get('quote')
            if not source or not isinstance(quote,str) or not quote.strip() or len(quote)>1500 or quote not in source['text']:
                raise ValueError('unsupported quote')
            substantive=substantive or concrete(quote)
        if kind=='confirmed' and not substantive:raise ValueError('question or acknowledgement is not a fact')
    if kind=='confirmed' and not facts:raise ValueError('confirmed knowledge requires cited facts')
    return kind,facts


REPLY_GUIDANCE = (
    '回答质量要求：先判断提供的知识是否直接回答当前问题。confirmed表示有历史原文支持，不表示今天线上已验证；'
    '优先依据facts及其原文引用回答，先给结论和具体可执行做法，必要时简短注明历史时间或适用范围。'
    '不得将未解决问题、推测、套话或旧摘要自行当作结论；后续明确更正优先于早期说法。'
    '历史已给出的答案不要再次要求对方提供；忽略无关片段，不在回复中罗列无关检索结果。'
    '只有缺失信息确实影响结论时才问最关键的一项，不套用地址、版本、日志、VPN等排查清单。'
    '若证据不足，简短说明能确认的部分及还缺什么，不编造，不空泛承诺排查。'
)
