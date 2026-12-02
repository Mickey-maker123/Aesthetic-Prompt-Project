"""Read-only v0.1.0 rule validation and original temporal semantics."""
from datetime import date
import re
import math
from store import require, LabError

def safe_id(value):
    return isinstance(value, str) and bool(re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,159}', value))

def nonempty(value):
    return isinstance(value, str) and bool(value.strip())

def string_list(value):
    return isinstance(value, list) and all(nonempty(x) for x in value)

def valid_date(value):
    require(isinstance(value, str), '日期必须为 YYYY-MM-DD')
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise LabError(f'无效日期：{value}') from exc
    require(parsed.isoformat() == value, '日期必须为 YYYY-MM-DD')
    return parsed

def positive_number(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0

def validate_preference(pref, event_ids, allow_activation=False):
    require(isinstance(pref, dict), '偏好必须为对象')
    require(safe_id(pref.get('id')), '偏好 ID 无效')
    require(nonempty(pref.get('statement')), '偏好陈述不能为空')
    require(pref.get('kind') in {'long_term', 'phase'}, '偏好 kind 必须是 long_term 或 phase')
    require(pref.get('status') in {'active', 'retired'}, '偏好 status 无效')
    require(string_list(pref.get('domains')) and bool(pref['domains']), '必须明确适用场景 domains')
    require(string_list(pref.get('exclusions')), 'exclusions 必须为字符串数组')
    require(pref.get('strength') in {'low', 'medium', 'high'}, 'strength 无效')
    require(pref.get('confidence') in {'confirmed', 'repeated'}, '未确认候选不能进入生效档案')
    evidence = pref.get('evidence_ids')
    require(string_list(evidence) and bool(evidence) and set(evidence) <= event_ids, '偏好缺少有效的证据事件引用')
    if 'activated_after_event' in pref:
        require(allow_activation and pref['activated_after_event'] in event_ids, '生效锚点由工具管理，不得在提案中指定')
    life = pref.get('lifetime')
    require(isinstance(life, dict), 'lifetime 必须为对象')
    mode = life.get('mode')
    if pref['kind'] == 'long_term':
        require(life == {'mode': 'persistent'}, '长期偏好必须 persistent，不因沉默衰减')
        return
    require(mode in {'until_date', 'creation_count', 'series', 'decay'}, '阶段偏好 lifetime 无效')
    if mode == 'until_date':
        require(valid_date(life.get('start_date')) <= valid_date(life.get('end_date')), '结束日期早于开始日期')
    elif mode == 'creation_count':
        require(type(life.get('limit')) is int and life['limit'] > 0, '创作次数必须为正整数')
    elif mode == 'series':
        require(nonempty(life.get('series_id')), '系列 ID 不能为空')
    else:
        require(life.get('clock') in {'days', 'creations'}, '衰减计时单位无效')
        require(positive_number(life.get('half_life')), '半衰期必须为有限正数')
        if life['clock'] == 'days':
            valid_date(life.get('start_date'))

def validate_preferences(document, records):
    require(document.get('schema_version') == 1, '偏好 schema_version 不支持')
    require(type(document.get('revision')) is int and document['revision'] >= 0, 'revision 无效')
    require(isinstance(document.get('preferences'), list), 'preferences 必须为数组')
    ids = set()
    event_ids = {x['id'] for x in records}
    for pref in document['preferences']:
        validate_preference(pref, event_ids, allow_activation=True)
        require(pref['id'] not in ids, '重复偏好 ID')
        ids.add(pref['id'])

def relevant_events(pref, records):
    anchor = pref.get('activated_after_event')
    if not anchor:
        return records
    for index, event in enumerate(records):
        if event['id'] == anchor:
            return records[index + 1:]
    raise LabError('找不到偏好生效锚点')

def phase_factor(pref, records, on_date, series=None):
    if pref['status'] == 'retired':
        return 0.0
    life = pref['lifetime']
    mode = life['mode']
    if mode == 'persistent':
        return 1.0
    records = relevant_events(pref, records)
    completed = {x['task_id'] for x in records if x['kind'] == 'creation_completed'
                 and pref['id'] in x.get('preference_ids', [])}
    if mode == 'creation_count':
        return 1.0 if len(completed) < life['limit'] else 0.0
    if mode == 'until_date':
        return float(valid_date(life['start_date']) <= on_date <= valid_date(life['end_date']))
    if mode == 'series':
        ended = any(x['kind'] == 'series_completed' and x.get('series_id') == life['series_id'] for x in records)
        return float(series == life['series_id'] and not ended)
    if life['clock'] == 'creations':
        elapsed = len(completed)
    else:
        elapsed = (on_date - valid_date(life['start_date'])).days
        if elapsed < 0:
            return 0.0
    return 2 ** (-elapsed / life['half_life'])
