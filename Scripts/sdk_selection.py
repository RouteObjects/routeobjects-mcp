"""Verify the official SDK release and the full locked SwiftPM dependency graph."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess

from pilot_provenance import ProvenanceError, require, sha256, source_digest


URL = 'https://github.com/modelcontextprotocol/swift-sdk.git'
VERSION = '1.0.0'
REVISION = 'b91d1f08f156dafb5028e59f652b02a2ead029fa'


def load_selection(root):
    selection = json.loads((root / 'SDKSelection.json').read_bytes())
    require(selection.get('schemaVersion') == 2 and 'maintenance' not in selection,
            'Expected the released SDK selection.')
    release = selection['release']
    require((release['repositoryURL'], release['version'], release['revision']) == (URL, VERSION, REVISION),
            'Review SDK release changes separately.')
    # The SwiftPM declaration must be literal so a cached manifest cannot hide a changed pin.
    declarations = re.findall(r'^\s*\.package\(url:\s*"([^"]*?/swift-sdk(?:\.git)?)",\s*exact:\s*"([^"]+)"\),?\s*$',
                              (root / 'Package.swift').read_text(), re.MULTILINE)
    require(declarations == [(URL, VERSION)], 'Expected exactly one official Swift SDK release in Package.swift.')
    for digest in [release['sourceSHA256'], release['lockfileSHA256'], selection['applicationLockSHA256']]:
        require(isinstance(digest, str) and re.fullmatch('[0-9a-f]{64}', digest), 'Invalid reviewed digest.')
    return selection


def verify_lock(root, selection):
    lock = root / 'Package.resolved'
    require(sha256(lock) == selection['applicationLockSHA256'], 'Application lock differs from reviewed selection.')
    pins_list = json.loads(lock.read_bytes())['pins']
    pins = {pin['identity']: pin for pin in pins_list}
    require(len(pins_list) == len(pins) == 11, 'Review the complete eleven-package dependency graph.')
    for identity, version in {'swift-cidr': '0.8.1', 'swift-log': '1.6.2', 'swift-system': '1.4.0'}.items():
        require(pins.get(identity, {}).get('state', {}).get('version') == version, f'Unexpected {identity} version.')
    for pin in pins.values():
        require(pin['kind'] == 'remoteSourceControl' and re.fullmatch('[0-9a-f]{40}', pin['state']['revision']),
                'Expected an exact remote dependency revision.')
    sdk = pins.get('swift-sdk', {})
    require(sdk.get('location') == URL and sdk.get('state') == {'revision': REVISION, 'version': VERSION},
            'SDK lock must contain the official version and exact revision.')
    return pins


def checkout_paths(scratch, pins):
    """Resolve actual SwiftPM checkout names, including Yams on case-sensitive filesystems."""
    state = scratch / 'workspace-state.json'
    require(state.is_file(), 'Configure dependencies before building.')
    dependencies = json.loads(state.read_bytes())['object']['dependencies']
    checkouts = scratch / 'checkouts'
    require(checkouts.is_dir() and not checkouts.is_symlink(), 'Missing or redirected SwiftPM checkouts.')
    paths = {}
    for dependency in dependencies:
        ref = dependency['packageRef']
        identity = ref['identity']
        require(identity in pins and identity not in paths, 'Unexpected or duplicate workspace identity.')
        pin = pins[identity]
        require(ref['location'] == pin['location'] and ref['kind'] == pin['kind'],
                f'Unexpected {identity} checkout repository.')
        selected = dependency['state']
        require(selected['name'] == 'sourceControlCheckout' and selected['checkoutState'] == pin['state'],
                f'Unexpected {identity} checkout state or local edit.')
        subpath = dependency['subpath']
        require(subpath == Path(subpath).name and subpath.lower() == identity and identity not in ('', '.', '..'),
                'Unsafe checkout subpath.')
        path = checkouts / subpath
        require(path.is_dir() and not path.is_symlink(), f'Missing or redirected {identity} checkout.')
        paths[identity] = path
    require(paths.keys() == pins.keys(), 'SwiftPM workspace is missing locked packages.')
    return paths


def _git(checkout, *args):
    # Only inspect the locked commit. Neither refresh the index nor follow local replace refs.
    env = dict(os.environ, GIT_NO_REPLACE_OBJECTS='1', GIT_OPTIONAL_LOCKS='0')
    try:
        return subprocess.check_output(['git', '-C', str(checkout), *args], env=env)
    except subprocess.CalledProcessError as error:
        raise ProvenanceError(f'Cannot verify {checkout.name} checkout.') from error


def _blobs(checkout, revision):
    for entry in _git(checkout, 'ls-tree', '-r', '-z', revision).split(b'\0'):
        if entry:
            header, name = entry.split(b'\t', 1)
            mode, kind, oid = header.split()
            require(kind == b'blob', f'Unexpected Git object in {checkout.name}.')
            yield os.fsdecode(name), mode, oid.decode('ascii')


def _verify_blob(path, mode, oid):
    # A clean Git status can miss assume-unchanged, skip-worktree and stat-cache drift.
    # Compare the actual bytes to the locked Git blob, including symlink text without following it.
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode):
        actual_mode, data = b'120000', os.readlink(bytes(path))
    else:
        require(stat.S_ISREG(info.st_mode), f'Unexpected file type in checkout: {path}')
        actual_mode = b'100755' if info.st_mode & stat.S_IXUSR else b'100644'
        data = path.read_bytes()
    # The locked repositories use Git's SHA-1 object format. Receipts still use SHA-256.
    blob = hashlib.sha1(f'blob {len(data)}\0'.encode(), usedforsecurity=False)
    blob.update(data)
    require(actual_mode == mode and blob.hexdigest() == oid, f'File differs from locked Git tree: {path}')
    return data


def _verify_checkout(checkout, revision):
    top, head = _git(checkout, 'rev-parse', '--show-toplevel', '--verify', 'HEAD').splitlines()
    require(Path(os.fsdecode(top)).resolve() == checkout.resolve(), f'Unexpected {checkout.name} Git root.')
    require(head.decode('ascii') == revision, f'{checkout.name} HEAD differs from the selected revision.')
    status = _git(checkout, 'status', '--porcelain', '--untracked-files=all', '--ignored')
    require(not status, f'Pinned {checkout.name} checkout must be clean.')
    for name, mode, oid in _blobs(checkout, revision):
        _verify_blob(checkout / name, mode, oid)


def copy_dependency_licenses(checkout, revision, target):
    """Copy only pinned root notices and verify the bytes staged for the archive."""
    target.mkdir()
    for name, mode, oid in _blobs(checkout, revision):
        if '/' not in name and name.lower().startswith(('license', 'notice')):
            require(mode == b'100644', f'Expected regular license file for {checkout.name}.')
            output = target / name
            output.write_bytes(_verify_blob(checkout / name, mode, oid))
            _verify_blob(output, mode, oid)
    require(any(target.iterdir()), f'Missing license for {checkout.name}')


def verify_sdk(root, selection, sdk_path=None, scratch_path=None, *, selection_only=False):
    """Return the validated checkout without resolving dependencies or editing Git state."""
    require(sdk_path is None and 'ROUTEOBJECTS_MCP_SDK_PATH' not in os.environ,
            'Pinned SDK selection rejects local SDK overrides.')
    pins = verify_lock(root, selection)
    if selection_only:
        return None
    paths = checkout_paths(scratch_path or root / '.build', pins)
    sdk = paths['swift-sdk']
    release = selection['release']
    require(source_digest(sdk) == release['sourceSHA256'], 'SDK source differs from reviewed selection.')
    require(sha256(sdk / 'Package.resolved') == release['lockfileSHA256'], 'SDK lock differs from reviewed selection.')
    for identity, path in paths.items():
        _verify_checkout(path, pins[identity]['state']['revision'])
    return sdk
