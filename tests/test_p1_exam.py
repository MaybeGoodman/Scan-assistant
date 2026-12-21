"""Synthetic fixtures only. Never copy the private exam scans into the repository."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw
from docx import Document
from reportlab.pdfgen.canvas import Canvas
from test_figures import document
from test_p1_refine import phys
from export_docx import export_docx
from export_page import table_html
from figure_alignment import align
from figure_components import expand_scene
from figure_exam import bars, pulley_pair
from figure_layouts import graph, physical
from figure_workflow import generate
from prepare_pdf import prepare
from render_pdf_region import render_regions
from usage_metrics import summarize_host


class ExamTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_full_image_and_region_edge(self):
        img = self.root/'im.png'
        Image.new('RGB', (201, 250), 'red').save(img)
        pdf = self.root/'page.pdf'
        c = Canvas(str(pdf), pagesize=(201, 250))
        c.drawImage(str(img), 0, 0, 201, 250)
        c.showPage()
        c.save()
        page = prepare(pdf, self.root/'p')['pages'][0]
        self.assertEqual(page['scan_dpi'], 72)
        self.assertTrue(page['upsampled'])
        out = [self.root/'a.png', self.root/'b.png']
        render_regions(pdf, 1, [[0,0,10,10], [0,0,page['width'],page['height']]], 200, 400, out)
        with Image.open(out[1]) as final:
            self.assertEqual(final.size, (1117,1389))
            self.assertEqual(final.getpixel((10,10)), (255,0,0))
        self.assertRaises(FileExistsError, render_regions, pdf, 1, [[0,0,5,5]], 200, 400, out[:1])

    def test_region_failure_is_atomic(self):
        pdf = self.root/'f.pdf'
        c = Canvas(str(pdf), pagesize=(72,72))
        c.drawString(1,1,'t')
        c.save()
        out = [self.root/'a.png', self.root/'b.png']
        with self.assertRaises(ValueError):
            render_regions(pdf, 1, [[1,1,40,40], [1,1,90,90]], 72, 100, out)
        self.assertFalse(any(f.exists() for f in out))
        with patch.object(Image.Image, 'save', side_effect=[None, OSError('write failed')]):
            self.assertRaises(OSError, render_regions, pdf, 1, [[1,1,40,40]]*2, 72, 100, out)
        self.assertFalse(any(f.exists() for f in out))

    def draw(self, kind, facts, recipe):
        doc = document(self.root)
        doc['figure_task']['figures'][0].update(figure_type=kind, understanding=facts,
                                                drawing=dict(recipe=recipe))
        return generate(doc, self.root, self.root/'img', mode='redraw', image_format='png')['records'][0]

    def test_piecewise_signed_axes(self):
        points = [[-3,-2],[0,1],[2,1],[5,0]]
        facts = dict(objects=[dict(id='ax',kind='axes'),dict(id='v',kind='curve')],
                     data_space=dict(key_points=[dict(element_id='v',point=p) for p in points]))
        axes = dict(x_range=[-3,5], y_range=[-2,3], data_ticks=dict(x=[-3,2,5], y=[-2,1,3]), frame_ticks=True,
                    guides=[[2,1]], x_label='t', y_label='v')
        spec = dict(axes=axes, plots=[dict(id='v',points=points)])
        result = self.draw('coordinates', facts, spec)
        self.assertEqual(result['state'], 'awaiting_validation', result.get('reason'))
        compiled = expand_scene(graph(spec, facts), understanding=facts)
        els = {e['id']:e for e in compiled['elements']}
        self.assertEqual(els['ax/x_axis']['points'][0], [50,146])
        self.assertEqual(els['ax/y_axis']['points'][0], [162.5,218])
        self.assertEqual(els['v']['points'][1], [162.5,110])
        self.assertEqual(els['ax/y_num1']['at'][0], 44)
        axes['guides'] = [[2,2]]
        self.assertRaises(ValueError, graph, spec, facts)

    def test_grid(self):
        facts = dict(objects=[dict(id='ax',kind='axes'),dict(id='f',kind='curve')],
                     data_space=dict(key_points=[dict(element_id='f',point=[3,1])]))
        axes = dict(x_range=[0,6], y_range=[0,4], data_ticks=dict(x=[3,6],y=[1,2,3,4]),
                    decimals=dict(x=1),grid_step=[1,1])
        spec = dict(axes=axes,plots=[dict(id='f',points=[[2,0],[3,1],[6,4]])])
        result = self.draw('function',facts,spec)
        self.assertEqual(result['state'], 'awaiting_validation', result.get('reason'))
        axes['grid_step'][0] = 0
        self.assertRaises(ValueError, expand_scene, graph(spec,facts), understanding=facts)

    def test_bars_order_and_scale(self):
        labels = [dict(id='title', text='c', target='ax')]
        rows = []
        for key, val in [('a',1),('b',3)]:
            labels += [dict(id=key, text=key, target=key), dict(id='tick_'+key, text=str(val),target='ax')]
            rows.append(dict(id=key,value=val))
        facts = dict(objects=[dict(id=i) for i in ('ax','a','b')],labels=labels,
                     data_space=dict(bars=rows,maximum=4,minor=1))
        result = self.draw('coordinates',facts,dict(bars=['a','b']))
        self.assertEqual(result['state'], 'awaiting_validation', result.get('reason'))
        self.assertRaises(ValueError, bars, dict(bars=['b','a']),facts)
        labels[-1]['text']='4'
        self.assertRaises(ValueError, bars, dict(bars=['a','b']),facts)

    def test_rope(self):
        facts = dict(objects=[dict(id='m',kind='pulley',params=dict(mount='moving')),
                              dict(id='f',kind='pulley',params=dict(mount='fixed')),dict(id='r',kind='rope')],
                     rope_path=['ceiling','m','f','down'],supporting_strands=2)
        spec = dict(pulley_pair=['m','f','r'])
        result = self.draw('force',facts,spec)
        self.assertEqual(result['state'], 'awaiting_validation', result.get('reason'))
        points = pulley_pair(spec,facts)['elements'][-1]['points']
        self.assertEqual(points[17],[70,170])
        self.assertEqual(points[50],[110,34])
        facts['supporting_strands']=3
        self.assertRaises(ValueError,pulley_pair,spec,facts)

    def test_two_sided_wires(self):
        _, truth, drawing = deepcopy(phys)
        truth.update(connections=[['E','S'],['S','A'],['A','E']],
                     terminal_connections=[['E.a','S.a'],['S.b','A.b'],['A.a','E.b']])
        scene = physical(drawing['recipe'],truth)
        lanes = [el['via'][0][1] for el in scene['elements'] if el['kind']=='wire']
        self.assertTrue(min(lanes) < scene['elements'][0]['at'][1] < max(lanes))
        result = self.draw('circuit',truth,drawing['recipe'])
        self.assertEqual(result['state'], 'awaiting_validation', result.get('reason'))
        truth['terminal_connections'] = [['E.a','S.b'],['E.b','A.a'],['S.a','A.b']]
        self.assertRaises(ValueError,physical,drawing['recipe'],truth)

    def test_parallel_ink(self):
        im = Image.new('L',(100,100),255)
        for x in [26,32]:
            ImageDraw.Draw(im).line((x,10,x,90),fill=0)
        scene = dict(width=100,height=100,elements=[dict(kind='line',id='a',points=[[30,50],[90,50]],arrow='end')])
        with self.assertRaisesRegex(ValueError,'Ambiguous'):
            align(scene,dict(snap=[dict(id='a',radius=9)]),im,None)

    def test_table_weights_and_png_width(self):
        table = dict(type='table',rows=1,cols=2,column_weights=[1,3],
                     cells=[dict(row=0,col=i,text=str(i)) for i in range(2)])
        self.assertIn('75.00000%',table_html(table))
        Image.new('RGB',(256,128),'white').save(self.root/'a.png')
        src,dst = self.root/'s.json',self.root/'s.docx'
        src.write_text(json.dumps(dict(blocks=[table,dict(type='image',path='a.png',target_width_mm=73)])))
        export_docx(src,dst,word_confirmed=True)
        doc = Document(dst)
        self.assertAlmostEqual(doc.inline_shapes[0].width.mm,73,places=2)
        a,b = doc.tables[0].columns
        self.assertAlmostEqual(b.width/a.width,3,places=2)
        table['column_weights']=[1,0]
        self.assertRaises(ValueError,table_html,table)

    def test_unmetered_host_call(self):
        log = self.root/'usage.jsonl'
        row = dict(request_id='x',stage='host_image',seconds=3)
        log.write_text((json.dumps(row)+'\n')*2)
        result = summarize_host(log,'normalized')
        self.assertEqual(result['host_stages']['host_image'],dict(calls=1,seconds=3))
        self.assertEqual(result['input_tokens'],'UNAVAILABLE')

    def test_preserve_answer_space(self):
        for fmt in ('png','svg'):
            doc = document(self.root)
            item = doc['figure_task']['figures'][0]
            for name, box in [('clear',[.73,.68,.9,.8]), ('occupied',[.21,.3,.43,.54])]:
                for truth in (item['understanding'], item['drawing']['scene']['structure']):
                    truth['blank_regions'] = [box]
                record = generate(doc,self.root,self.root/(fmt+name),mode='redraw',image_format=fmt)['records'][0]
                if name == 'clear':
                    self.assertEqual(record['state'],'awaiting_validation',record.get('reason'))
                else:
                    self.assertEqual(record['state'],'needs_retry')
                    self.assertIn('Protected blank',record['reason'])
