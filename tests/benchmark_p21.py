"""Opt-in local comparison. No real host calls or private documents."""
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from zipfile import ZipFile

from test_pipeline import document, fill, pipeline, read, write
from exam_report import summarize


def measure(enabled):
    with TemporaryDirectory() as directory:
        root = Path(directory)
        source = write(root/'input.json', document(root, count=25))
        out = root/'sample.docx'
        work = root/'bench-work'
        start = perf_counter()
        state = pipeline.run_command(source, 'bench', source=root/'source.png', image_mode='redraw',
                                     image_format='png', fmt='docx', word_confirmed=True, output=out,
                                     trace_figures=enabled)
        pipeline.review_command(work/'bench.state.json', fill(state))
        elapsed = perf_counter() - start
        trace = work/'figure-events.json'
        assert trace.exists() == enabled
        if enabled:
            report = summarize(read(trace))
            assert len(report['figures']) == 25 and report['scope'] == 'observations_only'
        with ZipFile(out) as doc:
            return elapsed, {p:doc.read(p) for p in doc.namelist()
                             if p == 'word/document.xml' or p.startswith('word/media/')}


if __name__ == '__main__':
    _, baseline = measure(False)
    samples = {True: [], False: []}
    for i in range(4):
        for enabled in ((False, True) if i % 2 == 0 else (True, False)):
            seconds, content = measure(enabled)
            assert content == baseline
            samples[enabled].append(seconds)
    for enabled, values in samples.items():
        print('trace', enabled, 'median seconds', round(median(values), 4), values)
