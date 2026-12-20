"""Unit tests for chemistry apparatus components, glass_tube, drawing ergonomics, opt-in generative, and scan cleaning."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / 'plugins' / 'image-print-extractor' / 'skills' / 'image-print-extractor' / 'scripts'
sys.path.insert(0, str(SCRIPTS))

from figure_components import COMPONENTS, expand_scene, preflight  # noqa: E402
from figure_drawing import (  # noqa: E402
    CHECKS, _is_cjk, check_black_white, clean_scan_image, drawing_profile, layout_label, render, safe_svg,
)
from figure_workflow import allows_generative, complete, generate, plan, review_template  # noqa: E402


class ChemistryApparatusTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _source_png(self, name='src.png'):
        p = self.root / name
        img = Image.new('RGB', (400, 300), (195, 198, 202))
        d = ImageDraw.Draw(img)
        # Simulated faint reverse-side bleed-through and dark printed figure
        d.rectangle((20, 20, 380, 280), outline=(170, 172, 176), width=3)
        d.rectangle((120, 80, 280, 220), outline=(25, 25, 25), width=4)
        img.save(p, format='PNG')
        return p

    def test_is_cjk_includes_circled_and_roman_numerals(self):
        for ch in ('①', '②', '④', '⑩', '⑳', 'Ⅰ', 'Ⅱ', 'Ⅲ', 'Ⅻ'):
            self.assertTrue(_is_cjk(ch), f'{ch!r} should be treated as CJK')
        u = {'objects': [{'id': 'o1', 'kind': 'node'}],
             'labels': [{'id': 'l1', 'target': 'o1', 'text': '①②'}, {'id': 'l2', 'target': 'o1', 'text': '操作Ⅲ'}],
             'arrows': [], 'connections': []}
        scene = {'width': 200, 'height': 120, 'structure': u, 'elements': [
            {'id': 'b1', 'kind': 'rect', 'object_id': 'o1', 'at': [20, 20], 'width': 160, 'height': 80},
            {'id': 't1', 'kind': 'label', 'label_id': 'l1', 'object_id': 'o1', 'at': [60, 65], 'size': 18, 'anchor': 'middle', 'text': '①②'},
            {'id': 't2', 'kind': 'label', 'label_id': 'l2', 'object_id': 'o1', 'at': [135, 65], 'size': 18, 'anchor': 'middle', 'text': '操作Ⅲ'},
        ]}
        meta = render(scene, self.root / 'cjk.svg', self.root / 'cjk.png', understanding=u)
        self.assertNotIn('font_fallback', meta)
        safe_svg(self.root / 'cjk.svg')

    def test_multiline_label_renders_and_outlines(self):
        u = {'objects': [{'id': 'box', 'kind': 'box'}],
             'labels': [{'id': 'l1', 'target': 'box', 'text': '黄花\n青蒿'}],
             'arrows': [], 'connections': []}
        scene = {'width': 200, 'height': 140, 'structure': u, 'elements': [
            {'id': 'r1', 'kind': 'rect', 'object_id': 'box', 'at': [50, 25], 'width': 100, 'height': 80},
            {'id': 't1', 'kind': 'label', 'label_id': 'l1', 'object_id': 'box', 'at': [100, 60], 'size': 18, 'anchor': 'middle', 'text': '黄花\n青蒿'},
        ]}
        laid = layout_label(scene['elements'][1])
        self.assertTrue(laid.get('multiline'))
        self.assertGreater(laid['runs'][-1]['dy'], laid['runs'][0]['dy'])
        render(scene, self.root / 'ml.svg', self.root / 'ml.png', understanding=u, outline_text=True)
        render(scene, self.root / 'ml_txt.svg', None, understanding=u, outline_text=False)
        safe_svg(self.root / 'ml.svg')
        safe_svg(self.root / 'ml_txt.svg')
        self.assertIn('y=', (self.root / 'ml_txt.svg').read_text(encoding='utf-8'))

    def test_semantic_arrow_direction_accepts_sector_and_rejects_reverse(self):
        pts = [[40, 100], [100, 100], [120, 60], [180, 40]]
        u_ok = {'objects': [{'id': 'a', 'kind': 'arrow'}], 'labels': [],
                'arrows': [{'element_id': 'c1', 'direction': 'up_right'}], 'connections': []}
        sc_ok = {'width': 220, 'height': 140, 'structure': u_ok, 'elements': [
            {'id': 'c1', 'kind': 'curve', 'object_id': 'a', 'points': pts, 'arrow': 'end'}]}
        render(sc_ok, self.root / 'arr.svg', self.root / 'arr.png', understanding=u_ok)
        u_bad = {'objects': [{'id': 'a', 'kind': 'arrow'}], 'labels': [],
                 'arrows': [{'element_id': 'c1', 'direction': 'left'}], 'connections': []}
        sc_bad = {**sc_ok, 'structure': u_bad}
        with self.assertRaisesRegex(ValueError, 'Arrow direction'):
            render(sc_bad, self.root / 'bad_arr.svg', None, understanding=u_bad)

    def test_all_13_new_chemistry_components_registered_and_expand(self):
        expected = [
            'funnel', 'separatory_funnel', 'thistle_funnel', 'distillation_flask',
            'condenser', 'adapter', 'conical_flask', 'evaporating_dish',
            'wash_bottle', 'combustion_tube', 'glass_rod', 'graduated_cylinder', 'dropper',
        ]
        for name in expected:
            self.assertIn(name, COMPONENTS)
            u = {'objects': [{'id': 'x', 'kind': name}], 'labels': [], 'arrows': [], 'connections': []}
            scene = {'width': 'auto', 'height': 'auto', 'fit': {'margin': 12}, 'structure': u,
                     'elements': [{'id': 'c1', 'kind': 'component', 'type': name, 'object_id': 'x', 'at': [100, 100]}]}
            expanded = expand_scene(scene, understanding=u)
            render(scene, self.root / f'{name}.svg', self.root / f'{name}.png', understanding=u)
            safe_svg(self.root / f'{name}.svg')
            self.assertGreater(len(expanded['elements']), 0)

    def test_glass_tube_double_wall_and_rubber_joint(self):
        u = {'objects': [{'id': 'w1', 'kind': 'wash_bottle'}, {'id': 'w2', 'kind': 'wash_bottle'}],
             'labels': [], 'arrows': [], 'connections': [['w1', 'w2']]}
        scene = {
            'width': 'auto', 'height': 'auto', 'fit': {'margin': 14}, 'structure': u,
            'elements': [
                {'id': 'B1', 'kind': 'component', 'type': 'wash_bottle', 'object_id': 'w1', 'at': [80, 100],
                 'params': {'liquid': 0.55, 'in_depth': 'deep', 'out_depth': 'shallow'}},
                {'id': 'B2', 'kind': 'component', 'type': 'wash_bottle', 'object_id': 'w2', 'at': [200, 100],
                 'params': {'liquid': 0.55, 'in_depth': 'deep', 'out_depth': 'shallow'}},
                {'id': 'gt1', 'kind': 'glass_tube', 'from': 'B1.outlet', 'to': 'B2.inlet',
                 'route': 'arch', 'tube_width': 3.5, 'rubber_joint': True},
            ],
        }
        expanded = expand_scene(scene, understanding=u)
        ids = {e['id'] for e in expanded['elements']}
        self.assertIn('gt1/wall_a', ids)
        self.assertIn('gt1/wall_b', ids)
        self.assertIn('gt1/joint', ids)
        render(scene, self.root / 'gt.svg', self.root / 'gt.png', understanding=u)
        safe_svg(self.root / 'gt.svg')

    def test_test_tube_extended_stopper_and_strip(self):
        u = {'objects': [{'id': 't1', 'kind': 'test_tube'}], 'labels': [], 'arrows': [], 'connections': []}
        scene = {'width': 'auto', 'height': 'auto', 'fit': {'margin': 12}, 'structure': u, 'elements': [
            {'id': 'D', 'kind': 'component', 'type': 'test_tube', 'object_id': 't1', 'at': [80, 100],
             'params': {'stopper': True, 'in_depth': 'deep', 'out_depth': 'shallow', 'strip': True}},
        ]}
        expanded = expand_scene(scene, understanding=u)
        self.assertTrue(any(e['id'] == 'D/strip' for e in expanded['elements']))
        self.assertTrue(any(e['id'] == 'D/stopper' for e in expanded['elements']))
        render(scene, self.root / 'tt.svg', self.root / 'tt.png', understanding=u)

    def test_apparatus_opt_in_generative_route(self):
        item_default = {'figure_type': 'apparatus', 'relation': 'main'}
        item_optin = {'figure_type': 'apparatus', 'relation': 'main', 'allow_generative': True}
        self.assertFalse(allows_generative(item_default))
        self.assertTrue(allows_generative(item_optin))
        self.assertEqual(drawing_profile(item_optin, 'semantic', 'both')['method'], 'scene_or_generated_png')
        self.assertEqual(drawing_profile(item_optin, 'semantic', 'svg')['method'], 'component_scene')

    def test_clean_scan_image_fallback_and_generated(self):
        src = self._source_png()
        out_fb = self.root / 'cleaned_fb.png'
        meta = clean_scan_image(src, out_fb, mode='fallback')
        self.assertEqual(meta['mode'], 'fallback')
        with Image.open(out_fb) as im:
            px = im.getpixel((5, 5))
            self.assertEqual(px, (255, 255, 255))  # gray paper wiped to pure white
            dark_px = im.getpixel((120, 150))
            self.assertLess(dark_px[0], 40)        # printed ink deepened toward black
        # Generated mode normalization makes soft line art pass check_black_white
        soft = self.root / 'soft_gen.png'
        g = Image.new('RGB', (300, 220), (244, 244, 244))
        ImageDraw.Draw(g).rectangle((60, 40, 240, 180), outline=(45, 45, 45), width=4)
        g.save(soft)
        out_gen = self.root / 'cleaned_gen.png'
        clean_scan_image(soft, out_gen, mode='generated')
        check_black_white(out_gen)

    def test_workflow_clean_fallback_preserves_source_sha_and_records_cleaned_sha(self):
        src = self._source_png('f_bad.png')
        doc = {
            'blocks': [{'type': 'text', 'id': 'q1', 'text': '题1'},
                       {'type': 'image', 'id': 'i1', 'figure_id': 'f1', 'path': 'f_bad.png'}],
            'figure_task': {
                'schema_version': 1, 'task_id': 't1', 'page_count': 1, 'scan_complete': True,
                'figures': [{
                    'figure_id': 'f1', 'source_page': 1, 'source_bbox': [0, 0, 400, 300],
                    'source_path': 'f_bad.png', 'parent_block_id': 'q1',
                    'figure_type': 'apparatus', 'relation': 'main',
                    'redrawable': False, 'critical_uncertainty': False,
                    'understanding': {'objects': [{'id': 'a', 'kind': 'apparatus'}]},
                }],
            },
        }
        ledger = generate(doc, self.root, self.root / 'out', mode='redraw',
                          image_fallback='original', clean_fallback=True)
        result, _ = complete(ledger, [], self.root)
        fb = result['blocks'][1]['fallback']
        self.assertTrue(fb['cleaned'])
        self.assertIn('cleaned_sha256', fb)
        self.assertNotEqual(fb['cleaned_sha256'], fb['source_sha256'])
        self.assertTrue((self.root / result['blocks'][1]['path']).is_file())

    def test_preflight_cli_and_plan_group_warning(self):
        self._source_png('f1.png')
        u = {'objects': [{'id': 'a', 'kind': 'beaker'}], 'labels': [], 'arrows': [], 'connections': []}
        cand = {
            'blocks': [{'type': 'text', 'id': 'q1', 'text': 'q1'},
                       {'type': 'image', 'id': 'i1', 'figure_id': 'f1', 'path': 'f1.png'}],
            'figure_task': {
                'schema_version': 1, 'task_id': 't1', 'page_count': 1, 'scan_complete': True,
                'figures': [{
                    'figure_id': 'f1', 'source_page': 1, 'source_bbox': [0, 0, 400, 300],
                    'source_path': 'f1.png', 'parent_block_id': 'q1',
                    'figure_type': 'apparatus', 'relation': 'main',
                    'figure_group_id': 'grp1',
                    'redrawable': True, 'critical_uncertainty': False,
                    'understanding': u,
                    'drawing': {'scene': {'width': 'auto', 'height': 'auto', 'fit': {'margin': 12}, 'structure': u,
                                          'elements': [{'id': 'B1', 'kind': 'component', 'type': 'beaker', 'object_id': 'a', 'at': [80, 80]}]}},
                }],
            },
        }
        plan_res = plan(cand, mode='redraw')
        self.assertTrue(plan_res.get('warnings'))
        cpath = self.root / 'candidates.json'
        cpath.write_text(json.dumps(cand, ensure_ascii=False), encoding='utf-8')
        pf = preflight(cpath, self.root / 'pf', image_format='png')
        self.assertTrue(pf['ok'])
        self.assertEqual(pf['results'][0]['status'], 'ready')


if __name__ == '__main__':
    unittest.main()
