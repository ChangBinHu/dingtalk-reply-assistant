"""Classify observed system summaries, independent of sender names or IDs.

DWS projects these as ordinary private text events, not a distinct call event.
Match the complete observed template; do not filter by keywords in prose.
"""
import re
from urllib.parse import urlsplit, parse_qs

CALL_SUMMARY = re.compile(r'(未接来电|最近通话)\s*[:：]\s*([^\r\n]+)')
CONTACT = re.compile(r'[\w\-·.]{1,32}', re.UNICODE)


# DWS's observed native mail projection ends with an auth link and two
# identical detail links. A single shared link is not a notification proof.
MAIL_LINK = re.compile(r'^\[(dingtalk://[^\s\]]+)\]\(\1\)$')


def mail_notification(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) < 6 or re.search(r'[?？]|请问|怎么|如何|帮我|帮忙', '\n'.join(lines[:-3])):
        return False
    links = [MAIL_LINK.fullmatch(line) for line in lines[-3:]]
    if not all(links):
        return False
    try:
        urls = [urlsplit(link[1]) for link in links]
        if any(u.scheme != 'dingtalk' or u.netloc != 'dingtalkclient' for u in urls):
            return False
        if urls[0].path != '/page/link' or any(u.path != '/page/maildetail' for u in urls[1:]):
            return False
        target = urlsplit(parse_qs(urls[0].query).get('url', [''])[0])
        if target.scheme != 'https' or target.netloc != 'h5.dingtalk.com' or target.path != '/mail/auth.html':
            return False
        queries = [parse_qs(u.query) for u in [target, *urls[1:]]]
        identities = [(q.get('email'), q.get('mailmessageid')) for q in queries]
        return all(email and mid for email, mid in identities) and identities[0] == identities[1] == identities[2]
    except ValueError:
        return False


def system_message_category(message):
    if message.get('source') != 'live' or message.get('kind') != 'private':
        return None
    text = message.get('text', '')
    if not isinstance(text, str):
        return None
    if text.strip() == '[互动卡片]':
        return 'opaque_card'
    if mail_notification(text):
        return 'mail_notification'
    match = CALL_SUMMARY.fullmatch(text.strip())
    if not match:
        return None
    contacts = re.split(r'[,，、]', match[2])
    if not all(CONTACT.fullmatch(contact.strip()) for contact in contacts):
        return None
    return 'missed_calls' if match[1] == '未接来电' else 'recent_calls'
