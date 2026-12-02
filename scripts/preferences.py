"""Operational Markdown preferences; explicit, hash-bound updates and prompt receipts."""
import json
from store import DIMENSIONS, require, identifier, text, digest, strings


def validate_rule(rule):
    identifier(rule['id'])
    require(text(rule.get('principle')), '偏好需概括视觉原则')
    for field in ('conditions', 'visual_actions', 'not_implied'):
        require(strings(rule.get(field)) and rule[field], '偏好需适用条件、视觉动作与不推导的结论')
    require(strings(rule.get('evidence_ids')) and rule['evidence_ids'], '偏好需证据')
    require(isinstance(rule.get('combinations', []), list), '偏好组合需为数组')
    for link in rule.get('combinations', []):
        identifier(link['target_id'])
        require(link.get('relation') in {'compatible', 'conditional', 'alternative', 'avoid_together'}, '未知偏好关系')
        require(link.get('status') in {'candidate', 'confirmed'}, '关系需区分候选与确认')
        require(strings(link.get('conditions')) and link['conditions'], '组合关系需适用条件')
        require(strings(link.get('evidence_ids')) and link['evidence_ids'], '组合关系需证据')


def render_rules(rules):
    parts = []
    for r in rules:
        validate_rule(r)
        parts.extend([f'## {r["id"]} · {r["principle"]}',
                      '适用条件：' + '；'.join(r['conditions']),
                      '视觉安排：' + '；'.join(r['visual_actions']),
                      '不推导：' + '；'.join(r['not_implied']),
                      '证据：' + '、'.join(r['evidence_ids'])])
        for link in r.get('combinations', []):
            parts.append(f'组合：{link["target_id"]} / {link["relation"]} / {link["status"]}；条件：' + '；'.join(link['conditions']) + '；证据：' + '、'.join(link['evidence_ids']))
        parts.append('')
    return '\n'.join(parts)


def context(store, modules):
    """Approved, still-present rules with explicit scenario and combination boundaries."""
    current = {m['module']: m for m in read(store, modules)}
    rules = {}
    for history in store.json_files('state/module-history'):
        spec = history['proposal']
        if spec['module'] not in current:
            continue
        for rule in spec.get('rules', []):
            if render_rules([rule]).strip() in current[spec['module']]['content']:
                rules[rule['id']] = {**rule, 'module': spec['module']}
    return {'modules': list(current.values()), 'rules': list(rules.values()),
            'instruction': '先匹配任务前提，再选规则及组合；候选关系不作已确认偏好使用。未命中条件不等于用户不喜欢。'}


def path(module):
    require(module in DIMENSIONS, '未知偏好模块')
    return f'preferences/{module}.md'


def read(store, modules):
    result = []
    for module in modules:
        content = store.path(path(module)).read_bytes().decode('utf-8')
        result.append({'module': module, 'sha256': digest(content.encode()), 'content': content})
    return result


def propose(store, spec):
    identifier(spec['id'])
    target = path(spec['module'])
    require(text(spec.get('reason')) and text(spec.get('content')), '需要更新理由和完整新正文')
    require(spec.get('evidence_ids'), '需关联用户反馈证据')
    if 'rules' in spec:
        require(isinstance(spec['rules'], list) and spec['rules'], '结构化偏好不能为空')
        ids = set()
        for rule in spec['rules']:
            validate_rule(rule)
            require(rule['id'] not in ids, '偏好ID重复')
            ids.add(rule['id'])
            linked = [eid for link in rule.get('combinations', []) for eid in link['evidence_ids']]
            require(set(rule['evidence_ids'] + linked) <= set(spec['evidence_ids']), '偏好或组合证据不在提案证据中')
        require(render_rules(spec['rules']).strip() in spec['content'], '完整正文需包含条件化规则与组合关系')
    events = {e['id']: e for e in store.events()}
    for eid in spec['evidence_ids']:
        event = events.get(eid, {})
        require(event.get('kind') in {'user_feedback', 'user_correction', 'questionnaire_answer'}, '需真实用户反馈，观察不等于偏好')
        require(event.get('action') != 'skip', '跳过不能作为偏好证据')
    current = store.path(target).read_bytes()
    require(spec['base_sha256'] == digest(current), '模块已变，请重读')
    proposal = {**spec, 'target': target, 'content_sha256': digest(spec['content'].encode())}
    rel = f'state/module-proposals/{spec["id"]}.json'
    require(not store.path(rel).exists(), '提案 ID 已存在')
    store.commit({rel: proposal})
    return {'proposal': rel, 'review': proposal, 'proposal_sha256': digest(store.path(rel).read_bytes()), 'applied': False}


def apply(store, pid, sha256, raw_text, source):
    rel = f'state/module-proposals/{identifier(pid)}.json'
    raw = store.path(rel).read_bytes()
    require(digest(raw) == sha256, '提案内容已改变，请重新审阅确认')
    spec = json.loads(raw)
    target = path(spec['module'])
    require(spec['target'] == target and digest(spec['content'].encode()) == spec['content_sha256'], '提案内容校验失败')
    old = store.path(target).read_bytes().decode('utf-8')
    require(digest(old.encode()) == spec['base_sha256'], '模块已变，旧确认不能覆盖新内容')
    require(text(raw_text) and text(source), '需要真实用户确认原话及来源')
    history = f'state/module-history/{identifier(pid)}.json'
    require(not store.path(history).exists(), '此提案已应用')
    event = store.event('module_update', raw_text, source, proposal_id=pid, proposal_sha256=sha256, module=spec['module'])
    store.commit({target: spec['content'], history: {'before': old, 'after': spec['content'], 'proposal': spec, 'approval': event}}, [event])
    return {'applied': True, 'module': spec['module'], 'sha256': spec['content_sha256']}


def receipt(store, spec):
    identifier(spec['id'])
    require(text(spec.get('brief')) and text(spec.get('prompt')), '需创作想法与完整提示词')
    require(isinstance(spec.get('uses'), list), '需偏好使用说明，可为空')
    for use in spec['uses']:
        current = read(store, [use['module']])[0]
        require(current['sha256'] == use['sha256'], '偏好版本已变化')
        require(text(use.get('rule_quote')) and use['rule_quote'] in current['content'], '规则必须来自读取的模块原文')
        require(text(use.get('visual_decision')) and text(use.get('prompt_fragment')), '需具体视觉决策与提示词片段')
        require(use['prompt_fragment'] in spec['prompt'], '偏好片段未出现在最终提示词中')
        use['module_snapshot'] = current['content']
    rel = f'sessions/{spec["id"]}/preference-receipt.json'
    require(not store.path(rel).exists(), '回执 ID 已存在，请用新版本 ID')
    store.commit({rel: spec})
    return {'saved': rel, 'verified': '引用、版本和片段一致；实际审美效果需要用户出图反馈'}
