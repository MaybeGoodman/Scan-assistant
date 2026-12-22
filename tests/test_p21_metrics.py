"""P2.1 run isolation, attribution and denominator regressions."""
import json
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest

from test_pipeline import document, fill, pipeline, read, write
import test_v130_regression as fixtures
import test_p1_figures as image_fixtures
from _common import sha256
import exam_report as report
from exam_trace import inventory, classify


class ExamTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.doc = document(self.root)
        self.source = self.root/'source.png'
        self.item = dict(figure_id='f1', page=1, question='1', kind='force',
                         parent_block_id='q1', expected='redraw')
        self.manifest = dict(scope='sample', source_sha256=sha256(self.source), items=[self.item])
        self.work = self.root/'exam-work'
        self.state = self.work/'exam.state.json'

    def start(self, enabled=True):
        return pipeline.run_command(write(self.root/'input.json', self.doc), 'exam', source=self.source,
                                    fmt='html', output=self.root/'out.html', image_mode='redraw', image_format='png',
                                    inventory_path=write(self.root/'inv.json', self.manifest) if enabled else None)

    def trace(self):
        return read(self.work/'figure-events.json')

    def log(self, *rows):
        path = self.root/'host.jsonl'
        path.write_text('\n'.join(json.dumps({'run_id':'exam', **row}) for row in rows), encoding='utf8')
        return path

    def test_disabled(self):
        pipeline.review_command(self.state, fill(self.start(False)))
        self.assertFalse((self.work/'figure-events.json').exists())
        self.assertIn('commands', read(self.work/'metrics.json'))

    def test_inventory_frozen_missing_included(self):
        self.manifest['items'] += [dict(self.item, figure_id='extra', notes='private'),
                                   dict(self.item, figure_id='tab', expected='table')]
        state = self.start()
        write(self.root/'inv.json', {})
        pipeline.review_command(self.state, fill(state))
        trace = self.trace()
        for text in ('private', 'source.png', '已对照', '如图', str(self.root)):
            self.assertNotIn(text, str(trace))
        data = report.summarize(trace)
        self.assertEqual(data['groups']['first_pass_rate'], .5)
        self.assertEqual(data['by_kind']['force']['missing'], 1)
        self.assertEqual(data['failures'][0]['id'], 'extra')
        self.assertEqual(data['host']['input_tokens'], report.UNAVAILABLE)
        trace['inventory']['items'][0]['parent_key'] = 'wrong'
        self.assertEqual(report.summarize(trace)['groups']['passed'], 0)

    def test_bad_manifest(self):
        self.manifest['items'].append(self.item)
        with self.assertRaises(ValueError):
            self.start()
        self.assertFalse(self.work.exists())
        for value in (None, dict(self.manifest, items=[{}]), dict(self.manifest, items=[dict(self.item, page=2)]),
                      dict(self.manifest, source_sha256='wrong', items=[])):
            with self.assertRaises(ValueError):
                inventory(value, sha256(self.source), 1)

    def test_placeholder_is_not_original_fallback(self):
        state = self.start()
        state = pipeline.review_command(self.state, fill(state, 'major_issue', labels=False))
        fixed = read(self.root/state['files']['figure_source'])
        fixed['figure_task']['figures'][0]['drawing']['scene']['elements'][0]['width'] = 90
        state = pipeline.retry_command(self.state, write(self.root/'fix.json', fixed))
        state = pipeline.review_command(self.state, fill(state, 'major_issue', labels=False))
        data = report.summarize(self.trace())
        self.assertEqual(data['groups']['passed'], 0)
        self.assertEqual(data['groups']['fallback'], int('f1' in state.get('fallback_figures', [])))

    def test_retry(self):
        state = pipeline.review_command(self.state, fill(self.start(), 'major_issue', labels=False))
        fixed = read(self.root/state['files']['figure_source'])
        fixed['figure_task']['figures'][0]['drawing']['scene']['elements'][0]['width'] = 90
        state = pipeline.retry_command(self.state, write(self.root/'fix.json', fixed))
        pipeline.review_command(self.state, fill(state))
        data = report.summarize(self.trace())
        self.assertEqual(data['most_retried'], ['f1'])
        self.assertEqual(data['groups']['first_pass'], 0)
        self.assertEqual(data['groups']['passed'], 1)
        self.assertEqual(data['failures'][0]['reason'], 'review_rejected')

    def test_composite(self):
        self.doc = fixtures.FigureReviewTests.group(self)
        self.item['subfigures'] = ['first','second','third']
        state = self.start()
        for _ in range(2):
            if state['status'] == 'awaiting_review':
                state = pipeline.review_command(self.state, fill(state))
        trace = self.trace()
        data = report.summarize(trace)
        self.assertEqual(data['subfigures']['first_pass'], 3)
        self.assertEqual(data['groups']['first_pass'], 1)
        trace['inventory']['items'][0]['subfigures'].append('fourth')
        self.assertEqual(report.summarize(trace)['groups']['passed'], 0)

    def test_receipts(self):
        self.manifest['items'].append(dict(self.item, figure_id='extra'))
        pipeline.review_command(self.state, fill(self.start()))
        shared = dict(request_id='secret', stage='host_image', figures=['f1','extra'], attempt=1)
        path = self.log(dict(shared, status='timeout'), dict(shared, status='ok', seconds=4,
                        usage=dict(input_tokens=120, output_tokens=3), cost=.2, currency='USD'),
                        dict(request_id='w', stage='human_wait', seconds=5))
        data = report.summarize(self.trace(), path, wall_seconds=7)
        host = data['host']
        self.assertEqual((host['model_calls'], host['image_calls'], host['input_tokens']), (1,1,120))
        self.assertEqual(host['wait_seconds']['human_wait'], 5)
        self.assertEqual(host['cost'], {'USD':.2})
        self.assertEqual(data['wall_seconds'], 7)
        self.assertNotIn('secret', str(data))
        self.assertEqual(data['groups']['first_pass'], 1)
        data = report.summarize(self.trace(), self.log(shared, dict(shared, request_id='next',
                                                                   attempt=2, status='timeout')))
        self.assertEqual(data['groups']['first_pass'], 0)
        self.assertEqual(data['host']['issues'][0]['reason'], 'request_unknown')
        self.assertEqual(data['host']['input_tokens'], report.UNAVAILABLE)
        for bad in (dict(run_id='other'), dict(figures=['missing']), dict(seconds=-1), dict(stage='other')):
            with self.assertRaises(ValueError):
                report.summarize(self.trace(), self.log(shared, dict(shared, **bad)))

    def test_host_first_pass_missing_receipts(self):
        # A real local hybrid pipeline with a simulated PNG return, not a live host call.
        self.f = self.doc['figure_task']['figures'][0]
        image_fixtures.FigureImprovements.hybrid(self)
        pipeline.review_command(self.state, fill(self.start()))
        trace = self.trace()
        self.assertEqual(report.summarize(trace)['figures'][0]['actual'], 'hybrid')
        for method in ('hybrid', 'generative'):
            # Same local success, two possible host methods.
            for command in trace['commands']:
                for event in command['events']:
                    if event['stage'] == 'outcome':
                        event['method'] = method
            shared = dict(request_id='r', stage='host_image', figures=['f1'])
            for receipts in (None, (), (dict(shared, status='ok'),),
                             (dict(shared, attempt=1),),
                             (dict(shared, attempt=1, status='timeout'),),
                             (dict(shared, attempt=1, status='unknown'),)):
                with self.subTest(method=method, receipts=receipts):
                    result = report.summarize(trace, self.log(*receipts) if receipts is not None else None)
                    row, stats = result['figures'][0], result['groups']
                    self.assertTrue(row['local_first_pass'])
                    self.assertEqual(row['first_pass'], report.UNAVAILABLE)
                    self.assertEqual(stats['local_first_pass_rate'], 1.0)
                    self.assertEqual(stats['first_pass'], 0)
                    self.assertEqual(stats['first_pass_unknown'], 1)
                    self.assertEqual(stats['first_pass_rate'], report.UNAVAILABLE)
                    self.assertEqual(stats['first_pass_lower_bound'], 0.0)
                    self.assertEqual(stats['passed'], 1)
            good = dict(shared, attempt=1, status='ok')
            for receipts, expected in (
                ((good,), True),
                ((dict(good, status='timeout'), good), True),
                ((good, dict(good, request_id='r2', attempt=2)), False),
                ((good, dict(good, request_id='r2')), False),
                ((dict(good, status='failed'),), False),
                ((good, dict(good, request_id='r2', figures=[])), report.UNAVAILABLE),
            ):
                with self.subTest(method=method, receipts=receipts):
                    result = report.summarize(trace, self.log(*receipts))
                    self.assertEqual(result['figures'][0]['first_pass'], expected)
                    self.assertEqual(result['groups']['local_first_pass_rate'], 1.0)
                    self.assertEqual(result['groups']['first_pass_rate'],
                                     report.UNAVAILABLE if expected == report.UNAVAILABLE else float(expected))
        # Real report CLI reads existing trace without requiring any host log.
        cli = subprocess.check_output([sys.executable, str(Path(report.__file__)), str(self.work)],
                                      text=True, encoding='utf-8')
        self.assertEqual(json.loads(cli)['groups']['first_pass_rate'], report.UNAVAILABLE)

    def test_host_first_pass_mixed_group(self):
        self.doc = fixtures.FigureReviewTests.group(self)
        self.item['subfigures'] = ['first', 'second', 'third']
        state = self.start()
        for _ in range(2):
            if state['status'] == 'awaiting_review':
                state = pipeline.review_command(self.state, fill(state))
        trace = self.trace()
        # Simulate two host-rendered children and one structured child.
        for command in trace['commands']:
            for e in command['events']:
                if e['stage'] == 'outcome':
                    if e['subfigure_id'] is None:
                        e['method'] = 'hybrid'
                    elif e['subfigure_id'] in ('first', 'second'):
                        e['method'] = 'generative'
        receipt = dict(request_id='r', stage='host_image', attempt=1, status='ok')
        result = report.summarize(trace, self.log(dict(receipt, figures=['f1:first'])))
        self.assertEqual(result['groups']['first_pass_rate'], report.UNAVAILABLE)
        self.assertEqual(result['groups']['local_first_pass_rate'], 1.0)
        self.assertEqual(result['subfigures']['first_pass_unknown'], 1)
        self.assertEqual(result['subfigures']['first_pass'], 2)
        self.assertEqual(result['subfigures']['first_pass_lower_bound'], .6667)
        self.assertEqual(result['by_kind']['force']['first_pass_rate'], report.UNAVAILABLE)
        parent_only = report.summarize(trace, self.log(dict(receipt, figures=['f1'])))
        self.assertEqual(parent_only['groups']['first_pass_unknown'], 1)
        self.assertEqual(parent_only['subfigures']['first_pass_unknown'], 2)
        both = dict(receipt, figures=['f1:first', 'f1:second'])
        result = report.summarize(trace, self.log(both))
        self.assertEqual(result['host']['image_calls'], 1)
        self.assertEqual(result['groups']['first_pass_rate'], 1.0)
        self.assertEqual(result['subfigures']['first_pass_rate'], 1.0)
        # One separate successful request per child is not a parent retry,
        # even if both are also attributed to the parent.
        result = report.summarize(trace, self.log(dict(receipt, figures=['f1','f1:first']),
                                                  dict(receipt, request_id='r2', figures=['f1','f1:second'])))
        self.assertEqual(result['groups']['first_pass_rate'], 1.0)
        self.assertEqual(result['host']['image_calls'], 2)
        # Known loss overrides the unresolved other child.
        result = report.summarize(trace, self.log(dict(receipt, figures=['f1:first'], attempt=2)))
        self.assertEqual(result['groups']['first_pass_rate'], 0.0)
        self.assertEqual(result['groups']['first_pass_unknown'], 0)
        self.assertEqual(result['subfigures']['first_pass_unknown'], 1)
        trace['inventory'] = None
        observed = report.summarize(trace)
        self.assertEqual(observed['groups'], report.UNAVAILABLE)
        parent = next(f for f in observed['figures'] if f['id'] == 'f1')
        self.assertEqual(parent['first_pass'], report.UNAVAILABLE)

    def test_first_pass_mixed_denominator(self):
        self.doc = document(self.root, count=2)
        self.manifest['items'].append(dict(self.item, figure_id='f2', parent_block_id='q2', question='2'))
        pipeline.review_command(self.state, fill(self.start()))
        trace = self.trace()
        for command in trace['commands']:
            for e in command['events']:
                if e['stage'] == 'outcome' and e['figure_id'] == 'f2':
                    e['method'] = 'generative'
        stats = report.summarize(trace)['groups']
        self.assertEqual(stats['expected'], 2)
        self.assertEqual(stats['local_first_pass_rate'], 1.0)
        self.assertEqual(stats['first_pass'], 1)
        self.assertEqual(stats['first_pass_unknown'], 1)
        self.assertEqual(stats['first_pass_rate'], report.UNAVAILABLE)
        self.assertEqual(stats['first_pass_lower_bound'], .5)

    def test_repair_isolated(self):
        self.doc = document(self.root, count=2)
        self.manifest['items'].append(dict(self.item, figure_id='f2', parent_block_id='q2', question='2'))
        pipeline.review_command(self.state, fill(self.start()))
        original = self.trace()
        drawing = self.doc['figure_task']['figures'][0]['drawing']
        drawing['scene']['elements'][0]['width'] = 90
        state = pipeline.repair_command(self.state, 'fix', targets=['f1'], output=self.root/'fixed.html',
                                        drawings={'f1': write(self.root/'patch.json', dict(drawing=drawing))})
        pipeline.review_command(self.root/'fix-work/fix.state.json', fill(state))
        data = report.summarize(read(self.root/'fix-work/figure-events.json'))
        self.assertEqual(data['parent_run_id'], 'exam')
        self.assertEqual(data['slowest_local'], ['f1'])
        self.assertTrue(data['figures'][1]['reused'])
        self.assertFalse(data['figures'][1]['first_pass'])
        self.assertEqual(original, self.trace())

    def test_categories(self):
        for phrase, code in [('protected blank','blank_ink'), ('missing file','attachment_missing'),
                             ('overlap','collision'), ('不一致','data_conflict'), ('模糊','source_unclear'),
                             ('tool_unavailable','host_unavailable')]:
            self.assertEqual(classify(phrase), code)
