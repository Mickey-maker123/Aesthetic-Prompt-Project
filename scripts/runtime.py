"""Agent-independent state inspection, events, settings and creative tasks."""
import copy
import json
from pathlib import Path
from store import SCHEMA, DIMENSIONS, require, identifier, text, strings, dumps, atomic_text
import profiles


def record(store, payload):
    kind = payload['kind']
    require(kind in {'observation', 'hypothesis', 'user_feedback', 'correction', 'proposal_decision', 'series_completed'}, '不能用普通 record 伪造授权或创作完成事件')
    samples = payload.get('sample_ids', [])
    require(strings(samples), 'sample_ids 必须为数组')
    for sid in samples:
        store.sample(sid)
    scope = payload.get('scope', 'task')
    require(scope in {'task', 'phase', 'long_term', 'unknown'}, '反馈范围无效')
    fields = {'sample_ids': samples, 'scope': scope}
    if kind == 'observation':
        require(len(samples) == 1, '逐图观察每次记录一张图片')
        sample = store.sample(samples[0])
        require(payload.get('viewed_sha256') == sample['sha256'] and store.current_image(samples[0]), '须实际查看当前图片，再记录相同内容指纹')
        fields['viewed_sha256'] = payload['viewed_sha256']
    if kind == 'correction':
        old = payload.get('supersedes_event')
        require(old in {e['id'] for e in store.events()}, '被纠正的事件不存在')
        fields['supersedes_event'] = old
        # Preserve actual correction as user feedback, separate from the old hypothesis.
        kind = 'user_feedback'
    for key in ('batch_id', 'task_id', 'series_id'):
        if payload.get(key):
            fields[key] = identifier(payload[key])
    if kind == 'proposal_decision':
        require(payload.get('decision') in {'deferred', 'rejected'}, '采用须使用具体提案的 approve/apply')
        path = f'state/proposals/{identifier(payload["proposal_id"])}.json'
        proposal = store.read(path)
        fields.update(proposal_id=proposal['id'], decision=payload['decision'])
    updates = {}
    if 'creative_action' in payload:
        action = payload['creative_action']
        require(kind == 'user_feedback' and scope == 'task', '创作反馈须为本任务用户原话')
        require(action in {'selected', 'change_requested', 'accepted', 'retain'}, '创作反馈动作无效')
        task_id = identifier(payload.get('task_id'))
        path = f'sessions/{task_id}/session.json'
        session = store.read(path)
        version = payload.get('prompt_version')
        require(type(version) is int and 1 <= version <= len(session['prompt_versions']), '须引用已有提示词版本')
        reason = payload.get('reason')
        require(reason is None or text(reason), '原因未知请留空')
        fields.update(creative_action=action, prompt_version=version, reason=reason)
        if payload.get('follows_event'):
            prior = next((e for e in store.events() if e['id'] == payload['follows_event']), {})
            require(prior.get('task_id') == task_id and prior.get('creative_action'), '只能关联同一作品的创作反馈')
            fields['follows_event'] = prior['id']
        updates[f'sessions/{task_id}/history/revision-{session["revision"]:06d}.json'] = copy.deepcopy(session)
        session['revision'] += 1
        updates[path] = session
    event = store.event(kind, payload['text'], payload['source'], **fields)
    if updates:
        session['feedback_event_ids'].append(event['id'])
    store.commit(updates, [event])
    return event


def configure(store, settings, expected, raw_text, source):
    old = store.read('config/user-settings.json')
    store.assert_revision(old, expected)
    require(settings['schema_version'] == SCHEMA and settings['revision'] == expected + 1, '设置版本错误')
    validate_settings(settings)
    event = store.event('setting_change', raw_text, source, before_revision=expected, after_revision=settings['revision'])
    store.commit({'config/user-settings.json': settings}, [event])
    return settings


def validate_settings(settings):
    require(settings['schema_version'] == SCHEMA and type(settings['revision']) is int, '设置契约错误')
    require(type(settings['onboarding']['completed']) is bool, '初始化状态必须为布尔值')
    require(settings['interaction']['mode'] in {'light', 'standard', 'deep'}, '交流模式无效')
    for key in ('clarification_questions', 'questionnaire_page_size'):
        require(type(settings['interaction'][key]) is int and settings['interaction'][key] > 0, '澄清数量与分页大小分别为正整数')
    require(settings['iteration']['cadence'] in {'conservative', 'balanced', 'proactive'}, '更新频率无效')
    for key in ('archive_accessible_chat_attachments', 'auto_git_commit', 'auto_git_push'):
        require(type(settings['storage'][key]) is bool, '存储开关必须为布尔值')


def find_profile_version(store, pid, version):
    for p in store.knowledge()['profiles']:
        if p['id'] == pid and p['version'] == version:
            return p
    for history in store.json_files('state/history'):
        for side in ('before', 'after'):
            for p in history.get(side, {}).get('profiles', []):
                if p['id'] == pid and p['version'] == version:
                    return p
    raise ValueError('找不到指定档案版本')


def validate_session(store, doc):
    identifier(doc['id'])
    require(doc['schema_version'] == SCHEMA and type(doc['revision']) is int, '创作契约错误')
    require(doc['status'] in {'in_progress', 'completed', 'paused'}, '创作状态无效')
    require(text(doc['request']) and strings(doc['exceptions']), '创作需记录请求和本次例外')
    require(isinstance(doc['composition'], list) and isinstance(doc['prompt_versions'], list), '创作组合和提示词版本必须为数组')
    for chosen in doc['composition']:
        if chosen.get('exploratory'):
            p = store.read(f'state/profile-candidates/{identifier(chosen["profile_id"])}.json')
            if p['version'] != chosen['profile_version']:
                p = store.read(f'state/profile-candidates/history/{chosen["profile_id"]}-v{chosen["profile_version"]}.json')
            require(p['version'] == chosen['profile_version'] and text(chosen.get('user_exploration_request')), '候选只能作为用户明确选择的本次探索')
        else:
            p = find_profile_version(store, chosen['profile_id'], chosen['profile_version'])
        require(strings(chosen.get('dimension_ids')) and set(chosen['dimension_ids']) <= set(DIMENSIONS) | {'overall'}, '采用维度无效')
        available = {d['dimension_id'] for d in p['dimensions']} | {u for r in p['representatives'] for u in r['uses']} | {d for r in p['relationships'] for d in r['dimension_ids']}
        require(set(chosen['dimension_ids']) <= available, '不能将只认可的维度扩展为档案中未认可的其他维度')
        require(strings(chosen.get('representative_ids')) and strings(chosen.get('overrides')), '代表图及本次调整需为数组')
        require(set(chosen['representative_ids']) <= {r['sample_id'] for r in p['representatives']}, '创作引用了档案外的代表图')
    for number, prompt in enumerate(doc['prompt_versions'], 1):
        require(prompt['version'] == number and text(prompt['text']), '提示词版本应递增且非空')
    require(isinstance(doc.get('results'), list) and strings(doc.get('feedback_event_ids')), '结果与反馈引用无效')
    require(set(doc['feedback_event_ids']) <= {e['id'] for e in store.events()}, '创作反馈事件不存在')


def save_session(store, doc, expected):
    validate_session(store, doc)
    path = f'sessions/{doc["id"]}/session.json'
    updates = {path: doc}
    if store.path(path).exists():
        old = store.read(path)
        store.assert_revision(old, expected)
        require(doc['prompt_versions'][:len(old['prompt_versions'])] == old['prompt_versions'], '旧提示词版本不可覆写，追加新版')
        require(doc['status'] != 'completed' or old['status'] == 'completed', '写提示词不能标记出图完成，使用 session-complete')
        require(doc['results'] == old['results'], '实际结果由 session-complete 记录，不可在普通编辑中改写')
        updates[f'sessions/{doc["id"]}/history/revision-{old["revision"]:06d}.json'] = old
    else:
        require(expected == 0 and doc['status'] == 'in_progress' and not doc['results'], '新任务从进行中开始，无虚构结果')
    require(doc['revision'] == expected + 1, '创作修订号必须递增')
    store.commit(updates)
    return {'task_id': doc['id'], 'revision': doc['revision'], 'status': doc['status']}


def complete_session(store, task_id, expected, result_path, raw_text, source):
    path = f'sessions/{identifier(task_id)}/session.json'
    doc = store.read(path)
    store.assert_revision(doc, expected)
    require(doc['status'] != 'completed', '任务已完成，不重复计算同一作品')
    result = store.path(result_path)
    from assets import IMAGE_EXTENSIONS, sha_file
    require(result.is_file() and result.suffix.lower() in IMAGE_EXTENSIONS, '需提供可访问的实际出图，不以提示词当作结果')
    event = store.event('creation_completed', raw_text, source, task_id=task_id,
                        profile_versions=[{'id': x['profile_id'], 'version': x['profile_version']} for x in doc['composition']])
    before = copy.deepcopy(doc)
    doc['status'] = 'completed'
    doc['revision'] += 1
    doc['results'].append({'path': result.relative_to(store.root).as_posix(), 'sha256': sha_file(result)})
    doc['feedback_event_ids'].append(event['id'])
    store.commit({path: doc, f'sessions/{task_id}/history/revision-{expected:06d}.json': before}, [event])
    return {'task_id': task_id, 'status': 'completed', 'event_id': event['id']}


def status(store):
    import review_queue
    import questionnaires as qmod
    settings = store.read('config/user-settings.json')
    known = store.knowledge()
    records = store.events()
    decisions = {e['proposal_id']: e['decision'] for e in records if e['kind'] in {'proposal_decision', 'review_decision'}}
    applied = {e['proposal_id'] for e in records if e['kind'] == 'profile_update'}
    questionnaires = []
    for doc in store.json_files('state/questionnaires'):
        questionnaires.append({'id': doc['id'], 'revision': doc['revision'], 'status': doc['status'],
                               'total': len(doc.get('sample_ids', doc['questions'])), 'prepared': len(doc['questions']),
                               'unprepared_sample_ids': qmod.unprepared(doc),
                               'answered': sum(q['state'] == 'answered' for q in doc['questions']),
                               'skipped': sum(q['state'] == 'skipped' for q in doc['questions']),
                               'needs_clarification': sum(q['state'] == 'needs_clarification' for q in doc['questions']),
                               'next_question_ids': doc['next_question_ids']})
    proposals = [{'id': p['id'], 'status': 'applied' if p['id'] in applied else decisions.get(p['id'], 'pending'),
                  'base_revision': p['base_revision'], 'unresolved_questions': p.get('questions', [])} for p in store.json_files('state/proposals')]
    sessions = []
    for p in sorted(store.path('sessions').glob('*/session.json')):
        doc = store.read(p)
        sessions.append({'id': doc['id'], 'revision': doc['revision'], 'status': doc['status'], 'request': doc['request']})
    active = [{'id': p['id'], 'title': p['title'], 'version': p['version'], 'domains': p['domains']} for p in known['profiles'] if p['status'] == 'active']
    return {'project': store.read('project.json'), 'onboarding_completed': settings['onboarding']['completed'],
            'interaction': settings['interaction'], 'knowledge_revision': known['revision'],
            'active_profiles': active, 'compatibility_rule_count': len(known['compatibility_rules']),
              'questionnaires': questionnaires, 'proposals': proposals, 'sessions': sessions,
              'questionnaire_followups': [
                  {**{k: v for k, v in r.items() if k not in {'proposals', 'notes'}},
                   'notes_count': len(r['notes']),
                   'proposals': [{'id': p['id'], 'module': p['module'], 'status': p['status'], 'stale': p['stale']} for p in r['proposals']],
                   'source': f'state/questionnaires/{q["id"]}.json'}
                  for q in questionnaires if q['status'] == 'completed'
                  for r in [review_queue.view(store, q['id'])]],
              'module_proposals': [{'id': p['id'], 'module': p['module'],
                   'status': 'applied' if store.path(f'state/module-history/{p["id"]}.json').exists() else decisions.get(p['id'], 'pending')}
                   for p in store.json_files('state/module-proposals')],
              'prompt_receipts': [p.relative_to(store.root).as_posix() for p in sorted(store.path('sessions').glob('*/preference-receipt.json'))],
              'success_example_count': len(store.json_files('state/examples')),
              'experiments': [{'id': d['id'], 'kind': d['kind'], 'status': d['status'], 'revision': d['revision'], 'answer_count': len(d['answers'])} for d in store.json_files('state/experiments')],
            'candidate_ids': [p['id'] for p in store.json_files('state/profile-candidates')],
            'pending_transaction': store.path('state/pending-transaction.json').exists(),
            'note': '只读文件状态；paused 需用户恢复，deferred 不重复催问。可转向新创作，结构化记录优先于摘要。'}


def checkpoint(store):
    data = status(store)
    summary = '# 恢复入口（由工具更新）\n\n先运行 status 获取最新状态，再按当前请求读取相关文件。此摘要不是授权或审美证据。\n\n```json\n' + json.dumps(data, ensure_ascii=False, indent=2) + '\n```\n'
    atomic_text(store.path('state/session-summary.md'), summary)
    return {'checkpoint': 'state/session-summary.md'}
