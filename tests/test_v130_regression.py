"""Regression coverage for review transactions, reuse, OOXML and incremental page review."""
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from lxml import etree
from PIL import Image
from reportlab.pdfgen.canvas import Canvas

from test_pipeline import SCRIPTS, document, read, write
from test_redraw_v1_1 import _simple_scene
from _common import sha256
import docx_audit as audit
import docx_render_review as pages
from figure_drawing import CHECKS
import figure_workflow as figures
import pdf_batches
import pipeline
from usage_metrics import summarize_host


def fill(template, status=None):
    for row in template['reviews']:
        row['status'] = status or ('minor_issue' if row.get('font_fallback') else 'pass')
        row['checks'] = dict.fromkeys(CHECKS, True)
    return template


class WorkDirectory(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)


class FigureReviewTests(WorkDirectory):
    def group(self, *, linked=False):
        doc = document(self.root)
        group = doc['figure_task']['figures'][0]
        group['layout'] = {'mode': 'horizontal', 'caption_position': 'bottom'}
        group['subfigures'] = []
        for sid, x in [('first', 55), ('second', 95), ('third', 125)]:
            scene, understanding = _simple_scene(rect_x=x, label_text=sid[0].upper())
            group['subfigures'].append(
                {'subfigure_id': sid, 'label': sid[0].upper(), 'figure_type': 'structure',
                 'understanding': understanding, 'drawing': {'scene': scene},
                 'dependency_group': 'linked' if linked and sid != 'third' else None,
                 'redrawable': True, 'critical_uncertainty': False})
        return doc

    def test_partial_group_review_and_fallback_caps(self):
        doc = self.group()
        ledger = figures.generate(doc, self.root, self.root / 'figs', mode='redraw')
        sub = ledger['records'][0]['subfigures'][0]
        sub['attempts'][-1]['font_fallback'] = True
        rows = fill(figures.review_template(ledger))['reviews']
        invalid = deepcopy(rows[:2])
        invalid[0]['status'] = 'pass'
        with self.assertRaises(figures.ReviewSubmissionError) as caught:
            figures.complete(ledger, invalid, self.root)
        self.assertEqual(caught.exception.errors[0]['figure_id'], 'f1:first')
        self.assertTrue(all(sr['state'] == 'awaiting_validation' for sr in ledger['records'][0]['subfigures']))
        _, ledger = figures.complete(ledger, rows[:2], self.root)
        self.assertEqual(ledger['pending_reviews'], ['f1:third'])
        self.assertEqual(len(figures.review_template(ledger)['reviews']), 1)
        _, ledger = figures.complete(ledger, rows, self.root)
        group = figures.review_template(ledger)
        self.assertEqual(group['reviews'][0]['scope'], 'group')
        self.assertTrue(group['reviews'][0]['font_fallback'])
        with self.assertRaises(figures.ReviewSubmissionError):
            figures.complete(ledger, fill(group, 'pass'), self.root)
        result, ledger = figures.complete(ledger, fill(group, 'minor_issue'), self.root)
        self.assertTrue(result['blocks'][1]['redraw']['font_fallback'])
        self.assertEqual(ledger['records'][0]['composite_attempts'][0]['attempt'], 1)

    def test_composite_retry_layout_and_group_reuse(self):
        doc = self.group()
        ledger = figures.generate(doc, self.root, self.root / 'figs', mode='redraw')
        _, ledger = figures.complete(ledger, fill(figures.review_template(ledger)), self.root)
        _, ledger = figures.complete(ledger, fill(figures.review_template(ledger), 'major_issue'), self.root)
        self.assertEqual(ledger['needs_retry'], ['f1'])
        corrected = deepcopy(doc)
        corrected['figure_task']['figures'][0]['layout']['mode'] = 'vertical'
        with patch.object(figures, 'render', wraps=figures.render) as actual:
            second = figures.generate(corrected, self.root, self.root / 'figs', mode='redraw', previous=ledger)
            self.assertEqual(actual.call_count, 0)
        self.assertEqual([row['attempt'] for row in figures.review_template(second)['reviews']], [2])
        _, done = figures.complete(second, fill(figures.review_template(second)), self.root)
        old = write(self.root / 'done.json', done)
        with patch.object(figures, 'render', side_effect=AssertionError('unexpected renderer')):
            fresh = figures.generate(corrected, self.root, self.root / 'fresh', mode='redraw', reuse_from=old)
        self.assertEqual(set(fresh['reused_figures']), {'f1', 'f1:first', 'f1:second', 'f1:third'})
        self.assertFalse(figures.review_template(fresh)['reviews'])
        fixed_group = figures.prepare_repair(done, self.root, self.root / 'repair',
                                             targets=['f1'], updated_layouts={'f1': {'mode': 'grid', 'cols': 2}})
        self.assertEqual(fixed_group['records'][0]['composite_attempts'][-1]['unchanged_regions_verified'],
                         ['first', 'second', 'third'])

    def test_dependency_reinstated_and_mutated_subfigure_only_revoked(self):
        doc = self.group(linked=True)
        ledger = figures.generate(doc, self.root, self.root / 'figs', mode='redraw')
        rows = fill(figures.review_template(ledger))
        rows['reviews'][1]['status'] = 'unreliable'
        _, ledger = figures.complete(ledger, rows, self.root)
        _, ledger = figures.complete(ledger, fill(figures.review_template(ledger)), self.root)
        self.assertTrue(ledger['records'][0]['subfigures'][0]['dependency_failed'])
        fixed = figures.prepare_repair(ledger, self.root, self.root / 'fixed', targets=['f1:second'])
        _, fixed = figures.complete(fixed, fill(figures.review_template(fixed)), self.root)
        self.assertEqual(fixed['records'][0]['subfigures'][0]['state'], 'validated')
        _, fixed = figures.complete(fixed, fill(figures.review_template(fixed)), self.root)
        broken = self.root / fixed['records'][0]['subfigures'][1]['attempts'][-1]['svg_path']
        broken.unlink()
        with self.assertRaises(figures.ReviewSubmissionError) as caught:
            figures.complete(fixed, [], self.root)
        invalid = caught.exception.ledger['records'][0]
        self.assertFalse(invalid['validated'])
        self.assertEqual([row['state'] for row in invalid['subfigures']],
                         ['validated', 'awaiting_validation', 'validated'])

    def test_cross_run_targeted_key_and_invalid_history(self):
        doc = document(self.root, count=2)
        fig_defs = doc['figure_task']['figures']
        self.assertEqual(len(fig_defs), 2)
        ledger = figures.generate(doc, self.root, self.root / 'original', mode='redraw')
        _, done = figures.complete(ledger, fill(figures.review_template(ledger)), self.root)
        old = write(self.root / 'done.json', done)
        for change in ('bbox', 'owner', 'understanding', 'history', 'missing'):
            with self.subTest(change=change):
                current, history = deepcopy(doc), deepcopy(done)
                definition = current['figure_task']['figures'][0]
                previous = history['records'][0]['attempts'][-1]
                if change == 'bbox':
                    definition['source_bbox'][0] += 1
                elif change == 'owner':
                    definition['parent_block_id'] = current['figure_task']['figures'][1]['parent_block_id']
                elif change == 'understanding':
                    definition['understanding']['note'] = 'reviewed constraint revision'
                elif change == 'history':
                    previous.update(font_fallback=True, validation_status='pass')
                    previous['review']['status'] = 'pass'
                else:
                    previous['svg_path'] = 'absent.svg'
                write(old, history)
                fresh = figures.generate(current, self.root, self.root / change, mode='redraw', reuse_from=old)
                self.assertEqual(fresh['reused_figures'], ['f2'])
                self.assertEqual(fresh['redrawn_figures'], ['f1'])
        clean = write(old, done)
        font = self.root / 'custom.ttf'
        font.write_bytes(b'render configuration fingerprint')
        regenerated = figures.generate(doc, self.root, self.root / 'font', mode='redraw',
                                       reuse_from=clean, font_path=font)
        self.assertEqual(regenerated['reused_figures'], [])

    def test_partial_pipeline_ledger_and_failed_summary(self):
        doc = document(self.root, count=3)
        source = self.root / doc['figure_task']['figures'][0]['source_path']
        candidates = write(self.root / 'candidates.json', doc)
        state = pipeline.run_command(candidates, 'r1', source=source, image_mode='redraw',
                                     fmt='html', output=self.root / 'output')
        statefile = self.root / 'r1-work/r1.state.json'
        rows = fill(read(self.root / state['files']['review_template']))['reviews']
        png = self.root / rows[0]['view_files']['png']
        prior = sha256(png)
        rows[2]['status'] = 'unreliable'
        reviews_path = write(self.root / 'rows.json', {'reviews': [rows[0], rows[2]]})
        state = pipeline.review_command(statefile, reviews_path)
        self.assertEqual(state['status'], 'awaiting_review')
        self.assertEqual(len(state['view_files']), 1)
        stored = read(self.root / state['files']['ledger'])
        self.assertEqual(stored['records'][0]['state'], 'validated')
        self.assertEqual(len(pipeline.resume(self.root)['runs'][0]['view_files']), 1)
        rows[1]['status'] = 'major_issue'
        state = pipeline.review_command(statefile, write(reviews_path, {'reviews': rows[1:2]}))
        self.assertEqual(state['needs_retry'], ['f2'])
        self.assertEqual(state['failed_figures'], ['f3'])
        self.assertEqual(sha256(png), prior)
        metrics = read(self.root / 'r1-work/metrics.json')
        self.assertEqual(metrics['render_attempts'], ['f1:1', 'f2:1', 'f3:1'])
        self.assertEqual(metrics['commands']['review']['calls'], 2)


class WordSignatureTests(WorkDirectory):
    def baseline(self):
        path = self.root / 'fixed.docx'
        doc = Document()
        p = doc.add_paragraph('23．题面　')
        p.add_run().add_tab()
        p.add_run().add_break()
        emphasize = p.add_run('冰')
        em = OxmlElement('w:em')
        em.set(qn('w:val'), 'dot')
        emphasize._element.get_or_add_rPr().append(em)
        p.add_run('   ').underline = True
        doc.add_paragraph()
        math = etree.fromstring(f'''<m:oMath xmlns:m="{audit.M}">
          <m:f><m:num><m:r><m:t>1</m:t></m:r></m:num><m:den><m:r><m:t>x</m:t></m:r><m:r><m:t>y</m:t></m:r></m:den></m:f>
          <m:sSup><m:e><m:r><m:rPr><m:sty m:val="p"/></m:rPr><m:t>H</m:t></m:r></m:e><m:sup><m:r><m:t>+</m:t></m:r></m:sup></m:sSup>
          </m:oMath>'''.encode())
        p._p.append(math)
        table = doc.add_table(rows=3, cols=3)
        table.cell(0, 0).merge(table.cell(1, 0)).text = '上下'
        table.cell(0, 1).merge(table.cell(0, 2)).text = '左右'
        table.cell(2, 1).text = 'X'
        image = self.root / 'fig.png'
        Image.new('RGB', (250, 180), 'white').save(image)
        doc.add_picture(str(image))
        doc.save(path)
        return path

    def test_independent_mutations(self):
        reference = self.baseline()
        expected = audit.document_signature(reference)
        with ZipFile(reference) as file:
            original = {name: file.read(name) for name in file.namelist()}

        def xml(parts, name):
            return etree.fromstring(parts[name])

        def change_node(parts, expr, op, name='word/document.xml'):
            node = xml(parts, name)
            selected = node.xpath(expr, namespaces=audit.NS)[0]
            before = etree.tostring(node)
            op(selected)
            raw = etree.tostring(node)
            self.assertNotEqual(raw, before)
            parts[name] = raw
            self.assertEqual(etree.tostring(xml(parts, name)), raw)

        def remove(node):
            node.getparent().remove(node)

        def move_den_run(node):
            node.getparent().addnext(node)

        def add_crop(node):
            crop = etree.SubElement(node, f'{{{audit.A}}}srcRect')
            crop.set('l', '2000')

        def replace_image(parts):
            media = next(name for name in parts if name.startswith('word/media/'))
            with BytesIO() as buffer:
                Image.new('RGB', (250, 180), 'black').save(buffer, format='PNG')
                parts[media] = buffer.getvalue()
                with Image.open(BytesIO(parts[media])) as embedded:
                    self.assertEqual(embedded.getpixel((0, 0)), (0, 0, 0))

        def external(node):
            value = node.attrib.pop(f'{{{audit.R}}}embed')
            node.set(f'{{{audit.R}}}link', value)

        branches = [
            ('denominator', '//m:den/m:r[last()]', move_den_run, '第 1 段'),
            ('exponent_charge', '//m:sup//m:t', lambda n: setattr(n, 'text', '2-'), '第 1 段'),
            ('math_style', '//m:sty', lambda n: n.set(qn('m:val'), 'i'), '第 1 段'),
            ('vertical_merge', '//w:vMerge', remove, '第 1 行第 1 列'),
            ('horizontal_merge', '//w:gridSpan', remove, '第 1 行第 2 列'),
            ('cell_swap', '//w:tr[3]/w:tc[2]', lambda n: n.addprevious(n.getnext()), '第 3 行'),
            ('blank_paragraph', '/w:document/w:body/w:p[2]', remove, '第 2'),
            ('wide_space', '//w:t[contains(., "　")]', lambda n: setattr(n, 'text', n.text.rstrip()), '第 1 段'),
            ('tab', '//w:tab', remove, '第 1 段'),
            ('emphasis', '//w:em', remove, '第 1 段'),
            ('underline', '//w:u', remove, '第 1 段'),
            ('embedded_to_external', '//a:blip', external, '第 1 图'),
            ('extent', '//wp:extent', lambda n: n.set('cx', '16384000'), '第 1 图'),
            ('crop', '//a:blip/..', add_crop, '第 1 图'),
            ('rotate', '//a:xfrm', lambda n: n.set('rot', '900000'), '第 1 图'),
            ('anchor', '//wp:inline', lambda n: setattr(n, 'tag', qn('wp:anchor')), '第 1 图'),
        ]

        def check(parts, name, location):
            path = self.root / f'{name}.docx'
            with ZipFile(path, 'w') as output:
                for member, data in parts.items():
                    output.writestr(member, data)
            self.assertFalse(audit.compare_signatures(audit.document_signature(path), expected)['ok'])
            proc = subprocess.run([sys.executable, str(SCRIPTS / 'docx_audit.py'), str(path),
                                   '--original', '--baseline-docx', str(reference)],
                                  capture_output=True, text=True, encoding='utf-8', check=False)
            report = json.loads(proc.stdout)
            self.assertNotEqual(proc.returncode, 0)
            self.assertTrue(any(location in p for p in report['baseline']['problems']), report)

        for name, xpath, mutate, location in branches:
            with self.subTest(mutation=name):
                parts = dict(original)
                change_node(parts, xpath, mutate)
                check(parts, name, location)
        parts = dict(original)
        replace_image(parts)
        check(parts, 'pixels', '第 1 图')
        parts = dict(original)
        relationship_part = 'word/_rels/document.xml.rels'
        change_node(parts, '//*[contains(@Type, "/image")]',
                    lambda n: n.set('TargetMode', 'External'), relationship_part)
        check(parts, 'external_relationship', '第 1 图')
        self.assertEqual(expected['pictures'][0]['question'], '23')


class PageReviewTests(WorkDirectory):
    def pdf(self, name, labels, bold_page=None):
        output = self.root / f'{name}.pdf'
        pdf = Canvas(str(output), pagesize=(400, 550))
        for index, label in enumerate(labels, 1):
            pdf.setFont('Helvetica-Bold' if index == bold_page else 'Helvetica', 12)
            pdf.drawString(20, 525, label)
            pdf.drawString(20, 425, f'paragraph on {label}')
            pdf.showPage()
        pdf.save()
        return output

    def test_page_pixels_reuse_drift_and_environment(self):
        before = self.pdf('before', ['a', 'b', 'c'])
        initial = self.root / 'first.render-review.json'
        record = pages.render_review(before, initial, renderer='pdf', dpi=100)
        self.assertEqual(record['status'], 'awaiting_visual_review')
        reviews = pages.review_template(record)
        for row in reviews['reviews']:
            row.update(review_status='pass', notes=['synthetic fixture receipt'])
        approved = pages.submit_reviews(initial, reviews)
        self.assertEqual(approved['status'], 'completed')
        after = self.pdf('after', ['a', 'b', 'c'], bold_page=2)
        local = pages.render_review(after, self.root / 'after.json', previous=initial, renderer='pdf', dpi=100)
        self.assertEqual(pages.summary(local)['reused_pages'], [1, 3])
        self.assertEqual(len(pages.summary(local)['pending_page_files']), 1)
        shifted = self.pdf('shifted', ['a', 'added', 'b', 'c'])
        drift = pages.render_review(shifted, self.root / 'shifted.json', previous=initial, renderer='pdf', dpi=100)
        self.assertEqual(len(pages.summary(drift)['pending_page_files']), 4)
        changed = pages.render_review(after, self.root / 'dpi.json', previous=initial, renderer='pdf', dpi=120)
        self.assertEqual(pages.summary(changed)['reused_pages'], [])

    def test_word_pipeline_stops_at_visual_gate_and_preserves_structure(self):
        docx = self.root / 'out.docx'
        source = self.root / 'scan.png'
        Image.new('RGB', (5, 5)).save(source)
        payload = write(self.root / 'candidate.json', {'blocks': [{'type': 'text', 'text': '23．Hello'}]})
        with patch.object(pages, '_word_pdf', side_effect=pages.RenderBlocked('Word unavailable in test')):
            blocked = pipeline.run_command(payload, 'r1', source=source, fmt='docx', word_confirmed=True,
                                           visual_review=True, renderer='word', output=docx)
        self.assertEqual(blocked['status'], 'render_blocked')
        self.assertEqual(blocked['delivery'], 'blocked')
        self.assertEqual(blocked['visual_review']['structure'], 'PASS')
        fixture = self.pdf('fixture', ['first', 'second'])

        def local_renderer(source, out, timeout):
            out.write_bytes(fixture.read_bytes())
            return {'version': 'fixture'}

        state_path = self.root / 'r1-work/r1.state.json'
        with patch.object(pages, '_word_pdf', side_effect=local_renderer):
            awaiting = pipeline.render_command(state_path)
        self.assertEqual(awaiting['delivery'], 'partial')
        rows = read(self.root / awaiting['files']['render_template'])
        for row in rows['reviews']:
            row['review_status'] = 'pass'
        path = write(self.root / 'approved.json', rows)
        done = pipeline.visual_review_command(state_path, path)
        self.assertEqual(done['delivery'], 'final')
        self.assertEqual(done['status'], 'completed')


class BatchAndMetricsTests(WorkDirectory):
    def test_cross_batch_closes_with_prior_blocks_without_touching_locked_input(self):
        manifest = write(self.root / 'pages.json', {'source_sha256': '0' * 64, 'source_page_count': 2,
                                                    'selected_pages': [1, 2], 'pages': [{'page': 1}, {'page': 2}]})
        progress = self.root / 'progress.json'
        pdf_batches.init(manifest, progress, batch_size=1)
        first = write(self.root / 'first.json', {'batch': 1, 'pages': [1],
                      'blocks': [{'id': 'first', 'type': 'text', 'text': '23．The opening'}],
                      'handoff': {'open': [{'kind': 'question', 'id': 'q23', 'block_ids': ['first'],
                                            'tail_context': 'The opening'}], 'pending_reviews': ['f23']}})
        initial = sha256(first)
        pdf_batches.commit(progress, 1, first)
        status = pdf_batches.status(progress)['handoff_summary']
        self.assertEqual(status['next_pages'], [2])
        self.assertEqual(status['open'][0]['block_ids'], ['first'])
        final = write(self.root / 'final.json', {'batch': 2, 'pages': [2],
                      'blocks': [{'id': 'last', 'type': 'text', 'text': ' continuation', 'join_previous': True}],
                      'questions': [{'question_id': 'q23', 'blocks': ['first', 'last']}]})
        pdf_batches.commit(progress, 2, final)
        combined = pdf_batches.merge(progress, self.root / 'combined.json')
        self.assertEqual(combined['questions'][0]['blocks'], ['first'])
        self.assertEqual(sha256(first), initial)
        self.assertEqual(pdf_batches.status(progress)['handoff_summary']['committed_questions'], ['q23'])

    def test_missing_host_counters_remain_unavailable(self):
        path = self.root / 'host.jsonl'
        rows = [{'request_id': 'one', 'usage': {'input_tokens': 100, 'cached_input_tokens': 80}},
                {'request_id': 'one', 'usage': {'output_tokens': 8}},
                {'request_id': 'two', 'usage': {'input_tokens': 40, 'output_tokens': 3}}]
        path.write_text('\n'.join(map(json.dumps, rows)), encoding='utf-8')
        self.assertEqual(summarize_host(path, 'normalized'),
                         {'model_calls': 2, 'input_tokens': 140, 'cached_input_tokens': 'UNAVAILABLE',
                          'uncached_input_tokens': 'UNAVAILABLE', 'output_tokens': 11, 'wall_seconds': 'UNAVAILABLE'})


if __name__ == '__main__':
    unittest.main()
