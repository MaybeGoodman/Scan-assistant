"""Export already-transcribed blocks as offline HTML and Markdown."""
import argparse
import html
import shutil
import struct
from pathlib import Path
from _common import BLANK_LATEX, PASTE_TARGETS, local_path, read_json, sha256
from content_blocks import plain_source, reviewed_blocks
from latex_validation import validate_latex
from questions import DRAFT_NOTICE, MODES, delivery_status, project, review_items


def escape(text):
    if not isinstance(text, str):
        raise ValueError('Text must be a string')
    return html.escape(text).replace('\n', '<br>')


def column_ratios(block):
    """Relative source widths, independent of Word page and browser viewport."""
    weights = block.get('column_weights')
    if weights is None:
        return None
    if (not isinstance(weights, list) or len(weights) != block['cols']
            or any(type(w) is not int or not 1 <= w <= 10000 for w in weights)):
        raise ValueError('column_weights must contain one positive integer per column (max 10000)')
    total = sum(weights)
    return [w / total for w in weights]


def table_html(block, *, validate_chemistry=False):
    rows, cols = block['rows'], block['cols']
    if any(type(v) is not int or not 1 <= v <= 1000 for v in (rows, cols)):
        raise ValueError('Invalid table dimensions')
    occupied, starts = set(), {}
    for cell in block['cells']:
        r, c = cell['row'], cell['col']
        rs, cs = cell.get('rowspan', 1), cell.get('colspan', 1)
        if any(type(v) is not int for v in (r, c, rs, cs)):
            raise ValueError('Cell coordinates must be integers')
        if not (0 <= r < rows and 0 <= c < cols and rs >= 1 and cs >= 1
                and r + rs <= rows and c + cs <= cols):
            raise ValueError('Cell outside table')
        area = {(y, x) for y in range(r, r + rs) for x in range(c, c + cs)}
        if occupied & area:
            raise ValueError('Overlapping cells')
        occupied.update(area)
        starts[r, c] = f'<td rowspan="{rs}" colspan="{cs}">{escape(plain_source(cell, validate_chemistry=validate_chemistry))}</td>'
    if len(occupied) != rows * cols:
        raise ValueError('Every cell, including blanks, must be explicit')
    ratios = column_ratios(block)
    columns = ''
    if ratios:
        columns = '<colgroup>' + ''.join(f'<col style="width:{r*100:.5f}%">' for r in ratios) + '</colgroup>'
    return '<table border="1" cellspacing="0" cellpadding="6">' + columns + ''.join(
        '<tr>' + ''.join(starts.get((r, c), '') for c in range(cols)) + '</tr>'
        for r in range(rows)) + '</table>'


def image_source(base, relative):
    source = local_path(base, relative, error_message='Image path must stay inside input directory')
    if source.suffix.lower() != '.png':
        raise ValueError('Only local PNG images are supported')
    with source.open('rb') as stream:
        header = stream.read(24)
    if len(header) < 24 or header[:8] != b'\x89PNG\r\n\x1a\n' or header[12:16] != b'IHDR':
        raise ValueError('Invalid PNG header')
    width, height = struct.unpack('>II', header[16:24])
    if not width or not height:
        raise ValueError('Invalid PNG size')
    return source


def svg_source(base, relative):
    from figure_drawing import safe_svg
    source = local_path(base, relative, error_message='Image path must stay inside input directory')
    if source.suffix.lower() != '.svg':
        raise ValueError('Only local SVG images are supported')
    safe_svg(source)
    return source


def figure_assets(base, block):
    svg = None
    image = None
    if 'redraw' in block:
        from figure_drawing import check_black_white, safe_svg, validate_redraw_metadata
        validate_redraw_metadata(block)
        if 'fallback' in block:
            raise ValueError('A block cannot be both a validated redraw and an original fallback')
        path_is_svg = str(block.get('path', '')).lower().endswith('.svg')
        if path_is_svg:
            svg = svg_source(base, block['path'])
            if sha256(svg) != block['redraw']['svg_sha256']:
                raise ValueError('Invalid or changed reviewed SVG')
            if block.get('svg_path'):
                extra_svg = svg_source(base, block['svg_path'])
                if sha256(extra_svg) != block['redraw']['svg_sha256']:
                    raise ValueError('Invalid or changed reviewed SVG')
            return None, svg
        image = image_source(base, block['path'])
        if sha256(image) != block['redraw']['png_sha256']:
            raise ValueError('Redrawn PNG changed after visual validation')
        if not block['redraw'].get('contains_original_fallback'):
            check_black_white(image)
        if block.get('svg_path'):
            svg = local_path(base, block['svg_path'], error_message='Invalid or changed reviewed SVG')
            if svg.suffix.lower() != '.svg' or sha256(svg) != block['redraw']['svg_sha256']:
                raise ValueError('Invalid or changed reviewed SVG')
            safe_svg(svg)
        return image, svg
    image = image_source(base, block['path'])
    if block.get('svg_path'):
        raise ValueError('SVG companion needs validated redraw provenance')
    if 'fallback' in block:
        # A cleaned crop has its own recorded bytes; the original digest was verified before cleaning.
        if sha256(image) != block['fallback'].get('cleaned_sha256', block['fallback']['source_sha256']):
            raise ValueError('回退原图与记录的哈希不一致，原图可能已被修改')
    return image, svg


def export(source, output, *, output_mode='original', extra_review=(),
           paste_target='axmath', blank_latex='underline'):
    """Write result.html / result.md; returns the HTML path. Delivery info: export_result()."""
    return export_result(source, output, output_mode=output_mode, extra_review=extra_review,
                         paste_target=paste_target, blank_latex=blank_latex)['output']


def export_result(source, output, *, output_mode='original', extra_review=(),
                  paste_target='axmath', blank_latex='underline'):
    if output_mode not in MODES:
        raise ValueError('output_mode must be original or student')
    if paste_target not in PASTE_TARGETS:
        raise ValueError('paste_target must be axmath or markdown')
    if blank_latex not in BLANK_LATEX:
        raise ValueError('blank_latex must be underline or escaped')
    source, output = Path(source).resolve(), Path(output).resolve()
    loaded = read_json(source)
    reviewed_blocks(loaded)
    projected, removed = project(loaded, output_mode)
    blocks = projected['blocks'] if output_mode == 'original' else reviewed_blocks(projected)
    fragments, markdown, copies, merge_extra = [], [], [], []
    for index, block in enumerate(blocks, 1):
        kind = block['type']
        if kind == 'text':
            text = plain_source(block, validate_chemistry=True)
            fragments.append('<p>' + escape(text) + '</p>')
            failures = []
            markdown.append(plain_source(block, validate_chemistry=True, markdown=True,
                                         paste_target=paste_target, blank_latex=blank_latex,
                                         merge_failures=failures))
            for failure in failures:
                merge_extra.append({'kind': 'paste_merge_failed', 'location': f'blocks[{index - 1}]',
                                    'detail': '整式合并校验失败，已退回拆分输出：' + failure['detail'],
                                    'content': failure['content']})
        elif kind in {'math', 'chemistry'}:
            latex = block.get('latex')
            if not isinstance(latex, str):
                raise ValueError('latex must be a string')
            if kind == 'chemistry':
                validate_latex(latex, chemistry=True)
            text = '$$' + latex + '$$' if kind == 'math' else latex
            fragments.append('<p>' + escape(text) + '</p>')
            markdown.append('```latex\n' + latex + '\n```' if kind == 'chemistry' else text)
        elif kind == 'table':
            fragments.append(f'<div id="table-{index}">' + table_html(block, validate_chemistry=True) + '</div>')
            markdown.append(f'[表格](result.html#table-{index})')
        elif kind == 'image':
            image, svg = figure_assets(source.parent, block)
            alt = escape(block.get('alt', ''))
            if image is not None:
                target = f'figures/figure-{index:02d}.png'
                copies.append((image, target))
                fragments.append(f'<p><img src="{target}" alt="{alt}"></p>')
                markdown.append(f'![]({target})')
                if svg is not None:
                    vector_target = f'figures/figure-{index:02d}.svg'
                    copies.append((svg, vector_target))
                    markdown[-1] = f'![]({vector_target})'
            elif svg is not None:
                vector_target = f'figures/figure-{index:02d}.svg'
                copies.append((svg, vector_target))
                fragments.append(f'<p><img src="{vector_target}" alt="{alt}"></p>')
                markdown.append(f'![]({vector_target})')
        else:
            raise ValueError(f'Unknown block type: {kind}')
    items = review_items(projected, mode=output_mode, extra=[*extra_review, *merge_extra])
    delivery, open_items = delivery_status(items)
    if delivery == 'draft':
        notice = DRAFT_NOTICE.format(count=len(open_items))
        fragments.insert(0, '<p class="draft-notice"><strong>' + escape(notice) + '</strong></p>')
        markdown.insert(0, notice)
    # Validate everything before creating files; never overwrite an existing export.
    if output.exists() and any(output.iterdir()):
        raise FileExistsError('Output directory must be new or empty')
    output.mkdir(parents=True, exist_ok=True)
    for image, relative in copies:
        target = output / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(image, target)
    document = ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width,initial-scale=1">'
                '<title></title><style>body{font:16px/1.7 sans-serif;max-width:960px;'
                'margin:32px auto;padding:0 20px}p{white-space:pre-wrap}'
                'table{border-collapse:collapse;margin:16px 0;max-width:100%}'
                'td{border:1px solid #444;white-space:pre-wrap;vertical-align:top;'
                'min-width:2em;font-weight:normal}img{max-width:100%;height:auto}'
                '</style></head><body>' + '\n'.join(fragments) + '</body></html>')
    (output / 'result.html').write_text(document, encoding='utf-8')
    (output / 'result.md').write_text('\n\n'.join(markdown) + '\n', encoding='utf-8')
    return {'output': output / 'result.html', 'markdown': output / 'result.md', 'delivery': delivery,
            'review_items': items, 'open_review_items': len(open_items), 'output_mode': output_mode,
            'removed': [{'location': r['location'], 'role': r['role']} for r in removed]}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source')
    parser.add_argument('--output-dir', required=True)
    parser.add_argument('--output-mode', choices=MODES, default='original')
    parser.add_argument('--paste-target', choices=PASTE_TARGETS, default='axmath')
    parser.add_argument('--blank-latex', choices=BLANK_LATEX, default='underline')
    args = parser.parse_args()
    print(export(args.source, args.output_dir, output_mode=args.output_mode,
                 paste_target=args.paste_target, blank_latex=args.blank_latex))
