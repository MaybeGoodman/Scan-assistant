"""Per-command observations and task-local unapproved render artifacts."""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from _common import sha256

_stats = ContextVar('stage_timings', default=None)


@contextmanager
def measuring():
    stats = {}
    token = _stats.set(stats)
    try:
        yield stats
    finally:
        _stats.reset(token)


def stage(name):
    def decorate(fn):
        @wraps(fn)
        def wrapped(*args, **kwargs):
            stats = _stats.get()
            if stats is None:
                return fn(*args, **kwargs)
            start = monotonic()
            try:
                return fn(*args, **kwargs)
            finally:
                row = stats.setdefault(name, {'calls': 0, 'seconds': 0})
                row['calls'] += 1
                row['seconds'] += monotonic() - start
        return wrapped
    return decorate


def cache_root(base):
    root = Path(base) / '.scan-preflight'
    if not root.resolve().is_relative_to(Path(base).resolve()) or root.is_symlink():
        return None
    return root


@stage('preview_write')
def remember(base, key, targets, metadata):
    """Cache immutable preview files, never review receipts or acceptance."""
    root = cache_root(base)
    if root is None or (root / key).exists():
        return
    try:
        root.mkdir(exist_ok=True)
        with TemporaryDirectory(dir=root) as d:
            folder = Path(d)
            hashes = {}
            for name, path in targets.items():
                data = path.read_bytes()
                (folder / name).write_bytes(data)
                hashes[name] = sha256(folder / name)
            fields = {k: metadata[k] for k in ('viewbox_size', 'size', 'font_fallback') if k in metadata}
            (folder / 'preview.json').write_text(json.dumps([key, hashes, fields]), encoding='utf8')
            folder.rename(root / key)
    except OSError:
        pass  # A read-only or concurrent cache must not block delivery.


@stage('preview_lookup')
def restore(base, key, targets):
    from figure_drawing import safe_svg, check_black_white
    root = cache_root(base)
    if root is None:
        return None
    folder = root / key
    if not folder.is_dir() or folder.resolve() != folder:
        return None
    try:
        saved, hashes, meta = json.loads((folder / 'preview.json').read_text(encoding='utf8'))
        if saved != key or not isinstance(meta, dict) or set(hashes) != set(targets):
            return None
        result = {k: meta[k] for k in ('viewbox_size', 'size', 'font_fallback') if k in meta}
        blobs = {}
        for name in targets:
            path = folder / name
            if path.is_symlink() or not path.is_file() or sha256(path) != hashes[name]:
                return None
            if name == 'scene.svg':
                safe_svg(path)
                result['svg_sha256'] = hashes[name]
            else:
                check_black_white(path)
                if name == 'scene.png':
                    result['png_sha256'] = hashes[name]
            blobs[name] = path.read_bytes()
    except (ValueError, OSError, KeyError, TypeError, SyntaxError):
        return None
    created = []
    try:
        for name, path in targets.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open('xb') as stream:
                created.append(path)
                stream.write(blobs[name])
            if sha256(path) != hashes[name]:
                raise ValueError('Preview changed during copy')
    except Exception:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    return dict(result, preview_reused=True)
