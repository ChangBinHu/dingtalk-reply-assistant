"""Conservative completion checks against verified conversation messages."""
from datetime import datetime


ACTIVE = {'queued', 'analyzing', 'review', 'needs_project', 'failed'}


def is_acknowledgement(text):
    if not isinstance(text, str):
        return False
    return text.strip().casefold().rstrip('。.!！～~ ').strip() in {
        'ok', 'okay', '收到', '好的', '好', '明白', '了解', '谢谢', '感谢', '嗯', '嗯嗯', '👌', '👍'}


def reply_resolution(task, messages, own_id, conversation_id):
    """Return (verified, close_reason). Never infer group replies from proximity."""
    if not own_id or not conversation_id:
        return False, ''
    original_id = task['event_key'].rsplit(':', 1)[-1]
    timeline = []
    for message in messages:
        if message.get('conversationId') != conversation_id:
            continue
        if not message.get('messageId') or not message.get('senderId'):
            return False, ''
        try:
            stamp = datetime.strptime(message.get('createTime', ''), '%Y-%m-%d %H:%M:%S')
        except (ValueError, TypeError):
            return False, ''
        timeline.append((stamp, message))
    originals = [(stamp, m) for stamp, m in timeline if m['messageId'] == original_id]
    if len(originals) != 1:
        return False, ''
    started, original = originals[0]
    if original['senderId'] == own_id or (task['kind'] == 'private' and original['senderId'] != task['target']):
        return False, ''
    if any(stamp == started and m['messageId'] != original_id for stamp, m in timeline):
        return False, ''  # Second-resolution timestamps cannot establish order here.
    later = sorted(((stamp, m) for stamp, m in timeline if stamp > started), key=lambda item: item[0])
    for _, message in later:
        quote = message.get('quotedMessage') or {}
        quoted_id = quote.get('messageId') if isinstance(quote, dict) else None
        if message['senderId'] == own_id and (message.get('text') or '').strip():
            if quoted_id == original_id or (task['kind'] == 'private' and not quoted_id):
                return True, '已在钉钉回复，旧建议已收起'
        if (task['kind'] == 'private' and message['senderId'] == task['target']
                and not is_acknowledgement(message.get('text'))):
            snapshot = task.get('snapshot', {})
            # Display-time reconciliation must not discard a burst before
            # grouping, or retire a distinct question split out of that burst.
            if ((snapshot.get('collect') and task.get('status')=='queued')
                    or message['messageId']==snapshot.get('next_topic')):
                return False, ''
            return True, '对方已有新消息，旧建议已失效，请处理新消息'
    return True, ''
