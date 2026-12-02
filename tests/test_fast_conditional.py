"""Page transactions and conditional, non-exclusive aesthetic knowledge."""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from store import Store, LabError, digest, dumps
from fixtures import populated_questionnaire, answer_rows
import portability
import preferences
import questionnaires
import review_queue
from validation import validate


class FastConditionalTests(unittest.TestCase):
    def setUp(self):
        (ROOT / 'work').mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT / 'work')
        self.root = Path(self.tmp.name) / 'instance'
        portability.clean_into(ROOT, self.root)
        self.s = Store(self.root)
        self.doc = populated_questionnaire(self.s, 8)

    def tearDown(self): self.tmp.cleanup()

    def spec(self):
        rows = copy.deepcopy(self.doc['questions'][:3])
        for q in rows:
            q['observation'] = '已实际查看的合成图'
            q.pop('observation_event_id')
        return dict(id='fast-batch', batch_id='fast-batch', source='合成测试实际查看',
                    sample_ids=[q['sample_id'] for q in self.doc['questions']], questions=rows)

    def test_three_observations_and_questions_use_one_transaction(self):
        with self.s.lock(), patch.object(self.s, 'commit', wraps=self.s.commit) as commit:
            result = questionnaires.prepare_page(self.s, self.spec())
        self.assertEqual(commit.call_count, 1)
        self.assertEqual(result['total'], 8)
        self.assertEqual(result['prepared'], 3)
        self.assertEqual(questionnaires.view(self.s, 'fast-batch')['status'], 'in_progress')
        validate(self.s)

    def test_bad_last_question_does_not_save_partial_observations(self):
        spec = self.spec()
        spec['questions'][-1]['options'][0]['dimension_id'] = 'invalid'
        before = self.s.events()
        with self.s.lock(), self.assertRaises(LabError):
            questionnaires.prepare_page(self.s, spec)
        self.assertEqual(before, self.s.events())
        self.assertFalse(self.s.path(questionnaires.location('fast-batch')).exists())

    def test_raw_selections_are_evidence_not_per_image_long_term_rules(self):
        spec = self.spec()
        for q in spec['questions']:
            for o in q['options']:
                o.pop('rule_hint', None)
        spec['sample_ids'] = [q['sample_id'] for q in spec['questions']]
        with self.s.lock():
            questionnaires.prepare_page(self.s, spec)
            doc = self.s.read(questionnaires.location('fast-batch'))
            questionnaires.answer(self.s, doc['id'], answer_rows(doc), doc['revision'])
        review = review_queue.view(self.s, doc['id'])
        self.assertEqual(review['proposals'], [])
        self.assertEqual(review['state'], 'needs_synthesis')
        self.assertTrue(review['co_selections'])
        self.assertEqual(review['co_selections'][0]['status'], 'candidate')
        self.assertTrue(review['unresolved_evidence_ids'])

    def test_light_and_dark_preferences_coexist_with_conditional_links(self):
        with self.s.lock():
            questionnaires.answer(self.s, self.doc['id'], answer_rows(self.doc), self.doc['revision'])
        eid = next(e['id'] for e in self.s.events() if e['kind'] == 'questionnaire_answer')
        rules = [dict(id='bright-airy', principle='清亮通透的光色关系', conditions=['清新自然或轻盈氛围任务'],
                      visual_actions=['浅色环境中保持脸部层次、减少浑浊色层'],
                      not_implied=['不代表排斥暗环境'], evidence_ids=[eid], combinations=[]),
                 dict(id='dark-focus', principle='暗环境中的明亮主体', conditions=['神秘舞台或发光装置主题'],
                      visual_actions=['压低背景明度，局部光源分离人物轮廓'],
                      not_implied=['不代表所有画面都要暗底'], evidence_ids=[eid],
                      combinations=[dict(target_id='bright-airy', relation='conditional', status='candidate',
                                         conditions=['需要暗底与通透局部材质同时出现'], evidence_ids=[eid])])]
        current = preferences.read(self.s, ['lighting'])[0]
        spec = dict(id='conditional-test', module='lighting', base_sha256=current['sha256'],
                    reason='条件化偏好测试', evidence_ids=[eid], rules=rules,
                    content=current['content'] + '\n' + preferences.render_rules(rules))
        with self.s.lock():
            result = preferences.propose(self.s, spec)
            self.assertEqual(preferences.context(self.s, ['lighting'])['rules'], [])
            preferences.apply(self.s, spec['id'], result['proposal_sha256'], '同意测试范围', '测试')
        context = preferences.context(self.s, ['lighting'])
        self.assertEqual(len(context['rules']), 2)
        self.assertEqual(context['rules'][1]['combinations'][0]['status'], 'candidate')
        self.assertIn('不代表排斥暗环境', context['rules'][0]['not_implied'])
        validate(self.s)

    def test_missing_conditions_and_unbound_link_evidence_rejected(self):
        r = dict(id='bad', principle='喜欢清亮', conditions=[], visual_actions=['增加亮度'],
                 not_implied=['不推导厌恶暗色'], evidence_ids=['e-test'])
        with self.assertRaises(LabError): preferences.validate_rule(r)


if __name__ == '__main__': unittest.main()
