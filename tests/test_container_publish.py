"""Offline release-policy regressions; no credentials, registry or network needed."""
import importlib.util
import json
import os
from email.message import Message
from pathlib import Path
import subprocess
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/container_release.py'


class ReleasePolicyTest(unittest.TestCase):
    def setUp(self):
        self.assertTrue(SCRIPT.is_file(), 'Release policy must be executable and testable offline')
        spec = importlib.util.spec_from_file_location('container_release', SCRIPT)
        assert spec is not None and spec.loader is not None
        self.policy = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.policy)

    def test_readme_pinned_image_tag_matches_actual_resolve_output_without_v(self):
        import re
        from unittest.mock import patch
        readme = (ROOT / 'README.md').read_text()
        examples = re.findall(r'WB2HUB_TAG=([^`\s]+)', readme)
        self.assertTrue(examples, 'README must document a concrete pinned image tag')
        for image_tag in examples:
            tag = 'v' + image_tag
            release = {'tag_name': tag, 'draft': False, 'prerelease': False,
                       'published_at': '2026-12-04T00:00:00Z'}
            sha = 'a' * 40
            with tempfile.TemporaryDirectory() as directory:
                target = Path(directory) / 'outputs'
                with patch.dict('os.environ', {'GITHUB_REPOSITORY': self.policy.REPOSITORY,
                                              'GITHUB_OUTPUT': str(target)}), \
                        patch.object(self.policy, 'github_api', return_value=release), \
                        patch.object(self.policy, 'resolve_commit', return_value=sha):
                    self.policy.resolve(tag)
                self.assertEqual(target.read_text(), f'sha={sha}\ntag={tag}\nversion={image_tag}\n')
            self.assertRegex(image_tag, r'^[0-9]+\.[0-9]+\.[0-9]+$')

    def test_remote_descriptors_require_unique_platforms_and_strict_immutable_values(self):
        import copy
        sha = 'a' * 40
        index = {'annotations': {'org.opencontainers.image.version': '0.3.3',
                                  'org.opencontainers.image.revision': sha},
                 'manifests': [{'platform': {'os': 'linux', 'architecture': arch},
                                'digest': 'sha256:' + digit * 64}
                               for arch, digit in (('amd64', '1'), ('arm64', '2'))]}
        # BuildKit's unknown/unknown attestation descriptors must not be treated as images.
        index['manifests'].append({'platform': {'os': 'unknown', 'architecture': 'unknown'},
                                   'digest': 'sha256:' + '3' * 64})
        self.assertEqual(self.policy.remote_descriptors(index, 'v0.3.3', sha),
                         [('amd64', 'sha256:' + '1' * 64), ('arm64', 'sha256:' + '2' * 64)])
        bad_indexes = []
        for field in ('version', 'revision'):
            invalid = copy.deepcopy(index)
            invalid['annotations']['org.opencontainers.image.' + field] = 'wrong'
            bad_indexes.append(invalid)
        for arch in ('amd64', 'arm64'):
            invalid = copy.deepcopy(index)
            invalid['manifests'] = [m for m in invalid['manifests']
                                    if m['platform']['architecture'] != arch]
            bad_indexes.append(invalid)
        invalid = copy.deepcopy(index)
        invalid['manifests'].append(invalid['manifests'][0])
        bad_indexes.append(invalid)
        for digest in ('sha256:000', 'sha256:' + 'A' * 64, 'latest', 'sha256:' + '0' * 64 + '\n'):
            invalid = copy.deepcopy(index)
            invalid['manifests'][0]['digest'] = digest
            bad_indexes.append(invalid)
        for invalid in bad_indexes:
            with self.subTest(index=invalid), self.assertRaises(ValueError):
                self.policy.remote_descriptors(invalid, 'v0.3.3', sha)
        for invalid_sha in ('main', sha + '\n', 'A' * 40):
            with self.subTest(sha=invalid_sha), self.assertRaises(ValueError):
                self.policy.remote_descriptors(index, 'v0.3.3', invalid_sha)
        with self.assertRaises(ValueError):
            self.policy.remote_descriptors(index, '0.3.3', sha)

    def test_only_strict_stable_version_tags_are_accepted(self):
        self.assertEqual(self.policy.version('v0.3.3'), (0, 3, 3))
        for tag in ('0.3.3', 'v01.2.3', 'v1.2', 'v1.2.3-rc.1', 'v1.2.3+meta',
                    'v1.2.3\n', 'main', 'v1.2.3;echo x'):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                self.policy.version(tag)

    def test_release_must_be_published_stable_and_match_requested_tag(self):
        release = {'tag_name': 'v0.3.3', 'draft': False, 'prerelease': False,
                   'published_at': '2026-12-04T00:00:00Z'}
        self.policy.validate_release(release, 'v0.3.3')
        for field, value in (('draft', True), ('prerelease', True),
                             ('published_at', None), ('tag_name', 'v0.3.2')):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.policy.validate_release(dict(release, **{field: value}), 'v0.3.3')

    def test_backfill_cannot_move_latest_backwards(self):
        self.assertTrue(self.policy.promote_latest('v0.3.3', ['v0.3.2', 'v0.3.3']))
        self.assertFalse(self.policy.promote_latest('v0.3.2', ['v0.3.2', 'v0.3.3']))
        self.assertFalse(self.policy.promote_latest('v0.3.3', ['v0.3.3'], '0.4.0'))
        self.assertTrue(self.policy.promote_latest('v0.4.0', ['v0.4.0'], '0.3.3'))
        with self.assertRaises(ValueError):
            self.policy.promote_latest('v0.4.0', ['v0.4.0'], 'unknown')

    def test_invalid_tag_is_rejected_before_any_api_lookup(self):
        from unittest.mock import patch
        with patch.dict('os.environ', {'GITHUB_REPOSITORY': self.policy.REPOSITORY}), \
                patch.object(self.policy, 'github_api', side_effect=AssertionError('network called')):
            with self.assertRaises(ValueError):
                self.policy.resolve('main')

    def test_registry_auth_errors_never_mean_missing_version(self):
        from unittest.mock import patch
        import urllib.error
        for code in (401, 403, 429, 500):
            with self.subTest(code=code), patch.object(self.policy.urllib.request, 'build_opener') as opener:
                opener.return_value.open.side_effect = urllib.error.HTTPError(
                    'https://ghcr.io/', code, 'fixture', Message(), None)
                with self.assertRaises(urllib.error.HTTPError):
                    self.policy.registry_manifest('0.3.3', 'fixture-registry-token')
        with patch.object(self.policy.urllib.request, 'build_opener') as opener:
            opener.return_value.open.side_effect = urllib.error.HTTPError(
                'https://ghcr.io/', 404, 'missing', Message(), None)
            self.assertIsNone(self.policy.registry_manifest('0.3.3', 'fixture-registry-token'))
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(request.full_url, 'https://ghcr.io/v2/brucelau1987cn/wb2hub/manifests/0.3.3')
            self.assertEqual(request.get_header('Authorization'), 'Bearer fixture-registry-token')

    def test_existing_version_tag_fails_closed_before_any_push(self):
        from unittest.mock import patch
        import io
        release = {'tag_name': 'v0.3.3', 'draft': False, 'prerelease': False,
                   'published_at': '2026-12-04T00:00:00Z'}
        sha = 'a' * 40
        def api(path):
            if path.startswith('/releases/tags/'):
                return release
            return {'object': {'type': 'commit', 'sha': sha}}
        with patch.dict('os.environ', {'GITHUB_REPOSITORY': self.policy.REPOSITORY,
                                      'GITHUB_ACTOR': 'fixture', 'GH_TOKEN': 'fixture'}), \
                patch.object(self.policy, 'github_api', side_effect=api), \
                patch.object(self.policy.urllib.request, 'urlopen') as urlopen, \
                patch.object(self.policy, 'registry_manifest', return_value={'manifests': []}):
            urlopen.return_value.__enter__.return_value = io.StringIO('{"token":"fixture"}')
            with self.assertRaisesRegex(ValueError, 'already exists'):
                self.policy.registry_guard('v0.3.3', sha)

    def test_registry_scope_is_fixed_and_latest_backfill_outputs_false(self):
        from unittest.mock import patch
        import io
        import urllib.parse
        sha = 'a' * 40
        release = {'tag_name': 'v0.3.3', 'draft': False, 'prerelease': False,
                   'published_at': '2026-12-04T00:00:00Z'}
        def api(path):
            if path == '/releases/tags/v0.3.3':
                return release
            if path.startswith('/git/'):
                return {'object': {'type': 'commit', 'sha': sha}}
            return [release, dict(release, tag_name='v0.3.4')]
        with patch.dict('os.environ', {'GITHUB_REPOSITORY': self.policy.REPOSITORY,
                                      'GITHUB_ACTOR': 'fixture', 'GH_TOKEN': 'fixture'}), \
                patch.object(self.policy, 'github_api', side_effect=api), \
                patch.object(self.policy.urllib.request, 'urlopen') as urlopen, \
                patch.object(self.policy, 'registry_manifest', side_effect=[None, None]), \
                patch.object(self.policy, 'output') as output:
            urlopen.return_value.__enter__.return_value = io.StringIO('{"token":"fixture"}')
            self.policy.registry_guard('v0.3.3', sha)
            request = urlopen.call_args.args[0]
            parsed = urllib.parse.urlsplit(request.full_url)
            self.assertEqual(parsed.scheme + '://' + parsed.netloc + parsed.path, 'https://ghcr.io/token')
            self.assertEqual(urllib.parse.parse_qs(parsed.query), {
                'service': ['ghcr.io'], 'scope': ['repository:brucelau1987cn/wb2hub:pull,push']})
            self.assertTrue(request.get_header('Authorization').startswith('Basic '))
            output.assert_called_once_with({'latest': 'false'})

    def test_moved_release_tag_fails_before_registry_access(self):
        from unittest.mock import patch
        release = {'tag_name': 'v0.3.3', 'draft': False, 'prerelease': False,
                   'published_at': '2026-12-04T00:00:00Z'}
        with patch.dict('os.environ', {'GITHUB_REPOSITORY': self.policy.REPOSITORY}), \
                patch.object(self.policy, 'github_api', return_value=release), \
                patch.object(self.policy, 'resolve_commit', return_value='b' * 40), \
                patch.object(self.policy.urllib.request, 'urlopen') as urlopen:
            with self.assertRaisesRegex(ValueError, 'moved'):
                self.policy.registry_guard('v0.3.3', 'a' * 40)
            urlopen.assert_not_called()

    def test_noncanonical_repository_cannot_resolve_or_publish(self):
        from unittest.mock import patch
        with patch.dict('os.environ', {'GITHUB_REPOSITORY': 'fixture/fork'}), \
                patch.object(self.policy, 'github_api') as api:
            with self.assertRaises(ValueError):
                self.policy.resolve('v0.3.3')
            with self.assertRaises(ValueError):
                self.policy.registry_guard('v0.3.3', 'a' * 40)
            api.assert_not_called()

    def test_tag_resolution_peels_annotated_tags_and_rejects_other_object_types(self):
        calls = []
        commit = 'a' * 40
        objects = {
            '/git/ref/tags/v0.3.3': {'object': {'type': 'tag', 'sha': 'b' * 40}},
            '/git/tags/' + 'b' * 40: {'object': {'type': 'commit', 'sha': commit}},
        }
        def api(path):
            calls.append(path)
            return objects[path]
        self.assertEqual(self.policy.resolve_commit('v0.3.3', api), commit)
        self.assertEqual(len(calls), 2)
        with self.assertRaises(ValueError):
            self.policy.resolve_commit('v0.3.3', lambda _: {'object': {'type': 'tree', 'sha': commit}})
        with self.assertRaises(ValueError):
            self.policy.resolve_commit('v0.3.3', lambda _: {'object': {'type': 'commit', 'sha': 'main'}})


class RemoteImageVerificationTest(unittest.TestCase):
    """Execute the real workflow shell with a deliberately untrusted Docker boundary."""

    def run_remote_step(self, fault=None):
        sha = 'a' * 40
        version = '0.3.3'
        digests = {'amd64': 'sha256:' + '1' * 64, 'arm64': 'sha256:' + '0' * 64}
        index = {'annotations': {'org.opencontainers.image.version': version,
                                  'org.opencontainers.image.revision': sha},
                 'manifests': [{'digest': digest, 'platform': {'os': 'linux', 'architecture': arch}}
                               for arch, digest in digests.items()]}
        if fault == 'missing-platform':
            index['manifests'].pop()
        text = (ROOT / '.github/workflows/publish.yml').read_text()
        # Keep this harness attached to the actual release gate, not a copied implementation.
        block = text.split('      - name: Verify remote version digest', 1)[1]
        shell = textwrap.dedent(block.split('        run: |\n', 1)[1].split('      - uses:', 1)[0])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'index.json').write_text(json.dumps(index))
            docker = root / 'docker'
            docker.write_text('''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
a = sys.argv[1:]
with open('calls.jsonl', 'a') as f:
    f.write(json.dumps(a) + '\\n')
fault = os.environ.get('FAULT')
if a[:3] == ['buildx', 'imagetools', 'inspect']:
    print(Path('index.json').read_text())
elif a[:3] == ['buildx', 'imagetools', 'create']:
    pass
elif a[0] == 'pull':
    if fault == 'missing-child' and a[-1].endswith('0' * 64):
        sys.exit(1)
elif a[:2] == ['image', 'inspect']:
    arch = 'arm64' if a[-1].endswith('0' * 64) else 'amd64'
    labels = {'org.opencontainers.image.version': '0.3.3',
              'org.opencontainers.image.revision': 'a' * 40}
    if arch == 'arm64' and fault in ('revision', 'version'):
        labels['org.opencontainers.image.' + fault] = 'wrong'
    record = {'Os': 'windows' if fault == 'os' else 'linux',
              'Architecture': 'amd64' if fault == 'architecture' else arch,
              'Config': {'Labels': labels}}
    print(json.dumps([record]))
elif a[0] in ('run', 'exec', 'logs', 'rm'):
    if fault == 'smoke' and a[0] == 'exec':
        sys.exit(1)
elif a[0] == 'sleep':
    pass
else:
    sys.exit('Unexpected Docker call: ' + repr(a))
''')
            docker.chmod(0o755)
            # Failed readiness should be fast offline, not 90 seconds per regression.
            (root / 'sleep').write_text('#!/bin/sh\nexit 0\n')
            (root / 'sleep').chmod(0o755)
            (root / 'release-policy/scripts').mkdir(parents=True)
            (root / 'release-policy/scripts/container_release.py').symlink_to(SCRIPT)
            env = dict(os.environ, PATH=str(root) + os.pathsep + os.environ['PATH'],
                       IMAGE='ghcr.io/brucelau1987cn/wb2hub', VERSION=version,
                       SOURCE_SHA=sha, DIGEST='sha256:' + 'f' * 64,
                       PROMOTE_LATEST='true', GITHUB_STEP_SUMMARY=str(root / 'summary'),
                       FAULT=fault or '')
            result = subprocess.run(['sh', '-c', shell], cwd=root, env=env,
                                    capture_output=True, text=True, timeout=15)
            calls = [json.loads(line) for line in (root / 'calls.jsonl').read_text().splitlines()]
            evidence = {str(path.relative_to(root)): path.read_text()
                        for path in root.glob('remote-results/*') if path.is_file()}
            return result, calls, evidence

    def test_missing_remote_child_blocks_latest_even_when_top_level_index_matches(self):
        result, calls, _ = self.run_remote_step('missing-child')
        self.assertNotEqual(result.returncode, 0, 'A nonexistent sha256:000... child passed the gate')
        self.assertFalse(any(call[:3] == ['buildx', 'imagetools', 'create'] for call in calls))

    def test_descriptor_policy_failure_stops_shell_before_pull_or_latest(self):
        result, calls, _ = self.run_remote_step('missing-platform')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Expected exactly one linux/arm64 child manifest', result.stderr)
        self.assertFalse(any(call[0] == 'pull' or call[:3] == ['buildx', 'imagetools', 'create']
                             for call in calls))

    def test_remote_smoke_failure_blocks_latest(self):
        result, calls, _ = self.run_remote_step('smoke')
        self.assertNotEqual(result.returncode, 0, 'Failed remote-image readiness passed the gate')
        self.assertFalse(any(call[:3] == ['buildx', 'imagetools', 'create'] for call in calls))

    def test_both_pulled_child_digests_are_smoked_and_evidence_retained_before_latest(self):
        result, calls, evidence = self.run_remote_step()
        self.assertEqual(result.returncode, 0, result.stderr)
        promote = next(i for i, call in enumerate(calls)
                       if call[:3] == ['buildx', 'imagetools', 'create'])
        self.assertIn('remote-results/children.tsv', evidence)
        for arch, digit in (('amd64', '1'), ('arm64', '0')):
            ref = 'ghcr.io/brucelau1987cn/wb2hub@sha256:' + digit * 64
            self.assertIn(['pull', '--platform', 'linux/' + arch, ref], calls[:promote])
            self.assertIn(['image', 'inspect', ref], calls[:promote])
            runs = [call for call in calls[:promote] if call[0] == 'run' and ref in call]
            self.assertEqual(len(runs), 2, 'Must smoke helper and app from the exact pulled child')
            self.assertTrue(any('--entrypoint' in call and '--help' in call for call in runs))
            for call in runs:
                self.assertIn('linux/' + arch, call)
                self.assertIn('--pull=never', call)
                self.assertIn('none', call)
                self.assertIn('ALL', call)
                self.assertIn('no-new-privileges', call)
            checks = [call for call in calls[:promote]
                      if call[0] == 'exec' and 'wb2hub-remote-' + arch in call]
            self.assertTrue(checks)
            self.assertIn('d["accounts"] == 0', checks[0][-1])
            self.assertIn('wb_proxy.running_version() == v', checks[0][-1])
            for suffix in ('config.json', 'pull.log', 'helper.log', 'smoke.log'):
                self.assertIn('remote-results/' + arch + '-' + suffix, evidence)
        workflow = (ROOT / '.github/workflows/publish.yml').read_text()
        self.assertIn('            remote-results/', workflow)

    def test_wrong_remote_config_blocks_latest(self):
        for fault in ('architecture', 'os', 'revision', 'version'):
            with self.subTest(fault=fault):
                result, calls, _ = self.run_remote_step(fault)
                self.assertNotEqual(result.returncode, 0, 'Untrusted config passed: ' + fault)
                self.assertFalse(any(call[:3] == ['buildx', 'imagetools', 'create'] for call in calls))


class WorkflowContractTest(unittest.TestCase):
    def test_release_publishing_is_gated_and_source_pinned(self):
        path = ROOT / '.github/workflows/publish.yml'
        self.assertTrue(path.is_file(), 'Stable releases need a GHCR publish workflow')
        text = path.read_text()
        self.assertIn('types: [published]', text)
        self.assertIn('workflow_dispatch:', text)
        self.assertIn("github.repository == 'brucelau1987cn/wb2hub'", text)
        self.assertIn('github.event.release.draft == false', text)
        self.assertIn('github.event.release.prerelease == false', text)
        self.assertIn('uses: ./.github/workflows/ci.yml', text)
        self.assertIn('source_ref: ${{ needs.resolve.outputs.sha }}', text)
        self.assertIn('needs: [resolve, checks]', text)
        self.assertIn('ref: ${{ needs.resolve.outputs.sha }}', text)
        self.assertEqual(text.count('packages: write'), 1)
        self.assertNotIn('secrets: inherit', text)
        self.assertNotIn('pull_request', text)
        self.assertNotIn('build-args:', text)
        self.assertIn('docker/setup-qemu-action@', text)
        self.assertIn('linux/amd64,linux/arm64', text)
        self.assertIn('registry-guard', text)
        self.assertIn('org.opencontainers.image.revision', text)
        self.assertIn('org.opencontainers.image.version', text)
        self.assertIn('cancel-in-progress: false', text)
        self.assertIn('persist-credentials: false', text)

    def test_reusable_ci_keeps_all_existing_security_gates(self):
        text = (ROOT / '.github/workflows/ci.yml').read_text()
        self.assertIn('workflow_call:', text)
        self.assertIn('source_ref:', text)
        self.assertIn('ref: ${{ inputs.source_ref || github.sha }}', text)
        for gate in ('test-build:', 'bridge-cross-build:', '--network none',
                     '--cap-drop ALL', '--security-opt no-new-privileges',
                     'scripts/run_upstream_tests.py', 'd["accounts"] == 0'):
            self.assertIn(gate, text)
        self.assertNotIn('packages: write', text)
        self.assertIn('test_container_publish.py', text)
        self.assertIn('compose.build.yml config --quiet', text)

    def test_test_image_includes_workflow_contract_fixtures_not_private_env(self):
        text = (ROOT / '.dockerignore').read_text()
        self.assertNotIn('\n.github\n', '\n' + text)
        self.assertIn('.env\n', text)
        self.assertIn('.env.*\n', text)
        self.assertIn('!.env.example', text)
        self.assertIn('accounts\n', text)


if __name__ == '__main__':
    unittest.main()
