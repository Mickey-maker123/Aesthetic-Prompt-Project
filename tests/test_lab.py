import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from store import Store, LabError, write_json, read_json, dumps, digest
import store as storage
import assets
import profiles
import questionnaires as qmod
import runtime
import portability
from validation import validate
from fixtures import populated_questionnaire, answer_rows, profile_payload, proposal_payload, activate, png_bytes


class LabTests(unittest.TestCase):
    def setUp(self):
        work = ROOT / 'work'
        work.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=work)
        self.base = Path(self.temp.name)
        self.root = self.base / '助手 项目'
        portability.clean_into(ROOT, self.root)
        self.s = Store(self.root)

    def tearDown(self):
        self.temp.cleanup()

    def populate(self, count=12):
        return populated_questionnaire(self.s, count)

    def answer(self, doc, rows=None):
        with self.s.lock():
            return qmod.answer(self.s, doc['id'], rows or answer_rows(doc), doc['revision'])

    def cli(self, *args, root=None):
        return subprocess.run([sys.executable, str((root or self.root) / 'scripts/lab.py'), *args], cwd=self.base,
                              capture_output=True, text=True, encoding='utf-8', env=dict(os.environ, PYTHONUTF8='1'))

    def test_clean_blank_prototype(self):
        self.assertTrue(validate(self.s)['ok'])
        self.assertTrue(portability.assert_clean(self.s)['clean'])
        self.assertFalse(runtime.status(self.s)['onboarding_completed'])

    def test_twelve_questions_three_per_page(self):
        doc = self.populate()
        view = qmod.view(self.s, doc['id'])
        self.assertEqual(view['total'], 12)
        self.assertEqual(len(view['cards']), 3)
        self.assertTrue(all(c['image_path'] for c in view['cards']))

    def test_multiselect_free_text_and_partial_dislike_survive(self):
        doc = self.populate()
        self.answer(doc, answer_rows(doc, (0,), overall='dislike'))
        event = self.s.events()[-1]
        self.assertEqual(event['overall'], 'dislike')
        self.assertEqual([x['id'] for x in event['selected_options']], ['A', 'B'])
        self.assertEqual(event['free_text'], '测试自由描述')
        self.assertEqual(event['dislikes'], '横线略重')
        self.assertEqual(event['question_snapshot']['options'][2]['id'], 'C')
        self.assertNotIn('unselected_disliked', event)

    def test_overall_liked_without_reason_is_valid(self):
        doc = self.populate(1)
        rows = answer_rows(doc, (0,))
        rows['answers'][0].update(selected_options=[], free_text='整体喜欢但说不清', dislikes='')
        result = self.answer(doc, rows)
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(self.s.events()[-1]['selected_options'], [])

    def test_skip_does_not_become_dislike(self):
        doc = self.populate()
        self.answer(doc, answer_rows(doc, (0,), action='skip'))
        event = self.s.events()[-1]
        self.assertEqual(event['action'], 'skip')
        self.assertIsNone(event['overall'])
        self.assertEqual(event['selected_options'], [])

    def test_new_process_cold_start_restores_questionnaire_and_approved_profile(self):
        doc = self.populate()
        self.answer(doc)
        activate(self.s)
        result = self.cli('status')
        self.assertEqual(result.returncode, 0, result.stderr)
        state = json.loads(result.stdout)
        self.assertEqual(state['questionnaires'][0]['answered'], 3)
        self.assertEqual(state['questionnaires'][0]['next_question_ids'], ['question-04', 'question-05', 'question-06'])
        self.assertEqual(state['active_profiles'][0]['domains'], ['合成图测试'])
        view = self.cli('questionnaire-view', '--id', doc['id'])
        self.assertEqual(json.loads(view.stdout)['cards'][0]['short_label'], '04')

    def test_portable_copy_keeps_ids_and_next_page(self):
        doc = self.populate()
        self.answer(doc)
        moved = self.base / '迁移后 位置'
        shutil.copytree(self.root, moved, ignore=shutil.ignore_patterns('__pycache__'))
        result = self.cli('questionnaire-view', '--id', doc['id'], root=moved)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['cards'][0]['id'], 'question-04')
        self.assertTrue(validate(Store(moved))['ok'])

    def test_renaming_does_not_reassign_answers(self):
        doc = self.populate(1)
        self.answer(doc, answer_rows(doc, (0,)))
        sid = doc['questions'][0]['sample_id']
        original = self.s.path(self.s.sample(sid)['paths'][0])
        original.rename(original.with_name('不规则日期-新名字.png'))
        self.assertEqual(assets.scan(self.root)['new'], [])
        self.assertEqual(self.s.events()[-1]['sample_ids'], [sid])
        self.assertTrue(validate(self.s)['ok'])

    def test_replacing_image_shows_missing_old_card(self):
        doc = self.populate(1)
        sid = doc['questions'][0]['sample_id']
        self.s.path(self.s.sample(sid)['paths'][0]).write_bytes(png_bytes(5))
        scan = assets.scan(self.root)
        self.assertEqual(scan['missing'], [sid])
        self.assertIsNone(qmod.view(self.s, doc['id'])['cards'][0]['image_path'])

    def test_question_rewrite_keeps_old_selected_text(self):
        doc = self.populate(1)
        self.answer(doc, answer_rows(doc, (0,)))
        old_event = self.s.events()[-1]
        replacement = qmod.snapshot(doc['questions'][0])
        replacement['version'] = 2
        replacement['options'][0]['text'] = '新版：矩形相对背景的明暗差异'
        with self.s.lock():
            qmod.revise(self.s, doc['id'], replacement['id'], replacement, 2)
        new_doc = self.s.read(qmod.location(doc['id']))
        self.assertEqual(new_doc['questions'][0]['history'][0]['answer_event_ids'], [old_event['id']])
        self.assertEqual(old_event['selected_options'][0]['text'], '矩形与背景之间的色彩对照')
        self.assertTrue(validate(self.s)['ok'])
        with self.s.lock(), self.assertRaises(LabError):
            qmod.answer(self.s, doc['id'], answer_rows(doc, (0,)), 3)

    def test_correction_adds_event_and_keeps_original(self):
        doc = self.populate(1)
        first = answer_rows(doc, (0,), action='clarify')
        self.answer(doc, first)
        previous = self.s.events()[-1]
        current = self.s.read(qmod.location(doc['id']))
        corrected = answer_rows(current, (0,))
        corrected['answers'][0].update(supersedes_event=previous['id'], selected_options=['B'], raw_text='其实只喜欢留白')
        self.answer(current, corrected)
        self.assertEqual(self.s.events()[-1]['supersedes_event'], previous['id'])
        self.assertEqual(self.s.events()[-2], previous)

    def test_pause_resume_end_have_distinct_persistent_states(self):
        doc = self.populate()
        with self.s.lock():
            qmod.control(self.s, doc['id'], 'pause', 1, '测试用户', '暂停')
        self.assertEqual(runtime.status(self.s)['questionnaires'][0]['status'], 'paused')
        with self.s.lock(), self.assertRaises(LabError):
            qmod.answer(self.s, doc['id'], answer_rows(doc), 2)
        with self.s.lock():
            qmod.control(self.s, doc['id'], 'resume', 2, '测试用户', '继续')
            qmod.control(self.s, doc['id'], 'end', 3, '测试用户', '结束剩余题')
        state = runtime.status(self.s)['questionnaires'][0]
        self.assertEqual(state['status'], 'ended')
        self.assertEqual(state['skipped'], 12)

    def test_stale_revision_does_not_overwrite_answer(self):
        doc = self.populate()
        self.answer(doc)
        with self.s.lock(), self.assertRaises(LabError):
            qmod.answer(self.s, doc['id'], answer_rows(doc, (3,)), 1)
        self.assertEqual(runtime.status(self.s)['questionnaires'][0]['answered'], 3)

    def test_cli_concurrent_write_is_blocked(self):
        with self.s.lock():
            result = self.cli('scan')
        self.assertEqual(result.returncode, 2)
        self.assertIn('锁', result.stderr)

    def test_answer_transaction_recovers_after_partial_write(self):
        doc = self.populate()
        old_events = len(self.s.events())
        original = storage.atomic_text
        def fail(path, value):
            if Path(path) == self.s.path('knowledge/feedback.jsonl'):
                raise OSError('模拟断电')
            return original(path, value)
        with mock.patch.object(storage, 'atomic_text', side_effect=fail):
            with self.assertRaises(OSError):
                self.answer(doc)
        self.assertTrue(self.s.path('state/pending-transaction.json').exists())
        with self.s.lock(recovery=True):
            self.s.recover()
        self.assertEqual(len(self.s.events()), old_events + 3)
        self.assertEqual(runtime.status(self.s)['questionnaires'][0]['answered'], 3)
        self.assertTrue(validate(self.s)['ok'])

    def test_external_edit_during_recovery_blocks_all_writes(self):
        with mock.patch.object(self.s, 'recover', side_effect=OSError('interrupted')):
            with self.s.lock(), self.assertRaises(OSError):
                self.s.commit({'state/example.json': {'x': 1}, 'state/other.json': {'y': 2}})
        write_json(self.s.path('state/other.json'), {'outside': True})
        with self.s.lock(recovery=True), self.assertRaises(LabError):
            self.s.recover()
        self.assertFalse(self.s.path('state/example.json').exists())

    def test_different_profiles_coexist(self):
        doc = self.populate()
        self.answer(doc)
        p1, p2 = profile_payload(self.s), profile_payload(self.s, 'profile-other')
        p2['title'] = '另一个独立方向'
        proposal = proposal_payload(self.s, [p1, p2])
        path = 'state/proposals/multiple.json'
        write_json(self.s.path(path), proposal)
        with self.s.lock():
            auth = profiles.approve(self.s, path, '采用两个限定方向', '测试用户')
            profiles.apply(self.s, path, auth['id'])
        self.assertEqual(len(self.s.knowledge()['profiles']), 2)

    def test_changed_proposal_invalidates_approval(self):
        doc = self.populate()
        self.answer(doc)
        proposal = proposal_payload(self.s)
        path = 'state/proposals/change.json'
        write_json(self.s.path(path), proposal)
        with self.s.lock():
            auth = profiles.approve(self.s, path, '采用该范围', '测试用户')
            proposal['changes'][0]['profile']['domains'] = ['被扩大范围']
            write_json(self.s.path(path), proposal)
            with self.assertRaises(LabError):
                profiles.apply(self.s, path, auth['id'])
        self.assertEqual(self.s.knowledge()['revision'], 0)

    def test_partial_adoption_only_changes_approved_subset(self):
        doc = self.populate()
        self.answer(doc)
        first, second = profile_payload(self.s), profile_payload(self.s, 'profile-unapproved')
        full = proposal_payload(self.s, [first, second])
        write_json(self.s.path('state/proposals/full.json'), full)
        narrow = copy.deepcopy(full)
        narrow['id'] = 'proposal-partial'; narrow['changes'] = narrow['changes'][:1]
        path = 'state/proposals/partial.json'
        write_json(self.s.path(path), narrow)
        with self.s.lock():
            auth = profiles.approve(self.s, path, '只采用第一项的范围', '测试用户')
            profiles.apply(self.s, path, auth['id'])
        self.assertEqual([p['id'] for p in self.s.knowledge()['profiles']], ['profile-test'])

    def test_candidate_does_not_enter_enabled_profiles(self):
        doc = self.populate()
        self.answer(doc)
        candidate = profile_payload(self.s)
        candidate['status'] = 'candidate'
        with self.s.lock():
            profiles.candidate_save(self.s, candidate, 0)
        self.assertEqual(profiles.query(self.s)['profiles'], [])

    def test_render_has_images_no_fake_submission_and_escapes_text(self):
        doc = self.populate()
        changed = doc['questions'][0]
        changed['overview'] = '<script>alert(1)</script>'
        write_json(self.s.path(qmod.location(doc['id'])), doc)
        with self.s.lock():
            result = qmod.render(self.s, doc['id'])
        html = self.s.path(result['preview']).read_text(encoding='utf-8')
        self.assertEqual(html.count('<img '), 3)
        self.assertNotIn('<form', html)
        self.assertNotIn('<script>', html)
        self.assertIn('&lt;script&gt;', html)

    def test_private_backup_restores_questionnaire_authorization_and_profiles(self):
        doc = self.populate()
        self.answer(doc)
        activate(self.s)
        archive = self.base / 'private.zip'
        with self.s.lock():
            portability.backup(self.s, archive)
        destination = self.base / '恢复 助手'
        portability.restore(archive, destination)
        restored = Store(destination)
        self.assertEqual(restored.knowledge(), self.s.knowledge())
        self.assertEqual(restored.events(), self.s.events())
        self.assertEqual(runtime.status(restored)['questionnaires'][0]['answered'], 3)

    def test_clean_export_from_populated_instance_carries_no_private_runtime(self):
        doc = self.populate()
        self.answer(doc)
        activate(self.s)
        destination = self.base / 'clean-export'
        portability.export_clean(self.s, destination)
        clean = Store(destination)
        self.assertTrue(portability.assert_clean(clean)['clean'])
        self.assertEqual(clean.events(), [])
        self.assertEqual(clean.knowledge()['profiles'], [])

    def test_dirty_generic_file_blocks_clean_export(self):
        self.s.path('README.md').write_text('私人内容不得随通用文件导出', encoding='utf-8')
        with self.assertRaises(LabError):
            portability.export_clean(self.s, self.base / 'rejected')
        self.assertFalse((self.base / 'rejected').exists())

    def test_restore_rejects_path_traversal(self):
        archive = self.base / 'bad.zip'
        with zipfile.ZipFile(archive, 'w') as z:
            z.writestr('../escape.txt', 'x')
        with self.assertRaises(LabError):
            portability.restore(archive, self.base / 'rejected')

    def legacy(self):
        legacy = self.base / 'legacy'
        legacy.mkdir()
        settings = {'schema_version': 1, 'onboarding': {'completed': True}, 'interaction': {'mode': 'deep', 'max_questions_per_round': 1},
                    'iteration': {'cadence': 'balanced'}, 'storage': {'archive_accessible_chat_attachments': True, 'auto_git_commit': False, 'auto_git_push': False},
                    'platform': {'preferred': 'Krea', 'model': None, 'verified_profile': None}, 'timezone': 'Asia/Shanghai'}
        write_json(legacy / 'config/user-settings.json', settings)
        write_json(legacy / 'samples/index.json', {'schema_version': 1, 'samples': []})
        feedback = {'id': 'evt-legacy', 'at': '2026-10-17T00:00:00+00:00', 'kind': 'user_feedback', 'text': '测试：今后测试图留白', 'source': '模拟旧数据'}
        old = {'id': 'pref-legacy', 'statement': '测试图留白', 'kind': 'long_term', 'status': 'active', 'domains': ['测试图'], 'exclusions': [],
               'strength': 'medium', 'confidence': 'confirmed', 'evidence_ids': ['evt-legacy'], 'lifetime': {'mode': 'persistent'}}
        write_json(legacy / 'knowledge/preferences.json', {'schema_version': 1, 'revision': 1, 'preferences': [old]})
        (legacy / 'knowledge/feedback.jsonl').write_text(json.dumps(feedback, ensure_ascii=False) + '\n', encoding='utf-8')
        return legacy

    def test_migration_dry_run_is_read_only_and_preserves_original_rule(self):
        source = self.legacy()
        before = {p.relative_to(source).as_posix(): p.read_bytes() for p in source.rglob('*') if p.is_file()}
        preview = portability.migrate(self.s, source, dry_run=True)
        self.assertEqual(preview['writes'], 0)
        destination = self.base / 'migrated'
        portability.migrate(self.s, source, destination)
        migrated = Store(destination)
        self.assertEqual(migrated.knowledge()['profiles'], [])
        self.assertEqual(migrated.knowledge()['compatibility_rules'][0]['original'], read_json(source / 'knowledge/preferences.json')['preferences'][0])
        self.assertFalse((destination / 'knowledge/preferences.json').exists())
        self.assertEqual(before, {p.relative_to(source).as_posix(): p.read_bytes() for p in source.rglob('*') if p.is_file()})
        self.assertTrue(portability.migrate(self.s, source, destination)['already_migrated'])

    def test_unsupported_migration_creates_nothing(self):
        source = self.legacy()
        wrong = read_json(source / 'knowledge/preferences.json'); wrong['schema_version'] = 999
        write_json(source / 'knowledge/preferences.json', wrong)
        destination = self.base / 'unsupported'
        with self.assertRaises(LabError):
            portability.migrate(self.s, source, destination)
        self.assertFalse(destination.exists())

    def test_prompt_only_session_stays_in_progress(self):
        session = {'schema_version': 2, 'id': 'task-test', 'revision': 1, 'status': 'in_progress', 'request': '测试创作',
                   'composition': [], 'exceptions': [], 'prompt_versions': [{'version': 1, 'text': '测试提示词'}], 'results': [], 'feedback_event_ids': []}
        with self.s.lock():
            runtime.save_session(self.s, session, 0)
        self.assertEqual(runtime.status(self.s)['sessions'][0]['status'], 'in_progress')
        self.assertFalse(any(e['kind'] == 'creation_completed' for e in self.s.events()))
        session['status'] = 'completed'; session['revision'] = 2
        with self.s.lock(), self.assertRaises(LabError):
            runtime.save_session(self.s, session, 1)

    def test_candidate_old_version_remains_available_to_existing_session(self):
        doc = self.populate(1)
        self.answer(doc, answer_rows(doc, (0,)))
        candidate = profile_payload(self.s)
        candidate['status'] = 'candidate'
        session = {'schema_version': 2, 'id': 'task-candidate', 'revision': 1, 'status': 'in_progress', 'request': '仅本次试试候选',
                   'composition': [{'profile_id': candidate['id'], 'profile_version': 1, 'dimension_ids': ['composition_space'],
                                    'representative_ids': [candidate['representatives'][0]['sample_id']], 'overrides': [],
                                    'exploratory': True, 'user_exploration_request': '本次尝试这个候选'}],
                   'exceptions': [], 'prompt_versions': [], 'results': [], 'feedback_event_ids': []}
        with self.s.lock():
            profiles.candidate_save(self.s, candidate, 0)
            runtime.save_session(self.s, session, 0)
            candidate['version'] = 2
            candidate['summary'] = '候选后来修订的解释'
            profiles.candidate_save(self.s, candidate, 1)
        self.assertTrue(validate(self.s)['ok'])
        self.assertEqual(self.s.read('state/profile-candidates/history/profile-test-v1.json')['version'], 1)

    def test_merge_archives_sources_and_retains_lineage(self):
        doc = self.populate()
        self.answer(doc)
        first = activate(self.s)
        child = copy.deepcopy(first)
        child.update(id='profile-child', version=1, derived_from=[first['id']])
        proposal = proposal_payload(self.s, [child])
        proposal['id'] = 'proposal-branch'
        proposal['changes'].append({'op': 'archive', 'id': first['id'], 'expected_version': first['version']})
        path = 'state/proposals/branch.json'
        write_json(self.s.path(path), proposal)
        with self.s.lock():
            auth = profiles.approve(self.s, path, '将旧档案归档，采用有明确来源的新分支', '测试用户')
            profiles.apply(self.s, path, auth['id'])
        state = {p['id']: p for p in self.s.knowledge()['profiles']}
        self.assertEqual(state[first['id']]['status'], 'archived')
        self.assertEqual(state['profile-child']['derived_from'], [first['id']])
        self.assertEqual(runtime.find_profile_version(self.s, first['id'], 1)['status'], 'active')
        self.assertTrue(validate(self.s)['ok'])

    def test_actual_result_completion_and_session_history(self):
        session = {'schema_version': 2, 'id': 'task-result', 'revision': 1, 'status': 'in_progress', 'request': '合成测试结果',
                   'composition': [], 'exceptions': [], 'prompt_versions': [{'version': 1, 'text': '测试提示词'}], 'results': [], 'feedback_event_ids': []}
        with self.s.lock():
            runtime.save_session(self.s, session, 0)
        result = self.s.path('sessions/task-result/result.png')
        result.write_bytes(png_bytes(0))
        with self.s.lock():
            runtime.complete_session(self.s, session['id'], 1, result, '测试用户确认完成', '合成测试')
        self.assertEqual(self.s.read('sessions/task-result/history/revision-000001.json')['status'], 'in_progress')
        self.assertTrue(validate(self.s)['ok'])

    def test_duplicate_images_and_late_prompt_do_not_create_new_identity(self):
        doc = self.populate(1)
        sid = doc['questions'][0]['sample_id']
        original = self.s.path(self.s.sample(sid)['paths'][0])
        duplicate = self.s.path('samples/inbox/别名.png')
        duplicate.write_bytes(original.read_bytes())
        self.assertEqual(assets.scan(self.root)['new'], [])
        duplicate.with_suffix('.prompt.txt').write_text('补充的原始提示词（测试）', encoding='utf-8')
        result = assets.scan(self.root)
        self.assertEqual(result['new'], [])
        self.assertEqual(result['sidecars_changed'], [sid])

    def test_profile_does_not_borrow_another_images_feedback(self):
        doc = self.populate()
        self.answer(doc, answer_rows(doc, (0,)))
        p = profile_payload(self.s)
        p['representatives'][0]['sample_id'] = doc['questions'][1]['sample_id']
        with self.assertRaises(LabError):
            profiles.validate_profile(self.s, p)

    def test_composition_only_reference_cannot_silently_authorize_material_style(self):
        doc = self.populate(1)
        self.answer(doc, answer_rows(doc, (0,)))
        p = activate(self.s)
        session = {'schema_version': 2, 'id': 'task-scope', 'revision': 1, 'status': 'in_progress', 'request': '测试范围',
                   'composition': [{'profile_id': p['id'], 'profile_version': 1, 'dimension_ids': ['material_expression'],
                                    'representative_ids': [p['representatives'][0]['sample_id']], 'overrides': [], 'exploratory': False}],
                   'exceptions': [], 'prompt_versions': [], 'results': [], 'feedback_event_ids': []}
        with self.assertRaises(LabError):
            runtime.validate_session(self.s, session)


if __name__ == '__main__':
    unittest.main()
