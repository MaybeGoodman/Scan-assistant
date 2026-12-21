"""Export reviewed blocks to real DOCX after explicit Word confirmation."""
import argparse
import json
import math
import re
from pathlib import Path
from docx import Document
from docx.shared import Cm, Pt
from docx.oxml.ns import qn
from docx.document import Document as _DocxClass
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.packuri import PackURI
from docx.opc.part import Part
from docx.oxml.shape import CT_Inline
from docx.shape import InlineShape
from PIL import Image
from _common import CHEMISTRY_FORMATS, read_json
from export_page import column_ratios, figure_assets, table_html
from content_blocks import parts, check_word_text, reviewed_blocks
from formulas import FormulaError, to_omml, validate_latex, node
from questions import DRAFT_NOTICE, MODES, delivery_status, project, review_items, student_leak_strings


def paragraph_layout(blocks, index):
    """Keep adjacent question/option/figure blocks together without linking all pages."""
    block = blocks[index]
    explicit = block.get('layout', {})
    allowed = {'keep_with_next', 'keep_together', 'page_break_before'}
    if not isinstance(explicit, dict) or set(explicit) - allowed:
        raise ValueError('layout supports only keep_with_next, keep_together and page_break_before')
    if any(type(value) is not bool for value in explicit.values()):
        raise ValueError('layout values must be booleans')

    def text(item):
        if item['type'] != 'text':
            return ''
        return ''.join(p['text'] if p['type'] == 'text' else ' ' for p in parts(item)).lstrip()

    def option(item):
        match = re.match(r'^([A-H])[.．、]\s*', text(item))
        return match[1] if match else None

    following = blocks[index + 1] if index + 1 < len(blocks) else None
    keep = False
    if following:
        label, next_label = option(block), option(following)
        question = bool(re.match(r'^\d+[.．、]\s*', text(block)))
        if question and (following['type'] == 'image' or next_label == 'A'):
            keep = True
        elif label and next_label and ord(next_label) == ord(label) + 1:
            keep = True
        elif block['type'] == 'image' and next_label:
            keep = True
        elif label and following['type'] == 'image' and index + 2 < len(blocks):
            after_image = option(blocks[index + 2])
            keep = bool(after_image and ord(after_image) == ord(label) + 1)
    return {'keep_with_next': keep, 'keep_together': True, 'page_break_before': False, **explicit}


def apply_layout(paragraph, settings):
    for key, value in settings.items():
        setattr(paragraph.paragraph_format, key, value)
    paragraph.paragraph_format.widow_control = True


def _svg_dimensions_and_safe(svg_path):
    from figure_drawing import safe_svg_bytes
    raw = Path(svg_path).read_bytes()
    root = safe_svg_bytes(raw)
    vb = root.get('viewBox')
    if vb:
        parts_vb = [float(v) for v in vb.split()]
        if len(parts_vb) == 4 and parts_vb[2] > 0 and parts_vb[3] > 0:
            return parts_vb[2], parts_vb[3], raw
    return float(root.attrib['width']), float(root.attrib['height']), raw


SVG_BLIP_EXT_URI = '{96DAC541-7B7A-43D3-8B79-37D633B846F1}'
SVG_BLIP_NS = 'http://schemas.microsoft.com/office/drawing/2016/SVG/main'
FALLBACK_DPI = 220
FALLBACK_MAX_PX = 2400


def _next_media_svg_uri(document):
    existing = {str(p.partname) for p in document.part.package.iter_parts()}
    index = 1
    while f'/word/media/image{index}.svg' in existing or f'/word/media/image{index}.png' in existing:
        index += 1
    return PackURI(f'/word/media/image{index}.svg'), f'image{index}.svg'


def _svg_fallback_png(raw, display_width_emu):
    """In-memory OOXML fallback raster for the main <a:blip>; never written to disk."""
    from io import BytesIO
    from svg_raster import rasterize_svg_to_png_bytes
    width_px = max(200, min(FALLBACK_MAX_PX, round(display_width_emu / 914400 * FALLBACK_DPI)))
    png_bytes, _ = rasterize_svg_to_png_bytes(raw, width_px=width_px, dpi=FALLBACK_DPI)
    return BytesIO(png_bytes)


def _add_svg_picture(document, svg_path, max_width, max_height, *, target_width_mm=None):
    """Embed per [MS-ODRAWXML] 2.2.3.26: <a:blip r:embed=PNG fallback> + extLst/asvg:svgBlip r:embed=SVG."""
    from docx.oxml import parse_xml
    svg_w, svg_h, raw = _svg_dimensions_and_safe(svg_path)
    natural_width = Cm(float(target_width_mm) / 10.0) if target_width_mm else Cm(svg_w / 100.0 * 2.54)
    display_width = min(int(max_width), int(max_height * svg_w / svg_h), int(natural_width))
    display_height = max(1, int(round(display_width * svg_h / svg_w)))
    part = document.part
    fallback_rid, _ = part.get_or_add_image(_svg_fallback_png(raw, display_width))
    uri, filename = _next_media_svg_uri(document)
    svg_part = Part(uri, 'image/svg+xml', raw, part.package)
    svg_rid = part.relate_to(svg_part, RT.IMAGE)
    inline = CT_Inline.new_pic_inline(part.next_id, fallback_rid, filename, display_width, display_height)
    blip = inline.xpath('.//a:blip')[0]
    ext_lst = parse_xml(
        '<a:extLst xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<a:ext uri="{SVG_BLIP_EXT_URI}"><asvg:svgBlip xmlns:asvg="{SVG_BLIP_NS}" r:embed="{svg_rid}"/></a:ext>'
        '</a:extLst>')
    blip.append(ext_lst)
    paragraph = document.add_paragraph()
    run = paragraph.add_run()
    run._r.add_drawing(inline)
    return InlineShape(inline), paragraph


def add_expression(paragraph, expression, records, location, *, display=False, source_location=None,
                   chemistry_format='native'):
    kind = expression['type']
    latex = expression.get('latex')
    if not isinstance(latex, str):
        raise ValueError('latex must be a string')
    status = expression.get('status', 'recognized')
    if status not in {'recognized', 'unresolved'}:
        raise ValueError('Expression status must be recognized or unresolved')
    repairs = expression.get('repairs', [])
    if not isinstance(repairs, list):
        raise ValueError('repairs must be a list of source restoration records')
    record = {'location': location, 'source': expression.get('source', source_location),
              'type': kind, 'latex': latex, 'display': display, 'repairs': repairs}
    if 'id' in expression:
        record['id'] = expression['id']
    if 'confidence' in expression:
        record['confidence'] = expression['confidence']
    try:
        if status == 'unresolved':
            raise FormulaError(expression.get('reason', 'Expression could not be reliably recognized'))
        if kind == 'math':
            formula = to_omml(latex, display=display)
            if display:
                wrapper = node('oMathPara', node('oMathParaPr', node('jc', val='center')), formula)
                paragraph._p.append(wrapper)
            else:
                paragraph._p.append(formula)
        elif kind == 'chemistry':
            validate_latex(latex, chemistry=True)
            if chemistry_format == 'source':
                paragraph.add_run(latex)  # 0.8.1 compatible literal source; never fed to the math converter.
                record['rendering'] = 'source'
            else:
                from chemistry_word import ChemistryRenderError, add_chemistry
                try:
                    record['rendering'] = add_chemistry(paragraph, latex, display=display)
                except ChemistryRenderError as exc:
                    # Keep the reliable source visible and send the element to review.
                    paragraph.add_run(latex)
                    record.update(rendering='source', status='needs_review',
                                  reason='化学式未能直接呈现，已保留源码：' + str(exc))
                    records.append(record)
                    return
        else:
            raise ValueError('Unknown expression type: ' + kind)
        native = kind == 'math' or record.get('rendering') in {'rich_text', 'omml'}
        record['status'] = 'needs_review' if 'XXX' in latex or repairs else 'converted' if native else 'preserved'
    except FormulaError as exc:
        paragraph.add_run('XXX')
        record.update(status='needs_review', reason=str(exc))
    records.append(record)


def add_content(paragraph, item, records, location, source_location=None, chemistry_format='native'):
    for index, part in enumerate(parts(item)):
        if part['type'] == 'text':
            check_word_text(part['text'])
            paragraph.add_run(part['text'])
        else:
            add_expression(paragraph, part, records, f'{location}.runs[{index}]',
                           source_location=item.get('source', source_location),
                           chemistry_format=chemistry_format)


def mark_draft(document, count):
    """A bold notice in every page header; the body keeps exactly the reviewed content."""
    for section in document.sections:
        paragraph = section.header.paragraphs[0]
        paragraph.text = ''
        notice = paragraph.add_run(DRAFT_NOTICE.format(count=count))
        notice.bold = True


def export_docx(source, output, *, word_confirmed=False, report_path=None, output_mode='original',
                chemistry_format='native', extra_review=(), forbidden=(), asset_base=None):
    if word_confirmed is not True:
        raise ValueError('Confirm Word output with the user first')
    if output_mode not in MODES:
        raise ValueError('output_mode must be original or student')
    if chemistry_format not in CHEMISTRY_FORMATS:
        raise ValueError('chemistry_format must be native or source')
    source, output = Path(source).resolve(), Path(output).resolve()
    base = Path(asset_base).resolve() if asset_base is not None else source.parent
    if output.suffix.lower() != '.docx':
        raise ValueError('Output must end in .docx')
    if output.exists():
        raise FileExistsError(output)
    report_path = Path(report_path).resolve() if report_path else output.with_suffix('.review.json')
    if report_path in {source, output} or report_path.suffix.lower() != '.json':
        raise ValueError('Review report must be a separate JSON file')
    if report_path.exists():
        raise FileExistsError(report_path)
    loaded = read_json(source)
    blocks = reviewed_blocks(loaded)
    projected, removed = project(loaded, output_mode)
    if output_mode == 'student':
        blocks = reviewed_blocks(projected)
    document = Document()
    section = document.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.top_margin = section.bottom_margin = Cm(2)
    section.left_margin = section.right_margin = Cm(2.2)
    style = document.styles['Normal']
    style.font.name = 'Times New Roman'
    style.font.size = Pt(11)
    style.element.get_or_add_rPr().get_or_add_rFonts().set(qn('w:eastAsia'), '宋体')
    style.paragraph_format.space_after = Pt(6)
    style.paragraph_format.line_spacing = 1.2
    max_width = int(section.page_width - section.left_margin - section.right_margin)
    max_height = int(section.page_height - section.top_margin - section.bottom_margin - Cm(1))
    records = []
    for block_index, block in enumerate(blocks):
        location = f'blocks[{block_index}]'
        kind = block['type']
        settings = paragraph_layout(blocks, block_index)
        paragraph = None
        if kind == 'text':
            paragraph = document.add_paragraph()
            add_content(paragraph, block, records, location, chemistry_format=chemistry_format)
        elif kind in {'math', 'chemistry'}:
            paragraph = document.add_paragraph()
            add_expression(paragraph, block, records, location, display=True, chemistry_format=chemistry_format)
        elif kind == 'table':
            table_html(block)  # Shared grid validation, including blank and merged cells.
            table = document.add_table(rows=block['rows'], cols=block['cols'])
            table.style = 'Table Grid'
            table.autofit = False
            ratios = column_ratios(block)
            for col, column in enumerate(table.columns):
                column.width = int(max_width * ratios[col]) if ratios else int(max_width / block['cols'])
            if ratios:
                for row in table.rows:
                    for col, cell in enumerate(row.cells):
                        cell.width = table.columns[col].width
            for cell_index, item in enumerate(block['cells']):
                r, c = item['row'], item['col']
                rs, cs = item.get('rowspan', 1), item.get('colspan', 1)
                cell = table.cell(r, c)
                if rs > 1 or cs > 1:
                    cell = cell.merge(table.cell(r + rs - 1, c + cs - 1))
                cell.text = ''
                add_content(cell.paragraphs[0], item, records, f'{location}.cells[{cell_index}]',
                            block.get('source'), chemistry_format=chemistry_format)
        elif kind == 'image':
            image, svg = figure_assets(base, block)
            fig_proc_fmt = (loaded.get('figure_processing') or {}).get('image_format')
            redraw_fmt = (block.get('redraw') or {}).get('image_format')
            use_svg = (svg is not None) and (
                str(block.get('path', '')).lower().endswith('.svg')
                or redraw_fmt in {'svg', 'both'}
                or fig_proc_fmt in {'svg', 'both'}
            )
            target_mm = (block.get('redraw') or {}).get('target_width_mm', block.get('target_width_mm'))
            if target_mm is not None and (type(target_mm) not in (float, int)
                                          or not math.isfinite(target_mm) or target_mm <= 0):
                raise ValueError('Invalid target_width_mm')
            if use_svg:
                shape, paragraph = _add_svg_picture(
                    document, svg, max_width, max_height,
                    target_width_mm=target_mm,
                )
            else:
                with Image.open(image) as pixels:
                    pixels.load()
                    width, height = pixels.size
                    dpi = pixels.info.get('dpi', (96, 96))[0]
                # Honour the PNG's own resolution (300 dpi redraws would otherwise be
                # sized as 96 dpi and overflow); missing or implausible values fall back to 96.
                dpi = float(dpi) if isinstance(dpi, (int, float)) and 72 <= dpi <= 1200 else 96.0
                natural = Cm(target_mm / 10) if target_mm else Cm(width / dpi * 2.54)
                display_width = min(max_width, int(max_height * width / height), int(natural))
                shape = document.add_picture(str(image), width=display_width)
                paragraph = document.paragraphs[-1]
            if 'redraw' in block:
                from docx.enum.text import WD_ALIGN_PARAGRAPH
                paragraph.alignment=WD_ALIGN_PARAGRAPH.CENTER
            alt = block.get('alt', '')
            if not isinstance(alt, str):
                raise ValueError('Image alt must be a string')
            shape._inline.docPr.set('descr', alt)
        else:
            raise ValueError(f'Unknown block type: {kind}')
        if paragraph is not None:
            apply_layout(paragraph, settings)
    for name in ('author', 'last_modified_by', 'comments', 'title', 'subject', 'keywords', 'category'):
        setattr(document.core_properties, name, '')
    base_items = review_items(projected, mode=output_mode)
    known = {item['location'] for item in base_items}
    extra = [{'kind': 'expression', 'location': r['location'], 'detail': r.get('reason', '表达式待复核'),
              'content': r['latex']} for r in records if r['status'] == 'needs_review' and r['location'] not in known]
    items = review_items(projected, mode=output_mode, extra=[*extra, *extra_review]) if (extra or extra_review) else base_items
    delivery, open_items = delivery_status(items)
    if delivery == 'draft':
        mark_draft(document, len(open_items))
    output.parent.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report = {'schema_version': 2, 'source_file': str(source), 'expressions': records,
              'needs_review': sum(record['status'] == 'needs_review' for record in records),
              'figures':[{'figure':block.get('figure'),'validation':block['redraw']} for block in blocks if 'redraw' in block],
              'output_mode': output_mode, 'chemistry_format': chemistry_format,
              'delivery': delivery, 'review_items': items, 'open_review_items': len(open_items)}
    if output_mode == 'student':
        # Locations only: the report must not carry the removed answer text.
        report['removed'] = [{'location': r['location'], 'role': r['role']} for r in removed]
    # Exclusive creation prevents accidental replacement if another process wrote meanwhile.
    created = []
    try:
        with report_path.open('x', encoding='utf-8') as stream:
            created.append(report_path)
            json.dump(report, stream, ensure_ascii=False, indent=2)
        with output.open('xb') as stream:
            created.append(output)
            document.save(stream)
        if output_mode == 'student':
            from docx_audit import audit, svg_label_leaks
            leak_forbidden = student_leak_strings(projected, removed) + list(forbidden)
            # Caller-supplied strings are used as given; only removed answer material is split.
            result = audit(output, leak_forbidden)
            # Outlined SVG labels have no Word XML text runs, so audit verified_labels too.
            label_problems = svg_label_leaks(projected, leak_forbidden)
            if label_problems:
                result['ok'] = False
                result['problems'].extend(label_problems)
            if not result['ok']:
                raise ValueError('学生版泄漏检查未通过：' + '；'.join(result['problems']))
    except Exception:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source')
    parser.add_argument('--output', required=True)
    parser.add_argument('--word-confirmed', action='store_true',
                        help='Use only after the user explicitly chose Word')
    parser.add_argument('--report', help='Internal review JSON (default: output.review.json)')
    parser.add_argument('--output-mode', choices=MODES, default='original',
                        help='original keeps printed answers; student removes answer-role content')
    parser.add_argument('--chemistry-format', choices=CHEMISTRY_FORMATS, default='native',
                        help='native: chemistry displayed directly (V1.0); source: 0.8.1 literal LaTeX text')
    args = parser.parse_args()
    print(export_docx(args.source, args.output, word_confirmed=args.word_confirmed, report_path=args.report,
                      output_mode=args.output_mode, chemistry_format=args.chemistry_format))
