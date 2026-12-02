"""Immutable question snapshots, incremental answers and portable image cards."""
import copy
import html
import json
import os
from pathlib import Path
from urllib.parse import quote
from store import SCHEMA, DIMENSIONS, require, identifier, text, strings
from store import Store

STATES = {'pending', 'answered', 'skipped', 'needs_clarification'}
OVERALL = {'like', 'dislike', 'mixed', 'unsure', 'experiment', None}


def prepare_page(store, spec, expected=0):
    """One recoverable page transaction for already-viewed images and questions."""
    import runtime
    class Staged(Store):
        def __init__(self):
            super().__init__(store.root)
            self.updates, self.new_events = {}, []
        def events(self):
            return store.events() + self.new_events
        def read(self, rel):
            return copy.deepcopy(self.updates[str(rel)]) if str(rel) in self.updates else store.read(rel)
        def commit(self, updates, new_events=()):
            self.updates.update(copy.deepcopy(updates))
            self.new_events.extend(new_events)
    staged = Staged()
    payload = copy.deepcopy(spec)
    for q in payload['questions']:
        observation = q.pop('observation')
        event = runtime.record(staged, {'kind': 'observation', 'text': observation,
                'source': payload['source'], 'sample_ids': [q['sample_id']],
                'viewed_sha256': q['sample_sha256'], 'scope': 'unknown'})
        q['observation_event_id'] = event['id']
    qid = payload['id']
    if expected == 0:
        create(staged, payload)
    else:
        append(staged, qid, payload, expected)
    store.commit(staged.updates, staged.new_events)
    return {'id': qid, 'total': len(store.read(location(qid)).get('sample_ids', [])),
            'prepared': len(store.read(location(qid))['questions']), 'transaction_count': 1}


def location(qid):
    return f'state/questionnaires/{identifier(qid)}.json'


def validate_question(store, q):
    identifier(q['id'])
    require(type(q['version']) is int and q['version'] >= 1, '题目版本无效')
    sample = store.sample(q['sample_id'])
    require(q['sample_sha256'] == sample['sha256'], '题目图片指纹不匹配')
    require(text(q['short_label']) and text(q['overview']), '题目缺少短编号或中性概述')
    observations = {e['id']: e for e in store.events()}
    observed = observations.get(q['observation_event_id'], {})
    require(observed.get('kind') == 'observation' and q['sample_id'] in observed.get('sample_ids', [])
            and observed.get('viewed_sha256') == sample['sha256'], '题目必须引用实际查看对应图片的观察事件')
    require(isinstance(q['options'], list) and 4 <= len(q['options']) <= 6, '核心题需要 4–6 个实际观察产生的选项')
    ids = set()
    for option in q['options']:
        identifier(option['id'])
        require(option['id'] not in ids and text(option['text']), '选项重复或为空')
        ids.add(option['id'])
        require(option['type'] in {'observation', 'interpretation'}, '选项须区分观察和解释')
        require(option['dimension_id'] in DIMENSIONS, '未知维度，可用 custom 保存开放描述')
        require(option['dimension_id'] != 'mood_intent' or option['type'] == 'interpretation', '情绪含义须标为解释候选')
        if 'rule_hint' in option:
            import preferences
            require(isinstance(option['rule_hint'], dict), '规则概括需为对象')
            preferences.validate_rule({**option['rule_hint'], 'evidence_ids': [q['observation_event_id']]})


def snapshot(q):
    return {key: copy.deepcopy(q[key]) for key in ('id', 'version', 'sample_id', 'sample_sha256',
            'short_label', 'overview', 'observation_event_id', 'options')}


def progress(doc):
    unresolved = [q['id'] for q in doc['questions'] if q['state'] in {'pending', 'needs_clarification'}]
    doc['next_question_ids'] = unresolved[:doc['page_size']]
    if doc['status'] == 'in_progress' and not unresolved and not unprepared(doc):
        doc['status'] = 'completed'
    return doc


def unprepared(doc):
    ready = {q['sample_id'] for q in doc['questions']}
    return [sid for sid in doc.get('sample_ids', []) if sid not in ready]


def append(store, qid, spec, expected):
    """Prepare later pages without changing the user's pause/end decision."""
    doc = store.read(location(qid))
    store.assert_revision(doc, expected)
    require(doc['status'] not in {'completed', 'ended'}, '已结束的批次不能追加；请建立新批次')
    rows = spec.get('questions', [])
    require(isinstance(rows, list) and rows, '追加题卡不能为空')
    ids = {q['id'] for q in doc['questions']}
    samples = {q['sample_id'] for q in doc['questions']}
    labels = {q['short_label'] for q in doc['questions']}
    for q in rows:
        validate_question(store, q)
        require(q['sample_id'] in doc.get('sample_ids', samples), '题卡不在整批图片清单中')
        require(q['id'] not in ids and q['sample_id'] not in samples and q['short_label'] not in labels, '追加题卡重复')
        require(store.current_image(q['sample_id']), '追加图片缺失或已变化')
        ids.add(q['id']); samples.add(q['sample_id']); labels.add(q['short_label'])
        doc['questions'].append({**snapshot(q), 'state': 'pending', 'answer_event_ids': [], 'history': []})
    doc['revision'] += 1
    progress(doc)
    store.commit({location(qid): doc}, [store.event('questions_prepared', '追加下一页已查看的题卡', '助手逐图准备', questionnaire_id=qid)])
    return view(store, qid)


def create(store, spec):
    qid = identifier(spec['id'])
    identifier(spec['batch_id'])
    require(not store.path(location(qid)).exists(), '问卷 ID 已存在')
    require(isinstance(spec.get('questions'), list) and bool(spec['questions']), '问卷不能为空')
    questions, ids, images, labels = [], set(), set(), set()
    for raw in spec['questions']:
        validate_question(store, raw)
        require(raw['id'] not in ids and raw['sample_id'] not in images and raw['short_label'] not in labels, '同批题目/图片/短编号重复')
        require(store.current_image(raw['sample_id']) is not None, '新问卷不能假装展示当前缺失的图片')
        ids.add(raw['id']); images.add(raw['sample_id']); labels.add(raw['short_label'])
        questions.append({**snapshot(raw), 'state': 'pending', 'answer_event_ids': [], 'history': []})
    page_size = spec.get('page_size', store.read('config/user-settings.json')['interaction']['questionnaire_page_size'])
    require(type(page_size) is int and page_size > 0, '分页大小必须为正整数')
    purpose = spec.get('purpose', 'unknown')
    require(purpose in {'liked_references', 'generated_results', 'improve', 'mixed', 'unknown'}, '批次用途无效')
    manifest = spec.get('sample_ids', [q['sample_id'] for q in questions])
    require(strings(manifest) and len(manifest) == len(set(manifest)) and images <= set(manifest), '整批图片清单无效')
    for sid in manifest:
        store.sample(sid)
    doc = progress({'schema_version': SCHEMA, 'id': qid, 'batch_id': spec['batch_id'], 'revision': 1, 'sample_ids': manifest,
                    'status': 'in_progress', 'purpose': purpose, 'page_size': page_size, 'questions': questions})
    event = store.event('questionnaire_created', '建立逐图问卷，未推断个人喜好', '助手按已记录图片观察出题', questionnaire_id=qid, batch_id=spec['batch_id'])
    store.commit({location(qid): doc}, [event])
    return view(store, qid)


def view(store, qid, all_questions=False):
    doc = store.read(location(qid))
    shown = doc['questions'] if all_questions else [q for q in doc['questions'] if q['id'] in doc['next_question_ids']]
    cards = []
    for q in shown:
        cards.append({**q, 'image_path': store.current_image(q['sample_id']),
                      'question': '这张图里，哪些地方吸引你？',
                      'overall_choices': ['整体喜欢但说不清', '整体不太喜欢/只是实验', '暂时不确定'],
                      'instructions': '可多选，自由补充或指出不喜欢之处；也可跳过、稍后继续或直接创作。未选保持未知。'})
    return {'id': qid, 'revision': doc['revision'], 'status': doc['status'], 'purpose': doc['purpose'],
            'total': len(doc.get('sample_ids', doc['questions'])), 'prepared': len(doc['questions']),
            'unprepared_sample_ids': unprepared(doc),
            'counts': {state: sum(q['state'] == state for q in doc['questions']) for state in STATES},
            'next_question_ids': doc['next_question_ids'], 'cards': cards}


def answer(store, qid, submission, expected):
    doc = store.read(location(qid))
    store.assert_revision(doc, expected)
    require(doc['status'] == 'in_progress', '问卷未进行中，请显式 resume 后再作答/纠正')
    require(text(submission.get('source')), '回答必须有真实来源描述')
    rows = submission.get('answers')
    require(isinstance(rows, list) and bool(rows), '没有提交答案')
    seen, records = set(), []
    by_id = {q['id']: q for q in doc['questions']}
    for raw in rows:
        qid_item = raw['question_id']
        require(qid_item in by_id and qid_item not in seen, '题目不存在或本次重复回答')
        seen.add(qid_item)
        q = by_id[qid_item]
        require(raw['question_version'] == q['version'], '选项版本已改变，请重新展示；旧答案不会按新选项解释')
        selected = raw.get('selected_options', [])
        require(strings(selected) and len(set(selected)) == len(selected), '多选 ID 无效或重复')
        options = {o['id']: o for o in q['options']}
        require(set(selected) <= set(options), '回答包含未知选项')
        action = raw.get('action', 'answer')
        require(action in {'answer', 'skip', 'clarify'}, '回答动作无效')
        overall = raw.get('overall')
        require(overall in OVERALL, '整体感受状态无效')
        for key in ('raw_text', 'free_text', 'dislikes'):
            require(isinstance(raw.get(key, ''), str), f'{key} 必须保留为文本')
        require(text(raw.get('raw_text')), '必须保留用户原始回答，不能只保存模型整理的选项')
        require(action != 'skip' or (not selected and overall is None and not raw.get('dislikes')), '跳过不能同时记录未确认喜好；请保留原话后澄清')
        old_answer = q['answer_event_ids'][-1] if q['answer_event_ids'] else None
        if old_answer:
            require(raw.get('supersedes_event') == old_answer, '纠正答案需明确关联上一回答，不静默覆盖')
        event = store.event('questionnaire_answer', raw['raw_text'], submission['source'],
                            batch_id=doc['batch_id'], questionnaire_id=qid,
                            sample_ids=[q['sample_id']], question_snapshot=snapshot(q),
                            selected_options=[options[x] for x in selected], overall=overall,
                            free_text=raw.get('free_text', ''), dislikes=raw.get('dislikes', ''),
                            action=action, scope='task', supersedes_event=old_answer)
        records.append(event)
        q['answer_event_ids'].append(event['id'])
        q['state'] = {'answer': 'answered', 'skip': 'skipped', 'clarify': 'needs_clarification'}[action]
    doc['revision'] += 1
    progress(doc)
    store.commit({location(qid): doc}, records)
    if doc['status'] == 'completed':
        import review_queue
        review_queue.prepare(store, qid)
    return view(store, qid)


def revise(store, qid, question_id, replacement, expected):
    doc = store.read(location(qid))
    store.assert_revision(doc, expected)
    match = [q for q in doc['questions'] if q['id'] == question_id]
    require(len(match) == 1, '题目不存在')
    old = match[0]
    validate_question(store, replacement)
    require(replacement['id'] == old['id'] and replacement['sample_id'] == old['sample_id']
            and replacement['version'] == old['version'] + 1 and replacement['short_label'] == old['short_label'], '重写需保留题目/图片/短编号身份并递增题目版本')
    history = old['history'] + [{'snapshot': snapshot(old), 'answer_event_ids': old['answer_event_ids'], 'state': old['state']}]
    old.clear()
    old.update({**snapshot(replacement), 'state': 'pending', 'answer_event_ids': [], 'history': history})
    doc['revision'] += 1
    # Revising a paused questionnaire must not silently resume it.
    if doc['status'] == 'completed':
        doc['status'] = 'in_progress'
    progress(doc)
    store.commit({location(qid): doc}, [store.event('question_revised', '重写题目，旧快照及答案保留', '助手调整题卡', questionnaire_id=qid, question_id=question_id)])
    return view(store, qid)


def control(store, qid, action, expected, source, raw_text):
    doc = store.read(location(qid))
    store.assert_revision(doc, expected)
    require(action in {'pause', 'resume', 'end'}, '控制动作无效')
    event = store.event('questionnaire_control', raw_text, source, questionnaire_id=qid, action=action)
    if action == 'pause':
        require(doc['status'] == 'in_progress', '只有进行中的问卷可暂停')
        doc['status'] = 'paused'
    elif action == 'end':
        doc['status'] = 'ended'
        for q in doc['questions']:
            if q['state'] in {'pending', 'needs_clarification'}:
                q['state'] = 'skipped'
                q['ended_by_event'] = event['id']
    else:
        doc['status'] = 'in_progress'
        if all(q['state'] in {'answered', 'skipped'} for q in doc['questions']):
            # A completed questionnaire can be reopened for an explicit correction.
            doc['next_question_ids'] = []
    doc['revision'] += 1
    if action != 'resume':
        progress(doc)
    store.commit({location(qid): doc}, [event])
    return view(store, qid)


def render(store, qid, all_questions=False):
    data = view(store, qid, all_questions)
    dest = store.path(f'state/previews/{qid}.html')
    esc = html.escape
    cards = []
    for card in data['cards']:
        if card['image_path']:
            relative = os.path.relpath(store.path(card['image_path']), dest.parent).replace(os.sep, '/')
            url = quote(relative, safe='/')
            picture = f'<a href="{url}"><img src="{url}" alt="图 {esc(card["short_label"])}"><br>打开原图</a>'
        else:
            picture = '<p class="missing">原图当前缺失或内容已变化；以下为历史题卡，不能视为重新看图。</p>'
        options = ''.join(f'<li><b>{esc(o["id"])}</b> {esc(o["text"])}' + (' <small>解释候选</small>' if o['type'] == 'interpretation' else '') + '</li>' for o in card['options'])
        cards.append(f'<article><h2>{esc(card["short_label"])}</h2>{picture}<p>{esc(card["overview"])}</p><h3>这张图里，哪些地方吸引你？</h3><ul>{options}</ul><p>整体喜欢但说不清 / 整体不太喜欢或只是实验 / 暂不确定</p><p>可多选、补充喜欢或想改的部分，也可跳过。</p><small>题目 {esc(card["id"])} · v{card["version"]} · {esc(card["state"])}</small></article>')
    content = '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>逐图审美题卡</title><style>body{font:16px/1.65 system-ui,sans-serif;background:#f4f2ed;color:#242424;max-width:1100px;margin:auto;padding:24px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:20px}article{background:white;padding:20px;border-radius:16px}img{width:100%;height:240px;object-fit:contain;background:#eee}h2{margin-top:0}h3{font-size:17px}small{color:#646464}.missing{color:#a03030}</style><h1>先看看你喜欢哪些部分</h1><p>这些题卡只负责展示；请回到聊天回复，例如“1：A、C；2：整体喜欢，说不清；3：跳过”。助手保存后会回报进度。此页没有自动提交或后台保存。</p><p>' + esc(f'问卷 {qid} · 版本 {data["revision"]} · 共 {data["total"]} 张') + '</p><main class="grid">' + ''.join(cards) + '</main></html>'
    store.commit({dest.relative_to(store.root).as_posix(): content})
    return {'preview': dest.relative_to(store.root).as_posix(), 'cards': len(cards), 'read_only': True}
