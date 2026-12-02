"""Synthetic end-to-end checks for reference retrieval and feedback trials."""
import copy
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from store import Store, LabError, write_json, digest
import creative
import preferences
import questionnaires
import runtime
import portability
from validation import validate
from fixtures import populated_questionnaire, answer_rows


class CreativeTests(unittest.TestCase):
    def setUp(self):
        (ROOT / 'work').mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / 'work')
        self.base = Path(self.temp.name)
        self.root = self.base / '用户 项目'
        portability.clean_into(ROOT, self.root)
        self.store = Store(self.root)
        doc = populated_questionnaire(self.store, 3)
        with self.store.lock(): questionnaires.answer(self.store, doc['id'], answer_rows(doc), doc['revision'])
        self.event = next(e for e in self.store.events() if e['kind'] == 'questionnaire_answer')
        self.sid = self.event['sample_ids'][0]
        self.example = {'id': 'ex-one', 'brief': '矩形海报', 'domain': '海报', 'sample_id': self.sid,
            'prompt': 'rectangle with empty space on right', 'success_statement': '合成测试用户：喜欢这次结果',
            'evidence_ids': [self.event['id']], 'tags': ['矩形', '留白'],
            'transferable': [{'module': 'composition_space', 'text': '主体右侧留白'}], 'do_not_copy': ['矩形主体']}
        with self.store.lock(): creative.example_add(self.store, self.example)
        self.store.path('preferences/composition_space.md').write_text('# 构图\n\n测试规则：主体右侧留白，仅适用海报。\n', encoding='utf-8')

    def tearDown(self): self.temp.cleanup()

    def comparison(self, eid='compare-test'):
        spec = {'id': eid, 'kind': 'comparison', 'brief': '新的矩形海报', 'target_domain': '海报', 'modules': ['composition_space'], 'constraints': [], 'example_ids': ['ex-one']}
        with self.store.lock(): return creative.create(self.store, spec)

    def publish(self, eid='compare-test', transfer=False):
        if transfer:
            variants = [{'mode': 'baseline', 'prompt': 'centered landscape'}, {'mode': 'transfer', 'prompt': 'landscape, empty space on right',
                'hypothesis_uses': [{'statement': '主体右侧留白', 'visual_decision': '左侧风景，右侧留白', 'prompt_fragment': 'empty space on right'}]}]
        else:
            module = {'module': 'composition_space', 'rule_quote': '主体右侧留白', 'visual_decision': '主体放左边', 'prompt_fragment': 'empty space on right'}
            example = {'example_id': 'ex-one', 'transfer_quote': '主体右侧留白', 'visual_decision': '迁移留白关系，换主体', 'prompt_fragment': 'empty space on right'}
            variants = [
                {'mode': 'modules', 'prompt': 'poster, empty space on right', 'module_uses': [module]},
                {'mode': 'examples', 'prompt': 'new subject, empty space on right', 'example_uses': [example]},
                {'mode': 'hybrid', 'prompt': 'new scene, empty space on right', 'module_uses': [module], 'example_uses': [example]}]
        with self.store.lock(): return creative.publish(self.store, eid, {'variants': variants, 'isolation_note': '合成测试按分支资料分别编写，不声明严格上下文隔离'}, 1)

    def answer(self, eid, choice='left', target='prompt', pair_index=0):
        data = creative.view(self.store, eid)
        pair = data['pairs'][pair_index]
        spec = {'pair_id': pair['id'], 'target': target, 'choice': choice, 'fingerprint': pair['fingerprints'][target],
                'raw_text': '合成用户原话：'+choice, 'source': '合成测试', 'methods_revealed': False,
                'supersedes_event': pair['latest_event_ids'][target]}
        with self.store.lock(): creative.answer(self.store, eid, spec, data['revision'])
        return spec, data['revision']

    def test_reference_retrieval_and_corrected_feedback(self):
        rows = creative.retrieve(self.store, '新海报构图', ['composition_space'])
        self.assertEqual(rows[0]['example']['id'], 'ex-one')
        self.assertEqual(rows[0]['matched_modules'], ['composition_space'])
        with self.store.lock(): runtime.record(self.store, {'kind': 'correction', 'supersedes_event': self.event['id'], 'text': '测试：这次其实不满意', 'source': '合成用户', 'sample_ids': [self.sid]})
        self.assertEqual(creative.retrieve(self.store, '海报', ['composition_space']), [])

    def test_success_example_rejects_other_image_evidence_and_no_prompt(self):
        bad = copy.deepcopy(self.example); bad['id'] = 'ex-bad'
        bad['sample_id'] = next(s['id'] for s in self.store.read('samples/index.json')['samples'] if s['id'] != self.sid)
        with self.store.lock():
            with self.assertRaises(LabError): creative.example_add(self.store, bad)
            bad['sample_id'] = self.sid; bad['prompt'] = ''
            with self.assertRaises(LabError): creative.example_add(self.store, bad)

    def test_dialogue_feedback_transfers_to_new_subject(self):
        task = {'id': 'synthetic-poster', 'schema_version': 2, 'revision': 1,
                'request': 'rectangle poster', 'status': 'in_progress', 'exceptions': [],
                'composition': [], 'results': [], 'feedback_event_ids': [],
                'prompt_versions': [{'version': 1, 'text': 'poster with bright background'}]}
        with self.store.lock():
            runtime.save_session(self.store, task, 0)
            previous = None
            for action, version, words in [('selected', 1, 'keep this one'),
                                          ('change_requested', 1, 'dim the background'),
                                          ('accepted', 2, 'yes, this revision'),
                                          ('retain', 2, 'keep the quiet background in the landscape trial')]:
                if action == 'accepted':
                    task = self.store.read('sessions/synthetic-poster/session.json')
                    old = task['revision']
                    task['revision'] += 1
                    task['prompt_versions'].append({'version': 2, 'text': 'poster with quiet background'})
                    runtime.save_session(self.store, task, old)
                payload = {'kind': 'user_feedback', 'creative_action': action, 'task_id': task['id'],
                           'prompt_version': version, 'text': words, 'source': 'synthetic dialogue'}
                if previous:
                    payload['follows_event'] = previous
                event = runtime.record(self.store, payload)
                self.assertIsNone(event['reason'])
                previous = event['id']
            session = self.store.read('sessions/synthetic-poster/session.json')
            self.assertEqual(len(session['feedback_event_ids']), 4)
            trial = creative.create(self.store, {'id': 'landscape-test', 'kind': 'transfer',
                'brief': 'quiet landscape', 'target_domain': 'landscape', 'constraints': [],
                'hypotheses': [{'module': 'composition_space', 'statement': 'quiet background',
                                'source_domain': 'poster', 'evidence_ids': [previous]}]})
            self.assertNotIn('hypotheses', trial['branches']['baseline'])
            self.assertEqual(trial['branches']['transfer']['hypotheses'][0]['evidence_ids'], [previous])
            self.assertFalse(self.store.json_files('state/module-history'))
            with self.assertRaises(LabError):
                runtime.record(self.store, dict(payload, prompt_version=99))

    def test_branch_contexts_and_anonymous_stable_labels(self):
        prepared = self.comparison()
        branches = prepared['branches']
        self.assertNotIn('examples', branches['modules'])
        self.assertNotIn('modules', branches['examples'])
        self.assertIn('modules', branches['hybrid']); self.assertIn('examples', branches['hybrid'])
        first = self.publish()
        self.assertEqual(len(first['pairs']), 3)
        self.assertTrue(all(v['mode'] is None for p in first['pairs'] for v in p['variants']))
        self.assertEqual(first, creative.view(Store(self.root), 'compare-test'))

    def test_publish_blocks_cross_branch_provenance_and_missing_fragments(self):
        self.comparison()
        doc = self.store.read(creative.location('compare-test'))
        with self.assertRaises(LabError): creative.check_variant(doc, {'mode': 'examples', 'prompt': 'test', 'module_uses': [{'module': 'composition_space', 'rule_quote': '主体右侧留白'}]})
        with self.assertRaises(LabError): creative.check_variant(doc, {'mode': 'modules', 'prompt': 'centered', 'module_uses': [{'module': 'composition_space', 'rule_quote': '主体右侧留白', 'visual_decision': '测试', 'prompt_fragment': 'on right'}]})

    def test_neither_then_correction_preserves_history_and_blocks_stale_revision(self):
        self.comparison(); self.publish()
        old, revision = self.answer('compare-test', 'neither')
        self.answer('compare-test', 'tie')
        report = creative.report(self.store, 'compare-test')
        self.assertEqual(report['other_choices']['prompt']['tie'], 1)
        self.assertEqual(report['other_choices']['prompt']['neither'], 0)
        self.assertEqual(len(self.store.read(creative.location('compare-test'))['answers']), 2)
        with self.store.lock():
            with self.assertRaises(LabError): creative.answer(self.store, 'compare-test', old, revision)
        validate(self.store)

    def test_actual_images_required_and_new_result_invalidates_old_image_vote_only(self):
        self.comparison(); self.publish()
        with self.assertRaises(LabError): self.answer('compare-test', target='image')
        self.answer('compare-test', target='prompt')
        doc = self.store.read(creative.location('compare-test'))
        pair = doc['pairs'][0]
        samples = self.store.read('samples/index.json')['samples']
        for i, vid in enumerate(pair['variants']):
            with self.store.lock(): creative.attach(self.store, doc['id'], {'variant_id': vid, 'sample_id': samples[i]['id'], 'generation_settings': '合成测试，非真实出图'}, self.store.read(creative.location(doc['id']))['revision'])
        self.answer('compare-test', target='image')
        before = creative.report(self.store, doc['id'])
        self.assertEqual(sum(before['wins']['image'].values()), 1)
        with self.store.lock(): creative.attach(self.store, doc['id'], {'variant_id': pair['variants'][0], 'sample_id': samples[2]['id'], 'generation_settings': '合成新版本'}, self.store.read(creative.location(doc['id']))['revision'])
        after = creative.report(self.store, doc['id'])
        self.assertEqual(sum(after['wins']['image'].values()), 0)
        self.assertEqual(sum(after['wins']['prompt'].values()), 1)
        self.answer('compare-test', target='image')
        validate(self.store)

    def test_transfer_remains_candidate_and_feedback_can_support_explicit_proposal(self):
        spec = {'id': 'transfer-test', 'kind': 'transfer', 'brief': '风景创作', 'target_domain': '风景', 'hypotheses': [{'module': 'composition_space', 'statement': '主体右侧留白', 'source_domain': '海报', 'evidence_ids': [self.event['id']]}]}
        module_path = self.store.path('preferences/composition_space.md'); before = module_path.read_bytes()
        with self.store.lock(): creative.create(self.store, spec)
        self.publish('transfer-test', True); self.answer('transfer-test')
        report = creative.report(self.store, 'transfer-test')
        self.assertFalse(report['long_term_rule_changed']); self.assertEqual(module_path.read_bytes(), before)
        with self.store.lock():
            proposal = preferences.propose(self.store, {'id': 'explicit-transfer', 'module': 'composition_space', 'base_sha256': digest(before), 'reason': '测试用户希望扩大范围，待审批', 'evidence_ids': report['evidence_ids'], 'content': '# 构图\n新范围待确认\n'})
        self.assertFalse(proposal['applied']); self.assertEqual(module_path.read_bytes(), before)
        spec['id'] = 'bad-domain'; spec['target_domain'] = '海报'
        with self.store.lock():
            with self.assertRaises(LabError): creative.create(self.store, spec)
        validate(self.store)

    def test_private_backup_clean_export_and_v102_module_migration(self):
        self.comparison(); self.publish(); self.answer('compare-test')
        archive = self.base / 'private.zip'
        portability.backup(self.store, archive)
        dest = self.base / 'restored'; portability.restore(archive, dest)
        self.assertEqual(creative.report(Store(dest), 'compare-test'), creative.report(self.store, 'compare-test'))
        clean = self.base / 'clean'; portability.export_clean(self.store, clean)
        portability.assert_clean(Store(clean))
        self.assertEqual(Store(clean).json_files('state/examples'), [])
        self.assertEqual(Store(clean).json_files('state/experiments'), [])
        info = self.store.read('project.json'); info['version'] = '1.0.2'; write_json(self.store.path('project.json'), info)
        before = self.store.path('preferences/composition_space.md').read_bytes()
        portability.migrate(Store(clean), self.root, self.base / 'migrated')
        migrated = Store(self.base / 'migrated')
        self.assertEqual(migrated.path('preferences/composition_space.md').read_bytes(), before)
        self.assertEqual(creative.report(migrated, 'compare-test'), creative.report(self.store, 'compare-test'))
        validate(migrated)


if __name__ == '__main__': unittest.main()
