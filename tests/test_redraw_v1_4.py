"""v1.4.0 acceptance tests (A01–A07): SVG default, fonttools outlining, physics checks, Word SVG & audit."""
from copy import deepcopy
from io import BytesIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from docx import Document
from lxml import etree
from PIL import Image, ImageDraw

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
SCRIPTS = ROOT / 'plugins/image-print-extractor/skills/image-print-extractor/scripts'
SAMPLES = ROOT / 'samples/v1_4_redraw'
for p in (str(SCRIPTS), str(TESTS), str(SAMPLES)):
    if p not in sys.path:
        sys.path.insert(0, p)

import confirmation  # noqa: E402
from docx_audit import audit, consistency, document_signature  # noqa: E402
from export_docx import export_docx  # noqa: E402
from export_page import export as export_html  # noqa: E402
from figure_drawing import (  # noqa: E402
    CHECKS, check_black_white, check_print_readability, compose_group_tiles, pick_font, render, safe_svg, sha256,
    verify_unchanged_svg_regions,
)
from figure_workflow import complete, generate, prepare_repair, review_template  # noqa: E402
import pipeline  # noqa: E402
import variants  # noqa: E402
from test_figures import document, reviews, scene as base_scene  # noqa: E402
from test_redraw_v1_1 import _fill_reviews, _simple_scene  # noqa: E402


SVG_BLIP_URI = '{96DAC541-7B7A-43D3-8B79-37D633B846F1}'


def assert_svgblip_structure(test, zf):
    """Every SVG picture: main a:blip -> in-package PNG fallback, extLst/ext[uri]/asvg:svgBlip -> SVG."""
    ns = {'a': 'http://schemas.openxmlformats.org/drawingml/2006/main',
          'asvg': 'http://schemas.microsoft.com/office/drawing/2016/SVG/main',
          'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'}
    root = etree.fromstring(zf.read('word/document.xml'))
    rels = {r.get('Id'): r.get('Target') for r in etree.fromstring(zf.read('word/_rels/document.xml.rels'))}
    blips = root.findall('.//a:blip', ns)
    test.assertTrue(blips)
    svg_targets = []
    for blip in blips:
        main = rels[blip.get('{%s}embed' % ns['r'])]
        test.assertTrue(main.endswith('.png'), main)
        ext = blip.find('a:extLst/a:ext', ns)
        test.assertEqual(ext.get('uri'), SVG_BLIP_URI)
        svg_rid = ext.find('asvg:svgBlip', ns).get('{%s}embed' % ns['r'])
        test.assertTrue(rels[svg_rid].endswith('.svg'))
        svg_targets.append(rels[svg_rid])
    test.assertIn('image/svg+xml', zf.read('[Content_Types].xml').decode('utf-8'))
    return svg_targets


def _has_cjk_font():
    try:
        pick_font(16, '液体')
        return True
    except ValueError:
        return False


def _write_json(path, obj):
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf-8')
    return Path(path)


class RedrawV14Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.scan = self.root / 'scan.png'
        Image.new('RGB', (400, 300), 'white').save(self.scan)

    def _candidates(self):
        doc = document(self.root, count=1)
        doc['blocks'][0]['selection'] = {'category': 'MAIN_CONTENT', 'relation': 'main', 'certainty': 'high', 'reason': '题干'}
        doc['blocks'][1]['selection'] = {'category': 'MAIN_CONTENT', 'relation': 'main', 'certainty': 'high', 'reason': '插图'}
        doc['blocks'][2]['selection'] = {'category': 'MAIN_CONTENT', 'relation': 'main', 'certainty': 'high', 'reason': '选项'}
        doc['blocks'][3]['selection'] = {'category': 'MAIN_CONTENT', 'relation': 'main', 'certainty': 'high', 'reason': '公式'}
        return _write_json(self.root / 'candidates.json', doc)

    def test_a01_default_svg_zero_implicit_png_and_four_format_modes(self):
        cand = self._candidates()
        # 1. Default svg + html
        out_html = self.root / 'out_html'
        st = pipeline.run_command(cand, 'svg1', source=self.scan, image_mode='redraw', fmt='html', output=out_html)
        rev_path = self.root / st['files']['reviews']
        tpl = json.loads((self.root / st['files']['review_template']).read_text(encoding='utf-8'))
        # Preview PNG exists inside -work/review-previews, ZERO PNG inside svg1-images
        self.assertEqual(list((self.root / 'svg1-images').glob('*.png')), [])
        self.assertTrue(list((self.root / 'svg1-images').glob('*.svg')))
        self.assertTrue((self.root / tpl['reviews'][0]['view_files']['review_preview']).is_file())
        rev_path.write_text(json.dumps(_fill_reviews(tpl), ensure_ascii=False), encoding='utf-8')
        done = pipeline.review_command(self.root / 'svg1-work/svg1.state.json', rev_path)
        self.assertEqual(done['status'], 'completed')
        self.assertEqual(list((out_html / 'figures').glob('*.png')), [])
        self.assertEqual([p.name for p in (out_html / 'figures').glob('*.svg')], ['figure-02.svg'])
        self.assertIn('figure-02.svg', (out_html / 'result.html').read_text(encoding='utf-8'))
        self.assertIn('figure-02.svg', (out_html / 'result.md').read_text(encoding='utf-8'))

        # 2. Supplemental export-format -> png deterministically
        sup_png = self.root / 'sup_png'
        man_png = pipeline.export_format_command(self.root / 'svg1-work/svg1.state.json', 'png', sup_png)
        self.assertTrue((sup_png / 'f1.png').is_file())
        self.assertFalse((sup_png / 'f1.svg').exists())
        self.assertEqual(man_png['image_format'], 'png')

        # 3. Default svg + standalone --format images + docx
        out_imgs = self.root / 'out_imgs'
        st_img = pipeline.run_command(cand, 'svg2', source=self.scan, image_mode='redraw', fmt='images', output=out_imgs)
        tpl2 = json.loads((self.root / st_img['files']['review_template']).read_text(encoding='utf-8'))
        r2 = self.root / st_img['files']['reviews']
        r2.write_text(json.dumps(_fill_reviews(tpl2), ensure_ascii=False), encoding='utf-8')
        pipeline.review_command(self.root / 'svg2-work/svg2.state.json', r2)
        self.assertEqual(list(out_imgs.glob('*.png')), [])
        self.assertTrue((out_imgs / 'f1.svg').is_file())

        # 4. Explicit --image-format png and both
        out_png = self.root / 'out_png'
        st_p = pipeline.run_command(cand, 'png1', source=self.scan, image_mode='redraw',
                                    image_format='png', fmt='images', output=out_png)
        tpl_p = json.loads((self.root / st_p['files']['review_template']).read_text(encoding='utf-8'))
        rp = self.root / st_p['files']['reviews']
        rp.write_text(json.dumps(_fill_reviews(tpl_p), ensure_ascii=False), encoding='utf-8')
        pipeline.review_command(self.root / 'png1-work/png1.state.json', rp)
        self.assertEqual(list(out_png.glob('*.svg')), [])
        self.assertTrue((out_png / 'f1.png').is_file())
        # export-format -> svg from approved PNG run
        sup_svg = self.root / 'sup_svg'
        pipeline.export_format_command(self.root / 'png1-work/png1.state.json', 'svg', sup_svg)
        self.assertTrue((sup_svg / 'f1.svg').is_file())

        out_both = self.root / 'out_both'
        st_b = pipeline.run_command(cand, 'both1', source=self.scan, image_mode='redraw',
                                    image_format='both', fmt='html', output=out_both)
        tpl_b = json.loads((self.root / st_b['files']['review_template']).read_text(encoding='utf-8'))
        rb = self.root / st_b['files']['reviews']
        rb.write_text(json.dumps(_fill_reviews(tpl_b), ensure_ascii=False), encoding='utf-8')
        pipeline.review_command(self.root / 'both1-work/both1.state.json', rb)
        self.assertTrue((out_both / 'figures/figure-02.svg').is_file())
        self.assertTrue((out_both / 'figures/figure-02.png').is_file())

    def test_a02_confirmation_image_format_parsing(self):
        # Word / Print / HD requests must NOT leave svg default
        res1 = confirmation.parse('生成Word文档，需要高清打印版本，重新绘制插图', ['word', 'image'])
        self.assertTrue(res1['word'])
        self.assertEqual(res1['image_mode'], 'redraw')
        self.assertNotIn('image_format', res1)
        self.assertEqual(confirmation.image_format_value('导出高清Word用于打印'), None)
        # Explicit format requests
        res2 = confirmation.parse('生成Word，重绘插图并导出PNG', ['word', 'image'])
        self.assertEqual(res2['image_format'], 'png')
        res3 = confirmation.parse('SVG和PNG双格式都要，重绘插图', ['image'])
        self.assertEqual(res3['image_format'], 'both')
        res4 = confirmation.parse('不要PNG，只要SVG矢量图', ['image_format'])
        self.assertEqual(res4['image_format'], 'svg')
        res5 = confirmation.parse('不要SVG，只要位图PNG', ['image_format'])
        self.assertEqual(res5['image_format'], 'png')

    def test_a03_scientific_and_collision_negative_gates(self):
        # 1. meter_dial: reading outside <0.5*min_division (0.02/2=0.01) rejected
        u_dial = {
            'objects': [{'id': 'dial', 'kind': 'meter_dial'}],
            'connections': [], 'facts': {}, 'labels': [],
            'data_space': {'readings': [{'component_id': 'dial', 'value': 0.255, 'tolerance': 0.05}]},
        }
        sc_dial = {
            'width': 200, 'height': 180, 'structure': u_dial,
            'elements': [{'id': 'dial', 'kind': 'component', 'type': 'meter_dial', 'object_id': 'dial',
                          'at': [100, 115], 'params': {
                              'ranges': [[0, 3], [0, 0.6]], 'major_ticks': 3, 'minor_ticks': 10,
                              'needle_index': 12, 'needle_range': 1, 'unit': 'A',
                              'terminals': ['-', '0.6', '3'], 'wired_terminals': ['-', '0.6'],
                          }}],
        }
        with self.assertRaisesRegex(ValueError, '必须严格小于半个最小分度'):
            render(sc_dial, self.root / 'bad_tol.svg', understanding=u_dial)
        u_dial['data_space']['readings'][0]['tolerance'] = 0.004
        with self.assertRaisesRegex(ValueError, '实际渲染指针读数'):
            render(sc_dial, self.root / 'bad_dial1.svg', understanding=u_dial)

        # 2. Wired terminal range mismatch rejected
        sc_bad_range = deepcopy(sc_dial)
        sc_bad_range['elements'][0]['params']['wired_terminals'] = ['-', '3']
        u_dial['data_space']['readings'][0]['value'] = 0.24
        with self.assertRaisesRegex(ValueError, '接线端子.*量程上限'):
            render(sc_bad_range, self.root / 'bad_dial2.svg', understanding=u_dial)

        # 3. Symbolic circuit cannot use curve wire
        u_sym = {'objects': [{'id': 'B', 'kind': 'battery'}, {'id': 'L', 'kind': 'lamp'}],
                 'connections': [['B', 'L']], 'facts': {}, 'labels': []}
        sc_sym = {
            'width': 220, 'height': 160, 'structure': u_sym,
            'elements': [
                {'id': 'B', 'kind': 'component', 'type': 'battery', 'object_id': 'B', 'at': [60, 80]},
                {'id': 'L', 'kind': 'component', 'type': 'lamp', 'object_id': 'L', 'at': [160, 80]},
                {'id': 'w', 'kind': 'wire', 'from': 'B.a', 'to': 'L.a', 'route': 'curve'},
            ],
        }
        with self.assertRaisesRegex(ValueError, 'curve'):
            render(sc_sym, self.root / 'bad_sym.svg', understanding=u_sym)

        # 4. Physical wire through open knife switch gap rejected
        u_gap = {'objects': [{'id': 'B', 'kind': 'phys_battery'}, {'id': 'S', 'kind': 'phys_knife_switch'}],
                 'connections': [['B', 'S']], 'terminal_connections': [['B.pos', 'S.a']],
                 'facts': {}, 'labels': []}
        sc_gap = {
            'width': 280, 'height': 180, 'structure': u_gap,
            'elements': [
                {'id': 'B', 'kind': 'component', 'type': 'phys_battery', 'object_id': 'B', 'at': [210, 90]},
                {'id': 'S', 'kind': 'component', 'type': 'phys_knife_switch', 'object_id': 'S',
                 'at': [90, 90], 'params': {'state': 'open'}},
                {'id': 'w', 'kind': 'wire', 'from': 'B.pos', 'to': 'S.a', 'route': 'curve', 'via': [[140, 48], [90, 86]]},
            ],
        }
        with self.assertRaisesRegex(ValueError, '闸刀触点间隙区'):
            render(sc_gap, self.root / 'bad_gap.svg', understanding=u_gap)

        # 5. Label-element collision detected by check_print_readability
        sc_col = base_scene()
        sc_col['elements'][-1]['at'] = [230, 140]  # Crosses 'force' arrow stroke at y=135
        rd = check_print_readability(sc_col)
        self.assertFalse(rd['ok'])
        self.assertTrue(rd['label_collisions'])

        # 6. enforce_key_facts blocks physical circuit without terminal_connections
        doc = document(self.root, count=1, figure_type='circuit')
        doc['figure_task']['figures'][0].update(
            understanding={'objects': [{'id': 'B', 'kind': 'phys_battery'}, {'id': 'S', 'kind': 'phys_knife_switch'}],
                           'connections': [['B', 'S']], 'facts': {}, 'labels': []},
            drawing={'scene': {
                'width': 260, 'height': 180,
                'elements': [
                    {'id': 'B', 'kind': 'component', 'type': 'phys_battery', 'object_id': 'B', 'at': [80, 90]},
                    {'id': 'S', 'kind': 'component', 'type': 'phys_knife_switch', 'object_id': 'S', 'at': [180, 90]},
                    {'id': 'w', 'kind': 'wire', 'from': 'B.pos', 'to': 'S.a', 'route': 'curve', 'via': [[110, 50]]},
                ],
            }},
        )
        # Note: expand_scene runs cleanly inside _validate_key_facts before render when validate_terminal_connections runs
        bad_l = generate(doc, self.root, self.root / 'kf_bad', mode='redraw', enforce_key_facts=True)
        self.assertEqual(bad_l['records'][0]['state'], 'needs_retry')
        self.assertIn('terminal_connections', bad_l['records'][0]['reason'])

    def test_a04_fonttools_outlining_and_supersampled_png_aa(self):
        u = {'objects': [{'id': 'b', 'kind': 'beaker'}], 'connections': [], 'facts': {},
             'labels': [{'id': 'lbl', 'target': 'b', 'runs': [{'text': 'F'}, {'text': '1', 'script': 'sub'}]}]}
        sc = {
            'width': 220, 'height': 160, 'structure': u,
            'elements': [
                {'id': 'b', 'kind': 'line', 'object_id': 'b', 'points': [[20, 20], [180, 140]]},
                {'id': 'lbl', 'kind': 'label', 'object_id': 'b', 'label_id': 'lbl', 'at': [110, 40],
                 'runs': [{'text': 'F'}, {'text': '1', 'script': 'sub'}]},
            ],
        }
        svg_p, png_p = self.root / 'vec.svg', self.root / 'vec.png'
        render(sc, svg_p, png_p, understanding=u, outline_text=True)
        svg_txt = svg_p.read_text(encoding='utf-8')
        self.assertNotIn('<text', svg_txt)
        self.assertIn('data-role="label"', svg_txt)
        self.assertIn('<path', svg_txt)
        safe_svg(svg_p)
        # Supersampled PNG has neutral-gray AA edges (R==G==B, 0 < v < 255) and passes check_black_white
        check_black_white(png_p)
        with Image.open(png_p) as im:
            pixels = im.get_flattened_data() if hasattr(im, 'get_flattened_data') else im.getdata()
            grays = {px for px in pixels if 0 < px[0] < 255}
            self.assertTrue(grays)
            self.assertTrue(all(px[0] == px[1] == px[2] for px in grays))
        # Colored gray (R != G) still fails check_black_white
        tinted = self.root / 'tinted.png'
        Image.new('RGB', (400, 300), (255, 255, 255)).save(tinted)
        with Image.open(tinted) as im:
            ImageDraw.Draw(im).line((20, 20, 300, 200), fill=(120, 125, 120), width=4)
            im.save(tinted)
        with self.assertRaises(ValueError):
            check_black_white(tinted)

    def test_a04b_mixed_cjk_latin_runs_outlining_and_split(self):
        if not _has_cjk_font() and os.environ.get('GITHUB_ACTIONS') != 'true':
            self.skipTest('No system CJK font installed')
        u = {'objects': [{'id': 'b', 'kind': 'beaker'}], 'connections': [], 'facts': {},
             'labels': [{'id': 'lbl', 'target': 'b', 'runs': [{'text': '液体'}, {'text': 'a'}]}]}
        sc = {
            'width': 220, 'height': 160, 'structure': u,
            'elements': [
                {'id': 'b', 'kind': 'line', 'object_id': 'b', 'points': [[20, 20], [180, 140]]},
                {'id': 'lbl', 'kind': 'label', 'object_id': 'b', 'label_id': 'lbl', 'at': [110, 40],
                 'runs': [{'text': '液体'}, {'text': 'a'}]},
            ],
        }
        svg_p, png_p = self.root / 'mix.svg', self.root / 'mix.png'
        render(sc, svg_p, png_p, understanding=u, outline_text=True)
        svg_txt = svg_p.read_text(encoding='utf-8')
        self.assertNotIn('<text', svg_txt)
        self.assertIn('data-role="label"', svg_txt)
        self.assertIn('<path', svg_txt)
        safe_svg(svg_p)
        check_black_white(png_p)
        # Mixed run outline_text=False keeps STIX italic for 'a' and CJK font for '液体'
        svg_txt_mode = self.root / 'mix_text.svg'
        render(sc, svg_txt_mode, understanding=u, outline_text=False)
        txt_xml = svg_txt_mode.read_text(encoding='utf-8')
        self.assertIn('font-style="italic">a<', txt_xml)
        self.assertIn('>液体<', txt_xml)

    def test_a05_word_vector_svg_embedding_audit_and_student_leak_block(self):
        doc = document(self.root, count=1)
        ledger = generate(doc, self.root, self.root / 'imgs', mode='redraw')
        reviewed, _ = complete(ledger, reviews(ledger), self.root)
        # SVG via asvg:svgBlip; the main a:blip carries an in-package PNG fallback (no PNG on disk)
        rev_json = _write_json(self.root / 'rev.json', reviewed)
        docx_p = export_docx(rev_json, self.root / 'vec.docx', word_confirmed=True)
        with ZipFile(docx_p) as zf:
            self.assertEqual(assert_svgblip_structure(self, zf), ['media/image2.svg'])
        self.assertEqual(sorted(p.name for p in self.root.rglob('*.png') if p.name != 'scan.png'
                                and 'source' not in p.name and 'preview' not in p.name), [])
        self.assertTrue(audit(docx_p, student=False)['ok'])
        cons = consistency(docx_p, reviewed, source=rev_json)
        self.assertTrue(cons['ok'], cons)

        # Tampering with SVG hash or aspect ratio fails consistency/audit
        buf = BytesIO()
        with ZipFile(docx_p) as zin, ZipFile(buf, 'w') as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename == 'word/media/image2.svg':
                    data = data.replace(b'viewBox="0 0 400 300"', b'viewBox="0 0 400 150"')
                zout.writestr(item, data)
        bad_aspect = self.root / 'bad_aspect.docx'
        bad_aspect.write_bytes(buf.getvalue())
        self.assertFalse(document_signature(bad_aspect)['problems'] == [])
        self.assertFalse(consistency(bad_aspect, reviewed, source=rev_json)['ok'])

        # Student mode blocks verified_labels containing removed answer text
        leak_doc = deepcopy(reviewed)
        leak_doc['blocks'].append({'type': 'text', 'id': 'ans1', 'role': 'answer', 'text': '答案：F1=5N'})
        leak_doc['blocks'][1]['redraw']['verified_labels'] = ['答案：F1=5N']
        leak_doc['blocks'][1]['alt'] = ''
        leak_json = _write_json(self.root / 'leak.json', leak_doc)
        with self.assertRaisesRegex(ValueError, '学生版泄漏检查未通过'):
            export_docx(leak_json, self.root / 'leak.docx', word_confirmed=True, output_mode='student')
        self.assertFalse((self.root / 'leak.docx').exists())

    def test_a06_svg_group_repair_invariance_and_variants_svg_delivery(self):
        # 1. Pure-SVG local repair identity verification
        sc_a, u_a = _simple_scene(rect_x=50, label_text='A')
        sc_b, u_b = _simple_scene(rect_x=80, label_text='B')
        doc = {
            'blocks': [{'type': 'text', 'id': 'q1', 'text': '1．SVG组'}, {'type': 'image', 'figure_id': 'g1', 'path': 'scan.png'}],
            'figure_task': {
                'schema_version': 1, 'task_id': 'svg-grp', 'page_count': 1, 'scan_complete': True,
                'figures': [{
                    'figure_id': 'g1', 'source_page': 1, 'source_bbox': [0, 0, 360, 260],
                    'source_path': 'scan.png', 'parent_block_id': 'q1', 'figure_type': 'structure', 'relation': 'main',
                    'layout': {'mode': 'horizontal', 'gap': 20, 'padding': 16},
                    'subfigures': [
                        {'subfigure_id': 'jia', 'label': '甲', 'figure_type': 'structure',
                         'redrawable': True, 'critical_uncertainty': False, 'understanding': u_a, 'drawing': {'scene': sc_a}},
                        {'subfigure_id': 'yi', 'label': '乙', 'figure_type': 'structure',
                         'redrawable': True, 'critical_uncertainty': False, 'understanding': u_b, 'drawing': {'scene': sc_b}},
                    ],
                }],
            },
        }
        l1 = generate(doc, self.root, self.root / 'g_v1', mode='redraw')
        _, l1_mid = complete(l1, _fill_reviews(review_template(l1)), self.root)
        _, l1_done = complete(l1_mid, _fill_reviews(review_template(l1_mid)), self.root)
        sc_b2, _ = _simple_scene(rect_x=110, label_text='B')
        l2 = prepare_repair(l1_done, self.root, self.root / 'g_v2', targets=['g1:yi'],
                            updated_drawings={'g1:yi': {'scene': sc_b2}})
        _, l2_mid = complete(l2, _fill_reviews(review_template(l2)), self.root)
        old_svg = l1_done['records'][0]['composite_attempts'][-1]['svg_path']
        new_svg = l2_mid['records'][0]['composite_attempts'][-1]['svg_path']
        self.assertTrue(verify_unchanged_svg_regions(
            self.root / old_svg, l1_done['records'][0]['composite_attempts'][-1]['subfigure_regions_svg'],
            self.root / new_svg, l2_mid['records'][0]['composite_attempts'][-1]['subfigure_regions_svg'],
            ['jia'],
        ))
        # Mutating an element inside untouched jia triggers verify_unchanged_svg_regions error
        mutated_svg = self.root / 'mutated.svg'
        orig_xml = (self.root / new_svg).read_text(encoding='utf-8')
        self.assertIn('jia__box', orig_xml)
        mutated_svg.write_text(orig_xml.replace('jia__box', 'jia__hacked'), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '矢量几何内容'):
            verify_unchanged_svg_regions(
                self.root / old_svg, l1_done['records'][0]['composite_attempts'][-1]['subfigure_regions_svg'],
                mutated_svg, l2_mid['records'][0]['composite_attempts'][-1]['subfigure_regions_svg'],
                ['jia'],
            )

        # 2. variants.py SVG-only variant freeze & Word delivery
        svg_fig = self.root / 'var_fig.svg'
        sc_v, u_v = _simple_scene(label_text='F')
        v_res = render(sc_v, svg_fig, understanding=u_v)
        from subjects import MODULES
        src_q = {
            'blocks': [
                {'id': 'stem', 'type': 'text', 'role': 'stem', 'text': '19．如图所示拉动木块，试求力学参数。'},
                {'id': 'qf1', 'type': 'image', 'path': 'scan.png'},
                {'id': 's1', 'type': 'text', 'role': 'subquestion', 'text': '（1）若 f(1)=0，求 a 的值；'},
                {'id': 'ans', 'type': 'text', 'role': 'answer', 'text': '【答案】（1）a=2。'},
            ],
            'questions': [{
                'question_id': 'q19', 'number': '19', 'module': 'M05', 'blocks': ['stem', 'qf1', 'ans'],
                'subquestions': [{'subquestion_id': 'a', 'number': '(1)', 'blocks': ['s1']}],
                'review_status': 'confirmed',
            }],
        }
        src_path = _write_json(self.root / 'src_q.json', src_q)
        init_res = variants.init(src_path, 'vrun', ['q19'], count=1, difficulty='same')
        led_file = init_res['ledger']
        cand = {
            'question_id': 'q19', 'slot': 1,
            'variant': {
                'blocks': [
                    {'id': 'stem', 'type': 'text', 'role': 'stem', 'text': '设函数 g(x)=x²-4x+5 并参考如图所示模型。'},
                    {'id': 'img1', 'type': 'image', 'path': 'var_fig.svg', 'svg_path': 'var_fig.svg',
                     'alt': '', 'redraw': {'source_sha256': v_res['svg_sha256'], 'svg_sha256': v_res['svg_sha256'],
                                           'drawing_method': 'structured', 'image_format': 'svg',
                                           'verified_labels': ['F'],
                                           'review': {'attempt': 1, 'reviewed_by': 'host_vision', 'status': 'pass',
                                                      'checks': {c: True for c in CHECKS},
                                                      'source_sha256': v_res['svg_sha256'], 'svg_sha256': v_res['svg_sha256']}}},
                    {'id': 's1', 'type': 'text', 'role': 'subquestion', 'text': '（1）已知 g(1)=0，求系数 a 的数值或说明条件。'},
                ],
                'stem': ['stem', 'img1'], 'materials': [],
                'subquestions': [{'number': '(1)', 'blocks': ['s1']}],
            },
            'design': {
                'knowledge_points': ['二次函数'], 'method': '代入求参', 'question_type': '函数与几何',
                'difficulty': 'same', 'difficulty_evidence': '同梯度',
                'difference_from_source': '改为函数系数求解', 'difference_from_siblings': '常数项为5',
            },
            'internal': {
                'answers': [{'item': '(1)', 'answer': 'a=3'}],
                'solution': '将 x=1 代入 g(1)=1-2a+5=0 解得 a=3。',
                'checks': [
                    {'kind': 'substitute', 'item': '(1)', 'equation': '1-2*a+5 = 0', 'vars': {'a': '3'}},
                    {'kind': 'semantic', 'item': '(1)', 'independent_answer': 'a=3'},
                ],
            },
            'review': {
                'checklist': {key: True for key in MODULES['M05']['checklist']},
                'notes': ['独立复核'],
                'figures': [{'id': 'img1', 'reviewed_by': 'host_vision', 'status': 'pass',
                             'svg_sha256': v_res['svg_sha256'],
                             'checks': dict.fromkeys(variants.FIGURE_CHECKS, True)}],
            },
        }
        cand_file = _write_json(self.root / 'cand1.json', cand)
        sub_res = variants.submit(led_file, cand_file)
        self.assertEqual(sub_res['submitted']['status'], 'passed', sub_res['submitted'].get('failures'))
        del_out = self.root / 'variant_pkg'
        deliv = variants.deliver(led_file, 'docx', del_out, word_confirmed=True)
        with ZipFile(deliv['files']['docx']) as zf:
            self.assertEqual(len(assert_svgblip_structure(self, zf)), 1)

    def test_a07_s01_s05_end_to_end_sample_bundle_builds_cleanly(self):
        if not _has_cjk_font() and os.environ.get('GITHUB_ACTIONS') != 'true':
            self.skipTest('No system CJK font installed')
        import build_s01_s05_samples
        out = self.root / 's01_s05_out'
        prv = self.root / 's01_s05_prv'
        res = build_s01_s05_samples.generate_all(out, preview_dir=prv)
        self.assertTrue(res['audit_ok'])
        self.assertTrue(res['consistency_ok'])
        self.assertEqual(res['pictures'], 5)
        self.assertEqual(list(out.glob('*.png')), [])
        self.assertEqual(sorted(p.name for p in out.glob('*.svg')),
                         ['s01_f20.svg', 's02_f21b.svg', 's03_f24a.svg', 's04_f26.svg', 's05_f27.svg'])
        with ZipFile(out / 's01_s05_vector.docx') as zf:
            self.assertEqual(len(assert_svgblip_structure(self, zf)), 5)


if __name__ == '__main__':
    unittest.main()
