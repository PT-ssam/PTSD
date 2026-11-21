"""Private worker scratch space shared only by workers on the same filesystem."""
import fcntl
import os
from contextlib import contextmanager
from pathlib import Path
import shutil
import tempfile


@contextmanager
def _locked_root():
    root = Path(tempfile.gettempdir()) / f'ptssam-file-jobs-{os.getuid()}'
    root.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        stat = os.fstat(fd)
        if stat.st_uid != os.getuid() or stat.st_mode & 0o077:
            raise PermissionError(f'Worker scratch directory must be private: {root}')
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield root
    finally:
        os.close(fd)


def _reclaim(root):
    for path in root.glob('job-*'):
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                continue
            shutil.rmtree(path)
        finally:
            os.close(fd)


def reclaim_abandoned(**kwargs):
    with _locked_root() as root:
        _reclaim(root)


@contextmanager
def job_directory():
    # 생성과 선점을 한 잠금 안에서 처리해 옆 워커가 새 디렉토리를 지우지 않게 한다.
    with _locked_root() as root:
        _reclaim(root)
        path = Path(tempfile.mkdtemp(prefix='job-', dir=root))
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
        except BaseException:
            os.close(fd)
            raise
    try:
        yield path, fd
    finally:
        try:
            with _locked_root():
                shutil.rmtree(path)
        finally:
            os.close(fd)
