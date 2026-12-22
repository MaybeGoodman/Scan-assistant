"""Shared internal helpers for Scan-assistant scripts (file I/O, hashing, path safety, constants)."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import threading

RUN_ID = re.compile(r'[A-Za-z0-9_-]{1,32}')
OUTPUT_MODES = ('original', 'student')
CHEMISTRY_FORMATS = ('native', 'source')
PASTE_TARGETS = ('axmath', 'markdown')
BLANK_LATEX = ('underline', 'escaped')
# Labels that usually introduce answer/analysis material. Requires either brackets around the
# keyword, a colon after the keyword, or "故选" followed by an option/colon, so ordinary stems
# like "答题时..." or "解答下列各题" do not false-positive while "【答案】B" is caught everywhere.
ANSWER_LABEL = re.compile(
    r'^\s*(?:[【\[（(]\s*(?:参考答案|答案|解析|解答|详解|点拨|评分|答)\s*[】\]）)]\s*[:：]?'
    r'|(?:参考答案|答案|解析|解答|详解|点拨|评分|答)\s*[:：]'
    r'|故选(?:\s*[A-H（(]|[:：]))'
)


def sha256(path):
    """Streaming SHA-256 hex digest (1 MiB chunks) to avoid loading large files into memory."""
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def write_new(path, value):
    """Create a new UTF-8 JSON file exclusively; fails if the file already exists."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(value, ensure_ascii=False, indent=2)
    if path.exists():
        raise FileExistsError(17, 'File exists', str(path))
    # Link a finished temporary file: a killed process never leaves a truncated JSON under the final name.
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(data)
        os.chmod(tmp_name, 0o644)  # mkstemp is owner-only; keep ordinary permissions for deliverables.
        try:
            os.link(tmp_name, path)
        except FileExistsError:
            raise
        except OSError:  # The file system has no hard links.
            with path.open('x', encoding='utf-8') as stream:
                stream.write(data)
    finally:
        Path(tmp_name).unlink(missing_ok=True)


class TaskBusy(ValueError):
    """Another live process owns this task."""


_held = threading.local()


def _try_lock(stream):
    try:
        if os.name == 'nt':
            import msvcrt
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(stream):
    if os.name == 'nt':
        import msvcrt
        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


@contextmanager
def task_lock(path):
    """Exclusive OS lock, released by the system when its process dies (no stale locks). Re-entrant per thread."""
    path = Path(path).resolve()
    held = getattr(_held, 'paths', None)
    if held is None:
        held = _held.paths = set()
    if path in held:
        yield
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as stream:
        if not _try_lock(stream):
            raise TaskBusy(f'该任务正在由另一个进程处理，请等它结束后再继续：{path.name}')
        held.add(path)
        try:
            yield
        finally:
            held.discard(path)
            _unlock(stream)


def lock_active(path):
    """Read-only probe: does a live process hold this lock right now?"""
    path = Path(path)
    if not path.is_file():
        return False
    with path.open('r+b') as stream:
        if not _try_lock(stream):
            return True
        _unlock(stream)
    return False


def replace_atomic(path, value, *, durable=False):
    """Atomically replace a JSON state file via a unique temporary file in the same directory.

    ``durable`` also flushes to disk; use it before an external side effect that must not be repeated.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=path.parent)
    temporary = Path(tmp_name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            if durable:
                stream.flush()
                os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def local_path(base, relative, *, error_message='Path must be relative and inside the base directory'):
    """Resolve a relative path and ensure it cannot escape ``base``."""
    if not isinstance(relative, (str, Path)) or not str(relative):
        raise ValueError(error_message)
    path = Path(relative)
    if path.is_absolute() or '..' in path.parts:
        raise ValueError(error_message)
    base_resolved = Path(base).resolve()
    resolved = (base_resolved / path).resolve()
    if not resolved.is_relative_to(base_resolved):
        raise ValueError(error_message)
    return resolved


def iter_texts(item):
    """Yield (path, string) for every transcribed string inside a block, run or table cell."""
    if 'text' in item and isinstance(item['text'], str):
        yield 'text', item['text']
    if 'latex' in item and isinstance(item['latex'], str):
        yield 'latex', item['latex']
    for key in ('runs', 'cells'):
        for index, child in enumerate(item.get(key, []) or []):
            if isinstance(child, dict):
                for path, text in iter_texts(child):
                    yield f'{key}[{index}].{path}', text
