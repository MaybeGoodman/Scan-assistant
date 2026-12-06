"""Inspect a saved .docx for answer leaks and check it against the JSON it came from.

Used after every student-mode export (R05/R10, section 6.3): body, tables, OMML,
headers/footers, comments, tracked changes, hidden text, custom XML, embedded
objects, picture descriptions and document properties are all scanned. The
consistency check confirms the Word file shows exactly the reviewed content: it
re-exports the same JSON and compares every body paragraph's text, sub/superscript
marks and OMML structure (fractions, powers, radicals, reaction conditions), plus the
picture bytes when the JSON's location is known.
"""
import argparse
from copy import deepcopy
from fractions import Fraction
from itertools import zip_longest
from hashlib import sha256
from io import BytesIO
import posixpath
import json
import re
import sys
import tempfile
from pathlib import Path
from zipfile import BadZipFile, ZipFile
from urllib.parse import unquote, urlsplit
from lxml import etree
from _common import ANSWER_LABEL, read_json, write_new

W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
M = 'http://schemas.openxmlformats.org/officeDocument/2006/math'
WP = 'http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing'
NS = {'w': W, 'm': M, 'wp': WP}
PARSER = etree.XMLParser(resolve_entities=False, no_network=True)


def paragraphs(xml):
    """Text of each w:p, OMML glyphs included, in document order."""
    result = []
    for paragraph in xml.iter('{%s}p' % W):
        result.append(''.join(paragraph.xpath('.//w:t/text() | .//m:t/text()', namespaces=NS)))
    return result


def read_parts(path):
    with ZipFile(path) as package:
        names = package.namelist()
        parts = {name: package.read(name) for name in names}
    return names, parts


def audit(path, forbidden=(), *, student=True):
    """Return {'ok': bool, 'problems': [...], 'body': [paragraph texts]}."""
    names, parts = read_parts(path)
    problems = []
    document = etree.fromstring(parts['word/document.xml'], PARSER)
    body = paragraphs(document)
    if any(name == 'word/comments.xml' or name.startswith('word/comments') for name in names):
        problems.append('文档含批注部件')
    custom_text = []
    for name in names:
        # python-docx's template ships an empty bibliography store; only data-bearing parts matter.
        if name.startswith('customXml/') and name.endswith('.xml') and '/_rels/' not in name:
            root = etree.fromstring(parts[name], PARSER)
            custom_text += [t.strip() for t in root.itertext() if t.strip()]
    if custom_text:
        problems.append('文档含带数据的自定义 XML 部件')
    if any(name.startswith('word/embeddings/') for name in names):
        problems.append('文档含嵌入对象')
    if 'docProps/custom.xml' in names:
        problems.append('文档含自定义属性')
    scanned = list(body) + custom_text
    for name in names:
        if re.fullmatch(r'word/(header|footer|footnotes|endnotes)\d*\.xml', name):
            scanned += paragraphs(etree.fromstring(parts[name], PARSER))
    for tag, label in (('ins', '修订插入'), ('del', '修订删除'), ('vanish', '隐藏文字')):
        if document.xpath(f'//w:{tag}', namespaces=NS):
            problems.append(f'文档含{label}')
    for descr in document.xpath('//wp:docPr', namespaces=NS):
        for attribute in ('descr', 'title'):
            if descr.get(attribute):
                scanned.append(descr.get(attribute))
                if student:
                    problems.append('学生版图片含替代文字')
    if 'docProps/core.xml' in parts:
        core = etree.fromstring(parts['docProps/core.xml'], PARSER)
        scanned += [t for t in core.itertext() if t.strip() and not re.fullmatch(r'[\dT:\-.Z]+', t.strip())]
    from questions import glyphs
    joined = glyphs('\n'.join(scanned))
    for value in forbidden:
        if glyphs(value) and glyphs(value) in joined:
            problems.append(f'出现应移除的答案内容：{value[:24]}')
    if student:
        for text in scanned:
            if ANSWER_LABEL.match(text):
                problems.append(f'疑似答案标签：{text[:24]}')
    return {'ok': not problems, 'problems': problems, 'body': body,
            'pictures': len(document.xpath('//wp:docPr', namespaces=NS))}


IMAGE_TOKEN = '⟦图⟧'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
A = 'http://schemas.openxmlformats.org/drawingml/2006/main'
V = 'urn:schemas-microsoft-com:vml'
ASVG = 'http://schemas.microsoft.com/office/drawing/2016/SVG/main'
NS.update(r=R, a=A, v=V, asvg=ASVG)
WORD_VALUE = f'{{{W}}}val'
QUESTION_START = re.compile(r'^\s*([0-9０-９]{1,3})[.．、)）](?![0-9０-９])')


def _local(tag):
    return tag.rsplit('}', 1)[-1]


def _tree(node):
    """Canonical XML tree with explicit child boundaries and no indentation-only tails."""
    text = node.text
    if text is not None and not text.strip() and _local(node.tag) not in {'t', 'instrText', 'delText'}:
        text = None
    return [_local(node.tag), dict(node.attrib), text,
            [_tree(child) for child in node if isinstance(child.tag, str)]]


def _math_signature(element):
    return _tree(element)


def _run_marks(run):
    props = run.find('w:rPr', NS)
    if props is None:
        return {}
    names = {'vertAlign', 'u', 'em', 'i', 'iCs', 'b', 'bCs', 'strike', 'dstrike', 'position',
             'rFonts', 'rStyle', 'vanish'}
    marks = {}
    for prop in props:
        name = _local(prop.tag)
        if name not in names:
            continue
        value = prop.get(WORD_VALUE, 'true')
        if name in {'i', 'iCs', 'b', 'bCs', 'strike', 'dstrike', 'vanish', 'u', 'em'}:
            if value not in {'0', 'false', 'off', 'none'}:
                marks[name] = True if value in {'1', 'true', 'on'} else value
        else:
            marks[name] = dict(prop.attrib)
    return marks


def paragraph_tokens(paragraph):
    """Ordered rich text, whitespace, OMML subtrees and picture locations for one paragraph."""
    tokens = []

    def visit(node, marks):
        name = _local(node.tag)
        if node.tag in {f'{{{M}}}oMath', f'{{{M}}}oMathPara'}:
            tokens.append({'math': _math_signature(node)})
        elif name in {'drawing', 'pict'}:
            tokens.append({'picture': True})
        elif node.tag == f'{{{W}}}t':
            text = node.text or ''
            if text and tokens and tokens[-1].get('marks') == marks:
                tokens[-1]['text'] += text
            elif text:
                tokens.append({'text': text, 'marks': marks})
        elif name in {'tab', 'ptab', 'br', 'cr', 'noBreakHyphen', 'softHyphen', 'sym',
                      'instrText', 'delText', 'fldChar', 'footnoteReference', 'endnoteReference'}:
            tokens.append({'control': name, 'attrs': dict(node.attrib), 'text': node.text})
        elif name not in {'pPr', 'rPr', 'lastRenderedPageBreak'}:
            child_marks = _run_marks(node) if node.tag == f'{{{W}}}r' else marks
            for child in node:
                if isinstance(child.tag, str):
                    visit(child, child_marks)

    visit(paragraph, {})
    return tokens


def _grid_value(node, name, default):
    element = node.find(name, NS)
    return int(element.get(WORD_VALUE, default)) if element is not None else default


def _table_signature(table):
    widths = [int(col.get(f'{{{W}}}w', '0')) for col in table.findall('w:tblGrid/w:gridCol', NS)]
    total = sum(widths)
    active, cells, row_extents = {}, [], []
    rows = table.findall('w:tr', NS)
    for row, tr in enumerate(rows, 1):
        col = 1 + _grid_value(tr, 'w:trPr/w:gridBefore', 0)
        next_active = {}
        for tc in tr.findall('w:tc', NS):
            span = _grid_value(tc, 'w:tcPr/w:gridSpan', 1)
            vm = tc.find('w:tcPr/w:vMerge', NS)
            merge = vm.get(WORD_VALUE, 'continue') if vm is not None else None
            content = [_block_signature(child) for child in tc if child.tag != f'{{{W}}}tcPr']
            key = (col, span)
            if merge == 'continue' and key in active:
                cell = active[key]
                cell['rowspan'] += 1
                cell['continuations'].append(content)
            else:
                cell = {'row': row, 'col': col, 'rowspan': 1, 'colspan': span, 'merge': merge,
                        'content': content, 'continuations': []}
                cells.append(cell)
            if merge is not None:
                next_active[key] = cell
            col += span
        row_extents.append(col - 1 + _grid_value(tr, 'w:trPr/w:gridAfter', 0))
        active = next_active
    return {'kind': 'table', 'rows': len(rows), 'cols': max([len(widths), *row_extents]),
            'row_extents': row_extents,
            'width_ratios': [str(Fraction(width, total)) if total else '0' for width in widths],
            'cells': cells}


def _block_signature(node):
    kind = _local(node.tag)
    if kind == 'p':
        return {'kind': 'paragraph', 'tokens': paragraph_tokens(node)}
    if kind == 'tbl':
        return _table_signature(node)
    if kind == 'sectPr':
        # Store section layout separately from dynamic header/footer relationship IDs.
        return {'kind': 'section', 'layout': [_tree(child) for child in node
                                              if _local(child.tag) not in {'headerReference', 'footerReference'}]}
    if kind in {'oMath', 'oMathPara'}:
        return {'kind': 'math', 'formula': _math_signature(node)}
    return {'kind': kind, 'xml': _tree(node)}


def _json_digest(value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return sha256(data.encode('utf-8')).hexdigest()


def _attributes(node, xpath):
    return [dict(child.attrib) for child in node.xpath(xpath, namespaces=NS)]


def _drawing_layout(node):
    anchors = node.xpath('./wp:inline | ./wp:anchor', namespaces=NS)
    frames = [
        {'kind': _local(anchor.tag), 'attrs': dict(anchor.attrib),
         'placement': [_tree(child) for child in anchor
                       if _local(child.tag) not in {'docPr', 'cNvGraphicFramePr', 'graphic'}]}
        for anchor in anchors
    ]
    transforms = []
    for transform in node.xpath('.//a:xfrm', namespaces=NS):
        attrs = dict(transform.attrib)
        attrs['rot'] = int(attrs.get('rot', 0))
        for axis in ('flipH', 'flipV'):
            attrs[axis] = attrs.get(axis) in ('1', 'true')
        transforms.append({'attrs': attrs, 'children': [_tree(child) for child in transform]})
    crops = [{key: int(rect.get(key, 0)) for key in ('l', 't', 'r', 'b')}
             for rect in node.xpath('.//a:srcRect', namespaces=NS)]
    return {'anchors': frames, 'shape_extents': _attributes(node, './/a:xfrm/a:ext'),
            'transforms': transforms, 'crops': crops or [dict.fromkeys(('l', 't', 'r', 'b'), 0)],
            'vml_shapes': [{key: value for key, value in item.attrib.items() if key != 'id'}
                           for item in node.xpath('.//v:shape | .//v:rect', namespaces=NS)],
            'alt': [{key: item.get(key, '') for key in ('title', 'descr')}
                    for item in node.xpath('.//wp:docPr', namespaces=NS)]}


def _embedded_image(blip, rels, parts, source_part):
    from PIL import Image

    embed = blip.get(f'{{{R}}}embed') or blip.get(f'{{{R}}}id')
    if blip.get(f'{{{R}}}link') or blip.get('src'):
        raise ValueError('external image link')
    if not embed or embed not in rels:
        raise ValueError(f'image relationship ID missing: {embed!r}')
    target, mode, kind = rels[embed]
    uri = urlsplit(target or '')
    if mode == 'External' or uri.scheme or uri.netloc:
        raise ValueError(f'external image relationship {embed}')
    if not kind.endswith('/image'):
        raise ValueError(f'{embed} is not an image relationship')
    path = unquote(uri.path)
    resolved = posixpath.normpath(path.lstrip('/') if path.startswith('/') else
                                  posixpath.join(posixpath.dirname(source_part), path))
    if resolved not in parts:
        raise ValueError(f'embedded image target missing for {embed}: {resolved}')
    raw = parts[resolved]
    if resolved.lower().endswith('.svg') or blip.tag == f'{{{ASVG}}}svgBlip':
        from figure_drawing import safe_svg_bytes
        try:
            root = safe_svg_bytes(raw)
            vb = root.get('viewBox')
            if vb:
                parts_vb = [float(v) for v in vb.split()]
                vb_size = [parts_vb[2], parts_vb[3]]
            else:
                vb_size = [float(root.get('width', 0)), float(root.get('height', 0))]
        except (ValueError, KeyError, TypeError) as exc:
            raise ValueError(f'embedded SVG is invalid or unsafe: {resolved} ({exc})') from exc
        if vb_size[0] <= 0 or vb_size[1] <= 0:
            raise ValueError(f'embedded SVG has invalid dimensions: {resolved}')
        return {'sha256': sha256(raw).hexdigest(), 'svg_viewbox': vb_size, 'vml_crop': None}, raw
    try:
        with Image.open(BytesIO(raw)) as image:
            image.load()
            size = list(image.size)
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise ValueError(f'embedded image cannot be decoded: {resolved}') from exc
    return {'sha256': sha256(raw).hexdigest(), 'pixels': size,
            'vml_crop': {key: blip.get(key, '0') for key in ('cropleft', 'croptop', 'cropright', 'cropbottom')}
            if blip.tag == f'{{{V}}}imagedata' else None}, raw


def _relationships(part, parts):
    folder, name = posixpath.split(part)
    rel_part = f'{folder}/_rels/{name}.rels'
    if rel_part not in parts:
        return {}
    root = etree.fromstring(parts[rel_part], PARSER)
    return {rel.get('Id'): (rel.get('Target'), rel.get('TargetMode'), rel.get('Type', '')) for rel in root}


def _pictures(node, part, parts, context, problems, pictures, raw_images):
    rels = _relationships(part, parts)
    for drawing in node.xpath('descendant-or-self::w:drawing | descendant-or-self::w:pict', namespaces=NS):
        items = drawing.xpath('.//a:blip | .//v:imagedata | .//asvg:svgBlip', namespaces=NS)
        # Text boxes and other harmless non-picture shapes have no image relationship.
        if not items and not drawing.xpath('.//*[local-name()="pic" or local-name()="blipFill"]', namespaces=NS):
            continue
        picture = {**context, 'image': len(pictures) + 1, 'layout': _drawing_layout(drawing), 'assets': []}
        pictures.append(picture)
        location = _picture_location(picture)
        if not items:
            problems.append(f'{location}: missing image relationship')
        svg_blips = drawing.xpath('.//asvg:svgBlip', namespaces=NS)
        for svg_blip in svg_blips:
            parent_blip = svg_blip.getparent().getparent().getparent() if svg_blip.getparent() is not None else None
            if (parent_blip is None or parent_blip.tag != f'{{{A}}}blip'
                    or svg_blip.getparent().get('uri') != '{96DAC541-7B7A-43D3-8B79-37D633B846F1}'
                    or not (parent_blip.get(f'{{{R}}}embed'))):
                problems.append(f'{location}: asvg:svgBlip must sit in a:blip/a:extLst/a:ext '
                                'uri={96DAC541-7B7A-43D3-8B79-37D633B846F1} with a main r:embed fallback')
        for item in items:
            try:
                signature, raw = _embedded_image(item, rels, parts, part)
                if 'svg_viewbox' in signature:
                    if item.tag == f'{{{A}}}blip':
                        problems.append(f'{location}: SVG must be embedded via asvg:svgBlip with a raster fallback '
                                        'in the main a:blip ([MS-ODRAWXML] 2.2.3.26)')
                    extents = picture['layout'].get('shape_extents', [])
                    if extents:
                        cx = int(extents[0].get('cx', 0))
                        cy = int(extents[0].get('cy', 0))
                        vw, vh = signature['svg_viewbox']
                        if cx <= 0 or cy <= 0 or abs((cx / cy) - (vw / vh)) / max(vw / vh, 1e-6) > 0.005:
                            problems.append(f'{location}: SVG viewBox aspect ratio mismatch')
                picture['assets'].append(signature)
                raw_images.append(raw)
            except ValueError as exc:
                problems.append(f'{location}: {exc}')
        svg_assets = [a for a in picture['assets'] if 'svg_viewbox' in a]
        raster_assets = [a for a in picture['assets'] if 'pixels' in a]
        if svg_assets and raster_assets:
            vw, vh = svg_assets[0]['svg_viewbox']
            pw, ph = raster_assets[0]['pixels']
            if abs(pw - ph * vw / vh) > 1.5:
                problems.append(f'{location}: SVG fallback raster aspect ratio differs from viewBox')


def _package_metadata(package, parts):
    result = {'zip_timestamps': {item.filename: list(item.date_time) for item in package.infolist()}}
    if 'docProps/core.xml' in parts:
        root = etree.fromstring(parts['docProps/core.xml'], PARSER)
        result['core_timestamps'] = {_local(node.tag): node.text for node in root
                                     if _local(node.tag) in {'created', 'modified', 'lastPrinted'}}
    return result


def _document_signature(path):
    with ZipFile(path) as package:
        parts = {name: package.read(name) for name in package.namelist()}
        metadata = _package_metadata(package, parts)

    part = 'word/document.xml'
    body = etree.fromstring(parts[part], PARSER).find('w:body', NS)
    nodes = [node for node in body if isinstance(node.tag, str)]
    blocks = [_block_signature(node) for node in nodes]
    neighbors = [_json_digest(block) for block in blocks]
    pictures, problems, raw_images = [], [], []
    question = None
    for index, (node, block) in enumerate(zip(nodes, blocks), 1):
        if block['kind'] == 'paragraph':
            match = QUESTION_START.match(''.join((token.get('text') or '') for token in block['tokens']))
            if match:
                question = match.group(1)
        # Keep question context even for blank paragraphs, nested tables and anchored drawings.
        block['question'] = question
        _pictures(node, part, parts,
                  {'part': part, 'block': index, 'question': question,
                   'previous': neighbors[index - 2] if index > 1 else None,
                   'next': neighbors[index] if index < len(nodes) else None},
                  problems, pictures, raw_images)
    auxiliary = {}
    for name, raw in parts.items():
        if re.fullmatch(r'word/(header|footer|footnotes|endnotes)\d*\.xml', name):
            root = etree.fromstring(raw, PARSER)
            auxiliary[name] = _tree(root)
            _pictures(root, name, parts, {'part': name, 'block': None, 'question': None},
                      problems, pictures, raw_images)
    return ({'schema_version': 1, 'blocks': blocks, 'pictures': pictures,
             'auxiliary': auxiliary, 'problems': problems, 'package_metadata': metadata}, raw_images)


def document_signature(path):
    """Ordered OOXML content and validated image relationships, independent of the exporter."""
    return _document_signature(path)[0]


def body_signature(path):
    """Return ordered body blocks and embedded image bytes."""
    signature, images = _document_signature(path)
    return signature['blocks'], images


def svg_label_leaks(projected, forbidden):
    """Student-mode check of outlined SVG labels (no XML text runs) via reviewed verified_labels."""
    from questions import glyphs
    problems = []
    for block in projected.get('blocks', []):
        labels = (block.get('redraw') or {}).get('verified_labels') or []
        if not labels:
            continue
        joined = glyphs('\n'.join(str(v) for v in labels))
        for value in forbidden:
            if glyphs(value) and glyphs(value) in joined:
                problems.append(f'插图矢量标注包含应移除答案内容：{value[:24]}')
        for lbl in labels:
            if ANSWER_LABEL.match(str(lbl)):
                problems.append(f'插图矢量标注含疑似答案标签：{str(lbl)[:24]}')
    return problems


def _picture_location(item):
    if item.get('block'):
        return f"第 {item['image']} 图（第 {item['block']} 块，题号 {item.get('question') or '—'}）"
    return f"第 {item['image']} 图（{item['part']}）"


def compare_signatures(actual, baseline, *, compare_pictures=True):
    if actual.get('schema_version') != 1 or baseline.get('schema_version') != 1:
        raise ValueError('Unsupported DOCX signature schema')
    problems = [*actual['problems'], *(f'基准：{item}' for item in baseline['problems'])]
    for number, (got, want) in enumerate(zip_longest(actual['blocks'], baseline['blocks']), 1):
        if got == want:
            continue
        context = got or want
        kind = '段' if context['kind'] == 'paragraph' else '块'
        location = f"第 {number} {kind}（题号 {context.get('question') or '—'}）"
        if got and want and got['kind'] == want['kind'] == 'table':
            if any(got[key] != want[key] for key in ('rows', 'cols', 'width_ratios', 'row_extents')):
                problems.append(f'{location} 表格网格不一致')
            got_cells = {(item['row'], item['col']): item for item in got['cells']}
            want_cells = {(item['row'], item['col']): item for item in want['cells']}
            for row, col in sorted(got_cells.keys() | want_cells.keys()):
                if got_cells.get((row, col)) != want_cells.get((row, col)):
                    problems.append(f'{location} 表格第 {row} 行第 {col} 列内容或合并拓扑不一致')
        else:
            problems.append(f'{location} 内容、顺序或结构不一致')
    if compare_pictures:
        for got, want in zip_longest(actual['pictures'], baseline['pictures']):
            if got != want:
                fields = [key for key in got.keys() | want.keys() if got.get(key) != want.get(key)
                          ] if got and want else ['count']
                problems.append(f'{_picture_location(got or want)} 不一致（{", ".join(sorted(fields))}）')
    if actual['auxiliary'] != baseline['auxiliary']:
        problems.append('页眉、页脚、脚注或尾注不一致')
    metadata_a, metadata_b = actual['package_metadata'], baseline['package_metadata']
    metadata_diff = [key for key in sorted(metadata_a.keys() | metadata_b.keys())
                     if metadata_a.get(key) != metadata_b.get(key)]
    return {'ok': not problems, 'problems': problems, 'package_metadata_diff': metadata_diff}


def consistency(path, document, *, source=None, chemistry_format='native'):
    """Compare with a re-export of reviewed JSON. Without source, compare image slots only."""
    from export_docx import export_docx
    from questions import project

    mode = 'student' if document.get('output_mode') == 'student' else 'original'
    projected, removed = project(document, mode)
    images = [block for block in projected.get('blocks', []) if block.get('type') == 'image']
    actual = document_signature(path)
    with tempfile.TemporaryDirectory() as temp_name:
        temp = Path(temp_name)
        reference_json = temp / 'expected.json'
        payload = deepcopy(document)
        if source is None:
            for block in payload['blocks']:
                if block.get('type') == 'image':
                    for key in ('path', 'redraw', 'svg_path', 'runs'):
                        block.pop(key, None)
                    block.update(type='text', text=IMAGE_TOKEN)
        reference_json.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
        reference_docx = temp / 'expected.docx'
        export_docx(reference_json, reference_docx, word_confirmed=True, report_path=temp / 'report.json',
                    output_mode=mode, chemistry_format=chemistry_format,
                    asset_base=Path(source).resolve().parent if source is not None else None)
        expected = document_signature(reference_docx)
    if source is None:
        for block in expected['blocks']:
            if block.get('tokens') == [{'text': IMAGE_TOKEN, 'marks': {}}]:
                block['tokens'] = [{'picture': True}]
    result = compare_signatures(actual, expected, compare_pictures=source is not None)
    body_pictures = [item for item in actual['pictures'] if item['part'] == 'word/document.xml']
    if len(images) != len(body_pictures):
        result['problems'].append(f'图片数量不一致：JSON {len(images)}，Word {len(body_pictures)}')
    if source is not None and len(images) == len(body_pictures):
        for item, block in zip(body_pictures, images):
            redraw = block.get('redraw') or {}
            expect_svg = (
                str(block.get('path', '')).lower().endswith('.svg')
                or redraw.get('image_format') in {'svg', 'both'}
            )
            if expect_svg and redraw.get('svg_sha256'):
                svg_hashes = [a.get('sha256') for a in item.get('assets', []) if 'svg_viewbox' in a]
                if not svg_hashes:
                    result['problems'].append(f'{_picture_location(item)} 缺少 SVG 矢量资产')
                elif redraw['svg_sha256'] not in svg_hashes:
                    result['problems'].append(f'{_picture_location(item)} 内嵌 SVG 与已审核 svg_sha256 不一致')
    if mode == 'student':
        from questions import student_leak_strings
        result['problems'].extend(svg_label_leaks(projected, student_leak_strings(projected, removed)))
    # Report the source association alongside the verified Word picture slot.
    result['picture_associations'] = [
        {'image': item['image'], 'block': item['block'], 'question': item['question'],
         'figure_id': (block.get('figure') or {}).get('figure_id', block.get('figure_id')),
         'parent_block_id': (block.get('figure') or {}).get('parent_block_id')}
        for item, block in zip(body_pictures, images)
    ]
    result['ok'] = not result['problems']
    return result


def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('docx')
    parser.add_argument('--forbidden', help='JSON list of strings that must not appear')
    parser.add_argument('--against', help='Reviewed JSON the document was exported from')
    baseline = parser.add_mutually_exclusive_group()
    baseline.add_argument('--baseline-docx', help='Fixed DOCX reference')
    baseline.add_argument('--baseline-signature', help='Previously recorded independent signature')
    parser.add_argument('--dump-signature', help='Save the current signature as a new JSON file')
    parser.add_argument('--original', action='store_true', help='Original-answer mode: skip student-only checks')
    parser.add_argument('--chemistry-format', choices=['native', 'source'], default='native',
                        help='Chemistry format the Word file was exported with (for --against)')
    args = parser.parse_args()
    forbidden = json.loads(Path(args.forbidden).read_text(encoding='utf-8')) if args.forbidden else []
    report = audit(args.docx, forbidden, student=not args.original)
    report.pop('body')
    if args.baseline_docx or args.baseline_signature or args.dump_signature:
        signature = document_signature(args.docx)
        report['ok'] &= not signature['problems']
        report['problems'].extend(signature['problems'])
        if args.dump_signature:
            write_new(args.dump_signature, signature)
        if args.baseline_docx or args.baseline_signature:
            expected = (document_signature(args.baseline_docx) if args.baseline_docx
                        else read_json(args.baseline_signature))
            report['baseline'] = compare_signatures(signature, expected)
            report['ok'] &= report['baseline']['ok']
    if args.against:
        against = Path(args.against)
        report['consistency'] = consistency(args.docx, json.loads(against.read_text(encoding='utf-8')), source=against,
                                            chemistry_format=args.chemistry_format)
        report['ok'] = report['ok'] and report['consistency']['ok']
    print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(0 if report['ok'] else 1)


if __name__ == '__main__':
    try:
        main()
    except (BadZipFile, KeyError, OSError, ValueError, etree.XMLSyntaxError) as exc:
        print(json.dumps({'ok': False, 'problems': [str(exc)]}, ensure_ascii=False))
        sys.exit(1)
