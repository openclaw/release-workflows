#!/usr/bin/env python3
"""Create the exclusive namespace used by one immutable checkout action."""
import json
import os
import stat
import uuid

def require(ok, message):
    if not ok:
        raise RuntimeError(message)

root = os.path.realpath(os.environ['RUNNER_TEMP'])
require(os.path.isabs(root) and '\n' not in root and '\r' not in root, 'invalid runner temp')
flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
rfd = os.open(root, flags)
try:
    rs = os.fstat(rfd)
    require(rs.st_uid == os.geteuid() and not rs.st_mode & 0o022, 'unsafe runner temp')
    name = 'pqc-checkout-' + str(uuid.uuid4())
    os.mkdir(name, 0o700, dir_fd=rfd)
    dfd = os.open(name, flags, dir_fd=rfd)
    try:
        ds = os.fstat(dfd)
        require(ds.st_uid == os.geteuid() and stat.S_IMODE(ds.st_mode) == 0o700
                and not os.listdir(dfd), 'unsafe checkout temp')
        receipt = {'version': 1, 'root': root, 'rootId': [rs.st_dev,rs.st_ino],
                   'name': name, 'directoryId': [ds.st_dev,ds.st_ino]}
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as out:
            out.write('path=' + os.path.join(root,name) + '\n')
            out.write('receipt=' + json.dumps(receipt,separators=(',',':')) + '\n')
    finally:
        os.close(dfd)
finally:
    os.close(rfd)
