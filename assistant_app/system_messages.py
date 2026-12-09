"""Classify observed system summaries, independent of sender names or IDs.

DWS projects these as ordinary private text events, not a distinct call event.
Match the complete observed template; do not filter by keywords in prose.
"""
import re

CALL_SUMMARY = re.compile(r'(未接来电|最近通话)\s*[:：]\s*([^\r\n]+)')
CONTACT = re.compile(r'[\w\-·.]{1,32}', re.UNICODE)


def system_message_category(message):
    if message.get('source') != 'live' or message.get('kind') != 'private':
        return None
    text = message.get('text', '')
    if not isinstance(text, str):
        return None
    match = CALL_SUMMARY.fullmatch(text.strip())
    if not match:
        return None
    contacts = re.split(r'[,，、]', match[2])
    if not all(CONTACT.fullmatch(contact.strip()) for contact in contacts):
        return None
    return 'missed_calls' if match[1] == '未接来电' else 'recent_calls'
