"""Scene-specific profiles, source evidence, approval and version history."""
import copy
import json
from store import SCHEMA, DIMENSIONS, require, text, strings, identifier, digest


def supported_feedback(event):
    return event.get('kind') == 'user_feedback' or (event.get('kind') == 'questionnaire_answer' and event.get('action') != 'skip')


def evidence(store, ids, require_user=False):
    require(strings(ids) and bool(ids), '需要可追溯证据 ID')
    records = {e['id']: e for e in store.events()}
    require(set(ids) <= set(records), '证据 ID 不存在')
    if require_user:
        require(any(supported_feedback(records[x]) for x in ids), '助手观察或推测不能独立成为已确认喜好')
    return records


def validate_profile(store, p, candidate=False):
    identifier(p['id'])
    require(text(p.get('title')) and text(p.get('summary')), '档案需要通俗名称和说明')
    require(type(p.get('version')) is int and p['version'] >= 1, '档案版本无效')
    require(p.get('status') in ({'candidate'} if candidate else {'active', 'archived'}), '档案状态无效')
    require(strings(p.get('domains')) and bool(p['domains']) and strings(p.get('exclusions')), '需要明确适用/排除场景')
    evidence(store, p.get('evidence_ids'), require_user=not candidate)
    require(isinstance(p.get('representatives'), list) and bool(p['representatives']), '至少一张代表图，可为暂时缺失的历史样本')
    for rep in p['representatives']:
        store.sample(rep['sample_id'])
        require(strings(rep.get('uses')) and bool(rep['uses']) and set(rep['uses']) <= set(DIMENSIONS) | {'overall'}, '代表图需要明确引用用途')
        rep_events = evidence(store, rep['evidence_ids'], require_user=not candidate)
        require(any(rep['sample_id'] in rep_events[eid].get('sample_ids', []) for eid in rep['evidence_ids']), '代表图的证据必须关联该图，不能挪用其他图片的评价')
        require(set(rep['evidence_ids']) <= set(p['evidence_ids']), '代表图证据不在档案证据中')
    require(isinstance(p.get('dimensions'), list) and isinstance(p.get('relationships'), list), '维度及组合关系必须为数组')
    dimension_ids = set()
    for dim in p['dimensions']:
        require(dim['dimension_id'] in DIMENSIONS and dim['dimension_id'] not in dimension_ids, '维度未知或重复')
        dimension_ids.add(dim['dimension_id'])
        require(strings(dim.get('unknowns')), '未知项需要保留')
        for group in ('attractions', 'dislikes'):
            require(isinstance(dim.get(group), list), '吸引点与明确不喜欢的部分分开保存')
            for statement in dim[group]:
                require(text(statement.get('text')), '维度描述不能为空')
                evidence(store, statement['evidence_ids'], require_user=not candidate)
                require(set(statement['evidence_ids']) <= set(p['evidence_ids']), '维度证据不在档案证据中')
    for relation in p['relationships']:
        require(text(relation.get('text')) and strings(relation.get('dimension_ids')) and bool(relation['dimension_ids']), '组合关系描述无效')
        require(set(relation['dimension_ids']) <= set(DIMENSIONS), '组合关系引用未知维度')
        evidence(store, relation['evidence_ids'], require_user=not candidate)
        require(set(relation['evidence_ids']) <= set(p['evidence_ids']), '关系证据不在档案证据中')
    require(strings(p.get('allowed_variations')) and strings(p.get('unknowns')) and strings(p.get('derived_from')), '允许变化、未知项及来源档案应为数组')
    condition = p.get('conditions')
    require(isinstance(condition, dict) and condition.get('mode') in {'persistent', 'series', 'until_date'}, '调用条件无效')
    if condition['mode'] == 'series':
        require(text(condition.get('series_id')), '需要系列 ID')
    if condition['mode'] == 'until_date':
        from datetime import date
        require(date.fromisoformat(condition['start_date']) <= date.fromisoformat(condition['end_date']), '日期范围无效')
    return p


def candidate_save(store, p, expected):
    validate_profile(store, p, candidate=True)
    path = f'state/profile-candidates/{p["id"]}.json'
    updates = {path: p}
    if store.path(path).exists():
        old = store.read(path)
        require(old['version'] == expected and p['version'] == expected + 1, '候选版本冲突')
        history = f'state/profile-candidates/history/{p["id"]}-v{old["version"]}.json'
        require(not store.path(history).exists(), '候选历史版本冲突')
        updates[history] = old
    else:
        require(expected == 0 and p['version'] == 1, '新候选从版本 1 开始')
    store.commit(updates)
    return {'candidate': p['id'], 'version': p['version'], 'enabled': False}


def check(store, path):
    proposal = store.read(path)
    known = store.knowledge()
    require(proposal.get('schema_version') == SCHEMA, '提案数据版本无效')
    identifier(proposal['id'])
    require(type(proposal.get('base_revision')) is int and proposal['base_revision'] == known['revision'], '档案库版本已变化，请重建提案')
    require(text(proposal.get('reason')) and text(proposal.get('validation_plan')), '需要更新原因和验证计划')
    require(proposal.get('questions') == [], '还有待澄清问题，不能批准')
    evidence(store, proposal.get('evidence_ids'), require_user=True)
    changes = proposal.get('changes')
    require(isinstance(changes, list) and bool(changes), '没有具体变更')
    profiles = {p['id']: p for p in known['profiles']}
    future_ids = set(profiles) | {c.get('profile', {}).get('id') for c in changes}
    changed = set()
    for c in changes:
        op = c.get('op')
        require(op in {'add', 'replace', 'archive'}, '未知档案操作')
        if op == 'archive':
            pid = c['id']
            require(pid in profiles and profiles[pid]['version'] == c['expected_version'], '待归档档案不存在或版本已变化')
        else:
            p = validate_profile(store, c['profile'])
            require(p['status'] == 'active', '新增/替换档案必须启用；停用使用 archive')
            pid = p['id']
            require(set(p['evidence_ids']) <= set(proposal['evidence_ids']), '档案证据必须列入提案')
            require(set(p['derived_from']) <= future_ids and pid not in p['derived_from'], '拆分/合并来源无效')
            if op == 'add':
                require(pid not in profiles and p['version'] == 1, '新增档案 ID 已存在或版本不是 1')
            else:
                require(pid in profiles and profiles[pid]['version'] == c['expected_version']
                        and p['version'] == c['expected_version'] + 1, '替换版本冲突')
        require(pid not in changed, '同一提案不能重复操作同一档案')
        changed.add(pid)
    return proposal


def approve(store, path, raw_text, source):
    proposal = check(store, path)
    event = store.event('approval', raw_text, source, proposal_id=proposal['id'],
                        proposal_sha256=digest(store.path(path).read_bytes()),
                        knowledge_sha256=digest(store.path('knowledge/aesthetic-profiles.json').read_bytes()),
                        base_revision=proposal['base_revision'])
    store.commit({}, [event])
    return event


def apply(store, path, approval_id):
    proposal = check(store, path)
    matches = [e for e in store.events() if e['id'] == approval_id]
    require(len(matches) == 1, '没有匹配授权')
    approval = matches[0]
    require(approval['kind'] == 'approval' and approval['proposal_id'] == proposal['id']
            and approval['proposal_sha256'] == digest(store.path(path).read_bytes())
            and approval['knowledge_sha256'] == digest(store.path('knowledge/aesthetic-profiles.json').read_bytes())
            and approval['base_revision'] == proposal['base_revision'], '内容或基础状态已变化，授权不匹配')
    before = store.knowledge()
    after = copy.deepcopy(before)
    by_id = {p['id']: p for p in after['profiles']}
    for c in proposal['changes']:
        if c['op'] == 'archive':
            by_id[c['id']]['status'] = 'archived'
            by_id[c['id']]['version'] += 1
        else:
            by_id[c['profile']['id']] = copy.deepcopy(c['profile'])
    after['profiles'] = list(by_id.values())
    after['revision'] += 1
    event = store.event('profile_update', proposal['reason'], '用户已批准的具体提案',
                        proposal_id=proposal['id'], approval_event=approval_id, revision=after['revision'])
    history_path = f'state/history/profiles-{after["revision"]:06d}.json'
    require(not store.path(history_path).exists(), '历史版本冲突')
    history = {'before': before, 'after': after, 'proposal': proposal,
               'proposal_bytes_hex': store.path(path).read_bytes().hex(), 'approval_event': approval_id, 'event_id': event['id']}
    store.commit({'knowledge/aesthetic-profiles.json': after, history_path: history}, [event])
    return {'revision': after['revision'], 'history': history_path, 'changed': [c.get('id', c.get('profile', {}).get('id')) for c in proposal['changes']]}


def query(store, words=None, limit=3, include_archived=False):
    """Transparent text lookup; agent performs visual/semantic comparison."""
    require(1 <= limit <= 30, 'limit 应为 1–30')
    tokens = (words or '').lower().split()
    found = []
    for p in store.knowledge()['profiles']:
        if not include_archived and p['status'] != 'active':
            continue
        haystack = json.dumps(p, ensure_ascii=False).lower()
        matched = [w for w in tokens if w in haystack]
        if tokens and not matched:
            continue
        found.append((len(matched), {**p, 'matched_terms': matched,
                    'representative_images': [{'sample_id': r['sample_id'], 'uses': r['uses'],
                                               'image_path': store.current_image(r['sample_id'])} for r in p['representatives']]}))
    found.sort(key=lambda x: (-x[0], x[1]['title']))
    return {'profiles': [x[1] for x in found[:limit]],
            'note': '文字检索候选，不是图像相似度或审美评分；助手须结合实际图片说明关联与差异。'}
