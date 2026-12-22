"""Run one public command in a fresh process and die at a chosen point (no cleanup, like a killed host session).

argv[1] is JSON: {"module", "function", "args", "kwargs", "kill": {"target", "when", "nth"}, "pages"}.
"""
import importlib
import json
import os
from pathlib import Path
import sys

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parent / 'plugins/image-print-extractor/skills/image-print-extractor/scripts'), str(TESTS)]
KILLED = 77


def dies(target, when, nth):
    module, name = target.rsplit('.', 1)
    module = importlib.import_module(module)
    original, calls = getattr(module, name), []

    def wrapped(*args, **kwargs):
        calls.append(1)
        if len(calls) == nth and when == 'before':
            os._exit(KILLED)
        result = original(*args, **kwargs)
        if len(calls) == nth:
            os._exit(KILLED)
        return result
    setattr(module, name, wrapped)


def fake_office(pages):
    """A deterministic stand-in for Office paging; page review itself still runs on real pixels."""
    import docx_render_review
    from test_pdf_batches import make_pdf

    def export(source, target, timeout):
        make_pdf(target, pages)
        return {'version': 'test paging'}
    docx_render_review._libreoffice_pdf = export


def main():
    spec = json.loads(sys.argv[1])
    module = importlib.import_module(spec['module'])
    if spec.get('pages'):
        fake_office(spec['pages'])
    if spec.get('kill'):
        dies(**spec['kill'])
    try:
        result = getattr(module, spec['function'])(*spec.get('args', []), **spec.get('kwargs', {}))
    except Exception as exc:
        print(json.dumps({'error': str(exc), 'type': type(exc).__name__}))
        return
    print(json.dumps(result if isinstance(result, dict) else str(result)))


if __name__ == '__main__':
    main()
