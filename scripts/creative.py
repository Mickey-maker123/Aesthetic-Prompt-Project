"""Evidence-backed exemplars, controlled prompt comparisons and transfer trials.

The conversational agent writes prompts. These local tools freeze input context,
check provenance, collect actual choices and retain a reproducible audit trail.
"""
import copy
import itertools
import random
import re
from store import DIMENSIONS, require, identifier, text, strings, digest, dumps
import preferences

MODES = {'comparison': ['modules', 'examples', 'hybrid'], 'transfer': ['baseline', 'transfer']}
CHOICES = {'left', 'right', 'tie', 'neither', 'unsure', 'skip'}


def event_map(store):
    return {e['id']: e for e in store.events()}


def evidence(store, ids, sample_id=None):
    require(strings(ids) and bool(ids), '需要用户反馈证据 ID')
    events = event_map(store)
    for eid in ids:
        e = events.get(eid, {})
        require(e.get('kind') in {'user_feedback', 'questionnaire_answer'}, '观察或助手假设不能当用户偏好证据')
        require(e.get('action') not in {'skip', 'clarify'}, '跳过或待澄清不能确认为成功实例')
        require(not e.get('superseded_by') and not any(x.get('supersedes_event') == eid for x in events.values()), '证据已被用户纠正，请引用最新反馈')
        if sample_id:
            require(sample_id in e.get('sample_ids', []), '成功反馈必须对应这张结果图')
            if e.get('kind') == 'questionnaire_answer':
                require(e.get('overall') == 'like', '问卷需明确整体喜欢才可列为成功实例')
            if e.get('creative_action'):
                require(e['creative_action'] in {'selected', 'accepted'}, '成功实例需要明确选定或认可该结果')
            if e.get('experiment_id'):
                doc = store.read(location(e['experiment_id']))
                answer = next((a for a in doc['answers'] if a['event_id'] == eid), None)
                require(answer and answer['target'] == 'image' and answer['chosen_variant'], '无明确胜出结果图的对比不能确认为成功')
                chosen = next(v for v in answer['variant_snapshot'] if v['id'] == answer['chosen_variant'])
                require(chosen['results'][-1]['sample_id'] == sample_id, '这张图不是用户选中的结果图')


def example_add(store, spec):
    spec = copy.deepcopy(spec)
    identifier(spec['id'])
    require(text(spec.get('brief')) and text(spec.get('prompt')) and text(spec.get('domain')), '成功实例需要创作想法、原提示词和题材')
    require(text(spec.get('success_statement')), '需保留用户确认结果成功的原话，不能只因提示词写完就算成功')
    sample = store.sample(spec['sample_id'])
    require(store.current_image(sample['id']), '成功实例需有可用实际图片')
    evidence(store, spec.get('evidence_ids'), sample['id'])
    require(strings(spec.get('tags', [])) and strings(spec.get('do_not_copy')), '需标签和不应照搬的内容清单，可为空')
    require(isinstance(spec.get('transferable'), list) and bool(spec['transferable']), '需明确哪些视觉关系可以迁移')
    for rule in spec['transferable']:
        require(rule.get('module') in DIMENSIONS and text(rule.get('text')), '迁移特点必须有维度与具体描述')
    spec.update(schema_version=1, image_sha256=sample['sha256'])
    rel = f'state/examples/{spec["id"]}.json'
    require(not store.path(rel).exists(), '实例 ID 已存在；修订请创建新 ID，保留原版本')
    store.commit({rel: spec})
    return {'example': rel, 'enabled_as': 'confirmed_reference_only', 'long_term_rule_changed': False}


def tokens(value):
    """Transparent bilingual lexical retrieval, not an embedding-quality claim."""
    value = value.lower()
    result = set(re.findall(r'[a-z0-9_]+', value))
    for run in re.findall(r'[\u4e00-\u9fff]+', value):
        result.update(run[i:i+2] for i in range(len(run)-1))
        if len(run) == 1: result.add(run)
    return result


def retrieve(store, query, modules, limit=3):
    require(text(query) and type(limit) is int and 1 <= limit <= 3, '检索需查询，数量1–3')
    require(strings(modules) and set(modules) <= set(DIMENSIONS), '检索维度无效')
    result = []
    for ex in store.json_files('state/examples'):
        try: evidence(store, ex['evidence_ids'], ex['sample_id'])
        except ValueError: continue
        if not store.current_image(ex['sample_id']): continue
        body = ' '.join([ex['brief'], ex['domain'], *ex.get('tags', []), *[r['text'] for r in ex['transferable']]])
        overlap = sorted(tokens(query) & tokens(body))
        shared = sorted(set(modules) & {r['module'] for r in ex['transferable']})
        score = len(overlap) + 2*len(shared)
        if score:
            result.append({'example': ex, 'score': score, 'matched_terms': overlap, 'matched_modules': shared,
                           'note': '词项/维度匹配，不代表视觉相似度；只迁移已确认特点，不照搬动作与场景。'})
    return sorted(result, key=lambda r: (-r['score'], r['example']['id']))[:limit]


def location(eid): return f'state/experiments/{identifier(eid)}.json'


def context_for(doc, mode):
    common = {'brief': doc['brief'], 'target_domain': doc['target_domain'], 'constraints': doc['constraints'],
              'instruction': '保留当前主题与约束。重新设计场景和动作；只使用本分支给出的偏好资料，不查阅其他分支或猜测缺失偏好。'}
    if mode in {'modules', 'hybrid'}: common['modules'] = doc['module_snapshots']
    if mode in {'examples', 'hybrid'}: common['examples'] = doc['example_snapshots']
    if mode == 'transfer': common['hypotheses'] = doc['hypotheses']
    if mode == 'baseline': common['instruction'] = '仅根据本次主题和约束写常规提示词，不使用待验证偏好。'
    return common


def create(store, spec):
    identifier(spec['id'])
    kind = spec['kind']
    require(kind in MODES and text(spec.get('brief')) and text(spec.get('target_domain')), '试验需类型、创作想法和目标题材')
    require(strings(spec.get('constraints', [])), '本次约束须为数组')
    snapshots, examples, hypotheses = [], [], []
    if kind == 'comparison':
        require(strings(spec.get('modules')) and bool(spec['modules']), '三路对比需明确采用的模块')
        snapshots = preferences.read(store, spec['modules'])
        from store import defaults
        require(any(m['content'] != defaults()[f'preferences/{m["module"]}.md'] for m in snapshots), '偏好模块为空，先建立确认规则再比较，不编造偏好')
        chosen = spec.get('example_ids')
        if chosen is None:
            examples = [r['example'] for r in retrieve(store, spec['brief'], spec['modules'])]
        else:
            require(strings(chosen) and 1 <= len(chosen) <= 3 and len(set(chosen)) == len(chosen), '选择1–3个不同成功实例')
            examples = [store.read(f'state/examples/{identifier(x)}.json') for x in chosen]
        require(bool(examples), '没有相关成功实例；先收集真实结果反馈，不能把普通历史当成功实例')
        for ex in examples:
            evidence(store, ex['evidence_ids'], ex['sample_id'])
            require(store.current_image(ex['sample_id']), '实例图片不可用')
    else:
        hypotheses = copy.deepcopy(spec.get('hypotheses'))
        require(isinstance(hypotheses, list) and bool(hypotheses), '新题材验证需待验证偏好')
        for h in hypotheses:
            require(h.get('module') in DIMENSIONS and text(h.get('statement')) and text(h.get('source_domain')), '待验证偏好缺少维度、描述或来源题材')
            require(h['source_domain'].strip().casefold() != spec['target_domain'].strip().casefold(), '新题材须与来源题材不同；不能只换同义标签伪称迁移')
            evidence(store, h.get('evidence_ids'))
    modes = MODES[kind].copy()
    random.SystemRandom().shuffle(modes)
    order = {mode: chr(65+i) for i, mode in enumerate(modes)}
    doc = {'schema_version': 1, 'id': spec['id'], 'revision': 1, 'kind': kind, 'status': 'draft',
           'brief': spec['brief'], 'target_domain': spec['target_domain'], 'constraints': spec.get('constraints', []),
           'module_snapshots': snapshots, 'example_snapshots': examples, 'hypotheses': hypotheses,
           'labels': order, 'variants': [], 'pairs': [], 'answers': []}
    require(not store.path(location(doc['id'])).exists(), '试验 ID 已存在')
    store.commit({location(doc['id']): doc})
    return {'id': doc['id'], 'revision': 1, 'branches': {mode: context_for(doc, mode) for mode in MODES[kind]},
            'note': '由当前智能体按各分支上下文分别写提示词，再 experiment-publish。未调用生图或训练服务。'}


def check_variant(doc, variant):
    mode = variant['mode']
    require(mode in MODES[doc['kind']] and text(variant.get('prompt')), '分支或提示词无效')
    traces = variant.get('module_uses', [])
    example_uses = variant.get('example_uses', [])
    candidate_uses = variant.get('hypothesis_uses', [])
    require(isinstance(traces, list) and isinstance(example_uses, list) and isinstance(candidate_uses, list), '使用回执必须是数组')
    require(not traces or mode in {'modules', 'hybrid'}, '此分支不能引用模块')
    require(not example_uses or mode in {'examples', 'hybrid'}, '此分支不能引用实例')
    require(not candidate_uses or mode == 'transfer', '此分支不能引用待验证偏好')
    for use in traces:
        original = next((m for m in doc['module_snapshots'] if m['module'] == use['module']), None)
        require(original and text(use.get('rule_quote')) and use['rule_quote'] in original['content'], '规则须来自冻结的模块正文')
    for use in example_uses:
        ex = next((e for e in doc['example_snapshots'] if e['id'] == use['example_id']), None)
        require(ex and use.get('transfer_quote') in [r['text'] for r in ex['transferable']], '只能引用实例已确认的可迁移特点')
    for use in candidate_uses:
        require(use.get('statement') in [h['statement'] for h in doc['hypotheses']], '使用了未声明的待验证偏好')
    for use in traces + example_uses + candidate_uses:
        require(text(use.get('visual_decision')) and text(use.get('prompt_fragment')) and use['prompt_fragment'] in variant['prompt'], '需具体视觉决策及最终提示词中的实际片段')
    if mode in {'modules', 'hybrid'}: require(traces, '模块分支需规则使用回执')
    if mode in {'examples', 'hybrid'}: require(example_uses, '实例分支需特点迁移回执')
    if mode == 'transfer': require(candidate_uses, '迁移分支需待验证偏好使用回执')


def publish(store, eid, spec, expected):
    doc = store.read(location(eid)); store.assert_revision(doc, expected)
    require(doc['status'] == 'draft', '已发布提示词不可改写；新方案请创建新试验')
    variants = copy.deepcopy(spec['variants'])
    require(isinstance(variants, list) and len(variants) == len(MODES[doc['kind']]) and {v['mode'] for v in variants} == set(MODES[doc['kind']]), '需完整且不重复的对比分支')
    require(text(spec.get('isolation_note')), '记录如何分别生成与复核，勿声称工具能消除同一上下文中的信息泄漏')
    for v in variants:
        check_variant(doc, v)
        v.update(id=v['mode'], label=doc['labels'][v['mode']], results=[])
    doc.update(variants=variants, status='in_progress', isolation_note=spec['isolation_note'])
    doc['pairs'] = [{'id': f'pair-{i+1}', 'variants': [a['id'], b['id']]} for i, (a, b) in enumerate(itertools.combinations(sorted(variants, key=lambda v: v['label']), 2))]
    doc['revision'] += 1
    store.commit({location(eid): doc})
    return view(store, eid)


def fingerprint(variants, target):
    return digest(dumps([{'id': v['id'], 'prompt': v['prompt'], 'result': v['results'][-1] if target == 'image' and v['results'] else None} for v in variants]).encode())


def attach(store, eid, spec, expected):
    doc = store.read(location(eid)); store.assert_revision(doc, expected)
    require(doc['status'] == 'in_progress', '试验尚未发布')
    v = next((v for v in doc['variants'] if v['id'] == spec['variant_id']), None)
    require(v is not None, '分支不存在')
    sample = store.sample(spec['sample_id'])
    require(store.current_image(sample['id']), '结果图不可用')
    require(text(spec.get('generation_settings')), '记录平台/模型/采样设置；不知道的字段写未知，不伪称受控')
    v['results'].append({'sample_id': sample['id'], 'sha256': sample['sha256'], 'generation_settings': spec['generation_settings'], 'version': len(v['results'])+1})
    doc['revision'] += 1
    store.commit({location(eid): doc})
    return view(store, eid)


def view(store, eid, reveal=False):
    doc = store.read(location(eid))
    cards = []
    for pair in doc['pairs']:
        variants = [next(v for v in doc['variants'] if v['id'] == vid) for vid in pair['variants']]
        targets = {t: fingerprint(variants, t) for t in ('prompt', 'image')}
        prior = [a for a in doc['answers'] if a['pair_id'] == pair['id']]
        current = [a for a in prior if a['fingerprint'] == targets[a['target']]]
        shown = []
        for v in variants:
            image = v['results'][-1] if v['results'] else None
            shown.append({'label': v['label'], 'prompt': v['prompt'], 'mode': v['mode'] if reveal else None,
                          'sample_id': image['sample_id'] if image else None,
                          'image_available': bool(image and store.current_image(image['sample_id'])),
                          'result_version': image['version'] if image else None})
        cards.append({'id': pair['id'], 'variants': shown, 'fingerprints': targets, 'current_answers': current,
                      'latest_event_ids': {t: next((a['event_id'] for a in reversed(prior) if a['target'] == t), None) for t in targets},
                      'historical_answer_count': len(prior)})
    return {'id': eid, 'kind': doc['kind'], 'brief': doc['brief'], 'target_domain': doc['target_domain'],
            'revision': doc['revision'], 'status': doc['status'], 'pairs': cards,
            'note': '未附结果图只能评提示词；试验结果不会自动修改长期偏好。方法默认隐藏。'}


def answer(store, eid, spec, expected):
    doc = store.read(location(eid)); store.assert_revision(doc, expected)
    require(doc['status'] == 'in_progress', '试验未发布')
    pair = next((p for p in doc['pairs'] if p['id'] == spec['pair_id']), None)
    require(pair and spec.get('choice') in CHOICES and spec.get('target') in {'prompt', 'image'}, '对比题、选择或评价对象无效')
    require(text(spec.get('raw_text')) and text(spec.get('source')), '保留用户原话与真实来源')
    require(type(spec.get('methods_revealed', False)) is bool, '方法揭示状态无效')
    variants = [next(v for v in doc['variants'] if v['id'] == vid) for vid in pair['variants']]
    target = spec['target']
    require(spec.get('fingerprint') == fingerprint(variants, target), '展示内容已变化，请重新查看再评价')
    if target == 'image':
        require(all(v['results'] and store.current_image(v['results'][-1]['sample_id']) for v in variants), '缺少双方真实结果图，不能当作图片反馈')
    previous = next((a for a in reversed(doc['answers']) if a['pair_id'] == pair['id'] and a['target'] == target), None)
    require(spec.get('supersedes_event') == (previous['event_id'] if previous else None), '修正需明确关联上一回答')
    chosen = variants[0 if spec['choice'] == 'left' else 1]['id'] if spec['choice'] in {'left', 'right'} else None
    sample_ids = [v['results'][-1]['sample_id'] for v in variants] if target == 'image' else []
    event = store.event('user_feedback', spec['raw_text'], spec['source'], scope='task', sample_ids=sample_ids,
                        experiment_id=eid, pair_id=pair['id'], choice=spec['choice'], target=target,
                        chosen_variant=chosen, fingerprint=spec['fingerprint'],
                        methods_revealed=spec.get('methods_revealed', False), supersedes_event=spec.get('supersedes_event'))
    row = {k: copy.deepcopy(spec[k]) for k in ('pair_id', 'choice', 'target', 'fingerprint', 'raw_text')}
    row.update(event_id=event['id'], chosen_variant=chosen, methods_revealed=spec.get('methods_revealed', False),
               reason=spec.get('reason', ''),
               supersedes_event=spec.get('supersedes_event'), variant_snapshot=copy.deepcopy(variants))
    doc['answers'].append(row); doc['revision'] += 1
    store.commit({location(eid): doc}, [event])
    return view(store, eid)


def report(store, eid):
    doc = store.read(location(eid)); data = view(store, eid, True)
    counts = {target: {mode: 0 for mode in MODES[doc['kind']]} for target in ('prompt', 'image')}
    other = {t: {c: 0 for c in CHOICES - {'left', 'right'}} for t in ('prompt', 'image')}
    valid_ids = []
    feedback = []
    superseded = {e.get('supersedes_event') for e in store.events() if e.get('supersedes_event')}
    for pair in data['pairs']:
        for target in ('prompt', 'image'):
            rows = [a for a in pair['current_answers'] if a['target'] == target and a['event_id'] not in superseded]
            if not rows: continue
            if target == 'image' and not all(v['image_available'] for v in pair['variants']): continue
            row = rows[-1]; valid_ids.append(row['event_id'])
            feedback.append({k: row[k] for k in ('event_id', 'pair_id', 'target', 'choice', 'raw_text', 'methods_revealed')})
            if row['chosen_variant']: counts[target][row['chosen_variant']] += 1
            else: other[target][row['choice']] += 1
    return {'id': eid, 'kind': doc['kind'], 'wins': counts, 'other_choices': other,
            'evidence_ids': valid_ids, 'feedback': feedback, 'labels': doc['labels'], 'hypotheses': doc['hypotheses'],
            'long_term_rule_changed': False,
            'next_step': '这是当前题材的有限反馈；先阅读原话与差异，必要时追问。长期范围扩展仍须具体 module-propose 和用户确认；文字偏好不能冒充出图效果。'}


def validate_records(store):
    events = event_map(store)
    for ex in store.json_files('state/examples'):
        identifier(ex['id'])
        require(ex['image_sha256'] == store.sample(ex['sample_id'])['sha256'], '实例图片身份变化')
        require(set(ex['evidence_ids']) <= set(events), '实例证据缺失')
    for doc in store.json_files('state/experiments'):
        identifier(doc['id'])
        require(doc['kind'] in MODES and doc['status'] in {'draft', 'in_progress'}, '试验结构无效')
        for m in doc['module_snapshots']:
            require(digest(m['content'].encode()) == m['sha256'], '试验模块快照损坏')
        for v in doc['variants']: check_variant(doc, v)
        for row in doc['answers']:
            e = events.get(row['event_id'], {})
            require(e.get('experiment_id') == doc['id'] and e.get('pair_id') == row['pair_id'] and e.get('text') == row['raw_text'], '试验反馈引用失效')
            require(e.get('choice') == row['choice'] and e.get('target') == row['target'] and e.get('chosen_variant') == row['chosen_variant'], '反馈选择与事件不符')
            require(fingerprint(row['variant_snapshot'], row['target']) == row['fingerprint'] == e.get('fingerprint'), '反馈对应的展示快照不一致')
