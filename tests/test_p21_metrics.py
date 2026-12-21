"""P2.1 run isolation, attribution and denominator regressions."""
import json
from pathlib import Path
import tempfile
import unittest

from test_pipeline import document, fill, pipeline, read, write
import test_v130_regression as fixtures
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
