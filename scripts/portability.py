"""Explicit clean-template export, private backup and out-of-place migration."""
from pathlib import Path, PurePosixPath
import json
import os
import shutil
import tempfile
import zipfile
from store import Store, VERSION, defaults, initialize, read_json, write_json, atomic_text, digest, dumps, require, inside

MANIFEST = 'distribution-manifest.json'


def static_files(root):
    manifest = read_json(Path(root) / MANIFEST)
    require(manifest['version'] == VERSION, '分发清单版本不匹配')
    for rel, expected in manifest['files'].items():
        path = inside(root, rel)
        require(path.is_file() and digest(path.read_bytes()) == expected, f'通用文件已修改：{rel}；请审查后重新生成分发清单，不能静默导出可能夹带私料的代码/文档')
    return manifest


def separate_destination(source, destination):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    require(not destination.is_relative_to(source) and not source.is_relative_to(destination), '导出/迁移目标须与源目录相互独立')
    require(not destination.exists(), '目标已存在，拒绝覆盖')
    return destination


def clean_into(source, destination):
    manifest = static_files(source)
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    for rel in list(manifest['files']) + [MANIFEST]:
        target = inside(destination, rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(inside(source, rel), target)
    initialize(destination)


def export_clean(store, destination):
    destination = separate_destination(store.root, destination)
    static_files(store.root)  # Fail before creating output if generic files have changed.
    destination.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix='.clean-stage-', dir=destination.parent))
    clean_into(store.root, stage)
    from validation import validate
    validate(Store(stage))
    assert_clean(Store(stage))
    os.replace(stage, destination)
    return {'clean_project': str(destination), 'personal_data_copied': False}


def assert_clean(store):
    manifest = static_files(store.root)
    for rel, empty in defaults().items():
        actual = store.path(rel).read_text(encoding='utf-8') if isinstance(empty, str) else store.read(rel)
        require(actual == empty, f'不是干净初始状态：{rel}')
    require(store.events() == [], '证据库不为空')
    runtime_roots = ['samples/inbox', 'samples/library', 'sessions', 'state/questionnaires',
                     'state/profile-candidates', 'state/proposals', 'state/module-proposals', 'state/module-history', 'state/examples', 'state/experiments', 'state/history', 'state/previews', 'state/questionnaire-reviews']
    for folder in runtime_roots:
        require(not any(p.is_file() and p.name != '.gitkeep' for p in store.path(folder).rglob('*')), f'包含运行资料：{folder}')
    allowed = set(manifest['files']) | {MANIFEST, *defaults(), 'knowledge/feedback.jsonl', 'state/session-summary.md'}
    for path in store.root.rglob('*'):
        rel = path.relative_to(store.root)
        if not path.is_file() or any(p in {'__pycache__', '.git', 'work'} for p in rel.parts) or path.name == '.gitkeep':
            continue
        require(rel.as_posix() in allowed, f'不在干净模板允许清单：{rel.as_posix()}')
    require(store.path('state/session-summary.md').read_text(encoding='utf-8') == '# 恢复入口\n\n全新原型，尚未初始化，无私人样本和档案。先运行 status，根据当前请求开始。\n', '恢复摘要包含运行信息')
    return {'clean': True, 'version': VERSION}


def backup(store, destination):
    from validation import validate
    validate(store)
    destination = Path(destination).resolve()
    require(not destination.is_relative_to(store.root) and not destination.exists(), '备份须使用项目外未占用的 ZIP 路径')
    destination.parent.mkdir(parents=True, exist_ok=True)
    members = {}
    for path in sorted(store.root.rglob('*')):
        rel = path.relative_to(store.root)
        if not path.is_file() or path.is_symlink() or any(p in {'.git', 'work', '__pycache__'} for p in rel.parts) or path.suffix in {'.tmp', '.lock', '.pyc'}:
            continue
        inside(store.root, path)
        members[rel.as_posix()] = path.read_bytes()
    checksum = {'kind': 'private-backup', 'version': VERSION, 'files': {r: digest(b) for r, b in members.items()}}
    temporary = destination.with_name(destination.name + '.tmp')
    require(not temporary.exists(), '备份临时路径已有文件')
    with zipfile.ZipFile(temporary, 'x', zipfile.ZIP_DEFLATED) as bundle:
        for rel, content in members.items():
            bundle.writestr(rel, content)
        bundle.writestr('backup-manifest.json', dumps(checksum))
    os.replace(temporary, destination)
    return {'private_backup': str(destination), 'files': len(members), 'uploaded': False}


def restore(archive, destination):
    destination = Path(destination).resolve()
    require(not destination.exists(), '恢复目标必须不存在')
    with zipfile.ZipFile(archive) as bundle:
        names = bundle.namelist()
        require(len(names) == len(set(names)), '备份包含重复文件名')
        for name in names:
            p = PurePosixPath(name)
            require(not p.is_absolute() and '..' not in p.parts and '\\' not in name and ':' not in name, '备份包含越界路径')
        manifest = json.loads(bundle.read('backup-manifest.json').decode('utf-8'))
        require(manifest['kind'] == 'private-backup' and manifest['version'] == VERSION, '备份类型或版本不支持')
        require(set(names) == set(manifest['files']) | {'backup-manifest.json'}, '备份文件清单不一致')
        for rel, sha in manifest['files'].items():
            require(digest(bundle.read(rel)) == sha, '备份内容校验失败')
        destination.parent.mkdir(parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(prefix='.restore-stage-', dir=destination.parent))
        for rel in manifest['files']:
            target = inside(stage, rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(bundle.read(rel))
    from validation import validate
    validate(Store(stage))
    os.replace(stage, destination)
    return {'restored': str(destination), 'knowledge_preserved': True}


def migration_plan(source):
    source = Path(source).resolve()
    require(not (source / 'state/pending-transaction.json').exists() and not (source / 'state/write.lock').exists(), '旧实例有未完成事务或写入，请先在旧环境处理')
    prefs = read_json(inside(source, 'knowledge/preferences.json'))
    settings = read_json(inside(source, 'config/user-settings.json'))
    index = read_json(inside(source, 'samples/index.json'))
    require(prefs['schema_version'] == settings['schema_version'] == index['schema_version'] == 1, '仅支持 v0.1.0 数据契约')
    require(isinstance(prefs['preferences'], list), '旧偏好结构无效')
    entries = ['knowledge/preferences.json', 'knowledge/feedback.jsonl', 'config/user-settings.json', 'samples/index.json']
    for folder in ('samples/inbox', 'samples/library', 'state', 'sessions'):
        base = inside(source, folder)
        if base.exists():
            for path in base.rglob('*'):
                if path.is_file() and not path.is_symlink() and path.suffix not in {'.tmp', '.lock', '.pyc'} and '__pycache__' not in path.parts:
                    entries.append(inside(source, path).relative_to(source).as_posix())
    files = {rel: digest(inside(source, rel).read_bytes()) for rel in sorted(set(entries))}
    require(all(not Path(rel).is_absolute() for s in index['samples'] for rel in s['paths']), '旧样本包含绝对路径，先人工处理')
    for s in index['samples']:
        for rel in s['paths']:
            require(rel.startswith(('samples/inbox/', 'samples/library/')) and rel in files, '旧样本路径不在允许的素材目录')
            require(files[rel] == s['sha256'], '旧索引与图片不一致，请先在旧实例扫描并确认')
    return {'supported': True, 'from_version': '0.1.0', 'to_version': VERSION,
            'source_fingerprint': digest(dumps(files).encode('utf-8')),
            'files': files, 'preference_count': len(prefs['preferences']), 'sample_count': len(index['samples']),
            'mapping': '原偏好逐条保留为 compatibility_rules，不自动归组或扩大范围；旧历史/会话归档，原ID和反馈保留。'}


def migrate(store, source, destination=None, dry_run=False):
    source = Path(source).resolve()
    if (source / 'project.json').exists() and read_json(source / 'project.json').get('version') in {'0.1.1', '1.0.1', '1.0.2', '1.0.3'}:
        return migrate_v2(store, source, destination, dry_run)
    plan = migration_plan(source)
    if dry_run:
        return {k: v for k, v in plan.items() if k != 'files'} | {'dry_run': True, 'writes': 0}
    require(destination is not None, '实际迁移必须指定新的 destination，不支持原地迁移')
    destination = Path(destination).resolve()
    require(not destination.is_relative_to(source) and not source.is_relative_to(destination), '迁移目录必须与旧实例独立')
    require(not destination.is_relative_to(store.root) and not store.root.is_relative_to(destination), '迁移目录必须与运行工具的项目独立')
    if destination.exists():
        info = read_json(destination / 'project.json')
        require(info.get('migration') == {'from': '0.1.0', 'source_fingerprint': plan['source_fingerprint']}, '目标已有其他内容或源数据已变化，拒绝覆盖')
        from validation import validate
        validate(Store(destination))
        return {'already_migrated': True, 'destination': str(destination)}
    destination.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix='.migration-stage-', dir=destination.parent))
    clean_into(store.root, stage)
    target = Store(stage)
    prefs = read_json(source / 'knowledge/preferences.json')
    old_settings = read_json(source / 'config/user-settings.json')
    for rel in plan['files']:
        if rel.startswith('samples/') or rel == 'knowledge/feedback.jsonl':
            output = target.path(rel)
        else:
            output = target.path('state/legacy-v0.1.0/' + rel)
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(inside(source, rel), output)
    known = target.knowledge()
    known['compatibility_rules'] = [{'id': p['id'], 'migration_origin': '0.1.0', 'original': p} for p in prefs['preferences']]
    write_json(target.path('knowledge/aesthetic-profiles.json'), known)
    settings = target.read('config/user-settings.json')
    settings['onboarding'] = old_settings['onboarding']
    settings['interaction']['mode'] = old_settings['interaction']['mode']
    settings['interaction']['clarification_questions'] = old_settings['interaction'].get('max_questions_per_round', 2)
    settings['iteration']['cadence'] = old_settings['iteration']['cadence']
    settings['storage'] = old_settings['storage']
    settings['platform'] = old_settings['platform']
    settings['timezone'] = old_settings.get('timezone', 'UTC')
    write_json(target.path('config/user-settings.json'), settings)
    info = target.read('project.json')
    info['migration'] = {'from': '0.1.0', 'source_fingerprint': plan['source_fingerprint']}
    write_json(target.path('project.json'), info)
    require(migration_plan(source)['source_fingerprint'] == plan['source_fingerprint'], '迁移期间源数据变化，目标未发布；暂存副本供排查')
    from validation import validate
    validate(target)
    from runtime import checkpoint
    checkpoint(target)
    os.replace(stage, destination)
    return {'migrated': str(destination), 'compatibility_rules': len(known['compatibility_rules']), 'source_modified': False}


def migrate_v2(store, source, destination, dry_run):
    """Preserve schema-2 runtime bytes; never infer new operational preferences."""
    require(read_json(source / 'project.json').get('schema_version') == 2, '源数据契约不受支持')
    require(not (source / 'state/write.lock').exists() and not (source / 'state/pending-transaction.json').exists(), '源实例写入或恢复中')
    def inventory():
        result = {}
        for base in ('config', 'samples', 'knowledge', 'state', 'sessions', 'preferences'):
            for p in (source / base).rglob('*'):
                require(not p.is_symlink() and not getattr(p, 'is_junction', lambda: False)(), '迁移源含链接，拒绝跟随')
                if p.is_file() and p.suffix not in {'.lock', '.tmp', '.pyc'}:
                    rel = p.relative_to(source).as_posix()
                    result[rel] = digest(inside(source, rel).read_bytes())
        result['project.json'] = digest((source / 'project.json').read_bytes())
        return result
    files = inventory()
    origin = read_json(source / 'project.json')['version']
    fingerprint = digest(dumps(files).encode())
    marker = {'from': origin, 'source_fingerprint': fingerprint}
    if dry_run:
        return {'dry_run': True, 'writes': 0, 'from_version': origin, 'to_version': VERSION,
                'source_fingerprint': fingerprint, 'preserved_files': len(files),
                'mapping': '原问卷、证据、授权、档案、设置、创作历史和已有 Markdown 模块原样保留；未有模块则初始化为空。'}
    require(destination, '请指定独立迁移目标')
    destination = Path(destination).resolve()
    for original in (source, store.root):
        require(not destination.is_relative_to(original) and not original.is_relative_to(destination), '迁移目标必须独立')
    if destination.exists():
        require(read_json(destination / 'project.json').get('migration') == marker, '目标已有其他内容或源已变化')
        from validation import validate
        validate(Store(destination))
        return {'already_migrated': True, 'destination': str(destination)}
    destination.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix='.migration-stage-', dir=destination.parent))
    clean_into(store.root, stage)
    for rel in files:
        if rel == 'project.json': continue
        target = inside(stage, rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(inside(source, rel), target)
    info = read_json(stage / 'project.json')
    info['migration'] = marker
    write_json(stage / 'project.json', info)
    require(inventory() == files, '源数据在迁移期间发生变化，目标未发布')
    from validation import validate
    from runtime import checkpoint
    validate(Store(stage))
    checkpoint(Store(stage))
    os.replace(stage, destination)
    return {'migrated': str(destination), 'source_modified': False, 'modules_initialized': 'preserved' if origin in {'1.0.2', '1.0.3'} else 'empty'}
