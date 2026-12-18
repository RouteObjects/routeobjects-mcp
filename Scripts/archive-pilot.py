#!/usr/bin/env python3
"""Package a local pilot, with source identity, dependency inventory and licenses.

This does not publish, sign, notarize, or assert qualification on another host.
"""
import argparse
import hashlib
import json
import pathlib
import platform
import shutil
import subprocess
import tarfile
import tempfile

from pilot_provenance import ProvenanceError, receipt_path, require, sha256, validate_receipt
from sdk_selection import checkout_paths, copy_dependency_licenses, load_selection, verify_sdk

# The opt-in NetClaw installer bounds the extracted executable, independently of compression.
NETCLAW_MAX_BYTES = 64 * 1024 * 1024


def portable_member(member):
    """Keep builder accounts and restrictive local umasks out of the distribution."""
    require(member.isdir() or member.isfile(), 'Archive members must be directories or regular files.')
    member.uid = member.gid = 0
    member.uname = member.gname = ''
    member.mode = 0o755 if member.isdir() or member.name.endswith('/bin/routeobjects-mcp') else 0o644
    return member


def verify_notices(directory):
    require(directory.is_dir() and not directory.is_symlink(), 'Missing third-party notices.')
    files = sorted(directory.iterdir())
    manifest = directory / 'SHA256SUMS'
    require(manifest in files and len(files) > 1 and all(
        path.is_file() and not path.is_symlink() for path in files), 'Invalid third-party notice inventory.')
    expected = ''.join(f'{sha256(path)}  {path.name}\n' for path in files if path != manifest)
    require(manifest.read_bytes() == expected.encode(), 'Third-party notices differ from SHA256SUMS.')
    return sha256(manifest)


root = pathlib.Path(__file__).resolve().parents[1]
p = argparse.ArgumentParser()
p.add_argument('--binary', type=pathlib.Path, required=True)
p.add_argument('--receipt', type=pathlib.Path, help='Build receipt; defaults to the executable sibling .build-receipt.json.')
p.add_argument('--sdk-path', type=pathlib.Path)
p.add_argument('--platform', required=True, choices=['macos-arm64','macos-x86_64','linux-arm64','linux-x86_64'])
p.add_argument('--execution', required=True, choices=['native','emulated','not-run'])
p.add_argument('--output', type=pathlib.Path, default=root / 'artifacts')
p.add_argument('--netclaw', action='store_true', help='Require the extracted binary to fit the 64 MiB NetClaw importer.')
a = p.parse_args()
binary = a.binary.resolve(strict=True)
if a.netclaw and not 0 < binary.stat().st_size <= NETCLAW_MAX_BYTES:
    p.error(f'NetClaw requires a 1–{NETCLAW_MAX_BYTES} byte executable, got {binary.stat().st_size} bytes.')
notices_digest = verify_notices(root / 'ThirdPartyNotices')
selection = load_selection(root)
# CHANGE: Pinned archives must use the selected immutable checkout, never a sibling development edit.
sdk = verify_sdk(root, selection, a.sdk_path)
receipt_file = a.receipt.resolve() if a.receipt else receipt_path(binary)
try:
    receipt, receipt_digest = validate_receipt(receipt_file, binary, root, sdk, a.platform)
except ProvenanceError as error:
    p.error(str(error))
a.output.mkdir(parents=True, exist_ok=True)
name = f'routeobjects-mcp-0.1.0-pilot-{a.platform}'
archive = a.output / (name + '.tar.gz')
require(not archive.exists(), 'Archive exists: use a fresh output directory to preserve prior evidence.')
file_description = subprocess.check_output(['file', '-b', str(binary)], text=True).strip()
architecture = 'arm64' if a.platform.endswith('arm64') else 'x86_64'
require(any(x in file_description for x in (['arm64','aarch64'] if architecture == 'arm64' else ['x86_64','x86-64'])), file_description)
if a.execution == 'native':
    require(platform.machine() in (['arm64','aarch64'] if architecture == 'arm64' else ['x86_64','AMD64']), 'Native architecture mismatch.')
    require(('macos' if platform.system() == 'Darwin' else platform.system().lower()) == a.platform.split('-')[0], 'Native platform mismatch.')
if a.execution != 'not-run':
    require(subprocess.check_output([str(binary), '--version'], text=True) == 'routeobjects-mcp 0.1.0\n', 'Executable version mismatch.')
build_inputs = receipt['inputs']
manifest = {
    'name':'routeobjects-mcp', 'version':'0.1.0', 'channel':'local-pilot', 'releaseReady':False,
    # CHANGE: Build claims come from the verified receipt, never the packaging host's current source/toolchain.
    'target':a.platform, 'executionEvidence':a.execution, 'sourceSHA256':build_inputs['application']['sourceSHA256'],
    'lockfileSHA256':build_inputs['application']['lockfileSHA256'],
    'buildHost':receipt['build']['host'], 'swift':receipt['build']['swift'], 'build':receipt['build'],
    'noticesManifestSHA256': notices_digest, 'binaryBytes': binary.stat().st_size,
    'binarySHA256':receipt['binary']['sha256'], 'binaryFormat':file_description,
    'sdk':{'baseline':selection['release']['version'], **build_inputs['sdk']},
    'dependencies':build_inputs['dependencies'], 'buildReceiptSHA256':receipt_digest,
}
with tempfile.TemporaryDirectory(prefix='cidr-archive-') as temporary:
    destination = pathlib.Path(temporary) / name
    (destination / 'bin').mkdir(parents=True)
    shutil.copy2(binary, destination / 'bin/routeobjects-mcp')
    (destination / 'bin/routeobjects-mcp').chmod(0o755)
    # CHANGE: Recheck the bytes actually archived, catching changes after the first validation.
    require(sha256(destination / 'bin/routeobjects-mcp') == receipt['binary']['sha256'], 'Executable changed while preparing the archive.')
    shutil.copy2(receipt_file, destination / 'BUILD-RECEIPT.json')
    require(sha256(destination / 'BUILD-RECEIPT.json') == manifest['buildReceiptSHA256'], 'Build receipt changed while preparing the archive.')
    for filename in ['README.md','CONTRACTS.md','LICENSE','Package.resolved','SDKSelection.json']:
        shutil.copy2(root / filename, destination / filename)
    shutil.copytree(root / 'Docs', destination / 'Docs')
    shutil.copytree(root / 'ThirdPartyNotices', destination / 'ThirdPartyNotices')
    require(verify_notices(destination / 'ThirdPartyNotices') == notices_digest,
            'Third-party notices changed while preparing the archive.')
    (destination / 'BUILD-INFO.json').write_text(json.dumps(manifest,indent=2)+'\n')
    licenses = destination / 'ThirdPartyLicenses'
    licenses.mkdir()
    sources = checkout_paths(root / '.build', {pin['identity']: pin for pin in build_inputs['dependencies']})
    for pin in build_inputs['dependencies']:
        copy_dependency_licenses(sources[pin['identity']], pin['state']['revision'], licenses / pin['identity'])
    require(sha256(destination / 'Package.resolved') == build_inputs['application']['lockfileSHA256'], 'Dependency lock changed while preparing the archive.')
    require(sha256(destination / 'SDKSelection.json') == build_inputs['application']['sdkSelectionSHA256'], 'SDK selection changed while preparing the archive.')
    validate_receipt(receipt_file, binary, root, sdk, a.platform)
    require(verify_sdk(root, selection, a.sdk_path) == sdk, 'Dependency checkout changed during packaging.')
    # Check the actual tar member before making the final archive visible.
    with tempfile.TemporaryDirectory(dir=a.output) as staging:
        pending = pathlib.Path(staging) / archive.name
        with tarfile.open(pending, 'w:gz') as tar:
            tar.add(destination, arcname=name, filter=portable_member)
        with tarfile.open(pending, 'r:gz') as tar:
            member = tar.getmember(name + '/bin/routeobjects-mcp')
            require(member.isfile() and member.size == manifest['binaryBytes'], 'Archived binary size changed.')
            if a.netclaw:
                require(0 < member.size <= NETCLAW_MAX_BYTES, 'Archived executable exceeds the NetClaw limit.')
            with tar.extractfile(member) as stream:
                require(hashlib.sha256(stream.read()).hexdigest() == manifest['binarySHA256'],
                        'Archived binary differs from the build receipt.')
        pending.rename(archive)
checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
(archive.parent / (archive.name + '.sha256')).write_text(f'{checksum}  {archive.name}\n')
print(json.dumps({'archive':str(archive),'sha256':checksum,'releaseReady':False},indent=2))
