#!/usr/bin/env python3
"""Offline tests of the credential-free CI activation's actual source."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location(
    'pqc_qualification', ROOT / 'scripts/qualify-pqc-artifact-transport.py')
QUALIFIER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(QUALIFIER)
NORMAL = ('validate', 'action-integration', 'swift-keychain-lifecycle',
          'macos-architecture', 'homebrew-preflight-integration')
QUALIFICATION = ('pqc-qualification-fixture', 'pqc-qualification-transport',
                 'pqc-qualification-native-arm64')
CHECKOUT = 'actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1'
MANUAL = "${{ github.event_name == 'workflow_dispatch' && inputs.pqc-qualification && inputs.pqc-provider-proof == 'none' && inputs.pqc-source-sha == github.sha && inputs.pqc-admission != '' }}"


def workflow():
    return json.loads(subprocess.check_output(
        ['node', '-e', "console.log(JSON.stringify(require('./scripts/workflow-source.cjs').loadWorkflow('ci.yml')))"],
        cwd=ROOT, text=True, timeout=30))


class SourceObservation(unittest.TestCase):
    def test_missing_future_source_is_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / 'release.py'
            self.assertIsNone(QUALIFIER.optional_source_sha(missing))
            with patch.object(QUALIFIER, 'SOURCE', missing):
                with self.assertRaisesRegex(QUALIFIER.Rejected, 'reviewed-parser-absent'):
                    QUALIFIER.load_parser('0' * 64)

    def test_whole_regular_bytes_and_unsafe_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'release.py'
            source.write_bytes(b'VALUE = 7\n')
            expected = hashlib.sha256(source.read_bytes()).hexdigest()
            self.assertEqual(QUALIFIER.optional_source_sha(source), expected)
            link = root / 'link.py'
            link.symlink_to(source.name)
            with self.assertRaises(OSError):
                QUALIFIER.optional_source_sha(link)
            with self.assertRaises((QUALIFIER.Rejected, IsADirectoryError)):
                QUALIFIER.optional_source_sha(root)
            with patch.object(QUALIFIER, 'SOURCE', source):
                with self.assertRaisesRegex(QUALIFIER.Rejected, 'reviewed-parser-identity'):
                    QUALIFIER.load_parser('0' * 64)
                self.assertEqual(QUALIFIER.load_parser(expected).VALUE, 7)

    def test_actual_git_identity_allows_observation_without_product(self):
        sha = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT,
                                      text=True, timeout=30).strip()
        env = {'PQC_SOURCE_SHA': sha, 'GITHUB_SHA': sha, 'GITHUB_WORKFLOW_SHA': sha,
               'GITHUB_EVENT_NAME': 'workflow_dispatch',
               'GITHUB_REPOSITORY': 'openclaw/release-workflows',
               'GITHUB_REPOSITORY_ID': '1', 'GITHUB_RUN_ID': '2',
               'GITHUB_RUN_ATTEMPT': '1', 'GITHUB_WORKFLOW_REF':
               'openclaw/release-workflows/.github/workflows/ci.yml@' + sha,
               'PQC_ADMISSION': 'PQC-qualification-source-test'}
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, env), \
                patch.object(QUALIFIER, 'SOURCE', Path(tmp) / 'absent.py'):
            old = Path.cwd()
            try:
                os.chdir(ROOT)
                actual = QUALIFIER.context()
                self.assertEqual(actual['sourceSha'], sha)
                self.assertIsNone(actual['parserSha256'])
                with patch.dict(os.environ, {'GITHUB_SHA': '0' * 40}):
                    with self.assertRaisesRegex(QUALIFIER.Rejected, 'source-admission'):
                        QUALIFIER.context()
            finally:
                os.chdir(old)

    def test_read_token_and_signed_query_boundaries(self):
        self.assertNotIn('Authorization', QUALIFIER.request_headers('blob.example', 'fixture-token'))
        self.assertEqual(QUALIFIER.request_headers('api.github.com', 'fixture-token')['Authorization'],
                         'Bearer fixture-token')
        observation = json.dumps(QUALIFIER.redacted_url('https://blob.example/a?sig=fixture-secret'))
        self.assertNotIn('fixture-secret', observation)
        self.assertNotIn('?sig', observation)
        with self.assertRaises(QUALIFIER.Rejected):
            QUALIFIER.hosts('127.0.0.1')
        with self.assertRaises(QUALIFIER.Rejected):
            QUALIFIER.hosts('api.github.com')


class WorkflowContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflow = workflow()

    def test_normal_events_keep_their_jobs(self):
        w = self.workflow
        events = w.get('on', w.get('true'))
        self.assertEqual(set(events), {'push', 'pull_request', 'workflow_dispatch'})
        self.assertEqual(events['push'], {'branches': ['main']})
        self.assertFalse(events['workflow_dispatch']['inputs']['pqc-qualification']['default'])
        self.assertEqual(set(w['jobs']), set(NORMAL + QUALIFICATION))
        for name in NORMAL:
            self.assertEqual(w['jobs'][name]['if'], "${{ github.event_name != 'workflow_dispatch' }}")

    def test_qualification_source_keeps_workflow_owners(self):
        owners = (ROOT / '.github/CODEOWNERS').read_text().splitlines()
        for filename in ('qualify-pqc-artifact-transport.py',
                         'prepare-checkout-credentials.py',
                         'remove-checkout-credentials.py',
                         'test-pqc-qualification-activation.py'):
            self.assertIn('/scripts/' + filename + ' @vincentkoc @steipete', owners)

    def test_three_bounded_read_only_jobs(self):
        for name, minutes in zip(QUALIFICATION, (5, 15, 5)):
            job = self.workflow['jobs'][name]
            if name == 'pqc-qualification-native-arm64':
                self.assertIn("!inputs.pqc-qualification && (inputs.pqc-provider-proof == 'bootstrap' || inputs.pqc-provider-proof == 'reproduce')", job['if'])
                self.assertIn("inputs.pqc-source-sha == github.sha", job['if'])
                self.assertEqual(job['timeout-minutes'], "${{ inputs.pqc-provider-proof != 'none' && 80 || 5 }}")
            else:
                self.assertEqual(job['if'], MANUAL)
                self.assertEqual(job['timeout-minutes'], minutes)
            expected = {'contents': 'read'}
            if name == 'pqc-qualification-transport':
                expected['actions'] = 'read'
            self.assertEqual(job['permissions'], expected)
            self.assertNotIn('environment', job)
            self.assertNotIn('secrets.', json.dumps(job))
        transport = self.workflow['jobs']['pqc-qualification-transport']
        self.assertEqual(transport['needs'], 'pqc-qualification-fixture')
        self.assertTrue(any(s.get('if') == "${{ inputs.pqc-parser-sha256 != '' }}"
                            and 'self-test --parser-sha256' in s.get('run', '')
                            for s in transport['steps']))

    def test_each_checkout_uses_canonical_cleanup(self):
        for name in QUALIFICATION:
            steps = self.workflow['jobs'][name]['steps']
            source = [s for s in steps if s.get('id') == 'source-checkout']
            self.assertEqual(len(source), 1)
            self.assertEqual(source[0]['uses'], CHECKOUT)
            self.assertFalse(source[0]['with']['persist-credentials'])
            self.assertEqual(source[0]['with']['ref'], '${{ inputs.pqc-source-sha }}')
            self.assertEqual(source[0]['env']['RUNNER_TEMP'], '${{ steps.checkout-scope.outputs.path }}')
            for mode, filename in [('PREPARE', 'prepare-checkout-credentials.py'),
                                   ('CLEANUP', 'remove-checkout-credentials.py')]:
                begin, end = '# BEGIN CHECKOUT-CREDENTIAL-' + mode, '# END CHECKOUT-CREDENTIAL-' + mode
                marked = [s for s in steps if begin in s.get('run', '')]
                self.assertEqual(len(marked), 1)
                body = marked[0]['run'].split(begin + '\n', 1)[1].split('\n' + end, 1)[0]
                self.assertEqual(body, (ROOT / 'scripts' / filename).read_text().rstrip('\n'))
                if mode == 'CLEANUP':
                    self.assertEqual(marked[0]['if'], "${{ always() && steps.checkout-scope.outcome == 'success' }}")


if __name__ == '__main__':
    unittest.main()
