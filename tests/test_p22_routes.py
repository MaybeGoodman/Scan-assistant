"""P2.2 routing and precision-layer regression tests. Local PNGs simulate host returns."""
from copy import deepcopy
import tempfile
import unittest
from pathlib import Path

from test_pipeline import document, pipeline, read, write, fill
import test_p1_figures as fixtures
import test_v130_regression as groups
from _common import sha256
from doctor import diagnose
from figure_components import preflight
from figure_exam import verify_tube_depths
import figure_workflow as flow
from test_figures import reviews


class Routes(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.doc = document(self.root)
        self.task = self.doc['figure_task']
        self.f = self.task['figures'][0]
        self.path = self.root/'exam-work/exam.state.json'

    def start(self):
        return pipeline.run_command(write(self.root/'input.json', self.doc), 'exam', source=self.root/'source.png',
                                    fmt='html', output=self.root/'out.html', image_mode='redraw')

    def plan(self, **kw):
        return flow.plan(self.doc, mode='redraw', **kw)

    def render(self, name='img'):
        return flow.generate(self.doc, self.root, self.root/name, mode='redraw')

    def hybrid(self):
        fixtures.FigureImprovements.hybrid(self)
        self.f.update(figure_type='force', allow_generative=True)

    def test_capability_and_precedence(self):
        self.f.update(figure_type='illustration', drawing={})
        self.assertTrue(self.plan()['host_image_jobs'][0]['check_capability'])
        self.task['host_image'] = 'available'
        self.assertFalse(self.plan()['host_image_jobs'][0]['check_capability'])
        self.assertFalse(self.plan(image_format='svg')['host_image_jobs'])
        self.task['host_image'] = 'unavailable'
        self.assertFalse(self.plan()['host_image_jobs'])
        self.assertIn('tool_unavailable', self.render()['records'][0]['reason'])
        self.f['drawing'] = document(self.root)['figure_task']['figures'][0]['drawing']
        self.assertEqual(self.plan()['drawing_plan']['f1']['reason'], 'provided_scene')
        self.assertEqual(self.render('ok')['records'][0]['state'], 'awaiting_validation')
        self.task['host_image'] = 'maybe'
        with self.assertRaises(ValueError):
            self.plan()

    def test_host_evidence(self):
        self.assertEqual(diagnose('text', host_image='available')['verified_host_image'], 'unknown')
        self.assertEqual(diagnose('images', host_sample=self.root/'missing')['host_image'], 'unknown')
        self.hybrid()
        bg = self.root/'background.png'
        self.assertEqual(diagnose('images', host_sample=bg)['verified_host_image'], 'available')
        self.f['drawing']['generated_sha256'] = 'wrong'
        # 1.7.2: the wrong file is refused, but the right one may still be submitted once.
        record = self.render()['records'][0]
        self.assertEqual((record['state'], record['attempts']), ('needs_retry', []))
        self.assertIn('digest mismatch', record['reason'])

    def test_group_safety(self):
        self.doc = groups.FigureReviewTests.group(self)
        f = self.doc['figure_task']['figures'][0]
        for sub in f['subfigures']:
            sub.update(figure_type='illustration', drawing={})
        self.assertEqual([j['id'] for j in self.plan()['host_image_jobs']], ['f1:first','f1:second','f1:third'])
        f['critical_uncertainty'] = True
        self.assertFalse(self.plan()['host_image_jobs'])
        self.assertEqual(self.render()['records'][0]['state'], 'failed')

    def test_consistent_decision(self):
        self.hybrid()
        path = write(self.root/'input.json', self.doc)
        route = self.plan()['drawing_plan']['f1']
        self.assertEqual(route['preferred'], 'hybrid')
        self.assertFalse(self.plan()['host_image_jobs'])
        self.assertEqual(preflight(path, self.root/'pre')['results'][0]['route'], route)
        ledger = self.render()
        self.assertEqual(flow.review_template(ledger)['reviews'][0]['drawing_profile'], route)
        result, _ = flow.complete(ledger, reviews(ledger), self.root)
        info = result['figure_processing']
        self.assertEqual(info['drawing_plan']['f1'], route)
        self.assertEqual(info['assets'][0]['method'], 'hybrid')

    def test_force_needs_registered_overlay(self):
        self.hybrid()
        layer = self.f['drawing'].pop('overlay')
        self.assertEqual(self.render()['records'][0]['state'], 'failed')
        self.f['drawing'] = {}
        self.assertTrue(self.plan()['host_image_jobs'][0]['background_only'])
        self.f['drawing'] = dict(generated_png='background.png', overlay=layer)
        layer['anchors'] = [[340,150]]
        self.assertIn('application point', self.render('bad')['records'][0]['reason'])
        self.f['understanding']['data_space'] = {'readings': [1]}
        self.assertEqual(self.render('exact')['records'][0]['state'], 'failed')

    def test_overlay_only_repair(self):
        self.hybrid()
        state = pipeline.review_command(self.path, fill(self.start()))
        layer = deepcopy(self.f['drawing']['overlay'])
        digest = layer.pop('background_sha256')
        layer['scene']['elements'][0]['points'][1][0] -= 25
        patch = write(self.root/'patch.json', {'overlay': layer})
        next_state = pipeline.repair_command(self.path, 'fix', targets=['f1'], drawings={'f1':patch},
                                             output=self.root/'fixed.html')
        def attempt(st):
            return read(self.root/st['files']['ledger'])['records'][0]['attempts'][-1]
        self.assertEqual(attempt(next_state)['background_sha256'], digest)
        self.assertNotEqual(attempt(state)['png_sha256'], attempt(next_state)['png_sha256'])
        self.assertEqual(next_state['status'], 'awaiting_review')
        (self.root/'background.png').write_bytes((self.root/'source.png').read_bytes())
        with self.assertRaisesRegex(ValueError, 'background changed'):
            pipeline.repair_command(self.path, 'again', targets=['f1'], drawings={'f1':patch},
                                    output=self.root/'second.html')
        self.assertFalse((self.root/'again-work').exists())

    def test_move_one_label(self):
        self.hybrid()
        scene = self.f['drawing']['overlay']['scene']
        scene['structure']['labels'] = [dict(id='F', target='arrow', text='F')]
        scene['elements'].append(dict(kind='label', id='force', label_id='F', object_id='arrow',
                                      at=[270,120], size=20, text='F'))
        state = pipeline.review_command(self.path, fill(self.start()))
        old = read(self.root/state['files']['reviewed_ledger'])
        for invalid in ({'a':[1,2]}, {'force':[1]}, {'force':[True,10]}):
            with self.assertRaises(ValueError):
                flow.overlay_patch(old, 'f1', invalid, self.root, moves=True)
        patch = write(self.root/'move.json', {'label_moves': {'force':[300,120]}})
        fixed = pipeline.repair_command(self.path, 'fix', targets=['f1'], drawings={'f1':patch},
                                        output=self.root/'fixed.html')
        row = read(self.root/fixed['files']['ledger'])['records'][0]['attempts'][-1]
        self.assertEqual(row['registration']['labels']['force'], [300,120])
        before = old['records'][0]['attempts'][-1]
        self.assertEqual(before['background_sha256'], row['background_sha256'])
        self.assertNotEqual(before['png_sha256'], row['png_sha256'])

    def test_identical_error_does_not_spend_retry(self):
        self.hybrid()
        layer = self.f['drawing']['overlay']
        layer['anchors'] = [[30,20]]
        state = self.start()
        self.assertEqual(state['status'], 'needs_retry')
        patch = write(self.root/'retry.json', {'overlay': layer})
        with self.assertRaisesRegex(ValueError, 'identical render error'):
            pipeline.retry_command(self.path, drawings={'f1':patch})
        self.assertEqual(read(self.path)['attempt'], 1)
        layer['anchors'] = [[230,150]]
        fixed = pipeline.retry_command(self.path, drawings={'f1':write(patch, {'overlay':layer})})
        self.assertEqual(fixed['status'], 'awaiting_review')
        self.assertEqual(fixed['attempt'], 2)

    def test_tube_depth(self):
        scene = dict(elements=[dict(id='t', kind='line', points=[[30,10],[30,80]]),
                               dict(id='s', kind='line', points=[[10,50],[70,50]])])
        spec = dict(tube='t', surface='s', submerged=True)
        verify_tube_depths(scene, [spec])
        verify_tube_depths(scene, [dict(spec, end='first', submerged=False)])
        for point in ([30,50],[80,80],[30,20]):
            scene['elements'][0]['points'][-1] = point
            with self.assertRaisesRegex(ValueError, 'depth mismatch'):
                verify_tube_depths(scene, [spec])
        self.f.update(figure_type='apparatus', allow_generative=True, drawing={})
        self.f['understanding']['tube_depths'] = [spec]
        self.assertFalse(self.plan()['host_image_jobs'])
