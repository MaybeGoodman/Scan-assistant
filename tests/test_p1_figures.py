"""P1 integration tests. All review attestations are synthetic fixtures."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw
from reportlab.pdfgen.canvas import Canvas
from test_figures import document, reviews
import figure_workflow as flow
from _common import sha256
from confirmation import parse
from doctor import diagnose
import docx_render_review as pages
from figure_accel import measuring
from figure_components import preflight
from figure_recipes import materialize


class FigureImprovements(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.doc = document(self.root)
        self.f = self.doc['figure_task']['figures'][0]

    def run_fig(self, name='images', **opts):
        return flow.generate(self.doc, self.root, self.root/name, mode='redraw', **opts)

    def series(self):
        facts = {'objects': [{'id': key, 'kind': kind} for key, kind in
                             [('E', 'battery'), ('S', 'switch'), ('L', 'lamp'), ('A', 'ammeter')]],
                 'connections': [['E', 'S'], ['S', 'L'], ['L', 'A'], ['A', 'E']]}
        self.f.update(figure_type='circuit', understanding=facts, drawing={'recipe': {'series': list('ESLA')}})

    def test_compile_once_preview_hit_and_stale_artifact(self):
        self.series()
        path = self.root / 'doc.json'
        path.write_text(json.dumps(self.doc), encoding='utf8')
        with measuring() as timings:
            result = preflight(path, self.root/'preview')
            self.assertTrue(result['ok'], result)
            ledger = self.run_fig()
        self.assertEqual(timings['expand']['calls'], 2)
        self.assertEqual(timings['render']['calls'], 1)
        self.assertTrue(ledger['records'][0]['attempts'][0]['preview_reused'])
        self.assertEqual(ledger['records'][0]['state'], 'awaiting_validation')
        scene = next((self.root/'.scan-preflight').glob('*/scene.svg'))
        scene.write_text('damaged', encoding='utf8')
        self.assertFalse(self.run_fig('other')['records'][0]['attempts'][0].get('preview_reused'))

    def test_independent_topology_and_compact_review(self):
        self.series()
        ledger = self.run_fig()
        template = flow.review_template(ledger)
        row = template['reviews'][0]
        row.update(status='pass', group_checks=dict.fromkeys(row['review_groups'], True))
        bad = deepcopy(template)
        bad['reviews'][0]['group_checks']['黑白、完整性与杂项'] = False
        with self.assertRaises(flow.ReviewSubmissionError):
            flow.complete(deepcopy(ledger), bad, self.root)
        output, _ = flow.complete(ledger, template, self.root)
        self.assertEqual(output['figure_processing']['assets'][0]['method'], 'structured')
        self.f['understanding']['connections'][0] = ['E', 'L']
        self.assertEqual(self.run_fig('wrong')['records'][0]['state'], 'needs_retry')

    def template(self):
        self.doc = document(self.root, count=2, figure_type='apparatus')
        task = self.doc['figure_task']
        task['scene_templates'] = {'bottle': {'width': 160, 'height': 150, 'elements': [
            dict(kind='component', id='jar', object_id='jar', type='reagent_bottle', at=[80, 80],
                 params={'liquid': .4, 'stopper': True})]}}
        for item, mouth in zip(task['figures'], ('wide', 'narrow')):
            item.update(understanding={'objects': [{'id': 'jar', 'kind': 'reagent_bottle'}]},
                        drawing={'recipe': {'template': 'bottle', 'params': {'jar': {'mouth': mouth}}}})

    def test_same_template_distinct_mouths(self):
        self.template()
        original = deepcopy(self.doc)
        records = self.run_fig()['records']
        self.assertEqual(original, self.doc)
        self.assertTrue(all(r['state'] == 'awaiting_validation' for r in records), records)
        self.assertNotEqual(*[r['attempts'][0]['svg_sha256'] for r in records])
        self.doc['figure_task']['figures'][0]['drawing']['recipe']['params']['invalid'] = {}
        with self.assertRaises(ValueError):
            materialize(self.doc)

    def test_invalid_recipe_is_isolated(self):
        self.template()
        self.doc['figure_task']['figures'][0]['drawing']['recipe']['template'] = 'unknown'
        ledger = self.run_fig()
        self.assertEqual([row['state'] for row in ledger['records']], ['failed', 'awaiting_validation'])
        self.assertIn('Invalid recipe', ledger['records'][0]['reason'])

    def test_engine_phases_and_valves(self):
        from figure_components import Parts, c_four_stroke
        for stroke in ('intake', 'compression', 'power', 'exhaust'):
            parts = Parts()
            c_four_stroke(parts, dict(stroke=stroke, progress=.5))
            lines = dict(parts.items)
            self.assertEqual(lines['inlet']['points'][0][1] == -58, stroke == 'intake')
            self.assertEqual(lines['outlet']['points'][0][1] == -58, stroke == 'exhaust')
            self.assertGreater(parts.terminals['pin'][1], -36)
            self.assertLess(parts.terminals['pin'][1], 8)
        with self.assertRaises(ValueError):
            c_four_stroke(Parts(), dict(stroke='compression', progress=1.2))

    def test_host_stage_statistics(self):
        from usage_metrics import summarize_host
        path = self.root/'usage.jsonl'
        path.write_text((json.dumps(dict(stage='host_image', seconds=2.5, request_id='r', usage={}))+'\n')*2)
        self.assertEqual(summarize_host(path, 'normalized')['host_stages']['host_image'],
                         {'calls': 1, 'seconds': 2.5})

    def test_other_subject_components(self):
        for kind in ('pulley', 'right_angle'):
            facts = {'objects': [{'id': 'obj', 'kind': kind}]}
            self.f.update(understanding=facts, drawing={'scene': dict(width=200, height=160,
                          structure=facts, elements=[dict(kind='component', type=kind,
                          id='obj', object_id='obj', at=[100, 80])])})
            record = self.run_fig(kind)['records'][0]
            self.assertEqual(record['state'], 'awaiting_validation', record)

    def hybrid(self):
        path = self.root / 'background.png'
        image = Image.new('RGB', (800, 600), 'white')
        draw = ImageDraw.Draw(image)
        draw.rectangle([160, 180, 460, 440], outline='black', width=6)
        image.save(path)
        facts = {'objects': [{'id': 'arrow'}], 'arrows': [{'element_id': 'a', 'direction': 'right'}]}
        scene = dict(width=400, height=300, structure=facts, elements=[dict(id='a', kind='line',
                     object_id='arrow', points=[[230, 150], [340, 150]], arrow='end', stroke_width=2)])
        self.f.update(figure_type='illustration', understanding={'objects': [{'id': 'box'}], 'overlay_facts': facts},
                      drawing={'generated_png': path.name, 'overlay': {'background_sha256': sha256(path),
                               'anchors': [[230, 150]], 'scene': scene}})

    def test_hybrid_registration_and_output(self):
        self.hybrid()
        ledger = self.run_fig()
        entry = ledger['records'][0]['attempts'][-1]
        self.assertEqual(entry['drawing_method'], 'hybrid')
        self.assertNotEqual(entry['png_sha256'], entry['background_sha256'])
        self.assertEqual(entry['image_format'], 'png')
        self.f['drawing']['overlay']['anchors'] = [[20, 20]]
        self.assertIn('Registration', self.run_fig('miss')['records'][0]['reason'])
        self.f['drawing']['overlay']['background_sha256'] = 'changed'
        self.assertIn('changed', self.run_fig('drift')['records'][0]['reason'])

    def test_snap_and_label_relocation(self):
        self.hybrid()
        layer = self.f['drawing']['overlay']
        layer.pop('anchors')
        layer['snap'] = [dict(id='a', radius=10)]
        scene = layer['scene']
        scene['elements'][0]['points'][0][0] = 234
        scene['structure']['labels'] = [dict(id='F', target='arrow', text='F')]
        scene['elements'].append(dict(kind='label', id='force', label_id='F', object_id='arrow',
                                      at=[230,150], size=20, text='F'))
        layer['label_positions'] = {'force': [[300,120]]}
        record = self.run_fig()['records'][0]
        self.assertEqual(record['state'], 'awaiting_validation', record.get('reason'))
        resolved = record['attempts'][0]['registration']
        self.assertAlmostEqual(resolved['anchors'][0][0], 230, delta=1)
        self.assertEqual(resolved['labels']['force'], [300,120])
        layer['label_positions']['force'] = []
        failed = self.run_fig('blocked')['records'][0]
        self.assertEqual(failed['state'], 'needs_retry')
        self.assertIn('No clear label', failed['reason'])

    def test_missing_ink_fails_locally(self):
        self.hybrid()
        layer = self.f['drawing']['overlay']
        layer.pop('anchors')
        layer['snap'] = [dict(id='a', radius=5)]
        layer['scene']['elements'][0]['points'][0][0] = 270
        record = self.run_fig()['records'][0]
        self.assertEqual(record['state'], 'needs_retry')
        self.assertIn('No registration ink', record['reason'])

    def test_auto_format_by_figure(self):
        self.doc = document(self.root, count=2)
        self.f = self.doc['figure_task']['figures'][1]
        self.hybrid()
        ledger = self.run_fig()
        output, _ = flow.complete(ledger, reviews(ledger), self.root)
        self.assertEqual([a['format'] for a in output['figure_processing']['assets']], ['svg', 'png'])
        self.assertFalse((self.root/'images/figure-f1-a1.png').exists())

    def test_intent_and_diagnostics(self):
        for text in ('不要忠实还原，按题意重绘', '按题意重绘，不必保持原图比例'):
            self.assertEqual(parse(text, ['image'])['redraw_strategy'], 'semantic')
        self.assertEqual(parse('Word，图片重绘', ['image'], confirmed={'word': True})['image_mode'], 'redraw')
        with self.assertRaises(ValueError):
            parse('Word，图片重绘', ['image'], confirmed={'word': False})
        with patch('doctor.find_spec', return_value=None):
            self.assertEqual(diagnose('text')['status'], 'ready')
            self.assertIn('PIL', diagnose('docx')['missing_dependencies'])
        self.assertTrue(diagnose('images')['bundled_fonts'])

    def test_incremental_pdf_resources(self):
        def make(name, offset):
            path = self.root/name
            pdf = Canvas(str(path), pagesize=(240, 300))
            for page in range(3):
                pdf.drawString(10, 260, str(page))
                pdf.circle(80, 90, 15 + (offset if page == 1 else 0))
                pdf.showPage()
            pdf.save()
            return path
        path = self.root/'first.json'
        with patch.object(pages, '_font_fingerprint', return_value='test'):
            record = pages.render_review(make('old.pdf', 0), path, renderer='pdf', dpi=100)
            template = pages.review_template(record)
            for row in template['reviews']:
                row.update(review_status='pass', notes=['fixture'])
            pages.submit_reviews(path, template)
            after = pages.render_review(make('new.pdf', 8), self.root/'second.json', previous=path,
                                        renderer='pdf', dpi=100)
        self.assertEqual(after['rasterized_pages'], 1, after)
        self.assertEqual(pages.summary(after)['reused_pages'], [1, 3])
