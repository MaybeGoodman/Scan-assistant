"""Synthetic P0 regressions. Review receipts here are test fixtures only."""
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw
from test_figures import document, reviews
from figure_workflow import generate, complete, plan
from figure_components import preflight


class HostFirstTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.doc = document(self.root)
        self.fig = self.doc['figure_task']['figures'][0]
        im = Image.new('RGB', (400, 300), 'white')
        ImageDraw.Draw(im).ellipse((60, 25, 310, 275), outline='black', width=4)
        im.save(self.root / 'host.png')

    def render(self, name='out', **kwargs):
        return generate(self.doc, self.root, self.root / name, mode='redraw', **kwargs)

    def check(self, **kwargs):
        path = self.root / 'data.json'
        path.write_text(json.dumps(self.doc), encoding='utf8')
        return preflight(path, self.root / 'preview', **kwargs)

    def test_host_plan_and_automatic_delivery(self):
        self.fig.update(figure_type='illustration', drawing={})
        decision = plan(self.doc, mode='redraw')
        self.assertEqual(decision['host_image_jobs'][0]['id'], 'f1')
        self.assertEqual(plan(self.doc, mode='redraw', image_format='svg')['host_image_jobs'], [])
        self.fig['drawing'] = {'generated_png': 'host.png'}
        self.assertTrue(self.check()['ok'])
        self.assertFalse(self.check(image_format='svg')['ok'])
        ledger = self.render()
        self.assertEqual(ledger['image_format'], 'png')
        self.assertEqual(ledger['records'][0]['state'], 'awaiting_validation')
        result, _ = complete(ledger, reviews(ledger), self.root)
        self.assertEqual(result['blocks'][1]['redraw']['image_format'], 'png')

    def test_technical_and_apparatus_policy(self):
        self.fig.update(figure_type='circuit', drawing={'generated_png': 'host.png'}, allow_generative=True)
        self.assertFalse(self.check(image_format='png')['ok'])
        self.assertEqual(self.render(image_format='png')['records'][0]['state'], 'failed')
        self.fig.update(figure_type='apparatus', allow_generative=False)
        self.assertFalse(self.check()['ok'])
        self.fig['allow_generative'] = True
        self.assertTrue(self.check()['ok'])
        self.assertEqual(self.render('chem')['records'][0]['state'], 'awaiting_validation')
        self.fig['drawing']['generated_png'] = 'source.png'
        self.assertFalse(self.check()['ok'])

    def test_nonquantitative_motion_opt_in(self):
        self.fig.update(figure_type='motion', allow_generative=True, drawing={}, understanding={'objects': [{'id': 'car'}]})
        self.assertTrue(plan(self.doc, mode='redraw')['host_image_jobs'])
        self.fig['understanding']['data_space'] = {'key_points': [{'point': [1, 2]}]}
        self.assertFalse(plan(self.doc, mode='redraw')['host_image_jobs'])

    def test_only_photo_options(self):
        self.fig.update(figure_type='photo', subfigures=[
            dict(subfigure_id=k, figure_type='photo') for k in 'ABCD'])
        self.assertEqual(plan(self.doc)['status'], 'awaiting_confirmation')
        for mode in ('original', 'placeholder'):
            ledger = self.render(mode, image_fallback=mode)
            result, _ = complete(ledger, [], self.root)
            self.assertIn('fallback' if mode == 'original' else 'figure_placeholder', result['blocks'][1])
        self.fig['subfigures'][0]['has_handwriting'] = True
        ledger = self.render('hw', image_fallback='original', disallow_handwriting_fallback=True)
        self.assertIn('figure_placeholder', complete(ledger, [], self.root)[0]['blocks'][1])

    def test_position_guard(self):
        ledger = self.render()
        ledger['records'][0]['state'] = 'ignored'
        with self.assertRaisesRegex(ValueError, 'teaching figures'):
            complete(ledger, [], self.root)

    def test_print_context_preflight_and_cache(self):
        facts = {'objects': [{'id': 'o'}]}
        scene = dict(width=800, height=150, structure=facts, elements=[
            dict(id='l', kind='line', points=[[10, 10], [170, 130]], object_id='o', stroke_width=1)])
        self.fig.update(figure_type='geometry', understanding=facts, drawing={'scene': scene})
        self.assertFalse(self.check()['ok'])
        self.assertTrue(self.check(print_target='word')['ok'])
        old = self.render('word', print_target='word')
        _, old = complete(old, reviews(old), self.root)
        path = self.root / 'old.json'
        path.write_text(json.dumps(old), encoding='utf8')
        self.assertEqual(self.render('reuse', reuse_from=path)['records'][0]['state'], 'needs_retry')
        self.assertEqual(self.render('fresh')['records'][0]['state'], 'needs_retry')
