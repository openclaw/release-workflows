#!/usr/bin/env python3
"""Delete only the receipt-bound checkout's regular credential files."""
import json
import os
import re
import stat

UUID = r'[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}'
DIRECTORY = re.compile('pqc-checkout-' + UUID)
CREDENTIAL = re.compile('git-credentials-' + UUID + r'\.config', re.I)
FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW

def require(ok, message):
    if not ok:
        raise RuntimeError(message)

def identity(s):
    return [s.st_dev,s.st_ino]

root = os.path.realpath(os.environ['RUNNER_TEMP'])
require(os.path.isabs(root) and '\n' not in root and '\r' not in root, 'invalid runner temp')
rfd = os.open(root,FLAGS)
try:
    rs = os.fstat(rfd)
    require(rs.st_uid == os.geteuid() and not rs.st_mode & 0o022, 'unsafe runner temp')
    raw = os.environ['PQC_CHECKOUT_RECEIPT']
    require(len(raw) <= 4096, 'checkout receipt bound')
    receipt = json.loads(raw)
    require(set(receipt) == {'version','root','rootId','name','directoryId'}
            and receipt['version'] == 1 and receipt['root'] == root
            and receipt['rootId'] == identity(rs)
            and type(receipt['name']) is str and DIRECTORY.fullmatch(receipt['name']),
            'checkout receipt identity')
    dfd = os.open(receipt['name'],FLAGS,dir_fd=rfd)
    try:
        ds = os.fstat(dfd)
        require(identity(ds) == receipt['directoryId'] and ds.st_uid == os.geteuid()
                and stat.S_IMODE(ds.st_mode) == 0o700, 'checkout directory identity')
        def stable():
            require(identity(os.stat(root,follow_symlinks=False)) == identity(rs)
                    and identity(os.stat(receipt['name'],dir_fd=rfd,follow_symlinks=False))
                    == identity(ds), 'checkout directory replaced')
        stable()
        names = os.listdir(dfd)
        require(len(names) <= 256, 'checkout directory entry bound')
        for name in names:
            if not name.startswith('git-credentials-'):
                continue
            require(CREDENTIAL.fullmatch(name), 'unexpected credential filename')
            s = os.stat(name,dir_fd=dfd,follow_symlinks=False)
            require(stat.S_ISREG(s.st_mode) and s.st_uid == os.geteuid()
                    and s.st_nlink == 1 and s.st_size <= 1048576, 'unsafe credential file')
            stable()
            # unlinkat on the held directory never follows a replaced file or parent.
            os.unlink(name,dir_fd=dfd)
        stable()
        require(not any(n.startswith('git-credentials-') for n in os.listdir(dfd)),
                'credential cleanup incomplete')
        # The directory remains available to checkout's ordinary post action.
    finally:
        os.close(dfd)
finally:
    os.close(rfd)
