"""Cross-file invariants, not assertions about aesthetic quality."""
import json
import re
from store import SCHEMA, VERSION, require, identifier, text, digest
import questionnaires as qmod
import profiles
import runtime


def validate(store):
    require(not store.path('state/pending-transaction.json').exists(), '先恢复未完成事务')
    require(store.read('project.json')['schema_version'] == SCHEMA and store.read('project.json')['version'] == VERSION, '不支持的项目版本')
    require(not store.path('knowledge/preferences.json').exists(), '不能同时保留两份可写权威库；旧规则须迁移到 compatibility_rules')
    runtime.validate_settings(store.read('config/user-settings.json'))
    records = store.events()
    by_event = {}
    for event in records:
        identifier(event['id'])
        require(event['id'] not in by_event and text(event['kind']) and text(event['source']) and text(event['text']), '事件 ID 重复或缺少来源')
        require(text(event['at']), '事件缺少时间')
        by_event[event['id']] = event
    index = store.read('samples/index.json')
    require(index['schema_version'] == 1, '样本索引版本无效')
    sample_ids = set()
    for sample in index['samples']:
        require(bool(re.fullmatch('[0-9a-f]{64}', sample['sha256'])) and sample['id'] == 'sample-' + sample['sha256'], '样本内容身份无效')
        require(sample['id'] not in sample_ids, '重复样本')
        sample_ids.add(sample['id'])
        require(bool(sample['paths']) == sample['present'], '可用状态与路径不一致')
        for rel in sample['paths']:
            path = store.path(rel)
            require(path.is_file() and digest(path.read_bytes()) == sample['sha256'], '样本变化，请重新 scan')
        for sidecar in sample.get('sidecars', []):
            path = store.path(sidecar['path'])
            require(path.is_file() and digest(path.read_bytes()) == sidecar['sha256'], '提示词/元信息变化，请重新 scan')
    for event in records:
        require(set(event.get('sample_ids', [])) <= sample_ids, '事件引用未知样本')
        if event.get('supersedes_event'):
            require(event['supersedes_event'] in by_event, '纠正关系丢失')
    knowledge = store.knowledge()
    require(knowledge['schema_version'] == SCHEMA and type(knowledge['revision']) is int and knowledge['revision'] >= 0, '知识库版本错误')
    pids = set()
    for p in knowledge['profiles']:
        profiles.validate_profile(store, p)
        require(p['id'] not in pids, '重复档案 ID')
        pids.add(p['id'])
    for p in knowledge['profiles']:
        require(set(p['derived_from']) <= pids, '拆分/合并来源 ID 丢失')
    for legacy in knowledge['compatibility_rules']:
        require(legacy['id'] not in pids, '旧规则和档案 ID 冲突')
        pids.add(legacy['id'])
        require(legacy.get('migration_origin') == '0.1.0' and isinstance(legacy.get('original'), dict), '兼容规则缺少原始内容')
        require(legacy['id'] == legacy['original']['id'], '旧规则 ID 被改变')
        require(set(legacy['original'].get('evidence_ids', [])) <= set(by_event), '旧规则证据丢失')
    from compatibility import validate_preferences
    validate_preferences({'schema_version': 1, 'revision': 0,
                          'preferences': [p['original'] for p in knowledge['compatibility_rules']]}, records)
    for p in store.json_files('state/profile-candidates'):
        profiles.validate_profile(store, p, candidate=True)
    snapshots = {}
    questionnaire_ids = set()
    for doc in store.json_files('state/questionnaires'):
        identifier(doc['id']); identifier(doc['batch_id'])
        questionnaire_ids.add(doc['id'])
        require(doc['schema_version'] == SCHEMA and doc['status'] in {'in_progress', 'paused', 'completed', 'ended'}, '问卷状态无效')
        require(type(doc['revision']) is int and doc['revision'] >= 1 and type(doc['page_size']) is int and doc['page_size'] > 0, '问卷版本/分页无效')
        ids = set()
        if 'sample_ids' in doc:
            manifest = doc['sample_ids']
            require(isinstance(manifest, list) and len(manifest) == len(set(manifest)) and set(manifest) <= sample_ids, '整批清单无效或引用未知样本')
            require({q['sample_id'] for q in doc['questions']} <= set(manifest), '题卡不在整批清单中')
            require(doc['status'] != 'completed' or not qmod.unprepared(doc), '尚有图片未出题，不能标记整批完成')
        for q in doc['questions']:
            require(q['id'] not in ids and q['state'] in qmod.STATES, '重复题目或无效题目状态')
            ids.add(q['id'])
            qmod.validate_question(store, q)
            variants = [{'snapshot': qmod.snapshot(q), 'answer_event_ids': q['answer_event_ids']}] + q['history']
            for variant in variants:
                snap = variant['snapshot']
                qmod.validate_question(store, snap)
                key = (doc['id'], snap['id'], snap['version'])
                require(key not in snapshots, '重复题目版本')
                snapshots[key] = snap
                for eid in variant['answer_event_ids']:
                    require(eid in by_event and by_event[eid]['kind'] == 'questionnaire_answer', '答案事件引用丢失')
                    require(by_event[eid]['questionnaire_id'] == doc['id'] and by_event[eid]['question_snapshot'] == snap, '答案与题目快照不一致')
            if q.get('ended_by_event'):
                require(q['ended_by_event'] in by_event, '结束问卷的依据缺失')
        expected = [q['id'] for q in doc['questions'] if q['state'] in {'pending', 'needs_clarification'}][:doc['page_size']]
        require(doc['next_question_ids'] == expected, '续答位置不一致')
    for event in records:
        if event['kind'] == 'questionnaire_answer':
            snap = event['question_snapshot']
            key = (event['questionnaire_id'], snap['id'], snap['version'])
            require(key in snapshots and snapshots[key] == snap, '答案不能脱离原题快照')
            options = {x['id']: x for x in snap['options']}
            require(all(options.get(x['id']) == x for x in event['selected_options']), '答案选项文字被改写')
    for history in store.json_files('state/history'):
        approval = by_event.get(history['approval_event'], {})
        raw = bytes.fromhex(history['proposal_bytes_hex'])
        require(approval.get('kind') == 'approval' and approval.get('proposal_sha256') == digest(raw), '历史变更缺少匹配的内容授权')
        require(json.loads(raw.decode('utf-8-sig')) == history['proposal'], '历史提案内容不一致')
        require(history['event_id'] in by_event, '档案更新事件丢失')
    for path in store.path('sessions').glob('*/session.json'):
        doc = store.read(path)
        runtime.validate_session(store, doc)
        if doc['status'] == 'completed':
            require(any(e['kind'] == 'creation_completed' and e.get('task_id') == doc['id'] for e in records), '不能只因写出提示词就声称完成出图')
        for result in doc['results']:
            store.path(result['path'])  # Missing historical output is allowed; never invent a preview.
    from store import DIMENSIONS
    for item in store.json_files('state/questionnaire-reviews'):
        require(item['questionnaire_id'] in questionnaire_ids and set(item['answer_event_ids']) <= set(by_event), '问卷整理记录引用失效')
    for module in DIMENSIONS:
        require(store.path(f'preferences/{module}.md').is_file(), '偏好模块缺失')
    for history in store.json_files('state/module-history'):
        spec = history['proposal']
        approval = by_event.get(history['approval']['id'], {})
        require(approval == history['approval'] and approval.get('kind') == 'module_update', '模块更新授权缺失')
        require(approval['proposal_sha256'] == digest(__import__('store').dumps(spec).encode()), '模块提案与授权不匹配')
        require(history['after'] == spec['content'] and digest(history['after'].encode()) == spec['content_sha256'], '模块历史正文不匹配')
    for path in store.path('sessions').glob('*/preference-receipt.json'):
        receipt = store.read(path)
        require(text(receipt['brief']) and text(receipt['prompt']), '提示词回执缺少创作想法或正文')
        for use in receipt['uses']:
            require(use['module'] in DIMENSIONS and digest(use['module_snapshot'].encode()) == use['sha256'], '回执模块快照不匹配')
            require(text(use['rule_quote']) and use['rule_quote'] in use['module_snapshot'], '回执规则引用失效')
            require(text(use['prompt_fragment']) and use['prompt_fragment'] in receipt['prompt'], '回执片段不在提示词中')
    import creative
    creative.validate_records(store)
    return {'ok': True, 'version': VERSION, 'samples': len(sample_ids), 'events': len(records),
            'profiles': len(knowledge['profiles']), 'questionnaires': len(questionnaire_ids), 'revision': knowledge['revision']}
