#!/usr/bin/env python3
"""Exercise the real build/archive drivers with isolated fake compiler processes.

These tests validate provenance enforcement, not a native Swift build or platform
qualification. They never read or modify the real build directory or SDK checkout.
"""
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest

if __package__:
    from .test_sdk_selection import prepare_checkout_fixture, write_python_tool
else:
    from test_sdk_selection import prepare_checkout_fixture, write_python_tool


PROJECT = Path(__file__).resolve().parents[2]
BASE = 'b91d1f08f156dafb5028e59f652b02a2ead029fa'
UPSTREAM = 'https://github.com/modelcontextprotocol/swift-sdk.git'


class ProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='cidr-provenance-test-')
        self.addCleanup(self.temporary.cleanup)
        self.workspace = Path(self.temporary.name)
        self.root = self.workspace / 'routeobjects-mcp'
        self.sdk = self.root / '.build/checkouts/swift-sdk'
        self.tools = self.workspace / 'tools'
        for path in [self.root / 'Scripts', self.root / 'Sources', self.root / 'Docs',
                     self.root / 'ThirdPartyNotices', self.root / '.build/debug', self.sdk / 'Sources', self.tools]:
            path.mkdir(parents=True)
        for name in ['build-pilot.py', 'archive-pilot.py', 'pilot_provenance.py', 'verify-dependencies.py', 'sdk_selection.py']:
            shutil.copy2(PROJECT / 'Scripts' / name, self.root / 'Scripts' / name)
        for directory in [self.root, self.sdk]:
            (directory / 'Package.swift').write_text('// fixture manifest\n')
            (directory / 'Sources/Entry.swift').write_text('// fixture source\n')
            (directory / 'LICENSE').write_text('Fixture license\n')
        (self.root / 'Package.swift').write_text(f'.package(url: "{UPSTREAM}", exact: "1.0.0"),\n')
        shutil.copy2(PROJECT / 'Package.resolved', self.root / 'Package.resolved')
        pins = json.loads((self.root / 'Package.resolved').read_bytes())['pins']
        dependencies = []
        for pin in pins:
            identity = pin['identity']
            subpath = 'Yams' if identity == 'yams' else identity
            checkout = self.root / '.build/checkouts' / subpath
            checkout.mkdir(parents=True, exist_ok=True)
            (checkout / 'LICENSE').write_text('Fixture dependency license\n')
            dependencies.append({
                'packageRef': {k: pin[k] for k in ['identity', 'kind', 'location']},
                'state': {'name': 'sourceControlCheckout', 'checkoutState': pin['state']},
                'subpath': subpath,
            })
        (self.sdk / 'Package.resolved').write_text('{"pins": [], "version": 3}\n')
        state = {'object': {'dependencies': dependencies}}
        (self.root / '.build/workspace-state.json').write_text(json.dumps(state))
        # CHANGE: Fixtures approve their own isolated source; production checks are not bypassed.
        sdk_digest = hashlib.sha256()
        for path in sorted([*self.sdk.glob('Package*.swift'), *self.sdk.glob('Sources/**/*')]):
            if path.is_file():
                sdk_digest.update(path.relative_to(self.sdk).as_posix().encode() + b'\0')
                sdk_digest.update(path.read_bytes() + b'\0')
        selection = {'schemaVersion': 2,
                     'release': {'repositoryURL': UPSTREAM, 'version': '1.0.0', 'revision': BASE,
                                 'sourceSHA256': sdk_digest.hexdigest(),
                                 'lockfileSHA256': hashlib.sha256((self.sdk / 'Package.resolved').read_bytes()).hexdigest()},
                     'applicationLockSHA256': hashlib.sha256((self.root / 'Package.resolved').read_bytes()).hexdigest()}
        (self.root / 'SDKSelection.json').write_text(json.dumps(selection) + '\n')
        for name in ['README.md', 'CONTRACTS.md']:
            (self.root / name).write_text('Fixture documentation\n')
        self.system = 'macos' if platform.system() == 'Darwin' else 'linux'
        self.arch = {'aarch64':'arm64', 'AMD64':'x86_64'}.get(platform.machine(), platform.machine())
        self.target = f'{self.system}-{self.arch}'
        self.env = dict(os.environ, PATH=str(self.tools) + os.pathsep + os.environ['PATH'],
                        FIXTURE_ROOT=str(self.root), FIXTURE_SDK=str(self.sdk), FIXTURE_ARCH=self.arch)
        prepare_checkout_fixture(self.root, self.tools, pins)
        write_python_tool(self.tools / 'file', '''
import json, os, pathlib, sys
root = pathlib.Path(os.environ['FIXTURE_ROOT'])
if (root / 'mutate-license-at-copy').exists():
    (root / '.build/checkouts/Yams/LICENSE').write_text('Replaced dependency license')
if (root / 'mutate-source-at-copy').exists():
    (root / '.build/checkouts/swift-cidr/Sources/Entry.swift').write_text('// Replaced source')
if (root / 'mutate-at-copy').exists():
    with pathlib.Path(sys.argv[-1]).open('a') as output: output.write('# changed after initial validation\\n')
if (root / 'mutate-receipt-at-copy').exists():
    receipt = pathlib.Path(sys.argv[-1] + '.build-receipt.json')
    data = json.loads(receipt.read_text()); data['build']['swift'] = 'Replaced receipt compiler'
    receipt.write_text(json.dumps(data))
print('fixture executable ' + os.environ['FIXTURE_ARCH'])
''')
        write_python_tool(self.tools / 'swift', '''
import hashlib, json, os, pathlib, sys
root = pathlib.Path(os.environ['FIXTURE_ROOT']); sdk = pathlib.Path(os.environ['FIXTURE_SDK'])
args = sys.argv[1:]
if args == ['--version']:
    print('Swift fixture compiler 6.2'); raise SystemExit(0)
if args == ['-print-target-info']:
    print(json.dumps({'target': {'triple': 'fixture-target'}})); raise SystemExit(0)
configuration = args[args.index('-c') + 1]
output = root / '.build' / configuration
output.mkdir(parents=True, exist_ok=True)
if '--show-bin-path' in args:
    print(output); raise SystemExit(0)
if (root / 'fail-build').exists(): raise SystemExit(1)
if (root / 'drift-app').exists(): (root / 'Sources/Entry.swift').write_text('// changed during build\\n')
if (root / 'drift-sdk').exists(): (sdk / 'Sources/Entry.swift').write_text('// changed during build\\n')
binary = output / 'routeobjects-mcp'
source = hashlib.sha256((root / 'Sources/Entry.swift').read_bytes()).hexdigest()
binary.write_text('#!/bin/sh\\n# ' + source + '\\nprintf "routeobjects-mcp 0.1.0\\\\n"\\n')
binary.chmod(0o755)
''')
        self.binary = self.root / '.build/debug/routeobjects-mcp'
        self.receipt = self.binary.with_name(self.binary.name + '.build-receipt.json')
        self.original_lock = (self.root / 'Package.resolved').read_bytes()

    def run_script(self, name, *arguments):
        return subprocess.run([sys.executable, str(self.root / 'Scripts' / name), *arguments],
                              cwd=self.root, env=self.env, text=True, capture_output=True)

    def build(self):
        result = self.run_script('build-pilot.py', 'build')
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertTrue(self.receipt.is_file())
        self.assertEqual((self.root / 'Package.resolved').read_bytes(), self.original_lock)

    def archive(self, target=None):
        return self.run_script('archive-pilot.py', '--binary', str(self.binary), '--platform', target or self.target,
                               '--execution', 'native', '--output', str(self.root / 'artifacts'))

    def assert_rejected(self, result, reason):
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(reason, result.stderr)
        self.assertEqual(list((self.root / 'artifacts').glob('*.tar.gz')), [])

    def test_successful_build_archive_preserves_build_time_metadata(self):
        self.build()
        receipt = json.loads(self.receipt.read_text())
        self.assertEqual(receipt['build']['arguments'], ['build', '--force-resolved-versions', '-c', 'debug', '--product', 'routeobjects-mcp'])
        self.assertEqual(receipt['build']['compilerDefaultTarget'], {'triple': 'fixture-target'})
        self.assertEqual(receipt['inputs']['application']['lockfileSHA256'], hashlib.sha256(self.original_lock).hexdigest())
        # A different/missing compiler on the packaging host must not rewrite build provenance.
        write_python_tool(self.tools / 'swift', 'raise SystemExit("Packager must not invoke Swift")\n')
        result = self.archive()
        self.assertEqual(result.returncode, 0, result.stderr)
        archive = next((self.root / 'artifacts').glob('*.tar.gz'))
        with tarfile.open(archive) as tar:
            prefix = f'routeobjects-mcp-0.1.0-pilot-{self.target}'
            for member in tar.getmembers():
                self.assertTrue(member.isdir() or member.isfile(), member.name)
                self.assertEqual((member.uid, member.gid, member.uname, member.gname),
                                 (0, 0, '', ''), member.name)
                executable_mode = member.isdir() or member.name == prefix + '/bin/routeobjects-mcp'
                self.assertEqual(member.mode, 0o755 if executable_mode else 0o644, member.name)
            metadata = json.load(tar.extractfile(prefix + '/BUILD-INFO.json'))
            archived_receipt = json.load(tar.extractfile(prefix + '/BUILD-RECEIPT.json'))
            executable = tar.extractfile(prefix + '/bin/routeobjects-mcp').read()
            selected = tar.extractfile(prefix + '/SDKSelection.json').read()
            self.assertEqual(tar.extractfile(prefix + '/ThirdPartyLicenses/yams/LICENSE').read(),
                             (self.sdk.parent / 'Yams/LICENSE').read_bytes())
        self.assertEqual(metadata['swift'], 'Swift fixture compiler 6.2')
        self.assertEqual(metadata['build'], receipt['build'])
        self.assertEqual(archived_receipt, receipt)
        self.assertEqual(metadata['binarySHA256'], hashlib.sha256(executable).hexdigest())
        self.assertFalse(metadata['releaseReady'])
        self.assertFalse(metadata['sdk']['uncommittedMaintenancePatch'])
        self.assertEqual(metadata['sdk']['selectionMode'], 'pinned')
        self.assertEqual(hashlib.sha256(selected).hexdigest(), receipt['inputs']['application']['sdkSelectionSHA256'])

    def test_notice_inventory_detects_tampering_and_unlisted_files(self):
        self.build()
        notices = self.root / 'ThirdPartyNotices'
        fixture = notices / 'Fixture.txt'
        original = fixture.read_bytes()
        fixture.write_bytes(b'changed')
        self.assert_rejected(self.archive(), 'Third-party notices differ')
        fixture.write_bytes(original)
        (notices / 'unlisted').write_bytes(b'extra')
        self.assert_rejected(self.archive(), 'Third-party notices differ')

    def test_netclaw_binary_limit_counts_uncompressed_bytes(self):
        self.build()
        args = ('archive-pilot.py', '--binary', str(self.binary), '--platform', self.target,
                '--execution', 'not-run', '--netclaw', '--output', str(self.root / 'artifacts'))
        limit = 64 * 1024 * 1024
        with self.binary.open('ab') as stream:
            stream.truncate(limit + 1)
        self.assert_rejected(self.run_script(*args), '67108865 bytes')
        with self.binary.open('ab') as stream:
            stream.truncate(limit)
        receipt = json.loads(self.receipt.read_text())
        receipt['binary']['sha256'] = hashlib.sha256(self.binary.read_bytes()).hexdigest()
        self.receipt.write_text(json.dumps(receipt))
        result = self.run_script(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        with tarfile.open(next((self.root / 'artifacts').glob('*.tar.gz'))) as tar:
            prefix = f'routeobjects-mcp-0.1.0-pilot-{self.target}'
            self.assertEqual(tar.getmember(prefix + '/bin/routeobjects-mcp').size, limit)
            info = json.load(tar.extractfile(prefix + '/BUILD-INFO.json'))
            self.assertEqual(info['binaryBytes'], limit)
            self.assertEqual(info['noticesManifestSHA256'],
                             hashlib.sha256(tar.extractfile(prefix + '/ThirdPartyNotices/SHA256SUMS').read()).hexdigest())

    def test_missing_receipt_is_rejected(self):
        self.build()
        self.receipt.unlink()
        self.assert_rejected(self.archive(), 'Missing build receipt')

    def test_linux_distribution_receipt_records_linker_stripping(self):
        # CHANGE: Model the Linux host at the process boundary without requiring a Linux compiler for this driver test.
        (self.root / 'Scripts/platform.py').write_text(
            "def system(): return 'Linux'\n"
            "def release(): return 'fixture'\n"
            f"def machine(): return {self.arch!r}\n")
        result = self.run_script('build-pilot.py', 'build', '--configuration', 'release',
                                 '--static-swift-stdlib', '--linker-strip-all')
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.binary = self.root / '.build/release/routeobjects-mcp'
        self.receipt = self.binary.with_name(self.binary.name + '.build-receipt.json')
        receipt = json.loads(self.receipt.read_text())
        self.assertEqual(receipt['build']['arguments'], [
            'build', '--force-resolved-versions', '-c', 'release', '--static-swift-stdlib',
            '-Xlinker', '--strip-all', '--product', 'routeobjects-mcp'])
        self.assertEqual(receipt['postProcessing'], [])
        self.assertEqual(receipt['binary']['sha256'], hashlib.sha256(self.binary.read_bytes()).hexdigest())
        self.assertEqual((self.root / 'Package.resolved').read_bytes(), self.original_lock)
        result = self.archive(f'linux-{self.arch}')
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

    def test_netclaw_size_profile_records_compiler_and_linker_options(self):
        (self.root / 'Scripts/platform.py').write_text(
            "def system(): return 'Linux'\n"
            "def release(): return 'fixture'\n"
            "def machine(): return 'x86_64'\n")
        result = self.run_script('build-pilot.py', 'build', '--configuration', 'release',
                                 '--static-swift-stdlib', '--linker-strip-all', '--netclaw-linux-size')
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = json.loads((self.root / '.build/release/routeobjects-mcp.build-receipt.json').read_text())
        self.assertEqual(receipt['build']['target'], 'linux-x86_64')
        self.assertTrue(receipt['build']['staticSwiftStdlib'])
        self.assertEqual(receipt['build']['arguments'], [
            'build', '--force-resolved-versions', '-c', 'release', '--static-swift-stdlib',
            '-Xlinker', '--strip-all', '-Xswiftc', '-Osize', '-Xswiftc', '-use-ld=lld',
            '-Xswiftc', '-Xfrontend', '-Xswiftc', '-function-sections',
            '-Xcc', '-Oz', '-Xcc', '-ffunction-sections', '-Xcc', '-fdata-sections',
            '-Xlinker', '--gc-sections', '-Xlinker', '--icf=safe',
            '-Xlinker', '--no-export-dynamic', '-Xlinker', '-z', '-Xlinker', 'nostart-stop-gc',
            '-Xlinker', '-z', '-Xlinker', 'pack-relative-relocs',
            '--product', 'routeobjects-mcp'])
        self.assertEqual(receipt['postProcessing'], [])

    def test_netclaw_size_profile_is_restricted_to_stripped_static_linux_x86_release(self):
        for args in (['build'], ['test', '--configuration', 'release'], ['build', '--configuration', 'release'],
                     ['build', '--configuration', 'release', '--static-swift-stdlib'],
                     ['build', '--configuration', 'release', '--static-swift-stdlib',
                      '--linker-strip-all', '--arch', 'arm64']):
            with self.subTest(args=args):
                result = self.run_script('build-pilot.py', *args, '--netclaw-linux-size')
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('requires a Linux', result.stderr)
                self.assertFalse(self.receipt.exists())
                self.assertFalse((self.root / '.build/release/routeobjects-mcp.build-receipt.json').exists())

    def test_linker_stripping_rejects_unsupported_modes_before_build(self):
        for command in [ ['build'], ['test', '--configuration', 'release'] ]:
            with self.subTest(command=command):
                result = self.run_script('build-pilot.py', *command, '--linker-strip-all')
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('requires a Linux Release build', result.stderr)
                self.assertFalse(self.receipt.exists())
                self.assertEqual((self.root / 'Package.resolved').read_bytes(), self.original_lock)
        if platform.system() != 'Linux':
            result = self.run_script('build-pilot.py', 'build', '--configuration', 'release', '--linker-strip-all')
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('requires a Linux Release build', result.stderr)

    def test_old_binary_cannot_receive_new_source_identity(self):
        self.build()
        old_binary = self.binary.read_bytes()
        (self.root / 'Sources/Entry.swift').write_text('// newer source\n')
        self.build()
        self.binary.write_bytes(old_binary)
        self.assert_rejected(self.archive(), 'Executable differs from the build receipt')

    def test_source_sdk_revision_and_lock_drift_are_rejected(self):
        self.build()
        for path in [self.root / 'Sources/Entry.swift', self.sdk / 'Sources/Entry.swift',
                     self.root / 'Package.resolved', self.sdk / 'Package.resolved', self.sdk / '.fixture-HEAD']:
            with self.subTest(path=path.relative_to(self.workspace)):
                original = path.read_bytes()
                path.write_bytes(original + b'\n')
                if path.name == '.fixture-HEAD':
                    path.write_text('b' * 40)
                reason = 'differs from the build receipt'
                if path in [self.root / 'Package.resolved', self.sdk / 'Sources/Entry.swift', self.sdk / 'Package.resolved']:
                    reason = 'differs from reviewed selection'
                elif path == self.sdk / '.fixture-HEAD':
                    reason = 'HEAD differs from the selected revision'
                self.assert_rejected(self.archive(), reason)
                path.write_bytes(original)

    def test_target_mismatch_is_rejected(self):
        self.build()
        other = 'x86_64' if self.arch == 'arm64' else 'arm64'
        self.assert_rejected(self.archive(f'{self.system}-{other}'), 'Archive target differs')

    def test_unsupported_postprocessing_is_rejected(self):
        self.build()
        data = json.loads(self.receipt.read_text())
        data['postProcessing'] = ['strip']
        self.receipt.write_text(json.dumps(data))
        self.assert_rejected(self.archive(), 'Post-build transformations are not supported')

    def test_failed_rebuild_invalidates_previous_receipt_and_restores_lock(self):
        self.build()
        (self.root / 'fail-build').touch()
        result = self.run_script('build-pilot.py', 'build')
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.receipt.exists())
        self.assertEqual((self.root / 'Package.resolved').read_bytes(), self.original_lock)

    def test_changed_sources_during_build_cannot_receive_a_receipt(self):
        for marker in ['drift-app', 'drift-sdk']:
            with self.subTest(marker=marker):
                (self.root / marker).touch()
                result = self.run_script('build-pilot.py', 'build')
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('changed during build', result.stderr)
                self.assertFalse(self.receipt.exists())
                self.assertEqual((self.root / 'Package.resolved').read_bytes(), self.original_lock)
                (self.root / marker).unlink()

    def test_binary_change_before_copy_is_rejected(self):
        self.build()
        (self.root / 'mutate-at-copy').touch()
        self.assert_rejected(self.archive(), 'Executable changed while preparing the archive')

    def test_dependency_license_change_during_packaging_is_rejected(self):
        self.build()
        (self.root / 'mutate-license-at-copy').touch()
        self.assert_rejected(self.archive(), 'File differs from locked Git tree')

    def test_dependency_source_change_during_packaging_is_rejected(self):
        self.build()
        (self.root / 'mutate-source-at-copy').touch()
        self.assert_rejected(self.archive(), 'File differs from locked Git tree')

    def test_receipt_replacement_before_copy_is_rejected(self):
        self.build()
        (self.root / 'mutate-receipt-at-copy').touch()
        self.assert_rejected(self.archive(), 'Build receipt changed while preparing the archive')

    def test_malformed_receipt_is_rejected(self):
        self.build()
        self.receipt.write_text('{"schemaVersion":1}')
        self.assert_rejected(self.archive(), 'Malformed or incomplete build receipt')


if __name__ == '__main__':
    unittest.main()
