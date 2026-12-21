#!/usr/bin/env python3
"""Build the exact published SDK and reject any changes to the dependency lock."""
import argparse
import json
import os
import pathlib
import subprocess
import sys

from pilot_provenance import host, inputs, receipt_path, require, target, write_receipt
from sdk_selection import load_selection, verify_sdk

root = pathlib.Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument('--sdk-path', type=pathlib.Path)
parser.add_argument('command', choices=['build', 'test'])
parser.add_argument('--configuration', choices=['debug', 'release'], default='debug')
parser.add_argument('--static-swift-stdlib', action='store_true')
parser.add_argument('--linker-strip-all', action='store_true',
                    help='Omit symbols during a Linux Release build; the receipt records the linker option.')
parser.add_argument('--netclaw-linux-size', action='store_true',
                    help='Optimize the stripped Linux x86-64 pilot for the NetClaw binary limit with LLD.')
parser.add_argument('--arch', choices=['arm64', 'x86_64'])
args = parser.parse_args()
if args.linker_strip_all and (args.command != 'build' or args.configuration != 'release'
                             or host()['system'] != 'Linux'):
    parser.error('--linker-strip-all requires a Linux Release build.')
if args.netclaw_linux_size and not (args.linker_strip_all and args.static_swift_stdlib
                                     and target(args.arch) == 'linux-x86_64'):
    parser.error('--netclaw-linux-size requires a Linux x86-64 Release build with --static-swift-stdlib --linker-strip-all.')
selection = load_selection(root)
sdk = verify_sdk(root, selection, args.sdk_path)
lock_path = root / 'Package.resolved'
original = lock_path.read_bytes()
inputs_before = inputs(root, sdk)
environment = os.environ.copy()
options = ['--force-resolved-versions', '-c', args.configuration]
if args.arch:
    # CHANGE: Cross-build explicitly without changing the canonical dependency graph.
    options.extend(['--arch', args.arch])
if args.command == 'build' and args.configuration == 'release' and host()['system'] == 'Darwin':
    # Mach-O debug maps embed the builder's absolute source and object paths.
    # Omit them at link time so the receipt hashes the final executable.
    options.extend(['-Xlinker', '-S'])
if args.static_swift_stdlib:
    options.append('--static-swift-stdlib')
if args.linker_strip_all:
    # CHANGE: Reduce distribution size at link time so the receipt binds final bytes, without post-build stripping.
    options.extend(['-Xlinker', '--strip-all'])
if args.netclaw_linux_size:
    # This CLI loads no plugins. Keep sections referenced through start/stop
    # symbols during garbage collection. Without them, --version can succeed
    # even though Swift crashes when decoding the first MCP request.
    options.extend(['-Xswiftc', '-Osize', '-Xswiftc', '-use-ld=lld',
                    '-Xswiftc', '-Xfrontend', '-Xswiftc', '-function-sections',
                    '-Xcc', '-Oz', '-Xcc', '-ffunction-sections', '-Xcc', '-fdata-sections',
                    '-Xlinker', '--gc-sections', '-Xlinker', '--icf=safe',
                    '-Xlinker', '--no-export-dynamic', '-Xlinker', '-z', '-Xlinker', 'nostart-stop-gc',
                    '-Xlinker', '-z', '-Xlinker', 'pack-relative-relocs'])
command = ['swift', args.command, *options]
if args.command == 'build':
    command.extend(['--product', 'routeobjects-mcp'])
receipt = None
binary = None
code = 1
try:
    if args.command == 'build':
        # CHANGE: SwiftPM selects the target output directory; never certify an arbitrary supplied binary.
        bin_path = subprocess.check_output(
            ['swift', 'build', *options, '--show-bin-path'], cwd=root, env=environment, text=True).strip()
        binary = pathlib.Path(bin_path) / 'routeobjects-mcp'
        receipt = receipt_path(binary)
        receipt.unlink(missing_ok=True)
        build = {
            'configuration': args.configuration,
            'arguments': command[1:],
            'requestedArchitecture': args.arch,
            'staticSwiftStdlib': args.static_swift_stdlib,
            'target': target(args.arch),
            'swift': subprocess.check_output(['swift', '--version'], text=True, stderr=subprocess.STDOUT).strip(),
            # CHANGE: This is the compiler's default, not SwiftPM's selected architecture/deployment target.
            'compilerDefaultTarget': json.loads(subprocess.check_output(['swift', '-print-target-info'], text=True))['target'],
            'host': host(),
        }
    code = subprocess.run(command, cwd=root, env=environment).returncode
    require(lock_path.read_bytes() == original, 'Dependency lock changed during build.')
finally:
    if not lock_path.is_file() or lock_path.read_bytes() != original:
        lock_path.write_bytes(original)
require(inputs(root, sdk) == inputs_before, 'Source, SDK revision, or lock changed during build; retry with a stable checkout.')
require(load_selection(root) == selection, 'SDK selection changed during build.')
require(verify_sdk(root, selection, args.sdk_path) == sdk, 'SDK checkout changed during build.')
if code == 0 and receipt is not None:
    require(binary.is_file(), 'Successful build did not produce the executable.')
    write_receipt(receipt, binary, inputs_before, build)
    print(f'Build receipt: {receipt}', flush=True)
print(f'Locked graph retained; SDK source SHA-256: {inputs_before["sdk"]["sourceSHA256"]}', flush=True)
sys.exit(code)
