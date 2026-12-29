"""Guard the two live SQLite databases when the operator relocates Matrix."""

import json
import os
import stat
from pathlib import Path


def _private(path):
    info = path.lstat()
    if info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise PermissionError('Matrix storage must be private')
    return info


class ExternalMatrix:
    def __init__(self, directory, marker, public):
        if not directory.is_absolute() or directory.resolve(strict=True) != directory:
            raise ValueError('Expected a canonical absolute directory')
        if any(directory.is_relative_to(p.resolve()) for p in (*public, marker.parent)):
            raise ValueError('Expected storage outside web data and public directories')
        if any((p / '.git').exists() for p in (directory, *directory.parents)):
            raise ValueError('Expected storage outside Git')
        self.directory = directory
        self.marker = marker
        self.files = {}
        self.identity = self._directory_id()
        if os.path.lexists(marker):
            if not stat.S_ISREG(_private(marker).st_mode) or json.loads(marker.read_text()) != self.identity:
                raise ValueError('Matrix storage identity changed')

    def _directory_id(self):
        info = _private(self.directory)
        if not stat.S_ISDIR(info.st_mode):
            raise OSError('Expected a directory')
        # Device numbers may change across boots. Pin the filesystem ID and directory inode.
        return [str(self.directory), os.statvfs(self.directory).f_fsid, info.st_ino]

    def remember(self):
        # The record stays on the original volume, even if the other disk is missing.
        if not os.path.lexists(self.marker):
            with os.fdopen(os.open(self.marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as f:
                json.dump(self.identity, f)
                f.flush()
                os.fsync(f.fileno())

    def check(self, path):
        if path.parent != self.directory or self._directory_id() != self.identity:
            raise OSError('Matrix volume unavailable')
        info = _private(path)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_size:
            raise OSError('Expected an existing private database')
        key = (info.st_dev, info.st_ino)
        if self.files.setdefault(path, key) != key:
            raise OSError('Matrix database changed while running')


def location(data, public):
    marker = data / '.matrix-location'
    value = os.getenv('LAN_CHAT_MATRIX_DIR')
    if value is None:
        if os.path.lexists(marker):
            raise ValueError('Missing Matrix storage configuration')
        return data / 'matrix', None
    directory = Path(value)
    return directory, ExternalMatrix(directory, marker, public)
