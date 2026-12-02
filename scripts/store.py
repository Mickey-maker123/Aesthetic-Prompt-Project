"""UTF-8 persistence, optimistic revisions and recoverable multi-file writes."""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import os
import re
import tempfile
import uuid

VERSION = '1.0.4'
SCHEMA = 2
DIMENSIONS = {
    'composition_space': '构图与空间', 'color_relationships': '色彩关系',
    'lighting': '光影', 'material_expression': '材质与表现',
    'subject_environment': '主体与环境关系', 'mood_intent': '氛围与表现意图',
    'subject_identity': '题材与主体身份', 'custom': '用户自定义描述'
}


class LabError(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise LabError(message)


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def uid(prefix):
    return prefix + '-' + uuid.uuid4().hex


def identifier(value):
    require(isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,159}', value), '无效稳定 ID')
    return value


def text(value):
    return isinstance(value, str) and bool(value.strip())


def strings(value):
    return isinstance(value, list) and all(text(x) for x in value)


def inside(root, path):
    root = Path(root).resolve()
    target = Path(path)
    target = (root / target).resolve() if not target.is_absolute() else target.resolve()
    require(target.is_relative_to(root), '路径越出项目边界')
    return target


def dumps(value):
    return json.dumps(value, ensure_ascii=False, indent=2) + '\n'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def atomic_text(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def write_json(path, value):
    atomic_text(path, dumps(value))


def defaults():
    return {
        **{f'preferences/{key}.md': f'# {title}\n\n尚无确认的操作偏好。不要把示例、观察或本次要求当成长久喜好。\n' for key, title in DIMENSIONS.items()},
        'project.json': {'version': VERSION, 'schema_version': SCHEMA, 'migration': None},
        'config/user-settings.json': {
            'schema_version': SCHEMA, 'revision': 0, 'onboarding': {'completed': False},
            'interaction': {'mode': 'standard', 'clarification_questions': 2,
                            'questionnaire_page_size': 3, 'language': 'zh-CN'},
            'iteration': {'cadence': 'balanced', 'max_proposals_per_round': 1},
            'storage': {'archive_accessible_chat_attachments': True,
                        'auto_git_commit': False, 'auto_git_push': False},
            'platform': {'preferred': 'Krea', 'model': None, 'verified_profile': None},
            'timezone': 'Asia/Shanghai'},
        'samples/index.json': {'schema_version': 1, 'samples': []},
        'knowledge/dimensions.json': {'schema_version': SCHEMA, 'dimensions': DIMENSIONS},
        'knowledge/aesthetic-profiles.json': {'schema_version': SCHEMA, 'revision': 0,
                                             'profiles': [], 'compatibility_rules': []}
    }


EMPTY_DIRS = ['samples/inbox', 'samples/library', 'sessions', 'state/questionnaires',
              'state/profile-candidates', 'state/proposals', 'state/history', 'state/previews']


def initialize(root):
    """Called only for a new destination, never reset an existing instance."""
    root = Path(root)
    require(not (root / 'project.json').exists(), '目标已初始化，拒绝重置')
    for rel, value in defaults().items():
        require(not (root / rel).exists(), f'目标已有运行数据：{rel}')
    for rel, value in defaults().items():
        if isinstance(value, str):
            atomic_text(root / rel, value)
        else:
            write_json(root / rel, value)
    atomic_text(root / 'knowledge/feedback.jsonl', '')
    atomic_text(root / 'state/session-summary.md', '# 恢复入口\n\n全新原型，尚未初始化，无私人样本和档案。先运行 status，根据当前请求开始。\n')
    for rel in EMPTY_DIRS:
        (root / rel).mkdir(parents=True, exist_ok=True)
        (root / rel / '.gitkeep').touch()


class Store:
    def __init__(self, root):
        self.root = Path(root).resolve()

    def path(self, rel):
        return inside(self.root, rel)

    def read(self, rel):
        return read_json(self.path(rel))

    def events(self):
        result = []
        for number, line in enumerate(self.path('knowledge/feedback.jsonl').read_text(encoding='utf-8-sig').splitlines(), 1):
            if line.strip():
                try:
                    result.append(json.loads(line))
                except ValueError as exc:
                    raise LabError(f'证据库第 {number} 行无效') from exc
        return result

    def event(self, kind, raw_text, source, **fields):
        require(text(raw_text) and text(source), '事件必须有真实文本和来源')
        return {'id': uid('evt'), 'at': now(), 'kind': kind, 'text': raw_text, 'source': source, **fields}

    @contextmanager
    def lock(self, recovery=False):
        path = self.path('state/write.lock')
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError as exc:
            raise LabError('项目正在写入或有遗留锁；确认无活跃进程后才清理，不覆盖其他智能体的写入') from exc
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                f.write(f'pid={os.getpid()}\nat={now()}\n')
            require(recovery or not self.path('state/pending-transaction.json').exists(), '存在未完成事务，请先 recover')
            yield
        finally:
            path.unlink(missing_ok=True)

    def commit(self, updates, new_events=()):
        """Caller holds project lock. Journal contains exact before/after texts."""
        require(not self.path('state/pending-transaction.json').exists(), '存在未完成事务')
        changes = dict(updates)
        if new_events:
            records = self.events()
            ids = {x['id'] for x in records}
            require(not (ids & {x['id'] for x in new_events}), '事件 ID 重复')
            changes['knowledge/feedback.jsonl'] = ''.join(json.dumps(x, ensure_ascii=False) + '\n' for x in records + list(new_events))
        entries = []
        for rel, value in changes.items():
            path = self.path(rel)
            require(rel != 'state/pending-transaction.json' and rel != 'state/write.lock', '保留事务路径不可覆盖')
            before = path.read_text(encoding='utf-8') if path.exists() else None
            after = value if isinstance(value, str) else dumps(value)
            entries.append({'path': path.relative_to(self.root).as_posix(), 'before': before, 'after': after})
        payload = {'id': uid('tx'), 'entries': entries}
        write_json(self.path('state/pending-transaction.json'), {'payload': payload, 'sha256': digest(dumps(payload).encode('utf-8'))})
        self.recover()

    def recover(self):
        pending = self.path('state/pending-transaction.json')
        require(pending.exists(), '没有待恢复事务')
        document = read_json(pending)
        payload = document['payload']
        require(document['sha256'] == digest(dumps(payload).encode('utf-8')), '事务内容指纹不匹配，停止恢复')
        # Check every target before writing any of them.
        for entry in payload['entries']:
            require(entry['path'] not in {'state/pending-transaction.json', 'state/write.lock'}, '非法事务目标')
            path = self.path(entry['path'])
            current = path.read_text(encoding='utf-8') if path.exists() else None
            require(current in (entry['before'], entry['after']), f'外部修改冲突：{entry["path"]}')
        for entry in payload['entries']:
            atomic_text(self.path(entry['path']), entry['after'])
        pending.unlink()
        return {'recovered': payload['id']}

    def json_files(self, folder):
        return [read_json(p) for p in sorted(self.path(folder).glob('*.json'))]

    def sample(self, sample_id):
        matches = [s for s in self.read('samples/index.json')['samples'] if s['id'] == sample_id]
        require(len(matches) == 1, '未知样本 ID，请先 scan')
        return matches[0]

    def current_image(self, sample_id):
        sample = self.sample(sample_id)
        for rel in sample['paths']:
            path = self.path(rel)
            if path.is_file() and digest(path.read_bytes()) == sample['sha256']:
                return rel
        return None

    def knowledge(self):
        return self.read('knowledge/aesthetic-profiles.json')

    def assert_revision(self, doc, expected):
        require(type(expected) is int and doc['revision'] == expected, '版本冲突：请重新读取当前文件再提交')
