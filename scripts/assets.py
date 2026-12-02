"""Content-addressed samples; adapted from the reviewed v0.1.0 generic scanner."""
from pathlib import Path
from datetime import datetime, timezone
import hashlib
import os
import shutil
from store import inside, require, now, read_json, write_json, atomic_text, LabError

IMAGE_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp', '.tif', '.tiff', '.avif'}

def sha_file(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def walk_images(root):
    for folder in ('samples/inbox', 'samples/library'):
        base = inside(root, folder)
        base.mkdir(parents=True, exist_ok=True)
        for current, dirs, files in os.walk(base, followlinks=False):
            dirs[:] = sorted(d for d in dirs
                             if not (Path(current) / d).is_symlink()
                             and not getattr(Path(current) / d, 'is_junction', lambda: False)())
            for name in sorted(files):
                path = Path(current) / name
                if path.suffix.lower() in IMAGE_EXTENSIONS and not path.is_symlink():
                    yield inside(root, path)


def sidecars(root, image):
    result = []
    for suffix, kind in [('.prompt.txt', 'prompt'), ('.txt', 'prompt'),
                         ('.meta.json', 'metadata'), ('.meta.yaml', 'metadata'), ('.meta.yml', 'metadata')]:
        path = image.with_name(image.stem + suffix)
        if path.is_file() and not path.is_symlink():
            path = inside(root, path)
            result.append({'path': path.relative_to(root).as_posix(), 'kind': kind, 'sha256': sha_file(path)})
    return result


def scan(root):
    root = Path(root).resolve()
    target = inside(root, 'samples/index.json')
    previous = read_json(target)
    old = {x['id']: x for x in previous['samples']}
    current = {}
    warnings = []
    for path in walk_images(root):
        digest = sha_file(path)
        sample_id = 'sample-' + digest
        entry = current.setdefault(sample_id, {'id': sample_id, 'sha256': digest,
                                              'paths': [], 'sidecars': [], 'present': True})
        entry['paths'].append(path.relative_to(root).as_posix())
        attached = sidecars(root, path)
        if sum(x['kind'] == 'prompt' for x in attached) > 1:
            warnings.append(f'{entry["paths"][-1]} 有多个提示词来源，需人工判断')
        entry['sidecars'].extend(attached)
    new, changed, moved, missing, restored = [], [], [], [], []
    timestamp = now()
    result = []
    for sample_id in sorted(set(old) | set(current)):
        before = old.get(sample_id)
        item = current.get(sample_id)
        if item is None:
            item = dict(before)
            if before.get('present'):
                missing.append(sample_id)
                item['last_paths'] = before['paths']
            item.update(present=False, paths=[], sidecars=[])
        else:
            item['paths'].sort()
            item['sidecars'] = sorted({x['path']: x for x in item['sidecars']}.values(), key=lambda x: x['path'])
            if len({x['sha256'] for x in item['sidecars'] if x['kind'] == 'prompt'}) > 1:
                warnings.append(f'{sample_id} 对应不同内容的提示词，保留来源差异，不自动选取或合并')
            item['first_seen'] = before.get('first_seen', timestamp) if before else timestamp
            if before is None:
                new.append(sample_id)
            else:
                if not before.get('present'):
                    restored.append(sample_id)
                if before.get('paths') != item['paths']:
                    moved.append(sample_id)
                # Same text at a new path is a move, not new evidence.
                fingerprint = lambda xs: sorted(set((x['kind'], x['sha256']) for x in xs))
                if fingerprint(before.get('sidecars', [])) != fingerprint(item['sidecars']):
                    changed.append(sample_id)
        result.append(item)
    updated = {'schema_version': 1, 'samples': result}
    if updated != previous:
        write_json(target, updated)
    return {'new': new, 'sidecars_changed': changed, 'paths_changed': moved,
            'missing': missing, 'restored': restored, 'warnings': warnings,
            'present_count': len(current), 'samples': [x for x in result if x['id'] in set(new + changed + restored)]}


def local_date(root):
    name = read_json(inside(root, 'config/user-settings.json')).get('timezone', 'UTC')
    # Windows may not have an IANA database. The default China timezone has a stdlib fallback.
    if name == 'Asia/Shanghai':
        from datetime import timedelta
        return datetime.now(timezone(timedelta(hours=8))).date()
    if name == 'UTC':
        return datetime.now(timezone.utc).date()
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo(name)).date()
    except (KeyError, ValueError) as exc:
        raise LabError(f'无法读取时区 {name}；请配置 UTC/Asia/Shanghai 或可用的 IANA 时区数据库') from exc


def import_image(root, image, prompt=None):
    root = Path(root).resolve()
    source = Path(image).resolve()
    require(source.is_file() and source.suffix.lower() in IMAGE_EXTENSIONS, '图片不存在或扩展名不支持')
    prompt_path = Path(prompt).resolve() if prompt else None
    require(prompt_path is None or prompt_path.is_file(), '提示词文件不存在')
    if prompt_path:
        prompt_text = prompt_path.read_text(encoding='utf-8-sig')
    else:
        prompt_text = None
    library = inside(root, 'samples/library')
    library.mkdir(parents=True, exist_ok=True)
    stem = local_date(root).isoformat()
    number = 1
    while any(library.glob(f'{stem}-{number:03d}.*')):
        number += 1
    name = f'{stem}-{number:03d}'
    destination = library / (name + source.suffix.lower())
    shutil.copy2(source, destination)
    if prompt_text is not None:
        atomic_text(library / (name + '.prompt.txt'), prompt_text)
    result = scan(root)
    return {'saved_image': destination.relative_to(root).as_posix(),
            'sample_id': 'sample-' + sha_file(destination), 'scan': result}
