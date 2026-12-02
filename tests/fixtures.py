"""Synthetic, non-private fixtures; PNGs built with the standard library."""
import copy
from pathlib import Path
import struct
import zlib
from store import Store, read_json, write_json
import assets
import runtime
import questionnaires
import profiles


def png_bytes(number, width=160, height=120):
    def chunk(name, data):
        return struct.pack('>I', len(data)) + name + data + struct.pack('>I', zlib.crc32(name + data) & 0xffffffff)
    colors = [(235, 225, 204), (32, 42, 62), (211, 223, 231)]
    accent = [(190, 64, 51), (42, 106, 151), (221, 175, 54), (75, 128, 105)]
    background = colors[number % 3]
    fill = accent[number % 4]
    rows = []
    for y in range(height):
        row = bytearray([0])
        for x in range(width):
            square = 15 + (number % 4) * 30 <= x < 45 + (number % 4) * 30 and 25 <= y < 80
            line = 90 <= y < 94 and 12 <= x < 148
            row.extend(fill if square else ((115, 115, 115) if line else background))
        rows.append(bytes(row))
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(b''.join(rows))) + chunk(b'IEND', b'')


def populated_questionnaire(store, count=12):
    for i in range(count):
        path = store.path(f'samples/inbox/2026-10-{16 + i % 2:02d}/{i + 1:02d}.png')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(png_bytes(i))
    scanned = assets.scan(store.root)
    questions = []
    with store.lock():
        for i, sid in enumerate(scanned['new']):
            observed = runtime.record(store, {'kind': 'observation', 'text': '合成测试图：纯色背景上有矩形和底部横线',
                                               'source': '程序生成的测试夹具，非真实用户样本', 'sample_ids': [sid],
                                               'viewed_sha256': store.sample(sid)['sha256']})
            questions.append({'id': f'question-{i+1:02d}', 'version': 1, 'sample_id': sid,
                              'sample_sha256': store.sample(sid)['sha256'], 'short_label': f'{i+1:02d}',
                              'overview': '纯色背景、一个竖矩形与底部短横线（合成测试图）',
                              'observation_event_id': observed['id'],
                              'options': [
                                  {'id': 'A', 'text': '矩形与背景之间的色彩对照', 'type': 'observation', 'dimension_id': 'color_relationships'},
                                  {'id': 'B', 'text': '矩形旁保留的空白区域', 'type': 'observation', 'dimension_id': 'composition_space'},
                                  {'id': 'C', 'text': '底部横线与竖矩形的方向对照', 'type': 'observation', 'dimension_id': 'composition_space'},
                                  {'id': 'D', 'text': '没有纹理的平涂表面', 'type': 'observation', 'dimension_id': 'material_expression'}]})
        # Synthetic abstract rules for exercising condition-aware synthesis.
        for q in questions:
            for o in q['options']:
                o['rule_hint'] = {'id': 'test-rule-' + o['dimension_id'] + '-' + o['id'],
                                  'principle': '合成测试视觉原则 ' + o['id'],
                                  'conditions': ['合成测试的角色图构图任务'],
                                  'visual_actions': ['按测试中的主次色块或疏密关系安排'],
                                  'not_implied': ['不排斥其他画风或明暗环境'], 'combinations': []}
        questionnaires.create(store, {'id': 'questionnaire-test', 'batch_id': 'batch-test', 'questions': questions})
    return store.read('state/questionnaires/questionnaire-test.json')


def answer_rows(doc, numbers=(0, 1, 2), overall='like', action='answer'):
    return {'source': '合成测试用户回答，非真实用户偏好', 'answers': [
        {'question_id': doc['questions'][i]['id'], 'question_version': doc['questions'][i]['version'],
         'selected_options': ['A', 'B'] if action != 'skip' else [],
         'overall': overall if action != 'skip' else None,
         'raw_text': '测试原话：选 A 和 B，但想改横线' if action != 'skip' else '测试原话：跳过',
         'free_text': '测试自由描述', 'dislikes': '横线略重' if action != 'skip' else '', 'action': action}
        for i in numbers]}


def profile_payload(store, pid='profile-test'):
    answer = next(e for e in store.events() if e['kind'] == 'questionnaire_answer' and e['action'] != 'skip')
    eid = answer['id']; sid = answer['sample_ids'][0]
    return {'id': pid, 'version': 1, 'status': 'active', 'title': '色块与留白（测试）',
            'summary': '测试档案：保留矩形旁的空白与局部色彩对照', 'domains': ['合成图测试'], 'exclusions': ['未授权场景'],
            'representatives': [{'sample_id': sid, 'uses': ['composition_space', 'color_relationships'], 'evidence_ids': [eid]}],
            'dimensions': [{'dimension_id': 'composition_space', 'attractions': [{'text': '矩形旁的留白', 'evidence_ids': [eid]}],
                            'dislikes': [], 'unknowns': ['是否适用于实际插画未知']}],
            'relationships': [], 'allowed_variations': ['测试中可换颜色'], 'unknowns': [], 'derived_from': [],
            'evidence_ids': [eid], 'conditions': {'mode': 'persistent'}}


def proposal_payload(store, ps=None):
    ps = ps or [profile_payload(store)]
    return {'schema_version': 2, 'id': 'proposal-test', 'base_revision': store.knowledge()['revision'],
            'reason': '测试具体授权范围', 'evidence_ids': list({x for p in ps for x in p['evidence_ids']}),
            'questions': [], 'changes': [{'op': 'add', 'profile': p} for p in ps], 'validation_plan': '仅功能测试，未验证真实审美'}


def activate(store):
    proposal = proposal_payload(store)
    path = 'state/proposals/proposal-test.json'
    write_json(store.path(path), proposal)
    with store.lock():
        authorization = profiles.approve(store, path, '测试用户明确同意测试档案的限定用途', '测试夹具')
        profiles.apply(store, path, authorization['id'])
    return store.knowledge()['profiles'][0]
