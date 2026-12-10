"""Shared relevance ranking for topic summaries and original knowledge excerpts."""
import json
import re
from .knowledge_quality import boilerplate,topic_usable


def query_keys(query):
    from .chat_knowledge import DOMAIN, terms
    domains=sorted(set(DOMAIN.findall(query.lower())))
    identifiers=sorted(set(re.findall(r'[a-zA-Z][a-zA-Z0-9_-]{2,}',query.lower()))-{'http','https','api','www','com','the'})
    return domains or identifiers or terms(query),bool(domains or identifiers)


def topic_text(content):
    data=json.loads(content)
    return '\n'.join([data.get(k,'') for k in ('title','background','conclusion','unresolved','changes')]+
                     [s.get('text','')+'\n'+s.get('quoted_text','') for s in data.get('sources',[])])


def relevance(query,text):
    from .chat_knowledge import DOMAIN,MIGRATION
    keys,strong=query_keys(query)
    lower=text.lower()
    matched=[k for k in keys if (re.search(r'(?<![a-z0-9_-])'+re.escape(k)+r'(?![a-z0-9_-])',lower) if strong else k in lower)]
    if not matched or (not strong and len(keys)>=3 and len(matched)<2):return 0
    score=len(matched)*(10 if strong else 1)
    score+=sum(k in lower[:300] for k in matched)*3
    domain_question='域名' in query or bool(DOMAIN.search(query))
    if domain_question and ('域名' in text or DOMAIN.search(text)):
        if MIGRATION.search(text) or re.search(r'域名.{0,15}(迁移|更换|改过|下线)|改过.{0,8}域名',text):score+=25
    return score


def candidates(db,profile,query,topics=False,limit=40):
    keys,_=query_keys(query)
    if not keys:return []
    column='content' if topics else 'body'
    table='knowledge_topics' if topics else 'entries'
    order='updated' if topics else 'timestamp'
    def rank(value):
        try:
            if (topics and not topic_usable(json.loads(value))) or (not topics and boilerplate(value)):return 0
            return relevance(query,topic_text(value) if topics else value)
        except (ValueError,TypeError,KeyError):return 0
    db.create_function('knowledge_rank',1,rank)
    exclusion='' if topics else """ AND NOT EXISTS (
        SELECT 1 FROM topic_messages tm LEFT JOIN knowledge_topics kt ON kt.id=tm.topic
        WHERE tm.profile=entries.profile AND tm.target=entries.target AND tm.mid=entries.message_id
        AND (tm.state IN ('ignored','deleted') OR kt.deleted=1
             OR json_extract(kt.content,'$.knowledge_type') IN ('open','tentative','noise'))) """
    # Rank before limiting: newer generic fragments cannot crowd out old exact evidence.
    return [dict(r) for r in db.execute(f'SELECT *,knowledge_rank({column}) AS relevance FROM {table} WHERE profile=? AND deleted=0 AND ('+
        ' OR '.join(f'instr(lower({column}),?)>0' for _ in keys)+f') AND knowledge_rank({column})>0 {exclusion} ORDER BY relevance DESC,{order} DESC LIMIT ?', [profile]+keys+[limit])]


def budget(complex_question=False):
    complex_question=complex_question is True
    return dict(max_items=10 if complex_question else 6,
                max_chars=40000 if complex_question else 24000, max_item_chars=12000)


def encoded_size(value):
    return len(json.dumps(value,ensure_ascii=False))


def bounded_row(row, max_chars):
    if encoded_size(row)<=max_chars:return row
    if row['kind']!='topic':return None
    value=json.loads(row['body'])
    # Facts retain their exact evidence quotes; remove duplicated full source bodies only.
    sources=[{k:v for k,v in source.items() if k not in ('text','quoted_text')} for source in value.get('sources',[])]
    value=dict(value,sources=sources,source_text_omitted=True)
    row=dict(row,body=json.dumps(value,ensure_ascii=False),sources=sources)
    return row if encoded_size(row)<=max_chars else None


def combined(knowledge,profile,query,complex_question=False):
    rows=knowledge.topics.context(profile,query,limit=40)
    with knowledge.db() as db:
        rows.extend({k:r[k] for k in ('id','message_id','target','kind','sender','timestamp','body')} for r in candidates(db,profile,query))
    def score(row):return relevance(query,topic_text(row['body']) if row['kind']=='topic' else row['body'])
    rows.sort(key=lambda r:(score(r),str(r['timestamp'])),reverse=True)
    limits=budget(complex_question)
    result=[];seen=set();bodies=set();used=2;best=score(rows[0]) if rows else 0
    for row in rows:
        if score(row)<best*.5:continue
        ids={(row['target'],s['key']) for s in row.get('sources',[])} if row['kind']=='topic' else {(row['target'],row['message_id'] or row['id'])}
        if ids and ids<=seen:continue
        body_key=' '.join(row['body'].split())
        if body_key in bodies:continue
        packed=bounded_row(row,limits['max_item_chars'])
        if packed is None:continue
        cost=encoded_size(packed)+(2 if result else 0)
        if used+cost>limits['max_chars']:continue
        used+=cost;seen.update(ids);bodies.add(body_key);result.append(packed)
        if len(result)==limits['max_items']:break
    return result
