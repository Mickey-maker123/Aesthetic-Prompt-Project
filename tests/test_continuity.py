"""Whole-batch continuity, completion review, consent and restart regression tests."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import urllib.request
import urllib.error
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from store import Store, LabError
import portability
import questionnaires as qmod
import review_queue
import runtime
import preferences
from interactive import make_server, submit_questionnaire
from fixtures import populated_questionnaire, answer_rows
from validation import validate


class ContinuityTests(unittest.TestCase):
    def setUp(self):
        (ROOT / 'work').mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / 'work')
        self.root = Path(self.temp.name) / 'instance'
        portability.clean_into(ROOT, self.root)
        self.s = Store(self.root)
        self.all = populated_questionnaire(self.s, 12)
        with self.s.lock():
            qmod.create(self.s, {'id': 'batch-stream', 'batch_id': 'batch-stream',
                                'sample_ids': [q['sample_id'] for q in self.all['questions']],
                                'questions': self.all['questions'][:3]})

    def tearDown(self):
        self.temp.cleanup()

    def doc(self):
        return self.s.read(qmod.location('batch-stream'))

    def complete(self):
        with self.s.lock():
            qmod.append(self.s, 'batch-stream', {'questions': self.all['questions'][3:]}, self.doc()['revision'])
            qmod.answer(self.s, 'batch-stream', answer_rows(self.doc(), tuple(range(12))), self.doc()['revision'])

    def test_completion_prefix_survives_restart_and_is_idempotent(self):
        self.complete()
        result = review_queue.view(Store(self.root), 'batch-stream')
        self.assertTrue(result['prefixed'])
        snapshots = list(self.s.path('state/questionnaire-reviews').glob('*-prefixed.json'))
        self.assertEqual(len(snapshots), 1)
        before = snapshots[0].read_bytes()
        with self.s.lock():
            review_queue.prepare(self.s, 'batch-stream')
        self.assertEqual(snapshots[0].read_bytes(), before)
        asset = self.s.read(snapshots[0])
        self.assertEqual(asset['authority'], 'candidate_only')
        self.assertEqual(len(asset['evidence']), 12)

    def test_first_three_do_not_finish_twelve_and_next_nine_survive_restart(self):
        with self.s.lock():
            qmod.answer(self.s, 'batch-stream', answer_rows(self.doc()), 1)
        waiting = qmod.view(Store(self.root), 'batch-stream')
        self.assertEqual(waiting['total'], 12)
        self.assertEqual(waiting['status'], 'in_progress')
        self.assertEqual(len(waiting['unprepared_sample_ids']), 9)
        self.assertEqual(waiting['cards'], [])
        with self.s.lock():
            qmod.append(self.s, 'batch-stream', {'questions': self.all['questions'][3:]}, 2)
        next_page = qmod.view(Store(self.root), 'batch-stream')
        self.assertEqual([c['short_label'] for c in next_page['cards']], ['04', '05', '06'])
        with self.s.lock():
            with self.assertRaises(LabError):
                qmod.append(self.s, 'batch-stream', {'questions': self.all['questions'][3:]}, 2)
            with self.assertRaises(LabError):
                qmod.append(self.s, 'batch-stream', {'questions': self.all['questions'][3:]}, 3)
        validate(self.s)

    def test_pause_during_preparation_does_not_resume(self):
        with self.s.lock():
            qmod.control(self.s, 'batch-stream', 'pause', 1, 'test', 'pause')
            qmod.append(self.s, 'batch-stream', {'questions': self.all['questions'][3:]}, 2)
        self.assertEqual(self.doc()['status'], 'paused')
        with self.s.lock():
            with self.assertRaises(LabError):
                qmod.answer(self.s, 'batch-stream', answer_rows(self.doc()), 3)

    def test_completion_prepares_review_and_explicit_selection_applies_only_one(self):
        before = preferences.read(self.s, ['color_relationships', 'composition_space'])
        self.complete()
        review = review_queue.view(Store(self.root), 'batch-stream')
        self.assertEqual(review['state'], 'ready')
        self.assertEqual(review['pending'], 2)
        self.assertEqual(review['applied'], 0)
        self.assertEqual(preferences.read(self.s, ['color_relationships', 'composition_space']), before)
        with self.s.lock():
            review_queue.prepare(self.s, 'batch-stream')
        self.assertEqual(len(review_queue.view(self.s, 'batch-stream')['proposals']), 2)
        p = review['proposals'][0]
        with self.s.lock():
            with self.assertRaises(LabError):
                review_queue.decide(self.s, 'batch-stream', p['id'], '0' * 64, 'apply')
            review_queue.decide(self.s, 'batch-stream', p['id'], p['sha256'], 'apply')
        review = review_queue.view(Store(self.root), 'batch-stream')
        self.assertEqual(review['applied'], 1)
        self.assertEqual(review['pending'], 1)
        other = next(p for p in review['proposals'] if p['status'] == 'pending')
        with self.s.lock():
            review_queue.decide(self.s, 'batch-stream', other['id'], other['sha256'], 'deferred')
        self.assertEqual(review_queue.view(self.s, 'batch-stream')['pending'], 0)
        self.assertTrue(runtime.status(self.s)['questionnaire_followups'])
        validate(self.s)

    def test_skip_or_experiment_never_becomes_long_term_rule(self):
        with self.s.lock():
            qmod.append(self.s, 'batch-stream', {'questions': self.all['questions'][3:]}, 1)
            qmod.answer(self.s, 'batch-stream', answer_rows(self.doc(), tuple(range(12)), overall='experiment'), 2)
        self.assertEqual(review_queue.view(self.s, 'batch-stream')['proposals'], [])

    def test_stale_review_can_be_refreshed_without_reusing_old_approval(self):
        self.complete()
        old = review_queue.view(self.s, 'batch-stream')['proposals'][0]
        module = preferences.read(self.s, [old['module']])[0]
        spec = dict(id='independent-change', module=old['module'], base_sha256=module['sha256'],
                    content=module['content'] + '\n合成测试的新规则。\n', reason='test', evidence_ids=old['evidence_ids'])
        with self.s.lock():
            made = preferences.propose(self.s, spec)
            preferences.apply(self.s, spec['id'], made['proposal_sha256'], '测试授权', 'test')
            review_queue.prepare(self.s, 'batch-stream', refresh=True)
        items = review_queue.view(self.s, 'batch-stream')['proposals']
        self.assertEqual(next(p for p in items if p['id'] == old['id'])['status'], 'superseded')
        replacement = next(p for p in items if p['module'] == old['module'] and p['status'] == 'pending')
        self.assertIn('合成测试的新规则', replacement['content'])
        with self.s.lock():
            with self.assertRaises(LabError):
                review_queue.decide(self.s, 'batch-stream', old['id'], old['sha256'], 'apply')

    def test_interrupted_synthesis_retains_answers_and_recovery_work_item(self):
        with patch('review_queue.preferences.propose', side_effect=OSError('模拟整理中断')):
            with self.assertRaises(OSError):
                self.complete()
        self.assertEqual(self.doc()['status'], 'completed')
        self.assertEqual(review_queue.view(Store(self.root), 'batch-stream')['state'], 'needs_synthesis')
        with self.s.lock():
            review_queue.prepare(self.s, 'batch-stream')
            runtime.checkpoint(self.s)
        self.assertEqual(review_queue.view(Store(self.root), 'batch-stream')['state'], 'ready')
        self.assertIn('questionnaire_followups', self.s.path('state/session-summary.md').read_text(encoding='utf-8'))

    def test_note_followup_can_be_deferred_without_altering_evidence(self):
        self.complete()
        before = self.s.events()
        with self.s.lock():
            review_queue.close_notes(self.s, 'batch-stream', 'deferred', '用户说稍后整理补充', 'test')
        self.assertEqual(review_queue.view(Store(self.root), 'batch-stream')['notes_state'], 'deferred')
        self.assertEqual(self.s.events()[:len(before)], before)

    def test_total_submit_saves_drafts_but_does_not_finish_unprepared_batch(self):
        with self.s.lock():
            result = submit_questionnaire(self.s, 'batch-stream', {'revision': 1, 'answers': answer_rows(self.doc())['answers']})
        self.assertFalse(result['completed'])
        self.assertEqual(result['unprepared'], 9)
        self.assertEqual(result['pending'], 0)
        self.assertNotIn('可关闭', result['message'])
        with self.s.lock():
            qmod.append(self.s, 'batch-stream', {'questions': self.all['questions'][3:]}, 2)
            result = submit_questionnaire(self.s, 'batch-stream', {'revision': 3, 'answers': answer_rows(self.doc(), tuple(range(3, 12)))['answers']})
        self.assertTrue(result['completed'])
        self.assertIn('您已经完成问卷，可关闭侧边聊天', result['message'])
        self.assertTrue(review_queue.view(self.s, 'batch-stream')['prefixed'])
        before = len(self.s.events())
        with self.s.lock():
            again = submit_questionnaire(self.s, 'batch-stream', {'revision': self.doc()['revision'], 'answers': []})
        self.assertTrue(again['completed'])
        self.assertEqual(len(self.s.events()), before)

    def test_http_state_updates_without_new_link_and_review_requires_origin(self):
        server, url = make_server(self.s, 'batch-stream')
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base, query = url.split('/?')
        def request(route, data=None, origin=True):
            req = urllib.request.Request(base + route + '?' + query,
                    data=json.dumps(data).encode() if data is not None else None,
                    headers={'Content-Type': 'application/json', **({'Origin': base} if origin else {})})
            with urllib.request.urlopen(req) as r:
                return json.load(r)
        try:
            with patch.object(self.s, 'current_image', side_effect=AssertionError('空闲轮询不应读取图片')):
                initial_signature = request('/api/revision')['signature']
                self.assertEqual(initial_signature, request('/api/revision')['signature'])
            request('/api/answer', {'revision': 1, 'answers': answer_rows(self.doc())['answers']})
            self.assertNotEqual(initial_signature, request('/api/revision')['signature'])
            self.assertEqual(request('/api/state')['questionnaire']['cards'], [])
            with self.s.lock():
                qmod.append(self.s, 'batch-stream', {'questions': self.all['questions'][3:]}, 2)
            self.assertEqual(request('/api/state')['questionnaire']['cards'][0]['short_label'], '04')
            payload = answer_rows(self.doc(), tuple(range(3, 12)))
            request('/api/answer', {'revision': 3, 'answers': payload['answers']})
            state = request('/api/state')
            self.assertEqual(state['review']['state'], 'ready')
            p = state['review']['proposals'][0]
            decision = {'id': p['id'], 'sha256': p['sha256'], 'decision': 'apply'}
            with self.assertRaises(urllib.error.HTTPError):
                request('/api/review', decision, False)
            request('/api/review', decision)
            self.assertEqual(request('/api/state')['review']['applied'], 1)
        finally:
            server.shutdown(); server.server_close(); thread.join()


if __name__ == '__main__':
    unittest.main()
