#!/usr/bin/env python3
"""Aesthetic Prompt Lab v1.0.3. Local tools, Python 3.10+, no third-party dependencies."""
import argparse
from pathlib import Path
import sys
import zipfile
from store import Store, LabError, require, read_json, dumps, identifier
import assets
import questionnaires
import profiles
import runtime
import portability
import preferences
import creative
from validation import validate


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', default=str(Path(__file__).resolve().parents[1]))
    sub = p.add_subparsers(dest='command', required=True)
    for name in ('status', 'scan', 'recover', 'checkpoint'):
        sub.add_parser(name)
    check = sub.add_parser('validate')
    check.add_argument('--clean', action='store_true')
    image = sub.add_parser('import')
    image.add_argument('--image', required=True); image.add_argument('--prompt')
    for name in ('record', 'questionnaire-create', 'proposal-save', 'module-propose', 'prompt-receipt', 'example-add', 'experiment-create'):
        cmd = sub.add_parser(name); cmd.add_argument('--input', required=True)
    for name in ('candidate-save', 'session-save', 'configure'):
        cmd = sub.add_parser(name); cmd.add_argument('--input', required=True)
        cmd.add_argument('--expect-revision', type=int, required=True)
        if name == 'configure':
            text_options(cmd)
    for name in ('questionnaire-view', 'questionnaire-render'):
        cmd = sub.add_parser(name); cmd.add_argument('--id', required=True); cmd.add_argument('--all', action='store_true')
    cmd = sub.add_parser('questionnaire-answer')
    cmd.add_argument('--id', required=True); cmd.add_argument('--input', required=True)
    cmd.add_argument('--expect-revision', type=int, required=True)
    cmd = sub.add_parser('questionnaire-append')
    cmd.add_argument('--id', required=True); cmd.add_argument('--input', required=True)
    cmd.add_argument('--expect-revision', type=int, required=True)
    cmd = sub.add_parser('questionnaire-prepare')
    cmd.add_argument('--input', required=True); cmd.add_argument('--expect-revision', type=int, default=0)
    cmd = sub.add_parser('questionnaire-review')
    cmd.add_argument('--id', required=True)
    cmd.add_argument('--refresh', action='store_true')
    cmd = sub.add_parser('questionnaire-notes')
    cmd.add_argument('--id', required=True); cmd.add_argument('--decision', choices=['resolved', 'deferred'], required=True)
    text_options(cmd)
    cmd = sub.add_parser('questionnaire-revise')
    cmd.add_argument('--id', required=True); cmd.add_argument('--question', required=True)
    cmd.add_argument('--input', required=True); cmd.add_argument('--expect-revision', type=int, required=True)
    cmd = sub.add_parser('questionnaire-control')
    cmd.add_argument('--id', required=True); cmd.add_argument('--action', choices=['pause', 'resume', 'end'], required=True)
    cmd.add_argument('--expect-revision', type=int, required=True); text_options(cmd)
    cmd = sub.add_parser('profiles')
    cmd.add_argument('--query'); cmd.add_argument('--limit', type=int, default=3); cmd.add_argument('--include-archived', action='store_true')
    cmd = sub.add_parser('compatibility')
    cmd.add_argument('--date'); cmd.add_argument('--series')
    for name in ('check-proposal', 'approve', 'apply'):
        cmd = sub.add_parser(name); cmd.add_argument('proposal')
        if name == 'approve': text_options(cmd)
        if name == 'apply': cmd.add_argument('--approval-event', required=True)
    cmd = sub.add_parser('session-complete')
    cmd.add_argument('--id', required=True); cmd.add_argument('--result', required=True)
    cmd.add_argument('--expect-revision', type=int, required=True); text_options(cmd)
    for name in ('export-clean', 'backup'):
        cmd = sub.add_parser(name); cmd.add_argument('--destination', required=True)
    cmd = sub.add_parser('restore')
    cmd.add_argument('--archive', required=True); cmd.add_argument('--destination', required=True)
    cmd = sub.add_parser('migrate')
    cmd.add_argument('--source', required=True); cmd.add_argument('--destination'); cmd.add_argument('--dry-run', action='store_true')
    cmd = sub.add_parser('module-read')
    cmd.add_argument('--modules', nargs='+', required=True)
    cmd = sub.add_parser('preference-context')
    cmd.add_argument('--modules', nargs='+', required=True)
    cmd = sub.add_parser('module-apply')
    cmd.add_argument('--id', required=True); cmd.add_argument('--sha256', required=True); text_options(cmd)
    cmd = sub.add_parser('example-search')
    cmd.add_argument('--query', required=True); cmd.add_argument('--modules', nargs='*', default=[])
    cmd.add_argument('--limit', type=int, default=3)
    for name in ('experiment-publish', 'experiment-result', 'experiment-answer'):
        cmd = sub.add_parser(name); cmd.add_argument('--id', required=True)
        cmd.add_argument('--input', required=True); cmd.add_argument('--expect-revision', required=True, type=int)
    for name in ('experiment-view', 'experiment-report'):
        cmd = sub.add_parser(name); cmd.add_argument('--id', required=True)
        if name == 'experiment-view': cmd.add_argument('--reveal', action='store_true')
    return p


def text_options(p):
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument('--text'); group.add_argument('--text-file')
    p.add_argument('--source', required=True)


def run(args, store):
    name = args.command
    raw_text = None
    if hasattr(args, 'text'):
        raw_text = Path(args.text_file).read_text(encoding='utf-8-sig') if args.text_file else args.text
    payload = read_json(args.input) if hasattr(args, 'input') else None
    if name == 'status': return runtime.status(store)
    if name == 'example-add': return creative.example_add(store, payload)
    if name == 'example-search': return creative.retrieve(store, args.query, args.modules, args.limit)
    if name == 'experiment-create': return creative.create(store, payload)
    if name == 'experiment-publish': return creative.publish(store, args.id, payload, args.expect_revision)
    if name == 'experiment-result': return creative.attach(store, args.id, payload, args.expect_revision)
    if name == 'experiment-answer': return creative.answer(store, args.id, payload, args.expect_revision)
    if name == 'experiment-view': return creative.view(store, args.id, args.reveal)
    if name == 'experiment-report': return creative.report(store, args.id)
    if name == 'module-read': return preferences.read(store, args.modules)
    if name == 'preference-context': return preferences.context(store, args.modules)
    if name == 'module-propose': return preferences.propose(store, payload)
    if name == 'module-apply': return preferences.apply(store, args.id, args.sha256, raw_text, args.source)
    if name == 'prompt-receipt': return preferences.receipt(store, payload)
    if name == 'validate':
        result = validate(store)
        if args.clean: result.update(portability.assert_clean(store))
        return result
    if name == 'scan': return assets.scan(store.root)
    if name == 'import': return assets.import_image(store.root, args.image, args.prompt)
    if name == 'recover': return store.recover()
    if name == 'checkpoint': return runtime.checkpoint(store)
    if name == 'record': return runtime.record(store, payload)
    if name == 'configure': return runtime.configure(store, payload, args.expect_revision, raw_text, args.source)
    if name == 'questionnaire-create': return questionnaires.create(store, payload)
    if name == 'questionnaire-append': return questionnaires.append(store, args.id, payload, args.expect_revision)
    if name == 'questionnaire-prepare': return questionnaires.prepare_page(store, payload, args.expect_revision)
    if name == 'questionnaire-review':
        import review_queue
        return review_queue.prepare(store, args.id, args.refresh)
    if name == 'questionnaire-notes':
        import review_queue
        return review_queue.close_notes(store, args.id, args.decision, raw_text, args.source)
    if name == 'questionnaire-view': return questionnaires.view(store, args.id, args.all)
    if name == 'questionnaire-render': return questionnaires.render(store, args.id, args.all)
    if name == 'questionnaire-answer': return questionnaires.answer(store, args.id, payload, args.expect_revision)
    if name == 'questionnaire-revise': return questionnaires.revise(store, args.id, args.question, payload, args.expect_revision)
    if name == 'questionnaire-control': return questionnaires.control(store, args.id, args.action, args.expect_revision, args.source, raw_text)
    if name == 'candidate-save': return profiles.candidate_save(store, payload, args.expect_revision)
    if name == 'profiles': return profiles.query(store, args.query, args.limit, args.include_archived)
    if name == 'compatibility':
        from compatibility import phase_factor, valid_date
        today = valid_date(args.date) if args.date else assets.local_date(store.root)
        return {'date': today.isoformat(), 'rules': [{'original': p['original'],
                'factor': phase_factor(p['original'], store.events(), today, args.series)} for p in store.knowledge()['compatibility_rules']],
                'note': '只读旧授权范围，不能将旧规则自动扩展成新档案。'}
    if name == 'proposal-save':
        identifier(payload['id'])
        require(payload.get('schema_version') == 2 and isinstance(payload.get('changes'), list), '提案结构无效')
        path = f'state/proposals/{payload["id"]}.json'
        require(not store.path(path).exists(), '提案 ID 已存在；修改内容请另存新 ID，旧授权不沿用')
        store.commit({path: payload})
        return {'proposal': path, 'approved': False}
    if name == 'check-proposal':
        p = profiles.check(store, args.proposal)
        return {'valid': True, 'id': p['id']}
    if name == 'approve': return profiles.approve(store, args.proposal, raw_text, args.source)
    if name == 'apply': return profiles.apply(store, args.proposal, args.approval_event)
    if name == 'session-save': return runtime.save_session(store, payload, args.expect_revision)
    if name == 'session-complete': return runtime.complete_session(store, args.id, args.expect_revision, args.result, raw_text, args.source)
    if name == 'export-clean': return portability.export_clean(store, args.destination)
    if name == 'backup': return portability.backup(store, args.destination)
    if name == 'restore': return portability.restore(args.archive, args.destination)
    if name == 'migrate': return portability.migrate(store, args.source, args.destination, args.dry_run)
    raise LabError('未知命令')


def main(argv=None):
    args = parser().parse_args(argv)
    store = Store(args.root)
    try:
        require(store.path('AGENTS.md').is_file(), '请选择项目根目录')
        readonly = {'status', 'validate', 'questionnaire-view', 'profiles', 'check-proposal', 'compatibility', 'module-read', 'example-search', 'experiment-view', 'experiment-report', 'preference-context'}
        readonly_operation = args.command in readonly or (args.command == 'migrate' and args.dry_run)
        if readonly_operation:
            require(not store.path('state/write.lock').exists(), '项目正在写入，稍后再读取一致状态')
            require(args.command == 'status' or not store.path('state/pending-transaction.json').exists(), '有未完成事务，请先 recover')
            result = run(args, store)
        else:
            with store.lock(recovery=args.command == 'recover'):
                result = run(args, store)
                if args.command not in {'export-clean', 'backup', 'restore', 'migrate'}:
                    runtime.checkpoint(store)
        print(dumps(result), end='')
        return 0
    except (LabError, OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as exc:
        print(dumps({'error': str(exc)}), file=sys.stderr, end='')
        return 2


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8'); sys.stderr.reconfigure(encoding='utf-8')
    raise SystemExit(main())
