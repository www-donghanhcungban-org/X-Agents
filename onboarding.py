"""Desktop handoff from one verified Oracle account to the local OCI worker."""
import configparser
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def write_once(path, data):
    # Never truncate an existing key or profile, even on concurrent runs.
    with tempfile.NamedTemporaryFile(dir=path.parent) as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
        os.link(f.name, path)


def command(*args):
    return subprocess.check_output(args, stderr=subprocess.DEVNULL)


def signing_key(folder):
    key = folder / 'api.pem'
    public = folder / 'api_public.pem'
    if not key.exists():
        if public.exists():
            raise ValueError('Missing original signing key. Check the key directory.')
        write_once(key, command('openssl', 'genrsa', '2048'))
    if key.is_symlink() or key.stat().st_mode & 0o077:
        raise ValueError('Check private key permissions')
    pub = command('openssl', 'rsa', '-in', key, '-pubout')
    if not public.exists():
        write_once(public, pub)
    if public.read_bytes() != pub:
        raise ValueError('Signing keys do not match')
    der = command('openssl', 'rsa', '-in', key, '-pubout', '-outform', 'DER')
    return key, public, hashlib.md5(der, usedforsecurity=False).digest().hex(':')


def ssh_key(folder):
    key = folder / 'vps_ed25519'
    public = key.with_suffix('.pub')
    if not key.exists() and not public.exists():
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            generated = Path(tmp) / 'ssh'
            command('ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', 'oci-vps', '-f', generated)
            write_once(key, generated.read_bytes())
    if key.is_symlink() or not key.exists() or key.stat().st_mode & 0o077:
        raise ValueError('Check SSH private key and permissions')
    pub = command('ssh-keygen', '-y', '-P', '', '-f', key)
    if not public.exists():
        write_once(public, pub)
    if public.read_bytes().split()[:2] != pub.split()[:2]:
        raise ValueError('SSH keys do not match')
    return public


def profile_data(preview, fingerprint):
    import re
    cfg = configparser.ConfigParser(interpolation=None)
    try:
        cfg.read_string(preview)
    except configparser.Error:
        raise ValueError('Invalid OCI configuration preview') from None
    fields = cfg.defaults()
    if fields.get('fingerprint', '').lower() != fingerprint:
        raise ValueError('Oracle fingerprint differs from the generated public key')
    for name in ('user', 'tenancy'):
        if not re.fullmatch(r'ocid1\.' + name + r'\.[A-Za-z0-9._-]+', fields.get(name, '')):
            raise ValueError('Invalid ' + name + ' OCID')
    if not re.fullmatch('[a-z0-9-]+', fields.get('region', '')):
        raise ValueError('Invalid region')
    return '[DEFAULT]\n' + ''.join(k + '=' + fields[k] + '\n'
                                   for k in ('user', 'tenancy', 'region', 'fingerprint'))


def install_profile(path, preview, key, fingerprint):
    data = profile_data(preview, fingerprint)
    write_once(path, (data + 'key_file=' + str(key) + '\n').encode())


def setup(root, folder, profile_path, *, read_preview=None, approve=None):
    import worker
    root, folder, profile_path = map(Path, (root, folder, profile_path))
    path = root / 'config.json'
    if (root / 'state.json').exists():
        raise ValueError('Existing VPS job. Use worker.py --reconcile or resume the existing job.')
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if folder.is_symlink() or folder.stat().st_mode & 0o077:
        raise ValueError('Use a private key directory with mode 0700')
    if not profile_path.exists():
        key, pub, fingerprint = signing_key(folder)
        print('Oracle Console → My profile → API keys → Add API key. Upload only', pub)
        print('Fingerprint', fingerprint)
        print('Paste the [DEFAULT] configuration preview here. Finish with a blank line.')
        if read_preview is None:
            lines = []
            while line := input().strip():
                lines.append(line)
            preview = '\n'.join(lines)
        else:
            preview = read_preview(pub, fingerprint)
            if preview is None:
                return
        profile_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        install_profile(profile_path, preview, key, fingerprint)
    if not path.exists():
        config = json.loads(Path(__file__).with_name('config.example.json').read_text())
        config['ssh_public_key_file'] = str(ssh_key(folder))
        write_once(path, json.dumps(config, indent=2).encode())
    script = Path(__file__).with_name('worker.py').resolve()
    args = [sys.executable, str(script), '--config', str(path)]
    subprocess.run(args + ['--prepare-existing'], check=True)
    prepared = json.loads(path.read_text())
    print('Review OCI pricing, region, subnet, image, key and remaining allowance in Console.')
    print('Requested OCPU, RAM GB, disk GB:', *(prepared[k] for k in ('ocpus', 'memory_gb', 'boot_gb')))
    print('SSH public key:', prepared['ssh_public_key_file'])
    accepted = approve(prepared) if approve else input('Type APPLY to confirm the plan and cost and start the worker, or Enter to stop: ').strip() == 'APPLY'
    if not accepted:
        return
    if json.loads(path.read_text()) != prepared or (root / 'state.json').exists():
        raise ValueError('Configuration or job changed during review')
    prepared[worker.modes.MODES[prepared['mode']]['confirm']] = True
    worker.save(path, prepared)
    subprocess.run(args + ['--apply'], check=True)
