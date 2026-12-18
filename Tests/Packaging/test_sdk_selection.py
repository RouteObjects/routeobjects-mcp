#!/usr/bin/env python3
"""Exercise SDK selection through real driver subprocesses and fake Git/Swift.

No real Git commits, repositories, network fetches, or compiler builds are made.
These regressions prove publication/build guards, not native SDK qualification.
"""
import hashlib
import json
import os
from pathlib import Path
import platform
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch


PROJECT = Path(__file__).resolve().parents[2]
PIN = 'b91d1f08f156dafb5028e59f652b02a2ead029fa'
WRONG_PIN = '1234567890abcdef1234567890abcdef12345678'
UPSTREAM = 'https://github.com/modelcontextprotocol/swift-sdk.git'
FORK = 'https://github.com/RouteObjects/swift-sdk.git'


def source_digest(root):
    digest = hashlib.sha256()
    for path in sorted([*root.glob('Package*.swift'), *root.glob('Sources/**/*')]):
        if path.is_file():
            digest.update(path.relative_to(root).as_posix().encode() + b'\0')
            digest.update(path.read_bytes() + b'\0')
    return digest.hexdigest()


def write_python_tool(path, source):
    # A shebang splits interpreter paths on whitespace. Launch the exact test
    # interpreter from a shell stub so a missing interpreter fails inside the
    # fixture instead of falling through to the next Swift or Git on PATH.
    script = path.with_name(path.name + '.py')
    script.write_text(source)
    command = shlex.join([sys.executable, '-B', str(script)])
    path.write_text(f'#!/bin/sh\nexec {command} "$@"\n')
    path.chmod(0o755)


def prepare_checkout_fixture(root, tools, pins):
    """Keep immutable fake Git objects separate from the mutable worktree bytes."""
    notices = root / 'ThirdPartyNotices'
    text = 'Third-party notice fixture.\n'
    (notices / 'Fixture.txt').write_text(text)
    (notices / 'SHA256SUMS').write_text(f'{hashlib.sha256(text.encode()).hexdigest()}  Fixture.txt\n')
    for pin in pins:
        name = 'Yams' if pin['identity'] == 'yams' else pin['identity']
        checkout = root / '.build/checkouts' / name
        if name == 'swift-cidr':
            (checkout / 'Sources').mkdir()
            (checkout / 'Sources/Entry.swift').write_text('// Fixture dependency source\n')
        tree = bytearray()
        for path in sorted(checkout.rglob('*')):
            if path.is_file():
                data = path.read_bytes()
                oid = hashlib.sha1(b'blob %d\0' % len(data) + data, usedforsecurity=False).hexdigest()
                tree.extend(f'100644 blob {oid}\t{path.relative_to(checkout)}\0'.encode())
        (checkout / '.fixture-tree').write_bytes(tree)
        (checkout / '.fixture-HEAD').write_text(pin['state']['revision'])
    # Each driver checks all eleven packages repeatedly. Avoid launching a Python VM per Git query.
    git = tools / 'git'
    git.write_text(r"""#!/bin/sh
set -eu
test "$1" = "-C"
cd "$2"
shift 2
case "$*" in
    'rev-parse --show-toplevel --verify HEAD') pwd -P; cat .fixture-HEAD ;;
    'rev-parse HEAD') cat .fixture-HEAD ;;
    'status --porcelain --untracked-files=all --ignored') if test -f .fixture-status; then cat .fixture-status; fi ;;
    "ls-tree -r -z $(cat .fixture-HEAD)") cat .fixture-tree ;;
    *) echo "Unexpected Git command: $*" >&2; exit 1 ;;
esac
""")
    git.chmod(0o755)


class SDKSelectionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='routeobjects-sdk-selection-')
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name)
        self.root = self.workspace / 'routeobjects-mcp'
        self.sdk = self.root / '.build/checkouts/swift-sdk'
        self.tools = self.workspace / 'tools'
        for path in [self.root / 'Scripts', self.root / 'Sources', self.root / '.build/debug',
                     self.root / 'Docs', self.root / 'ThirdPartyNotices',
                     self.sdk / 'Sources', self.tools]:
            path.mkdir(parents=True)
        for name in ['archive-pilot.py', 'build-pilot.py', 'configure-pilot.py', 'verify-dependencies.py',
                     'pilot_provenance.py', 'sdk_selection.py']:
            shutil.copy2(PROJECT / 'Scripts' / name, self.root / 'Scripts' / name)
        for root in [self.root, self.sdk]:
            (root / 'Package.swift').write_text('// Fixture package\n')
            (root / 'Sources/Entry.swift').write_text('// Fixture source\n')
            (root / 'LICENSE').write_text('Fixture license\n')
        for name in ['README.md', 'CONTRACTS.md', 'Docs/Fixture.md']:
            (self.root / name).write_text('Fixture documentation\n')
        (self.root / 'Package.swift').write_text(f'.package(url: "{UPSTREAM}", exact: "1.0.0"),\n')
        (self.sdk / 'Package.resolved').write_text('{"pins": [], "version": 3}\n')
        self.lock = json.loads((PROJECT / 'Package.resolved').read_bytes())
        self.selection = {
            'schemaVersion': 2,
            'release': {
                'repositoryURL': UPSTREAM, 'version': '1.0.0', 'revision': PIN,
                'sourceSHA256': source_digest(self.sdk),
                'lockfileSHA256': hashlib.sha256((self.sdk / 'Package.resolved').read_bytes()).hexdigest(),
            },
            'applicationLockSHA256': hashlib.sha256((json.dumps(self.lock) + '\n').encode()).hexdigest(),
        }
        self.state = {'object': {'dependencies': []}}
        for pin in self.lock['pins']:
            identity = pin['identity']
            subpath = 'Yams' if identity == 'yams' else identity
            if identity != 'swift-sdk':
                checkout = self.root / '.build/checkouts' / subpath
                checkout.mkdir(parents=True)
                (checkout / 'LICENSE').write_text('Fixture dependency license\n')
            self.state['object']['dependencies'].append({
                'packageRef': {'identity': identity, 'kind': 'remoteSourceControl', 'location': pin['location']},
                'state': {'name': 'sourceControlCheckout', 'checkoutState': dict(pin['state'])},
                'subpath': subpath,
            })
        self.sdk_entry = next(e for e in self.state['object']['dependencies'] if e['packageRef']['identity'] == 'swift-sdk')
        self.save_configuration()
        self.env = {k: v for k, v in os.environ.items() if k != 'ROUTEOBJECTS_MCP_SDK_PATH'}
        self.env.update(PATH=str(self.tools) + os.pathsep + os.environ['PATH'],
                        SDK_TEST_ROOT=str(self.root),
                        SDK_TEST_ARCH={'aarch64': 'arm64', 'AMD64': 'x86_64'}.get(platform.machine(), platform.machine()))
        write_python_tool(self.tools / 'file', '''
import os
print('Fixture executable ' + os.environ['SDK_TEST_ARCH'])
''')
        prepare_checkout_fixture(self.root, self.tools, self.lock['pins'])
        write_python_tool(self.tools / 'swift', '''
import json, os, pathlib, sys
root = pathlib.Path(os.environ['SDK_TEST_ROOT']); args = sys.argv[1:]
with (root / 'swift-invocations.jsonl').open('a') as log: log.write(json.dumps(args) + '\\n')
if 'ROUTEOBJECTS_MCP_SDK_PATH' in os.environ:
    raise SystemExit('Pinned compiler must not receive a development override')
if args == ['--version']:
    print('Swift fixture compiler 6.2'); raise SystemExit(0)
if args == ['-print-target-info']:
    print(json.dumps({'target': {'triple': 'fixture-target'}})); raise SystemExit(0)
if args[0] == 'package':
    lock = root / 'Package.resolved'; data = json.loads(lock.read_text())
    if (root / 'fail-resolve').exists():
        data['pins'][-1]['state']['revision'] = '0' * 40
        lock.write_text(json.dumps(data)); raise SystemExit(1)
    template = root / 'resolved-workspace-template.json'
    if 'resolve' in args:
        (root / '.build/workspace-state.json').write_bytes(template.read_bytes())
    if 'edit' in args: raise SystemExit('Pinned compiler attempted to edit the SDK')
    raise SystemExit(0)
configuration = args[args.index('-c') + 1]
output = root / '.build' / configuration; output.mkdir(parents=True, exist_ok=True)
if '--show-bin-path' in args:
    print(output); raise SystemExit(0)
lock = root / 'Package.resolved'; data = json.loads(lock.read_text())
if (root / 'drift-pin').exists(): data['pins'][-1]['state']['revision'] = '0' * 40
if (root / 'drop-sdk-pin').exists(): data['pins'] = [p for p in data['pins'] if p['identity'] != 'swift-sdk']
if (root / 'duplicate-pin').exists(): data['pins'].append(data['pins'][0].copy())
if data != json.loads(lock.read_text()): lock.write_text(json.dumps(data))
if (root / 'drift-selection').exists():
    selection = root / 'SDKSelection.json'; selected = json.loads(selection.read_text())
    selected['release']['sourceSHA256'] = '0' * 64
    selection.write_text(json.dumps(selected))
if (root / 'drift-dependency').exists():
    (root / '.build/checkouts/swift-cidr/Sources/Entry.swift').write_text('// Modified during build')
if (root / 'fail-build').exists(): raise SystemExit(1)
binary = output / 'routeobjects-mcp'
binary.write_text('#!/bin/sh\\n# This build-driver fixture must never be executed.\\nexit 99\\n'); binary.chmod(0o755)
''')
        self.binary = self.root / '.build/debug/routeobjects-mcp'
        self.receipt = self.binary.with_name(self.binary.name + '.build-receipt.json')

    def save_configuration(self):
        (self.root / 'Package.resolved').write_text(json.dumps(self.lock) + '\n')
        (self.root / 'SDKSelection.json').write_text(json.dumps(self.selection) + '\n')
        (self.root / '.build/workspace-state.json').write_text(json.dumps(self.state) + '\n')
        (self.root / 'resolved-workspace-template.json').write_text(json.dumps(self.state) + '\n')

    def run_script(self, name, *args, env=None):
        return subprocess.run([sys.executable, str(self.root / 'Scripts' / name), *args],
                              cwd=self.root, env=env or self.env, capture_output=True, text=True)

    def verify(self, *args):
        return self.run_script('verify-dependencies.py', *args)

    def build(self, *args, env=None):
        return self.run_script('build-pilot.py', 'build', *args, env=env)

    def assert_passed(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def assert_rejected(self, result, *, before_compiler=False):
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        if before_compiler:
            self.assertFalse((self.root / 'swift-invocations.jsonl').exists(), result.stdout + result.stderr)
            self.assertFalse(self.receipt.exists())

    def test_fixture_interpreter_path_with_spaces_and_quotes(self):
        directory = self.workspace / "Developer's Tools"
        directory.mkdir()
        interpreter = directory / 'python3'
        interpreter.symlink_to(sys.executable)
        with patch.object(sys, 'executable', str(interpreter)):
            write_python_tool(directory / 'probe', 'import json, sys\nprint(json.dumps(sys.argv[1:]))\n')

        fallback = self.tools / 'probe'
        fallback.write_text('#!/bin/sh\necho fallback\n')
        fallback.chmod(0o755)
        env = dict(self.env, PATH=os.pathsep.join([str(directory), str(self.tools)]))
        args = ['two words', '', "a'b", '$HOME', '*']
        result = subprocess.run(['probe', *args], env=env, capture_output=True, text=True)
        self.assert_passed(result)
        self.assertEqual(json.loads(result.stdout), args)
        interpreter.unlink()
        missing = subprocess.run(['probe'], env=env, capture_output=True, text=True)
        self.assertNotEqual(missing.returncode, 0)
        self.assertEqual(missing.stdout, '')

    def test_reviewed_release_checkout_and_preflight(self):
        self.assert_passed(self.verify())
        (self.root / '.build/workspace-state.json').unlink()
        self.assert_passed(self.verify('--selection-only'))
        self.assert_rejected(self.verify())

    def test_pinned_configure_bootstraps_locked_checkout_without_local_override(self):
        original = (self.root / 'Package.resolved').read_bytes()
        (self.root / '.build/workspace-state.json').unlink()
        self.assert_passed(self.run_script('configure-pilot.py'))
        self.assertEqual((self.root / 'Package.resolved').read_bytes(), original)
        commands = [json.loads(line) for line in (self.root / 'swift-invocations.jsonl').read_text().splitlines()]
        self.assertEqual(commands, [['package', '--force-resolved-versions', 'resolve']])
        self.assert_passed(self.verify())

    def test_pinned_configure_does_not_replace_existing_edit(self):
        self.sdk_entry['state'] = {'name': 'edited', 'path': str(self.sdk)}
        self.save_configuration()
        self.assert_rejected(self.run_script('configure-pilot.py'), before_compiler=True)
        self.assertEqual(json.loads((self.root / '.build/workspace-state.json').read_text()), self.state)

    def test_configure_rejects_local_sdk_path_before_resolve(self):
        (self.root / '.build/workspace-state.json').unlink()
        self.assert_rejected(self.run_script('configure-pilot.py', str(self.sdk)), before_compiler=True)
        env = dict(self.env, ROUTEOBJECTS_MCP_SDK_PATH=str(self.sdk))
        self.assert_rejected(self.run_script('configure-pilot.py', env=env), before_compiler=True)

    def test_configure_rejects_edited_transitive_dependency(self):
        self.state['object']['dependencies'][0]['state'] = {'name': 'edited', 'path': str(self.workspace)}
        self.save_configuration()
        self.assert_rejected(self.run_script('configure-pilot.py'), before_compiler=True)

    def test_configure_failed_resolution_restores_complete_lock(self):
        original = (self.root / 'Package.resolved').read_bytes()
        (self.root / '.build/workspace-state.json').unlink()
        (self.root / 'fail-resolve').touch()
        self.assert_rejected(self.run_script('configure-pilot.py'))
        self.assertEqual((self.root / 'Package.resolved').read_bytes(), original)
        self.assertFalse(self.receipt.exists())

    def test_pinned_revision_matches_official_release(self):
        self.assert_passed(self.verify())
        original = (self.root / 'Package.resolved').read_bytes()
        self.assert_passed(self.build())
        self.assertEqual((self.root / 'Package.resolved').read_bytes(), original)
        receipt = json.loads(self.receipt.read_text())
        self.assertIn('--force-resolved-versions', receipt['build']['arguments'])
        self.assertEqual(receipt['inputs']['sdk']['revision'], PIN)
        self.assertEqual(receipt['inputs']['sdk']['baseRevision'], PIN)
        self.assertEqual(receipt['inputs']['sdk']['selectionMode'], 'pinned')
        self.assertFalse(receipt['inputs']['sdk']['uncommittedMaintenancePatch'])
        self.assertEqual(receipt['inputs']['application']['sdkSelectionSHA256'],
                         hashlib.sha256((self.root / 'SDKSelection.json').read_bytes()).hexdigest())

    def test_pinned_archive_preserves_selection_and_rejects_later_selection_drift(self):
        self.assert_passed(self.build())
        receipt = json.loads(self.receipt.read_text())
        target = receipt['build']['target']
        output = self.root / 'archives'
        # CHANGE: Exercise pinned archive provenance without executing a pretend native binary.
        args = ['--binary', str(self.binary), '--platform', target, '--execution', 'not-run']
        self.assert_passed(self.run_script('archive-pilot.py', *args, '--output', str(output)))
        archive = next(output.glob('*.tar.gz'))
        original_archive = hashlib.sha256(archive.read_bytes()).hexdigest()
        with tarfile.open(archive) as bundle:
            prefix = f'routeobjects-mcp-0.1.0-pilot-{target}'
            metadata = json.load(bundle.extractfile(prefix + '/BUILD-INFO.json'))
            archived_receipt = json.load(bundle.extractfile(prefix + '/BUILD-RECEIPT.json'))
            selected = bundle.extractfile(prefix + '/SDKSelection.json').read()
            licenses = {Path(member.name).parts[2] for member in bundle.getmembers()
                        if member.name.startswith(prefix + '/ThirdPartyLicenses/') and member.isfile()}
        self.assertEqual(selected, (self.root / 'SDKSelection.json').read_bytes())
        self.assertEqual(archived_receipt, receipt)
        self.assertEqual(hashlib.sha256(selected).hexdigest(), receipt['inputs']['application']['sdkSelectionSHA256'])
        self.assertEqual(metadata['sdk']['revision'], PIN)
        self.assertEqual(metadata['sdk']['baseRevision'], PIN)
        self.assertEqual(metadata['sdk']['selectionMode'], 'pinned')
        self.assertEqual(metadata['sdk']['repositoryURL'], UPSTREAM)
        self.assertEqual(metadata['sdk']['baseline'], '1.0.0')
        self.assertEqual(metadata['sdk']['version'], '1.0.0')
        self.assertFalse(metadata['sdk']['uncommittedMaintenancePatch'])
        self.assertFalse(metadata['releaseReady'])
        self.assertEqual(metadata['executionEvidence'], 'not-run')
        self.assertEqual(licenses, {pin['identity'] for pin in self.lock['pins']})
        selection = self.root / 'SDKSelection.json'
        selection.write_bytes(selection.read_bytes() + b'\n')
        rejected_output = self.root / 'rejected-archives'
        result = self.run_script('archive-pilot.py', *args, '--output', str(rejected_output))
        self.assert_rejected(result)
        self.assertIn('differs from the build receipt', result.stderr)
        self.assertEqual(list(rejected_output.glob('*.tar.gz')), [])
        self.assertEqual(hashlib.sha256(archive.read_bytes()).hexdigest(), original_archive)

    def test_wrong_revision_is_rejected_before_compiler(self):
        (self.sdk / '.fixture-HEAD').write_text(WRONG_PIN)
        self.assert_rejected(self.build(), before_compiler=True)

    def test_pinned_dirty_checkout_is_rejected_before_compiler(self):
        (self.sdk / '.fixture-status').write_text(' M Sources/Entry.swift\n')
        self.assert_rejected(self.build(), before_compiler=True)

    def test_checkout_head_checked_for_every_locked_package(self):
        for entry in self.state['object']['dependencies']:
            with self.subTest(checkout=entry['subpath']):
                head = self.sdk.parent / entry['subpath'] / '.fixture-HEAD'
                original = head.read_bytes()
                head.write_text(WRONG_PIN)
                result = self.build()
                self.assert_rejected(result, before_compiler=True)
                self.assertIn('HEAD differs from the selected revision', result.stderr)
                head.write_bytes(original)

    def test_dirty_untracked_and_ignored_dependency_files_are_rejected(self):
        for status in [' M LICENSE', '?? Extra.swift', '!! Ignored.swift']:
            with self.subTest(status=status):
                (self.sdk.parent / 'Yams/.fixture-status').write_text(status + '\n')
                result = self.build()
                self.assert_rejected(result, before_compiler=True)
                self.assertIn('Yams checkout must be clean', result.stderr)

    def test_unreported_source_or_license_change_is_rejected(self):
        for relative in ['swift-cidr/Sources/Entry.swift', 'Yams/LICENSE']:
            with self.subTest(relative=relative):
                path = self.sdk.parent / relative
                original = path.read_bytes()
                path.write_bytes(original.upper())
                result = self.build()
                self.assert_rejected(result, before_compiler=True)
                self.assertIn('File differs from locked Git tree', result.stderr)
                path.write_bytes(original)

    def test_unreported_mode_or_symlink_change_is_rejected(self):
        source = self.sdk.parent / 'swift-cidr/Sources/Entry.swift'
        source.chmod(0o755)
        self.assert_rejected(self.build(), before_compiler=True)
        source.rename(self.workspace / 'Entry.swift')
        source.symlink_to(self.workspace / 'Entry.swift')
        self.assert_rejected(self.build(), before_compiler=True)

    def test_dependency_change_during_build_prevents_receipt(self):
        (self.root / 'drift-dependency').touch()
        result = self.build()
        self.assert_rejected(result)
        self.assertIn('File differs from locked Git tree', result.stderr)
        self.assertFalse(self.receipt.exists())

    def test_pinned_wrong_origin_and_edit_are_rejected(self):
        self.sdk_entry['packageRef']['location'] = FORK
        self.save_configuration()
        self.assert_rejected(self.build(), before_compiler=True)
        self.sdk_entry['packageRef']['location'] = UPSTREAM
        self.sdk_entry['state'] = {'name': 'edited', 'path': str(self.sdk)}
        self.save_configuration()
        self.assert_rejected(self.build(), before_compiler=True)

    def test_pinned_local_override_is_rejected(self):
        result = self.run_script('build-pilot.py', '--sdk-path', str(self.sdk), 'build')
        self.assert_rejected(result, before_compiler=True)
        environment = dict(self.env, ROUTEOBJECTS_MCP_SDK_PATH=str(self.sdk))
        self.assert_rejected(self.build(env=environment), before_compiler=True)

    def test_pinned_missing_pin_is_rejected_before_compiler(self):
        self.lock['pins'] = [p for p in self.lock['pins'] if p['identity'] != 'swift-sdk']
        self.save_configuration()
        self.assert_rejected(self.build(), before_compiler=True)

    def test_duplicate_sdk_pin_is_rejected_before_compiler(self):
        self.lock['pins'].append(next(p for p in self.lock['pins'] if p['identity'] == 'swift-sdk').copy())
        self.save_configuration()
        self.assert_rejected(self.build(), before_compiler=True)

    def test_invalid_pinned_revision_is_rejected_before_compiler(self):
        self.selection['release']['revision'] = 'main'
        self.save_configuration()
        self.assert_rejected(self.build(), before_compiler=True)

    def test_json_only_pin_change_is_rejected_before_cached_manifest_can_build(self):
        self.selection['release']['revision'] = WRONG_PIN
        self.save_configuration()
        self.assert_rejected(self.build(), before_compiler=True)

    def test_manifest_only_pin_change_is_rejected_before_compiler(self):
        manifest = self.root / 'Package.swift'
        manifest.write_text(manifest.read_text().replace('1.0.0', '1.0.0-rc.1'))
        self.assert_rejected(self.build(), before_compiler=True)

    def test_ambiguous_manifest_pin_is_rejected_before_compiler(self):
        manifest = self.root / 'Package.swift'
        manifest.write_text(manifest.read_text() * 2)
        self.assert_rejected(self.build(), before_compiler=True)

    def test_pinned_workspace_cannot_select_checkout_outside_build_directory(self):
        outside = self.workspace / 'outside-sdk'
        shutil.copytree(self.sdk, outside)
        for subpath in [str(outside), '../../../outside-sdk']:
            with self.subTest(subpath=subpath):
                self.sdk_entry['subpath'] = subpath
                self.save_configuration()
                self.assert_rejected(self.build(), before_compiler=True)

    def test_unapproved_sdk_source_and_lock_are_rejected(self):
        for target in ['Sources/Entry.swift', 'Package.resolved']:
            with self.subTest(target=target):
                path = self.sdk / target
                original = path.read_bytes()
                path.write_bytes(original + b'\n')
                self.assert_rejected(self.build(), before_compiler=True)
                path.write_bytes(original)

    def test_semver_lock_must_match_release_even_with_a_fresh_digest(self):
        pin = next(p for p in self.lock['pins'] if p['identity'] == 'swift-sdk')
        for field, variant in [('version', '1.0.0-rc.1'), ('revision', WRONG_PIN), ('version', None)]:
            with self.subTest(field=field, variant=variant):
                pin['state'] = {'version': '1.0.0', 'revision': PIN}
                if variant is None:
                    del pin['state'][field]
                else:
                    pin['state'][field] = variant
                self.selection['applicationLockSHA256'] = hashlib.sha256((json.dumps(self.lock) + '\n').encode()).hexdigest()
                self.save_configuration()
                self.assert_rejected(self.verify('--selection-only'))
                self.assert_rejected(self.build(), before_compiler=True)

    def test_transitive_pin_drift_is_rejected_before_compilation(self):
        self.lock['pins'][-1]['state']['revision'] = WRONG_PIN
        self.save_configuration()
        self.assert_rejected(self.build(), before_compiler=True)

    def test_workspace_rejects_transitive_version_drift(self):
        self.state['object']['dependencies'][-1]['state']['checkoutState']['version'] = '0.0.1'
        self.save_configuration()
        self.assert_rejected(self.build(), before_compiler=True)

    def test_workspace_rejects_redirected_sdk_directory(self):
        outside = self.workspace / 'outside-sdk'
        self.sdk.rename(outside)
        self.sdk.symlink_to(outside, target_is_directory=True)
        self.assert_rejected(self.build(), before_compiler=True)

    def test_pinned_lock_drift_never_receives_receipt(self):
        for marker in ['drift-pin', 'drop-sdk-pin', 'duplicate-pin']:
            with self.subTest(marker=marker):
                original = (self.root / 'Package.resolved').read_bytes()
                (self.root / marker).touch()
                self.assert_rejected(self.build())
                self.assertFalse(self.receipt.exists())
                self.assertEqual((self.root / 'Package.resolved').read_bytes(), original)
                (self.root / marker).unlink()

    def test_failed_rebuild_invalidates_receipt_and_restores_lock(self):
        original = (self.root / 'Package.resolved').read_bytes()
        self.assert_passed(self.build())
        self.assertTrue(self.receipt.exists())
        (self.root / 'fail-build').touch()
        self.assert_rejected(self.build())
        self.assertFalse(self.receipt.exists())
        self.assertEqual((self.root / 'Package.resolved').read_bytes(), original)

    def test_selection_change_during_build_never_receives_receipt(self):
        original = (self.root / 'Package.resolved').read_bytes()
        (self.root / 'drift-selection').touch()
        self.assert_rejected(self.build())
        self.assertFalse(self.receipt.exists())
        self.assertEqual((self.root / 'Package.resolved').read_bytes(), original)


if __name__ == '__main__':
    unittest.main()
