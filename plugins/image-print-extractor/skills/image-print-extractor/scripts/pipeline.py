"""Thin orchestration of selection, figure workflow and export.

It only calls the existing functions in order and manages file names. Every safety gate
(semantic selection rules, hash-bound visual review, retry limit, export refusal of
unfinished tasks) stays inside those functions. It stops wherever host vision is needed.
"""
import argparse
if __name__ == '__main__':
    from doctor import guard_cli
    guard_cli()

from figure_accel import stage, measuring
import exam_trace
from functools import wraps
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
from time import monotonic
from _common import BLANK_LATEX, CHEMISTRY_FORMATS, OUTPUT_MODES, PASTE_TARGETS, RUN_ID, local_path, lock_active, read_json, replace_atomic, sha256, task_lock, write_new
from confirmation import STRATEGIES, strategy_for
from figure_drawing import IMAGE_FORMATS, check_black_white, compose_group_tiles, normalize_image_format, render as render_figure, render_placeholder_svg_tile, render_placeholder_tile
from select_content import CATEGORIES, SCOPES, select_file
from figure_workflow import (FALLBACKS, ReviewSubmissionError, check_filled, complete, failed_figures,
                             fallback_choice, figure_activity, generate, plan, prepare_repair, overlay_patch, check_retry_inputs,
                             review_template, text_document)
from pdf_batches import load as load_progress, status as batch_status

FORMATS = ('html', 'docx', 'images')
MODES = ('ignore', 'preserve', 'redraw')
MAX_UNBATCHED_PAGES = 5
IMAGE_SUFFIXES = {'.png', '.jpg', '.jpeg', '.webp', '.bmp', '.gif', '.tif', '.tiff'}
FIGURE_FILE_KEYS = {
    'understanding', 'redrawable', 'critical_uncertainty', 'simple_schematic',
    'placeholder_label', 'drawing', 'subfigures', 'layout', 'group_dependency',
    'has_handwriting', 'allow_generative', 'disallow_handwriting_fallback',
    'allow_handwriting_original_exception',
}


def rel(base, path):
    return Path(path).resolve().relative_to(base).as_posix()


def lock_file(state_path):
    state_path = Path(state_path)
    return state_path.with_name(state_path.name.replace('.state.json', '') + '.lock')


def exclusive(command):
    """One process at a time per run. The operating system frees the lock when a process is killed."""
    @wraps(command)
    def wrapped(state_path, *args, **kwargs):
        if not Path(state_path).is_file():
            return command(state_path, *args, **kwargs)  # load_run reports the missing state.
        with task_lock(lock_file(Path(state_path).resolve())):
            return command(state_path, *args, **kwargs)
    return wrapped


class Run:
    """File layout and state for one run id; all outputs are created exclusively."""

    def __init__(self, base, run_id):
        self.base, self.id = Path(base).resolve(), run_id
        self.work = self.base / f'{run_id}-work'
        self.state_path = self.work / f'{run_id}.state.json'
        self.lock_path = lock_file(self.state_path)

    def at(self, name):
        return self.base / f'{self.id}.{name}'

    def inwork(self, name):
        return self.work / f'{self.id}.{name}'

    def images(self):
        return self.base / f'{self.id}-images'

    def preview_dir(self, version=1):
        return self.work / ('review-previews' if version <= 1 else f'review-previews-v{version}')

    def save(self, state):
        if self.state_path.exists():
            replace_atomic(self.state_path, state)
        else:
            write_new(self.state_path, state)


def load_run(state_path):
    state_path = Path(state_path).resolve()
    state = read_json(state_path)
    if state.get('schema_version') != 1:
        raise ValueError('流水线状态文件格式无效')
    run = Run(state['base'], state['run_id'])
    if run.state_path != state_path:
        raise ValueError('状态文件位置与记录不一致')
    candidates = run.base / state['inputs']['candidates']
    if sha256(candidates) != state['inputs']['candidates_sha256']:
        raise ValueError('candidates.json 在本次运行开始后被修改，请用新的 run-id 从 run 重新开始')
    inputs = state['inputs']
    current = check_source(read_json(candidates), inputs['source'], run.base)
    if any(inputs.get(key) != value for key, value in current.items()):
        raise ValueError('原始附件或批次来源已变更，请以已确认的来源重新运行')
    return run, state


def pdf_page_count(path):
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:
        raise ValueError('检查 PDF 页数需要 pypdfium2，请先安装技能目录下的 requirements.txt') from exc
    with pdfium.PdfDocument(str(path)) as pdf:
        return len(pdf)


def check_source(document, source, base):
    """Long PDFs must arrive through a complete pdf_batches run; this checks provenance, not content."""
    if source is None:
        raise ValueError('必须用 --source 指定本次处理的原始附件（PDF 或图片）')
    source = Path(source).resolve()
    if not source.is_file():
        raise ValueError(f'--source 不是文件：{source}')
    digest, suffix = sha256(source), source.suffix.lower()
    provenance = document.get('provenance')
    if suffix in IMAGE_SUFFIXES:
        if provenance is not None:
            raise ValueError('candidates.json 的 provenance 来自 PDF 分批，但 --source 是图片')
        return {'source': str(source), 'source_sha256': digest}
    if suffix != '.pdf':
        raise ValueError(f'--source 只支持 PDF 或图片：{source.name}')
    pages = pdf_page_count(source)
    if provenance is None:
        if pages > MAX_UNBATCHED_PAGES:
            raise ValueError(f'该 PDF 共 {pages} 页，须先用 pdf_batches.py 分批处理并 merge 后再运行 pipeline')
        return {'source': str(source), 'source_sha256': digest, 'source_page_count': pages}
    if not isinstance(provenance, dict) or provenance.get('tool') != 'pdf_batches' or provenance.get('schema_version') != 1:
        raise ValueError('candidates.json 的 provenance 格式无效')
    if provenance.get('source_sha256') != digest:
        raise ValueError('candidates.json 不是由这份 PDF 分批得到的（源文件哈希不一致）')
    if provenance.get('source_page_count') != pages:
        raise ValueError('candidates.json 记录的总页数与 PDF 不一致')
    progress = local_path(base, provenance.get('progress', ''))
    if not progress.is_file() or sha256(progress) != provenance.get('progress_sha256'):
        raise ValueError(f'进度文件缺失或在合并后被修改：{provenance.get("progress")}')
    ledger = load_progress(progress)
    unfinished = [b['batch'] for b in ledger['batches'] if b['status'] != 'done']
    if unfinished:
        raise ValueError(f'进度文件中仍有未完成批次：{unfinished}')
    if ledger.get('source_sha256') != digest or ledger.get('selected_pages') != provenance.get('selected_pages'):
        raise ValueError('进度文件与 candidates.json 的源文件或所选页不一致')
    return {'source': str(source), 'source_sha256': digest, 'source_page_count': pages,
            'progress': rel(base, progress), 'selected_pages': provenance['selected_pages']}


def preflight(candidates, source, fmt):
    """Check the local Python dependencies and source/batch chain without rendering."""
    from importlib.util import find_spec

    candidates = Path(candidates).resolve()
    document = read_json(candidates)
    modules = ['PIL', 'fontTools']
    if Path(source).suffix.lower() == '.pdf' or fmt == 'docx':
        modules.append('pypdfium2')
    if fmt == 'docx':
        modules.extend(('docx', 'lxml', 'latex2mathml'))
    missing = [name for name in modules if find_spec(name) is None]
    if missing:
        return {'status': 'BLOCKED', 'missing_dependencies': missing}
    origin = check_source(document, source, candidates.parent)
    return {'status': 'ready', 'source_pages': origin.get('source_page_count', 1),
            'selected_pages': origin.get('selected_pages'), 'batch_verified': 'progress' in origin}


def inline_figure_files(document, base):
    """Copy per-figure files into the figure source, so later steps see the 0.6.0 structure."""
    task = document.get('figure_task')
    records = {}
    for figure in (task or {}).get('figures', []):
        if not isinstance(figure, dict) or 'figure_file' not in figure:
            continue
        fid = figure.get('figure_id')
        path = local_path(base, figure.pop('figure_file'))
        data = read_json(path)
        if not isinstance(data, dict) or not data or set(data) - FIGURE_FILE_KEYS:
            raise ValueError(f'插图 {fid} 的 figure_file 只能包含 {sorted(FIGURE_FILE_KEYS)}')
        both = sorted(set(data) & set(figure))
        if both:
            raise ValueError(f'插图 {fid} 的字段 {both} 同时出现在 candidates.json 和 figure_file 中')
        figure.update(data)
        records[fid] = {'path': rel(base, path), 'sha256': sha256(path)}
    return document, records


def reconcile_figures(document):
    """Drop figure entries whose image block selection already removed; nothing is redrawn for them."""
    task = document.get('figure_task')
    if not isinstance(task, dict) or not isinstance(task.get('figures'), list):
        return document, []
    present = {b.get('figure_id') for b in document['blocks'] if b.get('type') == 'image'}
    removed = [f.get('figure_id') for f in task['figures'] if f.get('figure_id') not in present]
    task['figures'] = [f for f in task['figures'] if f.get('figure_id') in present]
    return document, removed


def set_aside(run, paths):
    """Move leftovers of a killed command out of the way; nothing a user might need is deleted."""
    paths = [path for path in map(Path, paths) if path.exists()]
    if not paths:
        return []
    root = run.work / 'interrupted'
    number = 1
    while (root / str(number)).exists():
        number += 1
    folder = root / str(number)
    folder.mkdir(parents=True)
    moved = []
    for index, path in enumerate(paths):
        target = folder / (path.name if not (folder / path.name).exists() else f'{index}-{path.name}')
        shutil.move(str(path), str(target))
        moved.append(rel(run.base, target))
    return moved


def orphan_images(run, ledger):
    """Image files that no saved ledger attempt mentions: a command was killed between drawing and saving."""
    known, composed = set(), {}

    def collect(value):
        if isinstance(value, dict):
            for item in value.values():
                collect(item)
        elif isinstance(value, list):
            for item in value:
                collect(item)
        elif isinstance(value, str):
            known.add(value)

    for record in ledger['records']:
        collect(record)
        composed[record['figure_id']] = len(record.get('composite_attempts', []))
    result = []
    for folder in (run.images(), *sorted(run.work.glob('review-previews*'))):
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir()):
            if not path.is_file() or rel(run.base, path) in known:
                continue
            # Placeholder and cleaned tiles belong to a composite attempt; the ledger keeps only their digest.
            tile = re.match(r'(?:figure|fallback-clean)-(.+)-c(\d+)\.', path.name)
            owners = [fid for fid in composed if tile and tile[1].startswith(fid + '-')]
            if owners and int(tile[2]) <= composed[max(owners, key=len)]:
                continue
            if path.name.startswith('fallback-clean-') and not tile:
                continue  # Rewritten from the verified original on every assembly.
            result.append(path)
    return result


def _same_word(left, right):
    """Same Word parts, ignoring package timestamps and document properties."""
    from zipfile import BadZipFile, ZipFile
    try:
        with ZipFile(left) as a, ZipFile(right) as b:
            names = sorted(set(a.namelist()) - {'docProps/core.xml'})
            return names == sorted(set(b.namelist()) - {'docProps/core.xml'}) and all(
                a.read(name) == b.read(name) for name in names)
    except (BadZipFile, OSError, KeyError):
        return False


def publish(staged, output):
    """Put a finished file under its delivery name once. Never replaces a file this task did not write."""
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        data = output.read_bytes()
        if sha256(output) == sha256(staged) or _same_word(output, staged):
            return
        if not staged.read_bytes().startswith(data):
            raise FileExistsError(str(output))
        output.unlink()  # A truncated copy of these very bytes.
    try:
        os.link(staged, output)
    except FileExistsError:
        raise
    except OSError:  # Other volume or no hard links.
        with output.open('xb') as target, staged.open('rb') as source:
            shutil.copyfileobj(source, target)


def _export_word(run, state, source, output, report, pending, extra):
    """Export to the work directory, record its digest, then publish, so a killed export is never redone blindly."""
    from export_docx import export_docx
    options = state['options']
    staged = run.work / f'{report.name[:-len(".json")]}.staged.docx'
    previous = state.get('pending_export') or {}
    digest = previous.get('sha256')
    ready = (digest and all(previous.get(key) == value for key, value in pending.items()) and report.is_file()
             and any(path.is_file() and sha256(path) == digest for path in (staged, output)))
    if ready:
        pending = previous
    else:
        set_aside(run, [staged, report])
        state['pending_export'] = pending
        run.save(state)
        try:
            export_docx(source, staged, word_confirmed=options['word_confirmed'] is True, report_path=report,
                        output_mode=options.get('output_mode', 'original'),
                        chemistry_format=options.get('chemistry_format', 'native'), extra_review=extra)
        except Exception:
            state.pop('pending_export', None)
            raise
        pending['sha256'] = sha256(staged)
        run.save(state)
    if staged.is_file():
        try:
            publish(staged, output)
        except FileExistsError:
            state.pop('pending_export', None)
            for path in (staged, report):
                path.unlink(missing_ok=True)
            raise
    return read_json(report)


def _claim_folder(run, state, output, report, pending):
    """HTML/image folders: what a killed export left in a folder it had claimed as new is moved aside."""
    previous = state.get('pending_export') or {}
    if all(previous.get(key) == value for key, value in pending.items()):
        set_aside(run, [output, report])
    if output.exists() and any(output.iterdir()):
        raise FileExistsError('Output directory must be new or empty')
    state['pending_export'] = pending
    run.save(state)


def selection_review(run, state):
    """Uncertain selection decisions recorded by select_content.py become review items."""
    report = state['files'].get('selection_report')
    if not report:
        return []
    rows = read_json(run.base / report).get('records', [])
    return [{'kind': 'selection', 'location': r['location'], 'detail': '主体筛选不确定，已保留供复核：' + r['reason'],
             'content': r['selection']} for r in rows if r.get('needs_review')]


def export_images_only(source, output, base):
    """Standalone figure delivery (--format images): copy validated PNG/SVG artifacts directly (V1.1 1, 5.3)."""
    from export_page import figure_assets
    output = Path(output).resolve()
    if output.exists() and any(output.iterdir()):
        raise FileExistsError('Output directory must be new or empty')
    loaded = read_json(source)
    entries = []
    copies = []
    for block in loaded.get('blocks', []):
        if block.get('type') == 'image':
            image, svg = figure_assets(base, block)
            fid = (block.get('figure') or {}).get('figure_id') or block.get('figure_id') or f'fig-{len(entries) + 1}'
            row = {'figure_id': fid, 'png': None, 'svg': None,
                   'mode': 'fallback_original' if 'fallback' in block else ('redraw' if 'redraw' in block else 'preserve')}
            if image is not None:
                png_name = f'{fid}.png'
                copies.append((image, output / png_name))
                row['png'] = png_name
            if svg is not None:
                svg_name = f'{fid}.svg'
                copies.append((svg, output / svg_name))
                row['svg'] = svg_name
            if 'redraw' in block and block['redraw'].get('partial_fallbacks'):
                row['partial_fallbacks'] = block['redraw']['partial_fallbacks']
            entries.append(row)
        elif block.get('figure_placeholder'):
            ph = block['figure_placeholder']
            entries.append({'figure_id': ph['figure_id'], 'png': None, 'svg': None,
                            'mode': 'placeholder', 'placeholder_text': block.get('text')})
    output.mkdir(parents=True, exist_ok=True)
    for src, dst in copies:
        shutil.copyfile(src, dst)
    manifest = {'schema_version': 1, 'delivery': 'final', 'open_review_items': 0,
                'review_items': [], 'figures': entries,
                'figure_processing': loaded.get('figure_processing', {})}
    write_new(output / 'manifest.json', manifest)
    return manifest


def _assert_same_source(fid, accepted, svg_path, png_path):
    """Supplementary export must reproduce the accepted geometry exactly (requirements R01.3)."""
    ref_svg = accepted.get('svg_sha256') or accepted.get('internal_svg_sha256')
    if ref_svg and svg_path is not None and Path(svg_path).is_file() and sha256(svg_path) != ref_svg:
        raise ValueError(f'{fid}: 已验收场景重新展开的 SVG 与验收记录不一致（渲染器、组件模板或字体已变化），'
                         '拒绝补导；请重新生成并复核')
    if accepted.get('png_sha256') and png_path is not None and sha256(png_path) != accepted['png_sha256']:
        raise ValueError(f'{fid}: 补导 PNG 与已验收 PNG 不一致，拒绝补导；请重新生成并复核')
    if png_path is not None:
        check_black_white(png_path)


def options_format(state):
    """Delivery format recorded for the run ('docx' when the figures will be shown inside Word)."""
    return (state.get('options') or {}).get('format')


def export_format_command(state_path, to_format, output_dir):
    """Deterministically export SVG/PNG/both from already-reviewed structured scenes without re-understanding."""
    run, state = load_run(state_path)
    to_format = normalize_image_format(to_format)
    output = Path(output_dir).resolve()
    if output.exists() and any(output.iterdir()):
        raise FileExistsError('Output directory must be new or empty')
    if not state['files'].get('reviewed_ledger'):
        raise ValueError('运行尚无已审核的插图台账，无法导出补充格式')
    ledger = read_json(local_path(run.base, state['files']['reviewed_ledger']))
    if ledger.get('status') != 'completed':
        raise ValueError('仅已完成审核的运行可确定性导出补充格式')
    fig_defs = {f['figure_id']: f for f in ledger['document']['figure_task']['figures']}
    font_path = state['options'].get('font')
    fallback = ledger.get('image_fallback', 'placeholder')
    output.mkdir(parents=True, exist_ok=True)
    exported = []
    with tempfile.TemporaryDirectory() as tmp_name:
        tmp = Path(tmp_name)
        for record in ledger['records']:
            fid = record['figure_id']
            if record.get('state') != 'validated':
                continue
            fdef = fig_defs[fid]
            svg_out = (output / f'{fid}.svg') if to_format in {'svg', 'both'} else None
            png_out = (output / f'{fid}.png') if to_format in {'png', 'both'} else None
            row = {'figure_id': fid, 'png': png_out.name if png_out else None,
                   'svg': svg_out.name if svg_out else None}
            if record.get('is_group'):
                sub_defs = {s['subfigure_id']: s for s in fdef['subfigures']}
                tiles = []
                for sr in record['subfigures']:
                    sid = sr['subfigure_id']
                    sdef = sub_defs[sid]
                    if sr['state'] == 'validated':
                        sub_drawing = sdef.get('drawing', {})
                        tile = {'subfigure_id': sid, 'label': sdef.get('label'), 'is_original_fallback': False}
                        if 'scene' in sub_drawing:
                            # Group PNGs are rasterized from the vector composite, so tiles only need SVG.
                            tsvg = tmp / f'{fid}-{sid}.svg'
                            render_figure(sub_drawing['scene'], tsvg,
                                          understanding=sdef.get('understanding'), font_path=font_path, outline_text=True)
                            tile['svg_path'] = tsvg
                        else:
                            if to_format == 'svg':
                                raise ValueError(f'{fid}:{sid} 仅含生成位图，无法确定性导出为纯 SVG')
                            last = sr['attempts'][-1]
                            src_file = local_path(run.base, last.get('png_path') or last['review_preview_path'])
                            tpng = tmp / f'{fid}-{sid}.png'
                            shutil.copyfile(src_file, tpng)
                            tile['png_path'] = tpng
                        tiles.append(tile)
                    else:
                        reason = 'photo' if sr['state'] == 'skipped_photo' else 'failed'
                        if fallback == 'original' and sr.get('source_sha256'):
                            src_path = local_path(run.base, sdef.get('source_path') or fdef['source_path'])
                            tiles.append({'subfigure_id': sid, 'png_path': src_path,
                                          'label': sdef.get('label'), 'is_original_fallback': True})
                        else:
                            ph_label = sdef.get('placeholder_label') or sdef.get('label') or sid
                            ph_text = f'{ph_label}（照片）：未重绘' if reason == 'photo' else f'{ph_label}：无法可靠重绘'
                            tile = {'subfigure_id': sid, 'label': sdef.get('label'), 'is_original_fallback': False}
                            ph_svg = tmp / f'{fid}-{sid}-ph.svg'
                            render_placeholder_svg_tile(ph_text, ph_svg, font_path=font_path)
                            tile['svg_path'] = ph_svg
                            tiles.append(tile)
                has_orig = any(t.get('is_original_fallback') for t in tiles)
                can_svg = all(t.get('svg_path') for t in tiles) and not has_orig
                if to_format == 'svg' and not can_svg:
                    raise ValueError(f'图组 {fid} 含原图回退或非结构化子图，无法导出纯 SVG')
                accepted = (record.get('composite_attempts') or [{}])[-1]
                check_svg = svg_out if (svg_out and can_svg) else None
                internal = None if check_svg else tmp / f'{fid}-group.check.svg'
                comp = compose_group_tiles(tiles, png_out, output_svg=check_svg,
                                           layout=fdef.get('layout'), font_path=font_path, outline_text=True,
                                           internal_svg=internal)
                _assert_same_source(fid, accepted, check_svg or internal, png_out)
                if 'svg_sha256' in comp:
                    row['svg_sha256'] = comp['svg_sha256']
                if 'png_sha256' in comp:
                    row['png_sha256'] = comp['png_sha256']
            else:
                drawing = fdef.get('drawing', {})
                if 'scene' in drawing:
                    check_svg = svg_out or tmp / f'{fid}.check.svg'
                    res = render_figure(drawing['scene'], check_svg, png_out,
                                        understanding=fdef.get('understanding'), font_path=font_path, outline_text=True)
                    _assert_same_source(fid, record['attempts'][-1], check_svg, png_out)
                    if svg_out is None:
                        res.pop('svg_sha256', None)
                    if 'svg_sha256' in res:
                        row['svg_sha256'] = res['svg_sha256']
                    if 'png_sha256' in res:
                        row['png_sha256'] = res['png_sha256']
                else:
                    if to_format == 'svg':
                        raise ValueError(f'{fid} 仅含生成位图，无法确定性导出为纯 SVG')
                    last = record['attempts'][-1]
                    src_file = local_path(run.base, last['png_path'])
                    shutil.copyfile(src_file, png_out)
                    row['png_sha256'] = sha256(png_out)
            exported.append(row)
    manifest = {'schema_version': 1, 'source_run_id': run.id, 'image_format': to_format,
                'output_dir': str(output), 'figures': exported}
    write_new(output / 'manifest.json', manifest)
    return manifest


@stage("export")
def export_result(run, state, source, output=None, report_name='word.review.json'):
    options = state['options']
    output = Path(output or options['output']).resolve()
    mode = options.get('output_mode', 'original')
    extra = selection_review(run, state)
    pending = {'source': rel(run.base, source), 'output': str(output), 'report_name': report_name}
    if options['format'] == 'images':
        report = run.inwork(report_name.replace('word', 'images'))
        _claim_folder(run, state, output, report, pending)
        result = export_images_only(source, output, run.base)
        write_new(report, result)
    elif options['format'] == 'html':
        from export_page import export_result as export_html
        report = run.inwork(report_name.replace('word', 'html'))
        _claim_folder(run, state, output, report, pending)
        result = export_html(source, output, output_mode=mode, extra_review=extra,
                             paste_target=options.get('paste_target', 'axmath'),
                             blank_latex=options.get('blank_latex', 'underline'))
        write_new(report, {key: value if not isinstance(value, Path) else str(value) for key, value in result.items()})
    else:
        report = run.inwork(report_name)
        result = _export_word(run, state, source, output, report, pending, extra)
    state['files']['export_source'] = rel(run.base, source)
    state['files']['export_report'] = rel(run.base, report)
    state.update(status='completed', output=str(output), delivery=result['delivery'],
                 open_review_items=result['open_review_items'], output_mode=mode)
    if result['delivery'] == 'draft':
        state['next_action'] = (f'output 为待复核草稿（{result["open_review_items"]} 处），交付时说明是草稿；'
                                f'逐项回看原图复核 {state["files"]["export_report"]} 的 review_items 后，'
                                '把确认结果写成 resolutions 文件并运行 pipeline.py finalize 生成正式成品')
    else:
        state['next_action'] = '交付 output（正式成品）；如有失败插图，只简短说明对应位置无法可靠重绘'
    state.pop('pending_export', None)
    if options['format'] == 'docx' and options.get('visual_review'):
        state['visual_delivery'] = {'delivery': state['delivery'], 'next_action': state['next_action']}
        state['visual_output_sha256'] = sha256(output)
        if state['files'].get('render_ledger'):
            state['files']['render_history'] = state['files']['render_ledger']
        state['files']['render_ledger'] = rel(run.base, run.inwork(report_name.replace('.review.json', '.render-review.json')))
        state.update(status='render_blocked', delivery='partial', step='visual_review',
                     next_action='Run pipeline.py render --state <state> to resume this pending Word render')
        run.save(state)
        _drop_staged(run)
        return _render_word(run, state)
    run.save(state)
    _drop_staged(run)
    return state


def _drop_staged(run):
    """Only after the state names the published file is the private copy redundant."""
    for path in run.work.glob(f'{run.id}.*.staged.docx'):
        path.unlink(missing_ok=True)


def verify_figure_inputs(run, state):
    current = state['files'].get('reviewed_ledger')
    if current:
        check_filled(read_json(local_path(run.base, current)), [], run.base)


def _visual_status(run, state, record, ledger_path):
    import docx_render_review as render

    review = render.summary(record)
    state['visual_review'] = review
    state['files']['render_ledger'] = rel(run.base, ledger_path)
    state['files'].pop('render_history', None)
    state['step'] = 'visual_review'
    if record['status'] == 'completed' and record['structure']['status'] == 'PASS':
        state.update(status='completed', **state['visual_delivery'])
    elif record['status'] == 'awaiting_visual_review':
        template = ledger_path.with_suffix('.template.json')
        replace_atomic(template, render.review_template(record))
        state['files']['render_template'] = rel(run.base, template)
        state.update(status='awaiting_visual_review', delivery='partial',
                     next_action=(f'逐页查看 pending_page_files 中的原尺寸 Word 页面 PNG，填写 {rel(run.base, template)} 的副本后'
                                  '运行 pipeline.py visual-review --state <state> --reviews <已填文件>'))
    else:
        state.update(status='render_blocked', delivery='blocked',
                     next_action='检查本地 Word 渲染或结构审计状态，再用 pipeline.py render --state <state> 续跑')
    return state


@stage("word_pages")
def _render_word(run, state):
    from docx_render_review import render_review

    verify_figure_inputs(run, state)
    output = state['output']
    if sha256(output) != state['visual_output_sha256']:
        raise ValueError('Word output changed after export; it must be re-exported and audited')
    files = state['files']
    ledger = local_path(run.base, files['render_ledger'])
    history = files.get('render_history')
    previous = ledger if ledger.is_file() else (
        local_path(run.base, history) if history else state['options'].get('reuse_render_from'))
    record = render_review(output, ledger, renderer=state['options'].get('renderer'),
                           dpi=state['options'].get('dpi', 200), previous=previous)
    return _visual_status(run, state, record, ledger)


@exclusive
def render_command(state_path):
    run, state = load_run(state_path)
    if state['status'] not in {'render_blocked', 'awaiting_visual_review'}:
        raise ValueError('A pending Word render is required')
    return guarded(run, state, lambda: _render_word(run, state), resumable=True, command='render')


@exclusive
def visual_review_command(state_path, reviews_path):
    from docx_render_review import submit_reviews

    run, state = load_run(state_path)
    if state['status'] != 'awaiting_visual_review':
        raise ValueError('No pending Word page review')
    ledger = local_path(run.base, state['files']['render_ledger'])

    def action():
        verify_figure_inputs(run, state)
        if sha256(state['output']) != state['visual_output_sha256']:
            raise ValueError('Word output changed after export')
        if Path(reviews_path).resolve() == local_path(run.base, state['files']['render_template']):
            raise ValueError('Submit a filled copy of the visual review template')
        record = submit_reviews(ledger, read_json(reviews_path))
        return _visual_status(run, state, record, ledger)

    return guarded(run, state, action, resumable=True, command='visual-review')


def awaiting(state, run, ledger, attempt, *, ledger_file=None, suffix=''):
    template = run.inwork(f'reviews{attempt}{suffix}.template.json')
    rows = review_template(ledger)['reviews']
    replace_atomic(template, {'reviews': rows})
    state.update(figure_activity(ledger))
    state['failed_figures'] = failed_figures(ledger)
    filled = run.inwork(f'reviews{attempt}{suffix}.json')
    state.update(status='awaiting_review', attempt=attempt,
                 view_files=[row['view_files'] for row in rows])
    lf = ledger_file or run.inwork(f'attempt{attempt}.json')
    state['files'].update(ledger=rel(run.base, lf),
                          review_template=rel(run.base, template), reviews=rel(run.base, filled))
    state['next_action'] = (f'逐图查看 view_files 中的原图、PNG 和 SVG，按实际比较结果填写模板中的 status 和全部 checks，'
                            f'另存为 {rel(run.base, filled)}，然后运行 pipeline.py review')
    return state


def retry_needed(state, run, ledger, attempt, reviewed_ledger):
    state['files']['reviewed_ledger'] = rel(run.base, reviewed_ledger)
    state.update(figure_activity(ledger), failed_figures=failed_figures(ledger))
    state.pop('view_files', None)
    state.update(status='needs_retry', attempt=attempt, needs_retry=ledger['needs_retry'],
                 composite_retries=[record['figure_id'] for record in ledger['records'] if record.get('composite_retry')])

    render_errors = {}
    for r in ledger['records']:
        if r.get('is_group'):
            for sr in r.get('subfigures', []):
                if sr.get('state') == 'needs_retry' and sr.get('reason'):
                    render_errors[f'{r["figure_id"]}:{sr["subfigure_id"]}'] = sr['reason']
        elif r.get('state') == 'needs_retry' and r.get('reason'):
            render_errors[r['figure_id']] = r['reason']
    if render_errors:
        state['render_errors'] = render_errors
    else:
        state.pop('render_errors', None)
    state['next_action'] = (f'为插图 {ledger["needs_retry"]} 写 {{"drawing": ...}}；待重试图组可写 {{"layout": ...}} 或修正指定子图，'
                            '不改 understanding、来源、关联和正文，然后运行 pipeline.py retry --drawing <figure_id>=<文件>'
                            '（每张图一个 --drawing）')
    return state


def finish_figures(run, state, result, ledger, attempt):
    figures_output = run.at('figures-reviewed.json')
    if figures_output.exists():
        if read_json(figures_output) != result:
            raise ValueError(f'Existing reviewed figure output differs: {figures_output}')
    else:
        replace_atomic(figures_output, result)
    state['files']['figures_reviewed'] = rel(run.base, figures_output)
    processing = result.get('figure_processing', {})
    state.update(figure_activity(ledger), failed_figures=failed_figures(ledger))
    for key in ('skipped_photos', 'fallback_figures', 'fallback_errors'):
        if processing.get(key):
            state[key] = processing[key]
    state.pop('view_files', None)
    state.pop('render_errors', None)
    return export_result(run, state, figures_output)


def run_command(candidates, run_id, *, source, scope='main', preserve=(), include_handwriting=False,
                image_mode=None, image_fallback=None, redraw_strategy=None, disallow_handwriting_fallback=False,
                image_format='auto', fmt='html', word_confirmed=False, font=None, output,
                output_mode='original', chemistry_format='native',
                paste_target='axmath', blank_latex='underline', reuse_from=None,
                visual_review=False, renderer=None, dpi=200, reuse_render_from=None,
                clean_fallback=False, trace_figures=False, inventory_path=None):
    from figure_drawing import normalize_image_format
    candidates = Path(candidates).resolve()
    if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):
        raise ValueError('run-id 只能包含字母、数字、下划线和连字符，长度 1–32')
    if fmt not in FORMATS:
        raise ValueError('format 只能为 html、docx 或 images')
    if image_format != 'auto':
        image_format = normalize_image_format(image_format)
    if fmt == 'docx' and word_confirmed is not True:
        raise ValueError('生成 Word 前必须已得到用户确认，并传入 --word-confirmed')
    if fmt == 'docx' and Path(output).suffix.lower() != '.docx':
        raise ValueError('docx 模式的 --output 必须以 .docx 结尾')
    if image_mode not in (None, *MODES):
        raise ValueError('未知的 image-mode')
    if output_mode not in OUTPUT_MODES or chemistry_format not in CHEMISTRY_FORMATS:
        raise ValueError('output-mode 只能为 original/student，chemistry-format 只能为 native/source')
    if paste_target not in PASTE_TARGETS or blank_latex not in BLANK_LATEX:
        raise ValueError('paste-target 只能为 axmath/markdown，blank-latex 只能为 underline/escaped')
    if image_fallback is not None:
        fallback_choice(image_mode, image_fallback)
    if scope not in SCOPES or not set(preserve) <= CATEGORIES:
        raise ValueError('未知的 scope 或 preserve 类别')
    run = Run(candidates.parent, run_id)
    used = [p for p in (run.work, run.at('reviewed.json'), run.images()) if p.exists()]
    if used:
        raise FileExistsError(f'run-id {run_id} 已在该目录使用过：{used[0]}，请换一个 run-id')
    document = read_json(candidates)
    if 'figure_task' in document and image_mode is None:
        raise ValueError('候选含插图任务，必须传 --image-mode，且取值来自用户的实际选择')
    origin = check_source(document, source, run.base)
    state = {'schema_version': 1, 'run_id': run_id, 'base': str(run.base),
             'options': {'scope': scope, 'preserve': sorted(set(preserve)),
                         'include_handwriting': include_handwriting, 'image_mode': image_mode,
                         'image_format': image_format,
                         'image_fallback': image_fallback,
                         'clean_fallback': bool(clean_fallback),
                         'redraw_strategy': strategy_for(image_mode, redraw_strategy),
                         'disallow_handwriting_fallback': bool(disallow_handwriting_fallback),
                         'format': fmt, 'word_confirmed': word_confirmed is True, 'font': font,
                         'output': str(Path(output).resolve()), 'output_mode': output_mode,
                         'reuse_from': str(Path(reuse_from).resolve()) if reuse_from else None,
                         'visual_review': visual_review, 'renderer': renderer, 'dpi': dpi,
                         'reuse_render_from': str(Path(reuse_render_from).resolve()) if reuse_render_from else None,
                         'chemistry_format': chemistry_format,
                         'paste_target': paste_target, 'blank_latex': blank_latex},
             'inputs': {'candidates': rel(run.base, candidates), 'candidates_sha256': sha256(candidates), **origin},
             'status': 'running', 'step': 'select', 'attempt': 0, 'files': {}}
    if inventory_path is not None:
        state['options']['exam_inventory'] = exam_trace.inventory(
            read_json(inventory_path), origin['source_sha256'], origin.get('source_page_count'))
    if trace_figures or inventory_path is not None:
        state["options"]["trace_figures"] = True
    run.work.mkdir(parents=True)
    with task_lock(run.lock_path):
        run.save(state)
        return guarded(run, state, lambda: _run(run, state, candidates), command='run')


def _run(run, state, candidates):
    options = state['options']
    reviewed = run.at('reviewed.json')
    report = run.inwork('selection.review.json')
    select_file(candidates, reviewed, report, scope=options['scope'], preserve=options['preserve'],
                include_handwriting=options['include_handwriting'])
    state['files'].update(reviewed=rel(run.base, reviewed), selection_report=rel(run.base, report))
    state['selection_needs_review'] = read_json(report)['needs_review']
    document = read_json(reviewed)
    if 'figure_task' not in document:
        state['step'] = 'export'
        return export_result(run, state, reviewed)
    document, removed = reconcile_figures(document)
    state['figures_removed_by_selection'] = removed
    document, figure_files = inline_figure_files(document, run.base)
    if figure_files:
        state['files']['figure_files'] = figure_files
    source = run.at('figure-source.json')
    write_new(source, document)
    state['files']['figure_source'] = rel(run.base, source)
    state['step'] = 'figures'
    strategy = strategy_for(options['image_mode'], previous=options)
    decision = plan(document, mode=options['image_mode'], redraw_strategy=strategy,
                    image_format=options.get('image_format', 'svg'))
    if decision['status'] == 'awaiting_confirmation':
        raise ValueError(decision['prompt'])
    exam_trace.planned(document, decision)
    options['auto_format'] = options['image_format'] == 'auto'
    options['image_format'] = decision['image_format']
    text_output = run.at('text-reviewed.json')
    write_new(text_output, text_document(document))
    state['files']['text_reviewed'] = rel(run.base, text_output)
    state['uncertain_figures'] = decision.get('uncertain_figures', [])
    if decision.get('undecided_photos'):
        state['undecided_photos'] = decision['undecided_photos']
    ledger = generate(document, run.base, run.images(), mode=options['image_mode'], font_path=options['font'],
                      redraw_strategy=strategy,
                      image_fallback=options.get('image_fallback'),
                      clean_fallback=options.get('clean_fallback', False),
                      disallow_handwriting_fallback=options.get('disallow_handwriting_fallback', False),
                      reuse_from=options.get('reuse_from'),
                      image_format='auto' if options.get('auto_format') else options.get('image_format', 'svg'),
                      preview_dir=run.preview_dir(),
                      enforce_key_facts=True,
                      print_target='word' if options_format(state) == 'docx' else 'standalone')
    replace_atomic(run.inwork('attempt1.json'), ledger)
    if any(r['state'] in {'awaiting_validation', 'awaiting_composite_validation'} for r in ledger['records']):
        return awaiting(state, run, ledger, 1)
    result, ledger = complete(ledger, [], run.base, font_path=options['font'])
    reviewed_ledger = run.inwork('reviewed1.json')
    replace_atomic(reviewed_ledger, ledger)
    state['files']['reviewed_ledger'] = rel(run.base, reviewed_ledger)
    if ledger['status'] == 'needs_retry':
        return retry_needed(state, run, ledger, 1, reviewed_ledger)
    state['attempt'] = 1
    state['step'] = 'export'
    return finish_figures(run, state, result, ledger, 1)


@exclusive
def review_command(state_path, reviews_path):
    run, state = load_run(state_path)
    if state['status'] != 'awaiting_review':
        raise ValueError(f'当前状态为 {state["status"]}，不能执行 review')
    return guarded(run, state, lambda: _review(run, state, Path(reviews_path).resolve()), resumable=True, command='review')


def _review(run, state, reviews_path):
    attempt = state['attempt']
    template = run.base / state['files']['review_template']
    if reviews_path is not None and reviews_path == template.resolve():
        raise ValueError('不得直接提交模板文件；请填写后另存为新文件')
    reviews = read_json(reviews_path) if reviews_path is not None else []
    lf = local_path(run.base, state['files']['ledger'])
    ledger = read_json(lf)
    set_aside(run, orphan_images(run, ledger))
    try:
        result, ledger = complete(ledger, reviews, run.base, font_path=state['options'].get('font'))
    except ReviewSubmissionError as exc:
        if exc.ledger is not None:
            replace_atomic(lf, exc.ledger)
            awaiting(state, run, exc.ledger, attempt, ledger_file=lf)
        raise
    replace_atomic(lf, ledger)
    if ledger['status'] == 'awaiting_validation':
        awaiting(state, run, ledger, attempt, ledger_file=lf,
                 suffix='.group' if any(row.get('scope') == 'group' for row in review_template(ledger)['reviews']) else '')
        state['missing_reviews'] = ledger['pending_reviews']
        return state
    state.pop('missing_reviews', None)
    reviewed_ledger = run.inwork(f'reviewed{attempt}.json')
    replace_atomic(reviewed_ledger, ledger)
    if ledger['status'] == 'needs_retry':
        return retry_needed(state, run, ledger, attempt, reviewed_ledger)
    state['files']['reviewed_ledger'] = rel(run.base, reviewed_ledger)
    state['step'] = 'export'
    state.pop('needs_retry', None)
    return finish_figures(run, state, result, ledger, attempt)


@exclusive
def continue_command(state_path):
    """Finish a killed or pending transition from durable records. Safe to repeat; never calls the host."""
    run, state = load_run(state_path)
    status = state['status']
    pending = state.get('pending_export')
    if pending:
        return guarded(run, state, lambda: export_result(
            run, state, local_path(run.base, pending['source']), output=pending['output'],
            report_name=pending['report_name']), resumable=True, command='continue')
    if status == 'completed':
        return state
    if status == 'running':
        return _restart(run, state)
    if status == 'render_blocked':
        return render_command(state_path)
    if status == 'awaiting_visual_review':
        ledger = local_path(run.base, state['files']['render_ledger'])
        record = read_json(ledger) if ledger.is_file() else {}
        if (not record.get('pages') or record.get('input_sha256') != state['visual_output_sha256']
                or sha256(state['output']) != state['visual_output_sha256']
                or not all(Path(page['path']).is_file() for page in record['pages'] if page.get('path'))):
            return render_command(state_path)

        def refresh():
            verify_figure_inputs(run, state)
            return _visual_status(run, state, record, ledger)
        return guarded(run, state, refresh, resumable=True, command='continue')
    if status == 'needs_retry':
        source = unsaved_retry(run, state)
        if source is None:
            raise ValueError('没有中断的重试；请按 needs_retry 提交修正后的绘图')
        return guarded(run, state, lambda: _retry(run, state, source), resumable=True, command='continue')
    if status != 'awaiting_review':
        raise ValueError(f'当前状态为 {status}，没有可继续的步骤')
    ledger = read_json(local_path(run.base, state['files']['ledger']))
    if review_template(ledger)['reviews']:
        raise ValueError('Host figure reviews are still pending')
    return guarded(run, state, lambda: _review(run, state, None), resumable=True, command='continue')


def unsaved_retry(run, state):
    """A correction that was accepted, but whose attempt never reached the state file."""
    source = run.at(f'figure-source.a{state["attempt"] + 1}.json')
    return source if state['status'] == 'needs_retry' and source.is_file() else None


def _restart(run, state):
    """Redo the deterministic local pass of a run killed before its first ledger was usable."""
    if state.get('parent_run_id') and 'repair_request' not in state['files']:
        raise ValueError('该返修由旧版本启动且未保存补丁，无法自动继续；请用新的 run-id 重新提交 repair')
    kept = {run.state_path.name, run.lock_path.name, 'interrupted', 'metrics.json', 'figure-events.json',
            run.inwork('repair-request.json').name}
    if not state.get('parent_run_id'):
        set_aside(run, [run.at(name) for name in ('reviewed.json', 'text-reviewed.json')])
    set_aside(run, [run.at('figure-source.json'), run.at('figures-reviewed.json'), run.images(),
                    *(path for path in sorted(run.work.iterdir()) if path.name not in kept)])
    if state.get('parent_run_id'):
        return guarded(run, state, lambda: _repair(run, state), command='repair')
    candidates = local_path(run.base, state['inputs']['candidates'])
    return guarded(run, state, lambda: _run(run, state, candidates), command='run')


@exclusive
def retry_command(state_path, source=None, drawings=None):
    run, state = load_run(state_path)
    if state['status'] != 'needs_retry':
        raise ValueError(f'当前状态为 {state["status"]}，不能执行 retry')
    if (source is None) == (not drawings):
        raise ValueError('retry 需要 --source 或 --drawing 二选一')
    if source is not None:
        return guarded(run, state, lambda: _retry(run, state, Path(source).resolve()), resumable=True, command='retry')

    def retry_patched():
        leftover = unsaved_retry(run, state)
        if leftover:
            set_aside(run, [leftover])
        target = patch_drawings(run, state, drawings)
        try:
            return _retry(run, state, target)
        except Exception:
            target.unlink(missing_ok=True)
            raise

    return guarded(run, state, retry_patched, resumable=True, command='retry')


def parse_drawings(values):
    drawings = {}
    for value in values:
        fid, sep, path = value.partition('=')
        if not sep or not fid or not path:
            raise ValueError(f'--drawing 格式应为 <figure_id[:subfigure_id]>=<文件>：{value}')
        if fid in drawings:
            raise ValueError(f'插图 {fid} 重复提供 --drawing')
        drawings[fid] = path
    return drawings


def read_patch(path, base, target=None, previous=None):
    path = Path(path).resolve()
    if not path.is_relative_to(base):
        raise ValueError(f'--drawing 必须位于工作目录内：{path}')
    patch = read_json(path)
    if isinstance(patch, dict) and set(patch) in ({'overlay'}, {'label_moves'}):
        key = next(iter(patch))
        if not isinstance(patch[key], dict) or previous is None:
            raise ValueError('Expected an overlay patch and a previous ledger')
        ledger = read_json(previous) if isinstance(previous, Path) else previous
        return {'drawing': overlay_patch(ledger, target, patch[key], base, moves=key == 'label_moves')}
    if (not isinstance(patch, dict) or not patch or set(patch) - {'layout', 'drawing'}
            or any(not isinstance(value, dict) for value in patch.values())):
        raise ValueError(f'{path} 只能包含 drawing、overlay、label_moves 或 layout 对象')
    return patch


def patch_drawings(run, state, drawings):
    """Replace only the drawing of figures/subfigures that need a retry; generate() still rejects other changes."""
    wanted = set(state.get('needs_retry', []))
    composite_groups = set(state.get('composite_retries', []))
    selected_groups = {key.partition(':')[0] for key in drawings if ':' in key
                       and key.partition(':')[0] in composite_groups}
    extra = sorted(key for key in drawings if key not in wanted and
                   not (':' in key and key.partition(':')[0] in selected_groups))
    missing = sorted(wanted - set(drawings) - selected_groups)
    if extra:
        raise ValueError(f'插图 {extra} 不在 needs_retry 中，不能替换')
    if missing:
        raise ValueError(f'needs_retry 中的插图 {missing} 未提供 --drawing')
    document = read_json(run.base / state['files']['figure_source'])
    figs = {f['figure_id']: f for f in document['figure_task']['figures']}
    for target_key, path in drawings.items():
        patch = read_patch(path, run.base, target_key, run.base / state['files']['reviewed_ledger'])
        fid, sep, sid = target_key.partition(':')
        figure = figs[fid]
        if sep:
            if set(patch) != {'drawing'}:
                raise ValueError(f'{target_key}: only a group can change layout')
            sub = next((item for item in figure['subfigures'] if item['subfigure_id'] == sid), None)
            if sub is None:
                raise ValueError(f'{target_key}: unknown subfigure')
            sub['drawing'] = patch['drawing']
        elif figure.get('subfigures'):
            if set(patch) != {'layout'}:
                raise ValueError(f'{target_key}: patch the group layout or target individual subfigure drawings')
            figure['layout'] = patch['layout']
        elif set(patch) == {'drawing'}:
            figure['drawing'] = patch['drawing']
        else:
            raise ValueError(f'{target_key}: only a group can change layout')
    target = run.at(f'figure-source.a{state["attempt"] + 1}.json')
    write_new(target, document)
    return target.resolve()


def resume(directory):
    """Read-only overview of runs, PDF batches and variant ledgers below a work directory."""
    directory = Path(directory).resolve()
    if not directory.is_dir():
        raise ValueError(f'不是目录：{directory}')
    runs, batches, variant_runs = [], [], []
    for path in sorted({*directory.glob('*-work/*.state.json'), *directory.glob('*/*-work/*.state.json')}):
        try:
            _, state = load_run(path)
            row = {'run_id': state['run_id'], 'status': state['status'], 'next_action': state.get('next_action'),
                   'state': str(path)}
            active = lock_active(lock_file(path))
            if active:
                row.update(active=True, next_action='另一个进程正在处理该任务，等待它结束')
            elif state['status'] == 'running' or state.get('pending_export') or unsaved_retry(
                    Run(state['base'], state['run_id']), state):
                row.update(interrupted=True, next_action='上次命令中途退出；运行 pipeline.py continue --state <state> '
                                                         '从已保存的步骤继续，不会重新请求宿主')
            if state['status'] == 'awaiting_review' and state['files'].get('ledger') and not (
                    active or row.get('interrupted')):
                ledger = read_json(local_path(state['base'], state['files']['ledger']))
                rows = review_template(ledger)['reviews']
                row['view_files'] = [item['view_files'] for item in rows]
                row.update(figure_activity(ledger))
                if not rows:
                    row['next_action'] = 'Last figure receipts are saved; run pipeline.py continue --state <state>'
            for key in ('needs_retry', 'missing_reviews', 'render_errors', 'error', 'failed_figures'):
                if key in state:
                    row[key] = state[key]
            if state.get('visual_review'):
                row['visual_review'] = state['visual_review']
            if state['status'] in {'completed', 'awaiting_visual_review', 'render_blocked'}:
                try:
                    verify_figure_inputs(Run(state['base'], state['run_id']), state)
                    if state.get('visual_output_sha256') and sha256(state['output']) != state['visual_output_sha256']:
                        raise ValueError('Word output changed after visual review')
                except ReviewSubmissionError as exc:
                    row.update(status='evidence_changed', error=exc.payload(),
                               next_action='Restore the bound assets or start a new run with --reuse-from to isolate affected figures')
                except (ValueError, OSError) as exc:
                    row.update(status='evidence_changed', error=str(exc))
            runs.append(row)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            runs.append({'state': str(path), 'error': f'无法读取：{exc}'})
    for path in sorted({*directory.glob('progress.json'), *directory.glob('*/progress.json')}):
        try:
            info = batch_status(path)
            batches.append({'progress': str(path), 'done_pages': info['done_pages'], 'total_pages': info['total_pages'],
                            'complete': info['complete'], 'next_batch': info['next_batch'],
                            'handoff_summary': info.get('handoff_summary')})
        except (OSError, ValueError, KeyError, TypeError) as exc:
            batches.append({'progress': str(path), 'error': f'无法读取：{exc}'})
    gen_files = sorted({*directory.glob('*-gen/*.gen.json'), *directory.glob('*/*-gen/*.gen.json')})
    if gen_files:
        import variants as variants_mod
        for path in gen_files:
            try:
                info = variants_mod.status(path)
                variant_runs.append({'ledger': str(path), 'status': info['status'],
                                     'questions': info['questions'], 'next_action': info['next_action']})
            except (OSError, ValueError, KeyError, TypeError) as exc:
                variant_runs.append({'ledger': str(path), 'error': f'无法读取：{exc}'})
    runs.sort(key=lambda row: row.get('status') == 'completed')
    result = {'runs': runs, 'batches': batches, 'variants': variant_runs}
    request_files = sorted({*directory.glob('figure-requests.json'), *directory.glob('*/figure-requests.json')})
    if request_files:
        import host_requests
        result['host_requests'] = []
        for path in request_files:
            try:
                result['host_requests'].append({'ledger': str(path), **host_requests.overview(path.parent)})
            except (OSError, ValueError, KeyError, TypeError) as exc:
                result['host_requests'].append({'ledger': str(path), 'error': f'无法读取：{exc}'})
    return result


def _retry(run, state, source):
    if source.parent != run.base:
        raise ValueError('修正后的源文件必须与 candidates.json 位于同一目录，以保持图片相对路径')
    previous = read_json(run.base / state['files']['reviewed_ledger'])
    document = read_json(source)
    attempt = state['attempt'] + 1
    set_aside(run, orphan_images(run, previous))
    check_retry_inputs(previous, document, run.base)
    # generate() enforces: same task, mode and text; unchanged understanding/association; retry limit.
    ledger = generate(document, run.base, run.images(), mode=state['options']['image_mode'],
                      previous=previous, font_path=state['options']['font'],
                      redraw_strategy=state['options'].get('redraw_strategy'),
                      image_fallback=state['options'].get('image_fallback'),
                      clean_fallback=state['options'].get('clean_fallback', False),
                      disallow_handwriting_fallback=state['options'].get('disallow_handwriting_fallback', False),
                      image_format=state['options'].get('image_format', 'svg'),
                      preview_dir=run.preview_dir(state.get('task_version', 1)),
                      enforce_key_facts=True,
                      print_target='word' if options_format(state) == 'docx' else 'standalone')
    created = []
    try:
        attempt_file = run.inwork(f'attempt{attempt}.json')
        replace_atomic(attempt_file, ledger)
        created.append(attempt_file)
        state['files']['figure_source'] = rel(run.base, source)
        state.pop('needs_retry', None)
        state.pop('render_errors', None)
        if any(r['state'] in {'awaiting_validation', 'awaiting_composite_validation'} for r in ledger['records']):
            return awaiting(state, run, ledger, attempt)
        result, ledger = complete(ledger, [], run.base, font_path=state['options'].get('font'))
        reviewed_file = run.inwork(f'reviewed{attempt}.json')
        replace_atomic(reviewed_file, ledger)
        state['files']['reviewed_ledger'] = rel(run.base, reviewed_file)
        created.append(reviewed_file)
        if ledger['status'] == 'needs_retry':
            return retry_needed(state, run, ledger, attempt, reviewed_file)
        state['attempt'] = attempt
        return finish_figures(run, state, result, ledger, attempt)
    except Exception:
        for path in created:
            path.unlink(missing_ok=True)
        raise


def repair_command(state_path, new_run_id, *, targets, drawings=None, fact_correction_path=None, output,
                   visual_review=None):
    """Start a new task-version run repairing only specified figure/subfigure targets (V1.1 Section 5.2)."""
    prev_run, prev_state = load_run(state_path)
    if prev_state['status'] != 'completed':
        raise ValueError('只有已完成的运行可以发起局部返修')
    if not prev_state['files'].get('reviewed_ledger'):
        raise ValueError('前次运行不含插图复核台账，无法发起局部返修')
    if not isinstance(new_run_id, str) or not RUN_ID.fullmatch(new_run_id):
        raise ValueError('run-id 只能包含字母、数字、下划线和连字符，长度 1–32')
    new_run = Run(prev_run.base, new_run_id)
    used = [p for p in (new_run.work, new_run.at('figure-source.json'), new_run.images()) if p.exists()]
    if used:
        raise FileExistsError(f'run-id {new_run_id} 已在该目录使用过：{used[0]}，请换一个 run-id')
    prev_ledger = read_json(prev_run.base / prev_state['files']['reviewed_ledger'])
    loaded_drawings, loaded_layouts = {}, {}
    for target_key, path in (drawings or {}).items():
        patch = read_patch(path, new_run.base, target_key, prev_ledger)
        if 'drawing' in patch:
            loaded_drawings[target_key] = patch['drawing']
        if 'layout' in patch:
            loaded_layouts[target_key] = patch['layout']
    fact_correction = read_json(Path(fact_correction_path).resolve()) if fact_correction_path else None
    new_options = {**prev_state['options'], 'output': str(Path(output).resolve())}
    if visual_review is not None:
        new_options['visual_review'] = visual_review
    if prev_state['files'].get('render_ledger'):
        new_options['reuse_render_from'] = str(local_path(prev_run.base, prev_state['files']['render_ledger']))
    state = {
        'schema_version': 1, 'run_id': new_run_id, 'base': str(new_run.base),
        'parent_run_id': prev_state['run_id'],
        'repaired_targets': list(targets),
        'options': new_options,
        'inputs': prev_state['inputs'],
        'status': 'running', 'step': 'figures', 'attempt': 0, 'files': {},
    }
    if prev_state['files'].get('selection_report'):
        state['files']['selection_report'] = prev_state['files']['selection_report']
    new_run.work.mkdir(parents=True)
    with task_lock(new_run.lock_path):
        request = new_run.inwork('repair-request.json')
        write_new(request, {'schema_version': 1, 'parent_ledger': prev_state['files']['reviewed_ledger'],
                            'parent_sha256': sha256(prev_run.base / prev_state['files']['reviewed_ledger']),
                            'targets': list(targets), 'drawings': loaded_drawings, 'layouts': loaded_layouts,
                            'fact_correction': fact_correction})
        state['files']['repair_request'] = rel(new_run.base, request)
        new_run.save(state)
        return guarded(new_run, state, lambda: _repair(new_run, state), command='repair')


def _repair(run, state):
    """Draw the saved repair request, so a killed repair can be continued without the caller's patch files."""
    request = read_json(local_path(run.base, state['files']['repair_request']))
    parent = local_path(run.base, request['parent_ledger'])
    if sha256(parent) != request['parent_sha256']:
        raise ValueError('返修依据的原台账已变化，请重新发起 repair')
    font = state['options'].get('font')
    ledger = prepare_repair(
        read_json(parent), run.base, run.images(),
        targets=request['targets'], updated_drawings=request['drawings'], updated_layouts=request['layouts'],
        fact_correction=request['fact_correction'], font_path=font, preview_dir=run.preview_dir(),
    )
    source = run.at('figure-source.json')
    write_new(source, ledger['document'])
    state['files']['figure_source'] = rel(run.base, source)
    state['task_version'] = ledger['task_version']
    replace_atomic(run.inwork('attempt1.json'), ledger)
    if any(r['state'] in {'awaiting_validation', 'awaiting_composite_validation'} for r in ledger['records']):
        return awaiting(state, run, ledger, 1)
    result, done_ledger = complete(ledger, [], run.base, font_path=font)
    reviewed_ledger = run.inwork('reviewed1.json')
    replace_atomic(reviewed_ledger, done_ledger)
    state['files']['reviewed_ledger'] = rel(run.base, reviewed_ledger)
    if done_ledger['status'] == 'needs_retry':
        return retry_needed(state, run, done_ledger, 1, reviewed_ledger)
    state['attempt'] = 1
    state['step'] = 'export'
    return finish_figures(run, state, result, done_ledger, 1)


@exclusive
def finalize_command(state_path, resolutions_path, output, *, visual_review=None):
    """Re-export with host/user review resolutions; every key must match a current review item."""
    run, state = load_run(state_path)
    if state['status'] != 'completed' or state.get('delivery') != 'draft':
        raise ValueError('只有已完成且交付状态为 draft 的运行可以 finalize')
    if visual_review is not None:
        state['options']['visual_review'] = visual_review
    return guarded(run, state, lambda: _finalize(run, state, Path(resolutions_path).resolve(), output), resumable=True, command='finalize')


def _finalize(run, state, resolutions_path, output):
    data = read_json(resolutions_path)
    rows = data.get('resolutions') if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows:
        raise ValueError('resolutions 文件必须包含非空的 resolutions 列表')
    report = read_json(run.base / state['files']['export_report'])
    current = {item['key'] for item in report['review_items']}
    for row in rows:
        if not isinstance(row, dict) or row.get('resolution') not in {'confirmed', 'accepted'}:
            raise ValueError('每条 resolution 只能为 confirmed 或 accepted')
        if row.get('by') not in {'host', 'user'} or not isinstance(row.get('note', ''), str):
            raise ValueError('每条 resolution 须写明 by（host 或 user）和 note')
        if row.get('key') not in current:
            raise ValueError(f'复核结论 {row.get("key")} 与当前待复核项不一致（内容已变化或确认已过期），不能沿用')
    source = run.base / state['files']['export_source']
    document = read_json(source)
    merged = {r['key']: r for r in document.get('review_resolutions', []) or []
              if isinstance(r, dict) and 'key' in r}
    for row in rows:
        merged[row['key']] = row
    document['review_resolutions'] = list(merged.values())
    attempt = sum(1 for p in run.work.iterdir() if re.fullmatch(re.escape(run.id) + r'\.final\d+\.json', p.name)) + 1
    final_source = run.at(f'final{attempt}-source.json')
    record = run.inwork(f'final{attempt}.json')
    set_aside(run, [final_source])  # Without its record this belongs to a killed finalize.
    created = []
    try:
        write_new(final_source, document)
        created.append(final_source)
        write_new(record, {'resolutions': str(resolutions_path), 'resolutions_sha256': sha256(resolutions_path)})
        created.append(record)
        state['files']['finalize'] = rel(run.base, record)
        state = export_result(run, state, final_source, output=output, report_name=f'final{attempt}.word.review.json')
    except Exception:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    return state


def record_metrics(run, state, command, started, stages):
    path = run.work / 'metrics.json'
    data = read_json(path) if path.is_file() else {
        'schema_version': 1,
        'counting': {'commands': 'local pipeline invocations including rejected submissions',
                     'render_attempts': 'unique figure, subfigure or group attempts including render errors',
                     'figure_view_files': 'unique original/PNG view paths emitted; SVG counted separately',
                     'word_pages': 'pages decoded locally; pending counts full pages for host viewing',
                     'model_metrics': 'UNAVAILABLE: provide a separate host usage log'},
        'commands': {}, 'render_attempts': [], 'figure_view_files': [], 'figure_svgs': [], 'word_renders': []}
    for name, sample in stages.items():
        total = data.setdefault('stages', {}).setdefault(name, {'calls': 0, 'seconds': 0})
        total['calls'] += sample['calls']
        total['seconds'] = round(total['seconds'] + sample['seconds'], 6)
    entry = data['commands'].setdefault(command, {'calls': 0, 'seconds': 0})
    entry['calls'] += 1
    entry['seconds'] = round(entry['seconds'] + monotonic() - started, 4)
    files = state['files']
    latest = (files.get('ledger') if state['status'] == 'awaiting_review'
              else files.get('reviewed_ledger', files.get('ledger')))
    current = None
    if latest:
        current = read_json(local_path(run.base, latest))
        hits = set(data.get('preview_hits', []))
        attempts = set(data['render_attempts'])
        for figure in current['records']:
            fid = figure['figure_id']
            for label, rows in [(fid, figure.get('attempts', []) + figure.get('composite_attempts', [])),
                                *((f'{fid}:{row["subfigure_id"]}', row['attempts'])
                                  for row in figure.get('subfigures', []))]:
                hits.update(f"{label}:{r['attempt']}" for r in rows if r.get('preview_reused'))
                if rows and not rows[-1].get('reused'):
                    attempts.update(f"{label}:{row['attempt']}" for row in rows if not row.get('reused'))
        data['render_attempts'] = sorted(attempts)
        data['preview_hits'] = sorted(hits)
    for key, names in (('figure_view_files', ('source', 'png', 'review_preview')), ('figure_svgs', ('svg',))):
        data[key] = sorted(set(data[key]) | {row[name] for row in state.get('view_files', [])
                                            for name in names if row.get(name)})
    if files.get('render_ledger') and 'visual_review' in state:
        render_path = local_path(run.base, files['render_ledger'])
        signature = sha256(render_path)
        if command != 'visual-review' and all(row['record_sha256'] != signature for row in data['word_renders']):
            visual = state['visual_review']
            data['word_renders'].append({'record_sha256': signature, 'rendered_pages': read_json(render_path).get('rasterized_pages', visual['page_count']),
                                         'reused_pages': len(visual['reused_pages']),
                                         'pending_pages': len(visual['pending_page_files'])})
    data['reused_figures'] = state.get('reused_figures', [])
    data['redrawn_figures'] = state.get('redrawn_figures', [])
    replace_atomic(path, data)
    exam_trace.record(run, state, command, current, monotonic() - started)


@exam_trace.observe
def guarded(run, state, action, *, resumable=False, command):
    """Record failures in the state file. review/retry failures keep the resumable status."""
    started = monotonic()
    snapshot = json.loads(json.dumps(state))
    try:
        with measuring() as stages:
            state = action()
    except Exception as exc:
        failed = snapshot if resumable else state
        if isinstance(exc, ReviewSubmissionError) and exc.ledger is not None and resumable:
            failed = state
            if command in {'render', 'visual-review'}:
                ledger_path = local_path(run.base, failed['files']['reviewed_ledger'])
                replace_atomic(ledger_path, exc.ledger)
                failed.update(status='evidence_changed', delivery='blocked',
                              next_action='Restore affected assets or run again with --reuse-from')
        failed['error'] = {'step': failed.get('step'), 'message': str(exc)}
        if isinstance(exc, ReviewSubmissionError):
            failed['error'].update(exc.payload())
        if not resumable:
            failed.update(status='error', next_action='按 error 信息修复输入后，用新的 run-id 重新运行 pipeline.py run')
        run.save(failed)
        record_metrics(run, failed, command, started, stages)
        raise
    state.pop('error', None)
    run.save(state)
    record_metrics(run, state, command, started, stages)
    return state


def summary(state):
    keys = ('status', 'delivery', 'open_review_items', 'output_mode', 'run_id', 'parent_run_id', 'task_version',
            'repaired_targets', 'visual_review', 'composite_retries', 'next_action', 'output', 'view_files', 'needs_retry', 'render_errors', 'missing_reviews',
            'reused_figures', 'redrawn_figures', 'failed_figures', 'skipped_photos', 'fallback_figures', 'fallback_errors',
            'figures_removed_by_selection', 'uncertain_figures', 'undecided_photos', 'selection_needs_review', 'error')
    result = {k: state[k] for k in keys if k in state}
    result['state'] = str(Path(state['base']) / f'{state["run_id"]}-work' / f'{state["run_id"]}.state.json')
    return result


def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('preflight')
    p.add_argument('candidates')
    p.add_argument('--source', required=True)
    p.add_argument('--format', choices=FORMATS, required=True)
    p = sub.add_parser('run')
    p.add_argument('candidates')
    p.add_argument('--source', required=True, help='Original attachment (PDF or image) the candidates came from')
    p.add_argument('--run-id', required=True)
    p.add_argument('--inventory', help='Independent, source-bound exam inventory (implies --trace-figures)')
    p.add_argument('--trace-figures', action='store_true', help='Record local figure events for exam_report.py')
    p.add_argument('--scope', choices=sorted(SCOPES), default='main')
    p.add_argument('--preserve', action='append', choices=sorted(CATEGORIES), default=[])
    p.add_argument('--include-handwriting', action='store_true')
    p.add_argument('--redraw-strategy', choices=STRATEGIES)
    p.add_argument('--image-mode', choices=MODES)
    p.add_argument('--image-format', choices=('auto', *IMAGE_FORMATS), default='auto',
                   help='Deliverable redraw format: auto (default), svg, png, or both')
    p.add_argument('--image-fallback', choices=FALLBACKS,
                   help='redraw only: keep the original crop for failed figures and photos (original)')
    p.add_argument('--clean-fallback', action='store_true',
                   help='Clean gray paper background and bleed-through on original fallback crops')
    p.add_argument('--disallow-handwriting-fallback', action='store_true',
                   help='Fallback to placeholder instead of original crop when source region contains handwriting')
    p.add_argument('--reuse-from', help='Previous state or figure ledger')
    p.add_argument('--format', choices=FORMATS, required=True)
    p.add_argument('--renderer', choices=('word', 'libreoffice'))
    p.add_argument('--dpi', type=int, default=200)
    p.add_argument('--reuse-render-from', help='Previous page visual review ledger')
    p.add_argument('--word-confirmed', action='store_true', help='Use only after the user explicitly chose Word')
    p.add_argument('--font', help='Font supporting figure labels')
    p.add_argument('--output', required=True, help='HTML/images output directory or .docx file')
    p.add_argument('--output-mode', choices=OUTPUT_MODES, default='original',
                   help='original keeps printed answers (default); student removes answer-role content')
    p.add_argument('--chemistry-format', choices=CHEMISTRY_FORMATS, default='native',
                   help='Word chemistry: native display (V1.0 default) or 0.8.1 literal LaTeX source')
    p.add_argument('--paste-target', choices=PASTE_TARGETS, default='axmath',
                   help='Markdown/chat output target: axmath (default) or legacy markdown')
    p.add_argument('--blank-latex', choices=BLANK_LATEX, default='underline',
                   help='Blank placeholder in merged LaTeX: underline (default) or escaped')
    p = sub.add_parser('finalize')
    p.add_argument('--state', required=True)
    p.add_argument('--resolutions', required=True, help='JSON {"resolutions": [{key, resolution, by, note}]}')
    p.add_argument('--output', required=True, help='New HTML directory or .docx for the reviewed product')
    p = sub.add_parser('review')
    p.add_argument('--state', required=True)
    p.add_argument('--reviews', required=True)
    p = sub.add_parser('retry')
    p.add_argument('--state', required=True)
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument('--source', help='Corrected copy of the whole figure source (0.6.0 style)')
    group.add_argument('--drawing', action='append', help='<figure_id[:subfigure_id]>=<file with {"drawing": ...}>; repeatable')
    p = sub.add_parser('repair')
    p.add_argument('--state', required=True, help='Completed state.json from previous task version')
    p.add_argument('--run-id', required=True, help='New run-id for this repair task version')
    p.add_argument('--target', action='append', required=True, help='figure_id or figure_id:subfigure_id; repeatable')
    p.add_argument('--drawing', action='append', default=[], help='<target>=<file with {"drawing": ...}>; repeatable')
    p.add_argument('--fact-correction', help='Optional JSON {"reason", "evidence", "updates": {target: understanding}}')
    p.add_argument('--output', required=True, help='New output directory or .docx for the repaired version')
    p = sub.add_parser('continue')
    p.add_argument('--state', required=True)
    p = sub.add_parser('render')
    p.add_argument('--state', required=True)
    p = sub.add_parser('visual-review')
    p.add_argument('--state', required=True)
    p.add_argument('--reviews', required=True)
    p = sub.add_parser('resume')
    p.add_argument('directory')
    p = sub.add_parser('status')
    p.add_argument('--state', required=True)
    p = sub.add_parser('export-format')
    p.add_argument('--state', required=True)
    p.add_argument('--to-format', choices=IMAGE_FORMATS, required=True)
    p.add_argument('--output', required=True, help='New directory for supplemental exported SVG/PNG figures')
    args = parser.parse_args()
    try:
        if args.command == 'preflight':
            result = preflight(args.candidates, args.source, args.format)
            print(json.dumps(result, ensure_ascii=False))
            sys.exit(0 if result['status'] == 'ready' else 2)
        if args.command == 'run':
            state = run_command(args.candidates, args.run_id, source=args.source, scope=args.scope, preserve=args.preserve,
                                include_handwriting=args.include_handwriting, image_mode=args.image_mode, redraw_strategy=args.redraw_strategy,
                                image_format=args.image_format, image_fallback=args.image_fallback,
                                clean_fallback=args.clean_fallback, trace_figures=args.trace_figures,
                                inventory_path=args.inventory,
                                disallow_handwriting_fallback=args.disallow_handwriting_fallback,
                                fmt=args.format, word_confirmed=args.word_confirmed, font=args.font,
                                output=args.output, output_mode=args.output_mode,
                                chemistry_format=args.chemistry_format,
                                paste_target=args.paste_target, blank_latex=args.blank_latex, reuse_from=args.reuse_from,
                                visual_review=True, renderer=args.renderer, dpi=args.dpi,
                                reuse_render_from=args.reuse_render_from)
        elif args.command == 'export-format':
            print(json.dumps(export_format_command(args.state, args.to_format, args.output), ensure_ascii=False, indent=2))
            return
        elif args.command == 'finalize':
            state = finalize_command(args.state, args.resolutions, args.output, visual_review=True)
        elif args.command == 'review':
            state = review_command(args.state, args.reviews)
        elif args.command == 'retry':
            state = retry_command(args.state, args.source, parse_drawings(args.drawing) if args.drawing else None)
        elif args.command == 'repair':
            state = repair_command(args.state, args.run_id, targets=args.target,
                                   drawings=parse_drawings(args.drawing) if args.drawing else None,
                                   fact_correction_path=args.fact_correction, output=args.output, visual_review=True)
        elif args.command == 'continue':
            state = continue_command(args.state)
        elif args.command == 'render':
            state = render_command(args.state)
        elif args.command == 'visual-review':
            state = visual_review_command(args.state, args.reviews)
        elif args.command == 'resume':
            print(json.dumps(resume(args.directory), ensure_ascii=False, indent=2))
            return
        else:
            state = read_json(args.state)
    except Exception as exc:
        result = {'status': 'error', 'error': str(exc)}
        if isinstance(exc, ReviewSubmissionError):
            result.update(exc.payload())
        print(json.dumps(result, ensure_ascii=False))
        sys.exit(1)
    print(json.dumps(summary(state), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
