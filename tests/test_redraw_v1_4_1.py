"""1.4.1 fixes against the 1.4.0 development spec: svgBlip, clearance, apparatus, same-source groups."""
from copy import deepcopy
from io import BytesIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from zipfile import ZipFile

from PIL import Image, ImageChops

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
SCRIPTS = ROOT / 'plugins/image-print-extractor/skills/image-print-extractor/scripts'
SAMPLES = ROOT / 'samples/v1_4_redraw'
for p in (str(SCRIPTS), str(TESTS), str(SAMPLES)):
    if p not in sys.path:
        sys.path.insert(0, str(p))

from docx_audit import audit, document_signature  # noqa: E402
from figure_components import expand_scene  # noqa: E402
from figure_drawing import (  # noqa: E402
    check_print_readability, compose_group_tiles, pick_font, render, safe_svg,
)
from figure_workflow import _verified_labels_from_scene  # noqa: E402
import pipeline  # noqa: E402
from svg_raster import rasterize_svg_bytes  # noqa: E402
from test_figures import document  # noqa: E402
from test_redraw_v1_1 import _fill_reviews  # noqa: E402


def _has_cjk_font():
    try:
        pick_font(16, '液体')
        return True
    except ValueError:
        return False


def _norm(text):
    return text.translate(str.maketrans('₀₁₂₃₄₅₆₇₈₉', '0123456789'))


class SvgBlipAndRasterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_rasterizer_matches_renderer_geometry(self):
        scene = {'width': 200, 'height': 120, 'elements': [
            {'id': 'l', 'kind': 'line', 'points': [[10, 10], [190, 110]], 'stroke_width': 1.5},
            {'id': 'c', 'kind': 'circle', 'center': [60, 60], 'radius': 20, 'stroke_width': 1.2},
            {'id': 't', 'kind': 'label', 'at': [120, 40], 'text': 'AB', 'size': 18}]}
        svg_p, png_p = self.root / 'a.svg', self.root / 'a.png'
        render(scene, svg_p, png_p)
        with Image.open(png_p) as im:
            native = im.convert('L')
        raster = rasterize_svg_bytes(svg_p.read_bytes(), width_px=native.width).convert('L')
        self.assertEqual(raster.size, native.size)
        strong = ImageChops.difference(native, raster).point(lambda v: 255 if v > 128 else 0)
        self.assertLess(sum(strong.histogram()[255:]), native.width * native.height * 0.002)
        px = raster.convert('RGB').getpixel((0, 0))
        self.assertEqual(px, (255, 255, 255))

    def test_audit_flags_bare_svg_in_main_blip(self):
        sample = SAMPLES / 's01_s05_vector.docx'
        if not sample.is_file():
            self.skipTest('sample bundle not built')
        self.assertEqual(document_signature(sample)['problems'], [])
        # Rewrite every main blip to point at the SVG part directly (the 1.4.0 layout) -> rejected.
        buf = BytesIO()
        with ZipFile(sample) as zin, ZipFile(buf, 'w') as zout:
            rels = zin.read('word/_rels/document.xml.rels').decode()
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename == 'word/document.xml':
                    text = data.decode()
                    import re
                    for main, svg in re.findall(r'<a:blip r:embed="(rId\d+)"><a:extLst><a:ext uri="[^"]+">'
                                                r'<asvg:svgBlip[^>]*r:embed="(rId\d+)"', text):
                        text = text.replace(f'<a:blip r:embed="{main}">', f'<a:blip r:embed="{svg}">', 1)
                    text = re.sub(r'<a:extLst>.*?</a:extLst>', '', text)
                    data = text.encode()
                zout.writestr(item, data)
        bare = self.root / 'bare.docx'
        bare.write_bytes(buf.getvalue())
        problems = document_signature(bare)['problems']
        self.assertTrue(any('asvg:svgBlip' in p for p in problems), problems)


class ClearanceAndApparatusTests(unittest.TestCase):
    def test_label_touching_or_near_a_line_is_rejected(self):
        for dy, ok in ((0, False), (6, False), (10, False), (-6, True), (16, True)):
            scene = {'width': 200, 'height': 120, 'elements': [
                {'id': 'w', 'kind': 'line', 'points': [[20, 60], [180, 60]], 'stroke_width': 1.2},
                {'id': 't', 'kind': 'label', 'at': [90, 60 + dy], 'text': 'L', 'size': 16}]}
            self.assertEqual(check_print_readability(scene)['ok'], ok, dy)

    def test_print_thresholds_main_small_and_stroke(self):
        base = {'width': 100, 'height': 80, 'elements': [
            {'id': 'w', 'kind': 'line', 'points': [[5, 70], [95, 70]], 'stroke_width': 1.0},
            {'id': 't', 'kind': 'label', 'at': [10, 30], 'text': 'A', 'size': 2.2}]}
        # 80 mm over 100 units: 2.2 -> 1.76 mm main label (< 1.8)
        self.assertIn('主标注阈值', ' '.join(check_print_readability(base)['issues']))
        small = deepcopy(base)
        small['elements'][1]['small'] = True
        self.assertTrue(check_print_readability(small)['ok'])
        thin = deepcopy(base)
        thin['elements'][1]['size'] = 4
        thin['elements'][0]['stroke_width'] = 0.14  # 0.112 mm
        self.assertIn('最细线条', ' '.join(check_print_readability(thin)['issues']))

    def _dial(self, index, **params):
        return {'width': 185, 'height': 190, 'elements': [
            {'id': 'dial', 'kind': 'component', 'type': 'meter_dial', 'object_id': 'dial', 'at': [92, 112],
             'params': {'ranges': [[0, 3], [0, 0.6]], 'major_ticks': 3, 'minor_ticks': 10,
                        'needle_index': index, 'needle_range': 1, 'unit': 'A',
                        'terminals': ['-', '0.6', '3'], **params}}]}

    def test_meter_unit_never_crossed_and_large_range_outside(self):
        for index in range(0, 31):
            ex = expand_scene(self._dial(index, inner_label_offset=8, scale_label_size=9))
            hits = [c for c in check_print_readability(self._dial(index, inner_label_offset=8, scale_label_size=9))
                    ['label_collisions'] if c[0] == 'dial/unit']
            self.assertEqual(hits, [], index)
        by_id = {e['id']: e for e in ex['elements']}
        self.assertLess(by_id['dial/value0_1']['at'][1], by_id['dial/value1_1']['at'][1])  # 0–3 outside (above)

    def test_needle_through_unit_letter_is_caught(self):
        scene = self._dial(15)
        scene['elements'].append({'id': 'u2', 'kind': 'label', 'at': [92, 75], 'text': 'A', 'size': 13})
        res = check_print_readability(scene)
        self.assertIn(('u2', 'dial/needle'), res['label_collisions'])

    def _stand(self, **stand):
        return {'width': 200, 'height': 270, 'elements': [
            {'id': 'stand', 'kind': 'component', 'type': 'iron_stand', 'object_id': 'stand', 'at': [105, 196],
             'params': {'ring_y': -28, **stand}},
            {'id': 'lamp', 'kind': 'component', 'type': 'alcohol_lamp', 'object_id': 'lamp', 'at': [105, 218],
             'params': {'lit': True}},
            {'id': 'net', 'kind': 'component', 'type': 'asbestos_net', 'object_id': 'net', 'at': [105, 161]},
            {'id': 'beaker', 'kind': 'component', 'type': 'beaker', 'object_id': 'beaker', 'at': [105, 122],
             'params': {'liquid': 0.5, 'spout': True}}]}

    def test_coaxial_stand_passes_and_interpenetration_is_rejected(self):
        expand_scene(self._stand())
        shifted = self._stand()
        shifted['elements'][0]['at'] = [150, 196]  # stand axis off the vessels: its rod runs through them
        with self.assertRaisesRegex(ValueError, '穿入'):
            expand_scene(shifted)
        sunk = self._stand()
        sunk['elements'][1]['at'] = [105, 226]
        with self.assertRaisesRegex(ValueError, '底座'):
            expand_scene(sunk)
        flame = self._stand()
        flame['elements'][1]['at'] = [105, 210]
        flame['elements'][0]['params']['base_width'] = 110
        with self.assertRaisesRegex(ValueError, '火焰|底座'):
            expand_scene(flame)

    def test_bubbles_must_be_submerged(self):
        def tile(top_y):
            return {'width': 180, 'height': 270, 'elements': [
                {'id': 'beaker', 'kind': 'component', 'type': 'beaker', 'object_id': 'beaker', 'at': [100, 118],
                 'params': {'liquid': 0.7}},
                {'id': 'b1', 'kind': 'circle', 'center': [92, 145], 'radius': 5.8, 'fill': 'white'},
                {'id': 'b2', 'kind': 'circle', 'center': [106, 128], 'radius': 3.8, 'fill': 'white'},
                {'id': 'b3', 'kind': 'circle', 'center': [98, top_y], 'radius': 2.0, 'fill': 'white'}]}
        u = {'state_checks': [{'kind': 'monotonic_radius', 'elements': ['b1', 'b2', 'b3'],
                               'direction': 'up', 'trend': 'decreasing'}]}
        expand_scene(tile(113), understanding=u)
        with self.assertRaisesRegex(ValueError, '越出液面'):
            expand_scene(tile(101), understanding=u)


class TopologyTests(unittest.TestCase):
    def _two_wire(self, via_b):
        return {'width': 300, 'height': 200, 'elements': [
            {'id': 'P', 'kind': 'component', 'type': 'binding_post', 'object_id': 'P', 'at': [40, 100]},
            {'id': 'Q', 'kind': 'component', 'type': 'binding_post', 'object_id': 'Q', 'at': [260, 60]},
            {'id': 'R', 'kind': 'component', 'type': 'binding_post', 'object_id': 'R', 'at': [260, 140]},
            {'id': 'w1', 'kind': 'wire', 'from': 'P.p', 'to': 'Q.p', 'route': 'curve', 'via': [[150, 100], [200, 70]]},
            {'id': 'w2', 'kind': 'wire', 'from': 'P.p', 'to': 'R.p', 'route': 'curve', 'via': via_b}]}

    def test_shared_post_wires_need_departure_angle(self):
        u = {'terminal_connections': [['P.p', 'Q.p'], ['P.p', 'R.p']]}
        expand_scene(self._two_wire([[120, 140], [200, 140]]), understanding=u)
        with self.assertRaisesRegex(ValueError, '共端导线'):
            expand_scene(self._two_wire([[150, 100], [200, 70], [240, 100]]), understanding=u)

    def test_wire_through_lamp_base_or_meter_window_is_rejected(self):
        scene = {'width': 300, 'height': 220, 'elements': [
            {'id': 'L', 'kind': 'component', 'type': 'phys_lamp_holder', 'object_id': 'L', 'at': [150, 80]},
            {'id': 'P', 'kind': 'component', 'type': 'binding_post', 'object_id': 'P', 'at': [200, 100]},
            {'id': 'w', 'kind': 'wire', 'from': 'P.p', 'to': 'L.a', 'route': 'direct'}]}
        with self.assertRaisesRegex(ValueError, '主体禁区'):
            expand_scene(scene, understanding={'terminal_connections': [['P.p', 'L.a']]})
        meter = {'width': 240, 'height': 200, 'elements': [
            {'id': 'A', 'kind': 'component', 'type': 'phys_meter', 'object_id': 'A', 'at': [120, 100],
             'params': {'kind': 'A', 'terminals': ['-', '0.6', '3']}},
            {'id': 'P', 'kind': 'component', 'type': 'binding_post', 'object_id': 'P', 'at': [120, 20]},
            {'id': 'w', 'kind': 'wire', 'from': 'P.p', 'to': 'A.0.6', 'route': 'direct'}]}
        with self.assertRaisesRegex(ValueError, '主体禁区'):
            expand_scene(meter, understanding={'terminal_connections': [['P.p', 'A.0.6']]})

    def test_meter_range_follows_terminal_connections(self):
        scene = {'width': 200, 'height': 160, 'elements': [
            {'id': 'A', 'kind': 'component', 'type': 'phys_meter', 'object_id': 'A', 'at': [100, 70],
             'params': {'kind': 'A', 'ranges': [[0, 3], [0, 0.6]], 'terminals': ['-', '0.6', '3'],
                        'needle': 1.2, 'needle_range': 0}},
            {'id': 'P', 'kind': 'component', 'type': 'binding_post', 'object_id': 'P', 'at': [100, 140]},
            {'id': 'w', 'kind': 'wire', 'from': 'A.0.6', 'to': 'P.p', 'route': 'direct'}]}
        u = {'terminal_connections': [['A.0.6', 'P.p']],
             'data_space': {'readings': [{'component_id': 'A', 'value': 1.2, 'tolerance': 0.02}]}}
        with self.assertRaisesRegex(ValueError, '量程上限'):
            expand_scene(scene, understanding=u)


class GroupSameSourceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_group_png_is_the_rasterized_svg_and_print_sized(self):
        scene = {'width': 200, 'height': 150, 'elements': [
            {'id': 'l', 'kind': 'line', 'points': [[10, 10], [190, 140]]}]}
        tiles = []
        for sid, lbl in (('jia', '甲'), ('yi', '乙')):
            svg = self.root / f'{sid}.svg'
            render(scene, svg)
            tiles.append({'subfigure_id': sid, 'label': lbl, 'svg_path': svg})
        layout = {'caption_position': 'bottom', 'group_caption': '图1'}
        res = compose_group_tiles(tiles, self.root / 'g.png', output_svg=self.root / 'g.svg', layout=layout)
        self.assertGreaterEqual(res['size'][0], 1772)
        with Image.open(self.root / 'g.png') as im:
            png = im.convert('L')
        again = rasterize_svg_bytes((self.root / 'g.svg').read_bytes(), width_px=png.width).convert('L')
        self.assertEqual(ImageChops.difference(png, again).getbbox(), None)
        safe_svg(self.root / 'g.svg')

    def test_export_format_rejects_drifted_geometry(self):
        doc = document(self.root, count=1)
        for b in doc['blocks'][:4]:
            b['selection'] = {'category': 'MAIN_CONTENT', 'relation': 'main', 'certainty': 'high', 'reason': 'x'}
        scan = self.root / 'scan.png'
        Image.new('RGB', (400, 300), 'white').save(scan)
        cand = self.root / 'c.json'
        cand.write_text(json.dumps(doc, ensure_ascii=False), encoding='utf-8')
        st = pipeline.run_command(cand, 'r1', source=scan, image_mode='redraw', fmt='images', output=self.root / 'o')
        tpl = json.loads((self.root / st['files']['review_template']).read_text(encoding='utf-8'))
        (self.root / st['files']['reviews']).write_text(json.dumps(_fill_reviews(tpl), ensure_ascii=False), encoding='utf-8')
        state_p = self.root / 'r1-work/r1.state.json'
        pipeline.review_command(state_p, self.root / st['files']['reviews'])
        man = pipeline.export_format_command(state_p, 'png', self.root / 'sup')
        self.assertTrue((self.root / 'sup' / man['figures'][0]['png']).is_file())
        state = json.loads(state_p.read_text(encoding='utf-8'))
        ledger_p = self.root / state['files']['reviewed_ledger']
        ledger = json.loads(ledger_p.read_text(encoding='utf-8'))
        ledger['records'][0]['attempts'][-1]['svg_sha256'] = '0' * 64
        ledger_p.write_text(json.dumps(ledger, ensure_ascii=False), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '拒绝补导'):
            pipeline.export_format_command(state_p, 'png', self.root / 'sup2')


class FixtureManifestTests(unittest.TestCase):
    """The S01–S05 sample scenes must encode the ground truth recorded in the fixture manifest."""

    def test_samples_match_manifest_ground_truth(self):
        if not _has_cjk_font() and os.environ.get('GITHUB_ACTIONS') != 'true':
            self.skipTest('No system CJK font installed')
        import build_s01_s05_samples as b
        manifest = json.loads((TESTS / 'fixtures/redraw_v1_4/manifest.json').read_text(encoding='utf-8'))
        fx = {f['id']: f for f in manifest['fixtures']}
        alias = {'L2.c': 'L2.a', 'L2.d': 'L2.b'}
        for sid, builder in (('S01', b.build_s01_scene), ('S02', b.build_s02_scene)):
            sc, u = builder()
            want = sorted(tuple(sorted(alias.get(t, t) for t in pair)) for pair in fx[sid]['terminal_connections'])
            got = sorted(tuple(sorted(pair)) for pair in u['terminal_connections'])
            self.assertEqual(got, want, sid)
            labels = {_norm(t) for t in _verified_labels_from_scene(expand_scene(sc, understanding=u))}
            for lbl in fx[sid]['required_labels']:
                self.assertIn(_norm(lbl), labels, f'{sid} {lbl}')
        tiles = {sid: (sc, u) for sid, _, sc, u in b.build_s05_tiles()}
        sc, u = tiles['bing']
        want = sorted(tuple(sorted(p)) for p in fx['S05']['terminal_connections'])
        self.assertEqual(sorted(tuple(sorted(p)) for p in u['terminal_connections']), want)
        yi = expand_scene(tiles['yi'][0], understanding=tiles['yi'][1])
        self.assertTrue(any(e['id'] == 'dial/needle' for e in yi['elements']))
        self.assertEqual(tiles['yi'][1]['data_space']['readings'][0]['value'], fx['S05']['meter_dial_value'])
        labels = {_norm(t) for sid_ in ('jia', 'bing')
                  for t in _verified_labels_from_scene(expand_scene(tiles[sid_][0], understanding=tiles[sid_][1]))}
        for lbl in set(fx['S05']['required_labels']) - {'甲', '乙', '丙'}:
            self.assertIn(_norm(lbl), labels, lbl)


if __name__ == '__main__':
    unittest.main()
