"""Exercise the installed checker in disposable Git repos; reviews here are fixtures."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CHECKER = Path(__file__).resolve().parents[1] / 'tools/flow-docs/flow_checker.py'


class FlowCheckerFixture(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='uav-flow-check-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.git('init', '-q')
        self.write('src/jobs.py', 'def run():\n    return 1\n\ndef other():\n    return 2\n')
        self.write('src/shared.py', 'def helper():\n    return 3\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'Source baseline')
        self.adoption_base = self.git('rev-parse', 'HEAD').stdout.strip()
        features = []
        for identity, path, symbol, dependencies in [
            ('job.run', 'src/jobs.py', 'run', ['shared']),
            ('job.other', 'src/jobs.py', 'other', []),
            ('shared', 'src/shared.py', 'helper', []),
        ]:
            flow = f'docs/flows/{identity}.mmd'
            self.write(flow, 'flowchart TD\nA["Run"]\nB["Return"]\nA --> B\n')
            features.append({'id': identity, 'flow': flow, 'depends_on': dependencies,
                             'mappings': [{'node': node, 'path': path, 'symbol': symbol}
                                          for node in ['A', 'B']]})
        self.manifest = {'version': 1, 'scope': {'include': ['src/*'], 'exclude': {}},
                         'sources': [{'path': path, 'kind': 'python'}
                                     for path in ['src/jobs.py', 'src/shared.py']],
                         'features': features, 'reviews': [], 'policy_inputs': []}
        self.save()
        self.cli('snapshot')
        self.review(self.adoption_base)
        self.cli('check', '--base', self.adoption_base)
        self.git('add', '.')
        self.git('commit', '-qm', 'Flow baseline with synthetic review fixtures')
        self.base = self.git('rev-parse', 'HEAD').stdout.strip()

    def write(self, path, text):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding='utf-8')

    def git(self, *args):
        return subprocess.run(['git', '-c', 'user.name=Flow tests',
                               '-c', 'user.email=flow-tests@example.invalid', *args],
                              cwd=self.root, text=True, capture_output=True, check=True)

    def cli(self, *args, ok=True):
        result = subprocess.run([sys.executable, str(CHECKER), args[0], '--root',
                                 str(self.root), *args[1:]], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0 if ok else 1, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def load(self):
        self.manifest = json.loads((self.root / 'docs/flow-manifest.json').read_text())

    def save(self):
        self.write('docs/flow-manifest.json', json.dumps(self.manifest))

    def fingerprint(self, feature):
        return self.cli('fingerprint', '--base', self.base, '--feature', feature).strip()

    def review(self, base):
        self.load()
        self.manifest['reviews'] = []
        for feature in self.manifest['features']:
            identity = feature['id']
            fingerprint = self.cli('fingerprint', '--base', base, '--feature', identity).strip()
            evidence = f'docs/reviews/{identity}/{fingerprint}.json'
            record = {'feature': identity, 'fingerprint': fingerprint,
                      'reviewer': 'synthetic-test-fixture', 'verdict': 'pass',
                      'findings': [], 'evidence': ['fixture sources'], 'limitations': []}
            self.write(evidence, json.dumps(record))
            self.manifest['reviews'].append({**{key: record[key] for key in
                                               ['feature', 'fingerprint', 'reviewer', 'verdict']},
                                             'evidence': evidence})
        self.save()


class FlowCheckerTests(FlowCheckerFixture):
    def test_symbol_type_ignore_anchor_uses_code_not_comment_metadata(self):
        path = self.root / 'src/jobs.py'
        original = path.read_text()
        path.write_text('# type: ignore\n' + original)
        self.cli('snapshot')
        self.review(self.base)
        self.git('add', '.')
        self.git('commit', '-qm', 'TypeIgnore baseline')
        self.base = self.git('rev-parse', 'HEAD').stdout.strip()
        path.write_text('\n# type: ignore\n\n' + original)
        self.assertEqual(json.loads(self.cli('impact', '--base', self.base))['review_required'], [])
        path.write_text(original.replace('def other', '# type: ignore\ndef other'))
        self.assertEqual(set(json.loads(self.cli('impact', '--base', self.base))['review_required']), {'job.run', 'job.other'})

    def test_symbol_mode_preserves_tool_directives(self):
        path = self.root / 'src/jobs.py'
        path.write_text('# pylint: disable=all\n' + path.read_text())
        impact = json.loads(self.cli('impact', '--base', self.base))
        self.assertEqual(set(impact['review_required']), {'job.run', 'job.other'})

    def test_cosmetic_change_refreshes_md5_without_review(self):
        before = self.fingerprint('job.run')
        path = self.root / 'src/jobs.py'
        path.write_text('# ordinary comment\n' + path.read_text())
        self.cli('check', '--base', self.base)
        self.cli('snapshot')
        self.assertEqual(self.fingerprint('job.run'), before)
        self.cli('check', '--base', self.base)

    def test_body_change_needs_review_without_invalidating_other_symbol(self):
        before = self.fingerprint('job.other')
        self.write('src/jobs.py', 'def run():\n    return 9\n\ndef other():\n    return 2\n')
        self.cli('snapshot')
        self.assertEqual(self.fingerprint('job.other'), before)
        self.assertIn('missing current review: job.run', self.cli('check', '--base', self.base, ok=False))
        self.review(self.base)
        self.cli('check', '--base', self.base)

    def test_globals_and_shared_dependencies_invalidate_consumers(self):
        before = {identity: self.fingerprint(identity) for identity in ['job.run', 'job.other']}
        self.write('src/shared.py', 'def helper():\n    return 4\n')
        self.cli('snapshot')
        self.assertNotEqual(self.fingerprint('job.run'), before['job.run'])
        self.assertEqual(self.fingerprint('job.other'), before['job.other'])
        path = self.root / 'src/jobs.py'
        path.write_text('FLAG = True\n' + path.read_text())
        self.cli('snapshot')
        self.assertNotEqual(self.fingerprint('job.other'), before['job.other'])

    def test_unregistered_file_and_unmapped_function_fail(self):
        self.write('src/new.py', 'def new():\n    pass\n')
        self.cli('snapshot')
        self.assertIn('unregistered source', self.cli('check', '--base', self.base, ok=False))
        (self.root / 'src/new.py').unlink()
        path = self.root / 'src/jobs.py'
        path.write_text(path.read_text() + '\ndef new():\n    pass\n')
        self.cli('snapshot')
        self.assertIn('unmapped AST symbols', self.cli('check', '--base', self.base, ok=False))

    def test_removed_mapping_missing_symbol_and_missing_path_fail(self):
        self.load()
        original = json.dumps(self.manifest)
        self.manifest['features'][0]['mappings'][0]['symbol'] = 'absent'
        self.save()
        self.assertIn('missing AST symbol', self.cli('check', '--base', self.base, ok=False))
        self.manifest = json.loads(original)
        self.manifest['features'][0]['mappings'] = []
        self.save()
        self.assertIn('unmapped flow nodes', self.cli('check', '--base', self.base, ok=False))
        self.manifest = json.loads(original)
        self.save()
        (self.root / 'src/jobs.py').unlink()
        self.assertIn('missing input', self.cli('check', '--base', self.base, ok=False))

    def test_failed_incomplete_or_altered_review_cannot_pass(self):
        self.write('src/shared.py', 'def helper():\n    return 4\n')
        self.cli('snapshot')
        self.review(self.base)
        self.load()
        record = self.manifest['reviews'][0]
        target = self.root / record['evidence']
        evidence = json.loads(target.read_text())
        for verdict in ['fail', 'incomplete']:
            evidence['verdict'] = verdict
            target.write_text(json.dumps(evidence))
            self.assertIn('invalid review evidence', self.cli('check', '--base', self.base, ok=False))
        evidence['verdict'] = 'pass'
        evidence['findings'] = ['unresolved']
        target.write_text(json.dumps(evidence))
        self.assertIn('invalid review evidence', self.cli('check', '--base', self.base, ok=False))

    def test_staged_candidate_is_independent_of_worktree_fix(self):
        path = self.root / 'src/jobs.py'
        original = path.read_text()
        path.write_text(original.replace('return 1', 'return 9'))
        self.git('add', 'src/jobs.py')
        path.write_text(original)
        self.cli('check', '--base', self.base)
        self.assertIn('stale symbols', self.cli('check', '--base', self.base, '--staged', ok=False))
        self.assertIn('snapshot --staged is unsupported', self.cli('snapshot', '--staged', ok=False))

    def test_missing_base_and_removed_feature_fail(self):
        self.assertIn('Git command failed', self.cli('check', '--base', 'missing-base', ok=False))
        self.load()
        self.manifest['features'].pop(1)
        self.manifest['features'][0]['mappings'].append(
            {'node': 'A', 'path': 'src/jobs.py', 'symbol': 'other'})
        self.save()
        self.assertIn('removed features', self.cli('check', '--base', self.base, ok=False))

    def test_file_mode_is_explicit_and_byte_sensitive(self):
        self.load()
        self.manifest['sources'][1]['kind'] = 'file'
        for mapping in self.manifest['features'][2]['mappings']:
            mapping.pop('symbol')
        self.save()
        self.cli('snapshot')
        before = self.fingerprint('shared')
        path = self.root / 'src/shared.py'
        path.write_text('# file mode includes comments\n' + path.read_text())
        self.cli('snapshot')
        self.assertNotEqual(self.fingerprint('shared'), before)

    def test_bad_diagram_paths_and_limits_fail_and_loop_terminates(self):
        flow = 'docs/flows/job.run.mmd'
        original = (self.root / flow).read_text()
        self.write(flow, original + 'B --> MISSING\n')
        self.assertIn('undefined edge node', self.cli('check', '--base', self.base, ok=False))
        self.write(flow, 'sequenceDiagram\nA->>B: unsupported\n')
        self.assertIn('unsupported diagram', self.cli('check', '--base', self.base, ok=False))
        self.write(flow, original + 'B --> A\n')
        self.review(self.base)
        self.cli('check', '--base', self.base)
        self.load()
        self.manifest['limits'] = {'nodes': 1}
        self.save()
        self.assertIn('node', self.cli('check', '--base', self.base, ok=False))
        self.manifest.pop('limits')
        self.manifest['limits'] = {'branch_depth': 0}
        self.save()
        self.write(flow, 'flowchart TD\nA["Run"]\nB["Return"]\nC["Fail"]\nA --> B\nA --> C\n')
        self.assertIn('branch depth', self.cli('check', '--base', self.base, ok=False))
        self.write(flow, original)
        self.manifest.pop('limits')
        self.manifest['policy_inputs'] = ['../outside']
        self.save()
        self.assertIn('unsafe path', self.cli('check', '--base', self.base, ok=False))


class ModuleAstTests(FlowCheckerFixture):
    def module_baseline(self, kind='python-module', language=None, content=None):
        self.load()
        source = self.manifest['sources'][1]
        source['kind'] = kind
        if language:
            source['language'] = language
        for mapping in self.manifest['features'][2]['mappings']:
            mapping.pop('symbol', None)
        if content:
            self.write('src/shared.py', content)
        self.save()
        self.cli('snapshot')
        self.review(self.base)
        self.git('add', '.')
        self.git('commit', '-qm', 'Module AST baseline')
        self.base = self.git('rev-parse', 'HEAD').stdout.strip()

    def test_module_cosmetic_edit_needs_no_review_but_logic_edit_does(self):
        self.module_baseline()
        self.write('src/shared.py', '# ordinary comment\n\ndef helper( ):\n    return (3)\n')
        impact = json.loads(self.cli('impact', '--base', self.base))
        self.assertEqual(impact['review_required'], [])
        self.assertEqual(impact['byte_only_sources'], ['src/shared.py'])
        self.cli('check', '--base', self.base)
        self.write('src/shared.py', 'def helper():\n    return 4\n')
        impact = json.loads(self.cli('impact', '--base', self.base))
        self.assertEqual(set(impact['review_required']), {'job.run', 'shared'})
        self.cli('snapshot')
        self.assertIn('missing current review', self.cli('check', '--base', self.base, ok=False))
        self.review(self.base)
        impact = json.loads(self.cli('impact', '--base', self.base))
        self.assertEqual(impact['review_required'], [])
        self.assertEqual(set(impact['review_reused']), {'job.run', 'shared'})

    def test_module_literal_whitespace_and_invalid_syntax_are_not_skipped(self):
        self.module_baseline(content='VALUE = "a b"\n')
        self.write('src/shared.py', 'VALUE = "a  b"\n')
        self.cli('snapshot')
        self.assertIn('shared', json.loads(self.cli('impact', '--base', self.base))['review_required'])
        self.write('src/shared.py', 'VALUE = (\n')
        self.assertIn('flow checker:', self.cli('snapshot', ok=False))

    def test_javascript_module_ignores_prose_but_keeps_tool_directives(self):
        self.module_baseline('tree-sitter-module', 'javascript', 'function helper() { return 3; }\n')
        self.write('src/shared.py', '// ordinary comment\nfunction helper( ) {\nreturn 3;\n}\n')
        self.cli('snapshot')
        self.assertEqual(json.loads(self.cli('impact', '--base', self.base))['review_required'], [])
        self.write('src/shared.py', '/* istanbul ignore next */\nfunction helper() { return 3; }\n')
        self.cli('snapshot')
        self.assertIn('shared', json.loads(self.cli('impact', '--base', self.base))['review_required'])

    def test_rust_module_ignores_formatting_but_not_literal_changes(self):
        self.module_baseline('tree-sitter-module', 'rust', 'fn helper() -> i32 { 3 }\n')
        self.write('src/shared.py', '// ordinary comment\nfn helper( ) -> i32 {\n 3\n}\n')
        self.cli('snapshot')
        self.assertEqual(json.loads(self.cli('impact', '--base', self.base))['review_required'], [])
        self.write('src/shared.py', 'fn helper() -> i32 { 4 }\n')
        self.cli('snapshot')
        self.assertIn('shared', json.loads(self.cli('impact', '--base', self.base))['review_required'])

    def test_javascript_literal_and_parse_error_fail_closed(self):
        self.module_baseline('tree-sitter-module', 'javascript', 'const helper = () => "a b";\n')
        self.write('src/shared.py', 'const helper = () => "a  b";\n')
        self.cli('snapshot')
        self.assertIn('shared', json.loads(self.cli('impact', '--base', self.base))['review_required'])
        self.write('src/shared.py', 'const helper = ( => ;\n')
        self.assertIn('parse error', self.cli('snapshot', ok=False))

    def scoped_policy_baseline(self):
        self.load()
        self.write('local.py', 'VALUE = 3\n')
        self.write('global.py', 'VALUE = 3\n')
        self.manifest['features'][2]['policy_inputs'] = ['local.py']
        self.manifest['policy_inputs'] = ['global.py']
        self.save()
        self.git('add', '.')
        self.git('commit', '-qm', 'Scoped policy baseline')
        self.base = self.git('rev-parse', 'HEAD').stdout.strip()

    def test_scoped_policy_change_reaches_only_dependents(self):
        self.scoped_policy_baseline()
        self.write('local.py', 'VALUE = 4\n')
        impact = json.loads(self.cli('impact', '--base', self.base))
        self.assertEqual(impact['review_required'], ['job.run', 'shared'])
        self.assertEqual(impact['changed_policy_inputs'], ['local.py'])
        self.write('local.py', '# prose\nVALUE = (3)\n')
        self.assertEqual(json.loads(self.cli('impact', '--base', self.base))['review_required'], [])

    def test_global_policy_change_still_reaches_all_features(self):
        self.scoped_policy_baseline()
        self.write('global.py', 'VALUE = 4\n')
        self.assertEqual(json.loads(self.cli('impact', '--base', self.base))['review_required'],
                         ['job.other', 'job.run', 'shared'])

    def test_scoped_policy_declaration_change_reaches_only_dependents(self):
        self.scoped_policy_baseline()
        self.manifest['features'][2]['policy_inputs'] = []
        self.save()
        impact = json.loads(self.cli('impact', '--base', self.base))
        self.assertEqual(impact['review_required'], ['job.run', 'shared'])
        self.assertEqual(impact['changed_policy_inputs'], ['local.py'])

    def test_scoped_policy_rejects_missing_unsafe_duplicate_and_nonlist_paths(self):
        self.load()
        for paths in (['missing.py'], ['../outside'], ['src/jobs.py', 'src/jobs.py'], 'src/jobs.py'):
            with self.subTest(paths=paths):
                self.manifest['features'][2]['policy_inputs'] = paths
                self.save()
                self.cli('impact', '--base', self.base, ok=False)

    def test_scoped_policy_staged_uses_index_content(self):
        self.scoped_policy_baseline()
        self.write('local.py', 'VALUE = 4\n')
        self.git('add', 'local.py')
        self.write('local.py', 'VALUE = 3\n')
        impact = json.loads(self.cli('impact', '--base', self.base, '--staged'))
        self.assertEqual(impact['review_required'], ['job.run', 'shared'])
        self.assertEqual(impact['candidate'], 'index')
        self.assertEqual(json.loads(self.cli('impact', '--base', self.base))['review_required'], [])

    def test_policy_code_uses_ast_and_preserves_python_tool_directives(self):
        self.load()
        self.write('policy.py', 'VALUE = 3\n')
        self.manifest['policy_inputs'] = ['policy.py']
        self.save()
        self.cli('snapshot')
        self.review(self.base)
        self.git('add', '.')
        self.git('commit', '-qm', 'Policy AST baseline')
        self.base = self.git('rev-parse', 'HEAD').stdout.strip()
        self.write('policy.py', '# ordinary comment\nVALUE = (3)\n')
        self.assertEqual(json.loads(self.cli('impact', '--base', self.base))['review_required'], [])
        self.write('policy.py', '# noqa\nVALUE = 3\n')
        self.assertEqual(len(json.loads(self.cli('impact', '--base', self.base))['review_required']), 3)

    def test_python_directive_attachment_changes_but_blank_lines_do_not(self):
        self.module_baseline(content='first()  # noqa\nsecond()\n')
        self.write('src/shared.py', '\nfirst()  # noqa\n\nsecond()\n')
        self.assertEqual(json.loads(self.cli('impact', '--base', self.base))['review_required'], [])
        self.write('src/shared.py', 'first()\nsecond()  # noqa\n')
        self.assertIn('shared', json.loads(self.cli('impact', '--base', self.base))['review_required'])
        self.module_baseline(content='def helper():\n    # fmt: off\n    first()\n    second()\n')
        self.write('src/shared.py', 'def helper():\n    first()\n    # fmt: off\n    second()\n')
        self.assertIn('shared', json.loads(self.cli('impact', '--base', self.base))['review_required'])

    def test_module_type_ignore_anchor_uses_code_not_comment_metadata(self):
        self.module_baseline(content='# type: ignore\nfirst()\nsecond()\n')
        self.write('src/shared.py', '\n# type: ignore\n\nfirst()\nsecond()\n')
        self.assertEqual(json.loads(self.cli('impact', '--base', self.base))['review_required'], [])
        self.write('src/shared.py', 'first()\n# type: ignore\nsecond()\n')
        self.assertIn('shared', json.loads(self.cli('impact', '--base', self.base))['review_required'])

    def test_python_and_javascript_tool_annotations_are_not_prose(self):
        self.module_baseline(content='first()\n')
        for directive in ('# pylint: disable=all', '# custom-tool: ignore-next', '# ruff: noqa'):
            with self.subTest(directive=directive):
                self.write('src/shared.py', directive + '\nfirst()\n')
                self.assertIn('shared', json.loads(self.cli('impact', '--base', self.base))['review_required'])
        self.module_baseline('tree-sitter-module', 'javascript', 'const value = first();\n')
        self.write('src/shared.py', 'const value = /*#__PURE__*/ first();\n')
        self.assertIn('shared', json.loads(self.cli('impact', '--base', self.base))['review_required'])


class ImportReviewTests(FlowCheckerFixture):
    def setUp(self):
        super().setUp()
        self.write('src/shared.py', 'def helper():\n    return 4\n')
        self.cli('snapshot')
        self.git('add', '.')
        self.git('commit', '-qm', 'Candidate')
        self.head = self.git('rev-parse', 'HEAD').stdout.strip()
        self.report = {'candidate': self.head, 'base': self.base, 'reviewer': 'reviewer',
                       'features': [{'feature': 'shared', 'fingerprint': self.fingerprint('shared'),
                                     'verdict': 'PASS', 'findings': [], 'evidence': ['checked']} ]}
        self.report_path = self.root / 'report.json'

    def run_import(self, apply=False, ok=True):
        self.report_path.write_text(json.dumps(self.report))
        return self.cli('import-review', '--base', self.base, '--report', str(self.report_path),
                        *(['--apply'] if apply else []), ok=ok)

    def test_preview_apply_and_retry(self):
        original = (self.root / 'docs/flow-manifest.json').read_bytes()
        self.report['features'][0].update(candidate='wrong', base='wrong')
        preview = json.loads(self.run_import())
        self.assertEqual(len(preview['files']), 2)
        self.assertEqual((self.root / 'docs/flow-manifest.json').read_bytes(), original)
        self.assertFalse((self.root / preview['files'][1]).exists() if preview['files'][1] != 'docs/flow-manifest.json' else False)
        self.run_import(apply=True)
        self.load()
        record = self.manifest['reviews'][-1]
        evidence = json.loads((self.root / record['evidence']).read_text())
        self.assertEqual(evidence['candidate'], self.head)
        self.assertEqual(evidence['base'], self.base)
        self.assertEqual(evidence['verdict'], 'pass')
        self.assertEqual(evidence['evidence'], ['checked'])
        self.assertEqual(json.loads(self.run_import(apply=True))['files'], [])
        (self.root / 'docs/flow-manifest.json').write_bytes(original)
        self.assertEqual(json.loads(self.run_import(apply=True))['files'], ['docs/flow-manifest.json'])

    def test_invalid_report_does_not_write(self):
        original = (self.root / 'docs/flow-manifest.json').read_bytes()
        for field, value in [('candidate', 'bad'), ('base', 'bad')]:
            with self.subTest(field=field):
                old = self.report[field]
                self.report[field] = value
                self.run_import(apply=True, ok=False)
                self.report[field] = old
        entry = self.report['features'][0]
        for field, value in [('fingerprint', 'bad'), ('verdict', 'blocked'), ('findings', ['issue']), ('reviewer', 'other')]:
            with self.subTest(field=field):
                old = entry.get(field)
                entry[field] = value
                self.run_import(apply=True, ok=False)
                if old is None:
                    del entry[field]
                else:
                    entry[field] = old
        self.report['features'].append(dict(entry))
        self.run_import(apply=True, ok=False)
        self.assertEqual((self.root / 'docs/flow-manifest.json').read_bytes(), original)

    def test_parallel_imports_preserve_both_reviews_and_unicode(self):
        self.load()
        self.manifest['reviews'][0]['note'] = '審查'
        self.save()
        commands = []
        for index, feature in enumerate(('shared', 'job.run')):
            report = {**self.report, 'features': [{'feature': feature,
                       'fingerprint': self.fingerprint(feature), 'verdict': 'pass', 'findings': []}]}
            path = self.root / f'report-{index}.json'
            path.write_text(json.dumps(report))
            commands.append([sys.executable, str(CHECKER), 'import-review', '--root', str(self.root),
                             '--base', self.base, '--report', str(path), '--apply'])
        processes = [subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                     for command in commands]
        for process in processes:
            stdout, stderr = process.communicate(timeout=30)
            self.assertEqual(process.returncode, 0, stdout + stderr)
        self.load()
        self.assertTrue({'shared', 'job.run'} <= {r['feature'] for r in self.manifest['reviews']
                        if r['reviewer'] == 'reviewer'})
        self.assertIn('審查', (self.root / 'docs/flow-manifest.json').read_text())

    def test_worktree_change_and_conflicting_evidence_rejected(self):
        self.write('src/shared.py', 'def helper():\n    return 5\n')
        self.cli('snapshot')
        self.assertIn('worktree semantic inputs differ', self.run_import(ok=False))
        self.git('checkout', '--', 'src/shared.py', 'docs/flow-manifest.json')
        entry = self.report['features'][0]
        path = f"docs/flow-evidence/reviews/{entry['feature']}/{entry['fingerprint']}.json"
        self.write(path, '{}')
        self.run_import(apply=True, ok=False)
        self.assertEqual((self.root / path).read_text(), '{}')


class FlowCiTests(FlowCheckerFixture):
    def test_ci_requires_a_real_ancestor_and_propagates_review_failure(self):
        project = CHECKER.parents[2]
        self.write('scripts/check_flow_docs.sh', (project / 'scripts/check_flow_docs.sh').read_text())
        for name in ('flow_checker.py', 'flow_parsers.py'):
            self.write('tools/flow-docs/' + name, (CHECKER.parent / name).read_text())
        self.git('add', '.')
        self.git('commit', '-qm', 'CI candidate')
        def ci(base):
            return subprocess.run(['bash', 'scripts/check_flow_docs.sh', base], cwd=self.root,
                                  env={**os.environ, 'PYTHON': sys.executable}, capture_output=True, text=True)
        result = ci(self.base)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotEqual(ci('HEAD').returncode, 0)
        self.assertNotEqual(ci(self.git('rev-parse', 'HEAD').stdout.strip()).returncode, 0)
        self.write('src/shared.py', 'def helper():\n    return 99\n')
        self.cli('snapshot')
        result = ci(self.base)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('missing current review', result.stderr)


if __name__ == '__main__':
    unittest.main()
