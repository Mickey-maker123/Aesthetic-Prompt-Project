"""Recoverable, evidence-bound questionnaire follow-up; no implicit approval."""
from store import digest, dumps, require, DIMENSIONS
import preferences
import questionnaires


def evidence(store, doc):
    events = {e['id']: e for e in store.events()}
    return [events[q['answer_event_ids'][-1]] for q in doc['questions'] if q['answer_event_ids']]


def key(doc, events):
    return digest(dumps([doc['id'], [e['id'] for e in events]]).encode())[:20]


def view(store, qid):
    doc = store.read(questionnaires.location(qid))
    events = evidence(store, doc)
    prefix = 'review-' + key(doc, events) + '-'
    marker = f'state/questionnaire-reviews/{key(doc, events)}.json'
    metadata = store.read(marker) if store.path(marker).exists() else {}
    decisions = {e['proposal_id']: e['decision'] for e in store.events() if e['kind'] == 'review_decision'}
    proposals = []
    for p in store.json_files('state/module-proposals'):
        if not p['id'].startswith(prefix):
            continue
        raw = store.path('state/module-proposals/' + p['id'] + '.json').read_bytes()
        applied = store.path('state/module-history/' + p['id'] + '.json').exists()
        proposals.append({**p, 'sha256': digest(raw), 'status': 'applied' if applied else decisions.get(p['id'], 'pending'),
                          'stale': not applied and preferences.read(store, [p['module']])[0]['sha256'] != p['base_sha256']})
    for p in proposals:
        if p['status'] == 'pending' and not p.get('rules'):
            p['status'] = 'needs_synthesis'
        if p['status'] == 'pending' and p['stale'] and any(other['module'] == p['module'] and other['id'] != p['id'] and not other['stale'] for other in proposals):
            p['status'] = 'superseded'
    notes = [{'event_id': e['id'], 'sample_id': e['sample_ids'][0], 'overall': e.get('overall'),
              'free_text': e.get('free_text', ''), 'dislikes': e.get('dislikes', '')}
             for e in events if e.get('action') != 'skip' and (e.get('free_text') or e.get('dislikes'))]
    notes_state = 'pending' if notes else 'none'
    for event in store.events():
        if event['kind'] == 'questionnaire_notes_reviewed' and event.get('review_key') == key(doc, events):
            notes_state = event['decision']
    ready = metadata.get('synthesis_version') == 2
    covered = {eid for p in proposals if p.get('rules') for eid in p['evidence_ids']}
    unresolved = [eid for eid in metadata.get('unresolved_evidence_ids', []) if eid not in covered]
    for p in proposals:
        if p['status'] == 'needs_synthesis' and any(n['module'] == p['module'] and n.get('rules') for n in proposals):
            p['status'] = 'superseded'
    semantic_pending = bool(unresolved) or any(p['status'] == 'needs_synthesis' for p in proposals)
    state = 'in_progress' if doc['status'] not in {'completed', 'ended'} else ('ready' if ready and not semantic_pending else 'needs_synthesis')
    pending = sum(p['status'] == 'pending' for p in proposals)
    applied = sum(p['status'] == 'applied' for p in proposals)
    message = (f'问卷已完成，答案已保存。已整理 {len(proposals)} 项偏好提案，已采用 {applied} 项，待确认 {pending} 项。确认采用后，后续适用创作会参考偏好知识库。'
               if ready and not semantic_pending else '答案已保存并按维度归组；正在等待提炼带适用条件的偏好及组合关系，原始选项不会直接写入长期规则。')
    return {'questionnaire_id': qid, 'state': state, 'proposals': proposals, 'notes': notes, 'notes_state': notes_state,
            'pending': pending, 'applied': applied, 'message': ('问卷证据已预固定；' if store.path(f'state/questionnaire-reviews/{key(doc, events)}-prefixed.json').exists() else '') + message,
            'prefixed': store.path(f'state/questionnaire-reviews/{key(doc, events)}-prefixed.json').exists(),
            'co_selections': metadata.get('co_selections', []),
            'unresolved_evidence_ids': unresolved,
            'needs_attention': state == 'needs_synthesis' or pending > 0 or notes_state == 'pending'}


def close_notes(store, qid, decision, raw_text, source):
    require(decision in {'resolved', 'deferred'} and raw_text.strip() and source.strip(), '需说明原话提炼结果或用户暂缓要求')
    doc = store.read(questionnaires.location(qid))
    require(doc['status'] == 'completed', '问卷尚未完成')
    store.commit({}, [store.event('questionnaire_notes_reviewed', raw_text, source,
                                  questionnaire_id=qid, review_key=key(doc, evidence(store, doc)), decision=decision)])
    return view(store, qid)


def prepare(store, qid, refresh=False):
    doc = store.read(questionnaires.location(qid))
    require(doc['status'] == 'completed', '整批完成后才整理；暂停和主动结束不自动升级偏好')
    events = evidence(store, doc)
    fingerprint = key(doc, events)
    marker = f'state/questionnaire-reviews/{fingerprint}.json'
    # Preserve exact submitted evidence before any semantic synthesis can fail.
    snapshot = f'state/questionnaire-reviews/{fingerprint}-prefixed.json'
    if not store.path(snapshot).exists():
        store.commit({snapshot: {
            'questionnaire_id': qid, 'state': 'prefixed', 'authority': 'candidate_only',
            'trigger': 'questionnaire_completed', 'answer_fingerprint': fingerprint,
            'questionnaire': doc, 'evidence': events,
            'answer_event_ids': [e['id'] for e in events],
            'scope': '本轮及来源图片；未确认不作为长期偏好',
            'followup': '提炼适用条件与组合；切换任务前补存后续反馈和最终要求'
        }})
    if store.path(marker).exists() and not refresh:
        return view(store, qid)
    groups, unresolved, associations = {}, [], []
    for e in events:
        if e.get('action') != 'answer' or e.get('overall') not in {'like', 'mixed'}:
            continue
        dimensions = sorted({o['dimension_id'] for o in e['selected_options']})
        if len(dimensions) > 1:
            associations.append({'dimensions': dimensions, 'evidence_id': e['id'],
                                 'relation': 'co_selected', 'status': 'candidate',
                                 'meaning': '同图选择是组合线索，不自动等于普遍兼容或因果关系'})
        for o in e['selected_options']:
            hint = o.get('rule_hint')
            if not hint:
                unresolved.append(e['id'])
                continue
            r = dict(hint, evidence_ids=[e['id']], combinations=hint.get('combinations', []))
            preferences.validate_rule(r)
            signature = digest(dumps([o['dimension_id'], hint]).encode())[:16]
            group = groups.setdefault((o['dimension_id'], signature), r)
            group['evidence_ids'] = list(dict.fromkeys(group['evidence_ids'] + [e['id']]))
    by_module = {}
    for (module, _), rule in groups.items():
        by_module.setdefault(module, []).append(rule)
    for module, rules in by_module.items():
        existing = [p for p in view(store, qid)['proposals'] if p['module'] == module and p.get('rules')]
        if any(p['status'] in {'applied', 'deferred'} or (p['status'] == 'pending' and not p['stale']) for p in existing):
            continue
        current = preferences.read(store, [module])[0]
        pid = f'review-{fingerprint}-{module}-v2-{current["sha256"][:10]}'
        if store.path(f'state/module-proposals/{pid}.json').exists():
            continue
        content = current['content'].replace('尚无确认的操作偏好。不要把示例、观察或本次要求当成长久喜好。', '').rstrip()
        preferences.propose(store, {'id': pid, 'module': module, 'base_sha256': current['sha256'],
                                  'reason': '合并重复证据，提炼有适用条件的视觉原则；不同风格可并存，关系须按条件选择。',
                                  'evidence_ids': list(dict.fromkeys(eid for r in rules for eid in r['evidence_ids'])),
                                  'rules': rules, 'content': content + '\n\n' + preferences.render_rules(rules) + '\n'})
    store.commit({marker: {'questionnaire_id': qid, 'answer_event_ids': [e['id'] for e in events],
                           'synthesis_version': 2, 'unresolved_evidence_ids': list(dict.fromkeys(unresolved)),
                           'co_selections': associations,
                           'notes': '缺少条件化提炼的旧选项保留为证据；不直接升级为长期规则。'}})
    return view(store, qid)


def decide(store, qid, pid, sha256, decision):
    item = next((p for p in view(store, qid)['proposals'] if p['id'] == pid), None)
    require(item and item['sha256'] == sha256 and item['status'] == 'pending', '提案已变化或已处理，请重新读取')
    require(decision in {'apply', 'deferred'}, '未知提案决定')
    if decision == 'apply':
        preferences.apply(store, pid, sha256, '用户点击：同意以上完整正文及适用范围，采用此项长期偏好', '本机问卷完成页')
    else:
        store.commit({}, [store.event('review_decision', '用户点击：暂缓此项偏好，不更新长期模块', '本机问卷完成页', proposal_id=pid, decision='deferred')])
    return view(store, qid)
