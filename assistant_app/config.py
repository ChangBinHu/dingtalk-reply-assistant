import copy
import json
import os
import re
import threading
from pathlib import Path


DEFAULT = {
    'profile': '', 'listen_at': False, 'private_mode': 'off', 'contacts': [],
    'memory_enabled': False, 'style_preferences': '',
    'knowledge_enabled': False, 'knowledge_share': False, 'knowledge_concurrency': 4,
    'notifications': True, 'assistant_avatar': True, 'assistant_animation': True, 'model': '',
    'projects': [], 'action_rules': [], 'browser_pages': [],
}


def validate_config(value):
    if not isinstance(value, dict):
        raise ValueError('配置必须为 JSON 对象')
    # Retire the short-lived configurable list without breaking installed configs.
    value = {k: v for k, v in value.items() if k != 'ignored_private_contacts'}
    unknown = set(value)-set(DEFAULT)
    if unknown:
        raise ValueError('未知配置字段: '+', '.join(sorted(unknown)))
    cfg = copy.deepcopy(DEFAULT)
    cfg.update(value)
    from .browser_review import validate_pages
    validate_pages(cfg['browser_pages'])
    if cfg['private_mode'] not in ('all', 'contacts', 'off'):
        raise ValueError('私聊模式必须为 all、contacts 或 off')
    for field in ('profile', 'model'):
        if not isinstance(cfg[field], str) or len(cfg[field]) > 200 or '\x00' in cfg[field]:
            raise ValueError(f'{field} 格式不正确')
    if ',' in cfg['profile']:
        raise ValueError('每个实例只能选择一个组织')
    if not isinstance(cfg['style_preferences'], str) or len(cfg['style_preferences']) > 3000:
        raise ValueError('风格偏好不能超过 3000 字符')
    for field in ('listen_at', 'notifications', 'assistant_avatar', 'assistant_animation', 'memory_enabled', 'knowledge_enabled', 'knowledge_share'):
        if type(cfg[field]) is not bool:
            raise ValueError(f'{field} 必须为布尔值')
    if type(cfg['knowledge_concurrency']) is not int or not 1 <= cfg['knowledge_concurrency'] <= 4:
        raise ValueError('知识整理并发数必须为 1～4 的整数')
    # Keep legacy animation values readable, but the avatar switch owns both.
    cfg['assistant_animation'] = cfg['assistant_avatar']
    if not isinstance(cfg['projects'], list) or len(cfg['projects']) > 30:
        raise ValueError('最多支持 30 个项目')
    ids = set()
    for project in cfg['projects']:
        if not isinstance(project, dict) or set(project)-{'kind'} != {'id', 'name', 'path', 'description', 'keywords'}:
            raise ValueError('项目需要 id/name/path/description/keywords 字段')
        project.setdefault('kind', 'code')
        if project['kind'] not in ('code', 'knowledge'):
            raise ValueError('资料类型必须为 code 或 knowledge')
        if not isinstance(project['id'], str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,60}', project['id']) or project['id'] in ids:
            raise ValueError('项目 ID 必须唯一且仅包含字母数字、下划线或短横线')
        ids.add(project['id'])
        if not isinstance(project['name'], str) or not project['name'].strip():
            raise ValueError('项目名称不能为空')
        if not isinstance(project['description'], str) or len(project['description']) > 3000:
            raise ValueError('项目描述不能超过 3000 字符')
        if not isinstance(project['path'], str) or not Path(project['path']).expanduser().is_dir():
            raise ValueError('项目目录不存在: '+str(project['path']))
        project['path'] = str(Path(project['path']).expanduser().resolve())
        if not isinstance(project['keywords'], list) or len(project['keywords']) > 50 or any(not isinstance(x, str) or not x.strip() or len(x) > 100 for x in project['keywords']):
            raise ValueError('keywords 必须是最多 50 个非空关键词')
    if not isinstance(cfg['contacts'], list) or len(cfg['contacts']) > 30:
        raise ValueError('联系人最多支持 30 位')
    ids = set()
    for contact in cfg['contacts']:
        if not isinstance(contact, dict) or set(contact) != {'user_id', 'name'}:
            raise ValueError('联系人需要 user_id 和 name')
        if not isinstance(contact['user_id'], str) or not re.fullmatch(r'[\w.-]{1,128}', contact['user_id']) or contact['user_id'] in ids:
            raise ValueError('联系人 user_id 无效或重复，请使用 dws 查询到的真实 ID')
        if not isinstance(contact['name'], str) or not contact['name'].strip():
            raise ValueError('联系人名称不能为空')
        ids.add(contact['user_id'])
    from .action_rules import validate_rules
    validate_rules(cfg['action_rules'],cfg['projects'])
    return cfg


class Config:
    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.RLock()
        loaded=json.loads(self.path.read_text()) if self.path.exists() else DEFAULT
        for rule in loaded.get('action_rules',[]):
            if not rule.get('description','').strip():rule['enabled']=False
        self.value = validate_config(loaded)
        if not self.path.exists():
            self.save(self.value)

    def get(self):
        with self.lock:
            return copy.deepcopy(self.value)

    def save(self, value):
        cfg = validate_config(value)
        with self.lock:
            tmp = self.path.with_suffix('.tmp')
            tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2)+'\n')
            os.chmod(tmp, 0o600)
            tmp.replace(self.path)
            self.value = cfg
        return self.get()
