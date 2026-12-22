"""Task-local figure confirmation, candidate generation and hash-bound visual review.

The host detects/classifies/understands images and compares the real outputs.
This module neither performs OCR nor calls an image/vision service.
"""
import argparse
from exam_trace import timed
from figure_recipes import materialize, blend_overlay
from figure_accel import stage, remember, restore, cache_root
import shutil
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import re
import sys
from _common import local_path, read_json, replace_atomic, sha256, write_new as write_json
from confirmation import STRATEGIES, parse, questions, reply_mode, strategy_for
from export_page import image_source
import figure_drawing as drawing_engine
from figure_drawing import (
    allows_generative, resolve_format, drawing_profile, CHECKS, GROUP_PRINT_WIDTH_MM, IMAGE_FORMATS, SINGLE_PRINT_WIDTH_MM, check_black_white,
    check_print_readability, compose_group_tiles,
    normalize_image_format, number, render, render_placeholder_svg_tile,
    render_placeholder_tile, safe_svg, verify_unchanged_regions, verify_unchanged_svg_regions,
)


CORE_TYPES = {'geometry','coordinates','function','motion','force','circuit','optics',
              'apparatus','structure','flowchart','wave','trajectory','biology','illustration'}
TYPES = CORE_TYPES | {'photo','table','formula','watermark','qr','logo','advertisement','decoration','unknown'}
SUBFIGURE_ID_RE = re.compile(r'[A-Za-z][A-Za-z0-9_-]{0,63}')
MAX_ATTEMPTS = 2
REVIEW_STATUSES = ('pass', 'minor_issue', 'major_issue', 'unreliable')
ACCEPTED = {'pass', 'minor_issue'}
FALLBACKS = ('placeholder','original')
LABEL_FORBIDDEN = re.compile(r'[\[\]\n\r]')


class AttachmentError(ValueError):
    """The host picture is absent, unreadable or not the registered file; the figure itself is still drawable."""


def fingerprint(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8')).hexdigest()


def text_document(document):
    """A separate, complete text/formula/table result, never modified by figure failure."""
    result = deepcopy(document)
    result.pop('figure_task',None)
    result.pop('figure_processing',None)
    result['blocks'] = [block for block in result['blocks'] if block.get('type')!='image']
    return result


def _validate_subfigures(figure, fid):
    subs = figure.get('subfigures')
    if subs is None:
        return
    if not isinstance(subs, list) or not subs:
        raise ValueError(f'插图 {fid} 的 subfigures 必须是非空列表')
    sub_ids = set()
    for sub in subs:
        if not isinstance(sub, dict):
            raise ValueError(f'插图 {fid} 的 subfigures 项必须是对象')
        sid = sub.get('subfigure_id')
        if not isinstance(sid, str) or not SUBFIGURE_ID_RE.fullmatch(sid) or sid in sub_ids:
            raise ValueError(f'插图 {fid} 的 subfigure_id 必须为组内唯一安全标识符：{sid!r}')
        sub_ids.add(sid)
        stype = sub.get('figure_type')
        if stype not in TYPES or stype in {'table', 'formula'}:
            raise ValueError(f'插图 {fid}:{sid} 的 figure_type 无效：{stype!r}')
        sbbox = sub.get('source_bbox')
        if sbbox is not None and (
            not isinstance(sbbox, list) or len(sbbox) != 4
            or not 0 <= number(sbbox[0]) < number(sbbox[2])
            or not 0 <= number(sbbox[1]) < number(sbbox[3])
        ):
            raise ValueError(f'插图 {fid}:{sid} 的 source_bbox 必须具有正面积')
        slabel = sub.get('placeholder_label')
        if slabel is not None and (not isinstance(slabel, str) or not 1 <= len(slabel) <= 20 or LABEL_FORBIDDEN.search(slabel)):
            raise ValueError(f'插图 {fid}:{sid} 的 placeholder_label 必须为 1–20 字且不含方括号或换行')


def figures(document):
    if not isinstance(document,dict) or not isinstance(document.get('blocks'),list):
        raise ValueError('Document must contain blocks')
    task = document.get('figure_task')
    if not isinstance(task,dict) or task.get('schema_version')!=1:
        raise ValueError('A version 1 figure_task is required')
    if (not isinstance(task.get('task_id'),str) or not task['task_id']
            or type(task.get('page_count')) is not int or task['page_count']<1):
        raise ValueError('Task needs task_id and positive page_count')
    if task.get('scan_complete') is not True:
        raise ValueError('Detect the entire current document before deciding whether to ask')
    candidates = task.get('figures')
    if not isinstance(candidates,list):
        raise ValueError('Task figures must be a list')
    ids, groups = set(),set()
    blocks = document['blocks']
    block_ids = [b['id'] for b in blocks if 'id' in b]
    if len(block_ids)!=len(set(block_ids)):
        raise ValueError('Block ids must be unique')
    for figure in candidates:
        fid = figure.get('figure_id') if isinstance(figure,dict) else None
        if not isinstance(fid,str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,63}',fid) or fid in ids:
            raise ValueError('Figure ids must be unique safe identifiers')
        ids.add(fid)
        page,bbox = figure.get('source_page'),figure.get('source_bbox')
        if type(page) is not int or not 1<=page<=task['page_count']:
            raise ValueError('Figure page is outside the current document')
        if not isinstance(bbox,list) or len(bbox)!=4 or not 0<=number(bbox[0])<number(bbox[2]) or not 0<=number(bbox[1])<number(bbox[3]):
            raise ValueError('Figure source_bbox must have positive area')
        if figure.get('parent_block_id') not in block_ids:
            raise ValueError('Figure must be associated with an existing parent block')
        if figure.get('figure_type') not in TYPES or figure.get('relation') not in {'main','supporting','unrelated','unknown'}:
            raise ValueError('Invalid figure classification')
        if figure['figure_type'] in {'table','formula'}:
            converted=[b for b in blocks if b.get('id') in figure.get('content_block_ids',[])]
            def expression(item):
                return item.get('type') in {'math','chemistry'} or any(expression(v) for key in ('runs','cells') for v in item.get(key,[]))
            if not converted or not all(b.get('type')=='table' if figure['figure_type']=='table' else expression(b) for b in converted):
                raise ValueError('Table/formula regions must reference their converted native content_block_ids')
        label = figure.get('placeholder_label')
        if label is not None and (not isinstance(label,str) or not 1<=len(label)<=20 or LABEL_FORBIDDEN.search(label)):
            raise ValueError(f'插图 {fid} 的 placeholder_label 必须为 1–20 字且不含方括号或换行')
        group = figure.get('figure_group_id')
        if group is not None:
            if not isinstance(group,str) or not group or group in groups:
                raise ValueError('Related subfigures must be represented by one combined figure')
            groups.add(group)
        _validate_subfigures(figure, fid)
        matches = [b for b in blocks if b.get('type')=='image' and b.get('figure_id')==fid]
        if len(matches)!=1 or matches[0].get('path')!=figure.get('source_path'):
            raise ValueError('Each figure needs one original-position image block matching source_path')
    if any(b.get('type')=='image' and b.get('figure_id') not in ids for b in blocks):
        raise ValueError('New figure tasks must classify every image block')
    def check_selection(item):
        if 'selection' in item:
            raise ValueError('Run select_content.py before processing figures')
        for key in ('runs','cells'):
            for child in item.get(key,[]): check_selection(child)
    for block in blocks: check_selection(block)
    return candidates


def _sub_eligible(sub):
    return (sub['figure_type'] in CORE_TYPES
            or (sub['figure_type'] == 'photo'
                and (sub.get('simple_schematic') is True or sub.get('allow_generative') is True)))


def eligible(figure):
    if figure['relation'] not in {'main', 'supporting'}:
        return False
    if figure.get('subfigures'):
        return any(_sub_eligible(sub) for sub in figure['subfigures'])
    return (figure['figure_type'] in CORE_TYPES
            or (figure['figure_type'] == 'photo'
                and (figure.get('simple_schematic') is True or figure.get('allow_generative') is True)))


def skipped_photo(figure):
    """A main/supporting photo that redraw mode leaves alone; it must not vanish silently."""
    if figure.get('subfigures'):
        return (figure['relation'] in {'main', 'supporting'}
                and all(sub['figure_type'] == 'photo' and not _sub_eligible(sub)
                        for sub in figure['subfigures']))
    return (figure['relation'] in {'main','supporting'} and figure['figure_type']=='photo'
            and figure.get('simple_schematic') is not True and figure.get('allow_generative') is not True)


def undecided_photos(figures_):
    """Teaching photos the host has not judged yet: neither a simple schematic nor explicitly a complex photo."""
    return [f'{f["figure_id"]}:{item["subfigure_id"]}' if item.get('subfigure_id') else f['figure_id']
            for f in figures_ if f['relation'] in {'main', 'supporting'}
            for item in f.get('subfigures') or [f]
            if item['figure_type'] == 'photo' and item.get('allow_generative') is not True
            and type(item.get('simple_schematic')) is not bool]


def _clean_mode(figure):
    items = figure.get('subfigures') or [figure]
    return 'photo' if any(item['figure_type'] == 'photo' for item in items) else 'fallback'


def fallback_choice(mode, fallback):
    if fallback is None:
        return 'placeholder'
    if fallback not in FALLBACKS:
        raise ValueError('image_fallback 只能为 placeholder 或 original')
    if fallback=='original' and mode!='redraw':
        raise ValueError('image_fallback 仅适用于 redraw 模式')
    return fallback


def preservable(figure):
    # Candidates have already passed semantic selection, including explicit scope overrides.
    return figure['figure_type'] not in {'table','formula'}


def overlay_patch(ledger, target, layer, base, *, moves=False):
    """Re-bind a replacement precision layer only to the previously verified background."""
    fid, _, sid = target.partition(':')
    def locate(items, field, key):
        for item in items:
            if item[field] == key:
                return item
        raise ValueError('Unknown overlay target')
    definition = locate(figures(ledger['document']), 'figure_id', fid)
    record = locate(ledger['records'], 'figure_id', fid)
    if sid:
        definition = locate(definition.get('subfigures', []), 'subfigure_id', sid)
        record = locate(record.get('subfigures', []), 'subfigure_id', sid)
    old = definition.get('drawing', {})
    attempts = record.get('attempts', [])
    digest = attempts[-1].get('background_sha256') if attempts else None
    if not digest or 'overlay' not in old or 'generated_png' not in old:
        raise ValueError('Overlay repair requires a previous hybrid candidate')
    if moves:
        positions = layer
        layer = deepcopy(old['overlay'])
        labels = {e['id']: e for e in layer['scene']['elements'] if e['kind'] == 'label'}
        if not positions or not positions.keys() <= labels.keys():
            raise ValueError('label_moves requires existing overlay label IDs')
        for key, at in positions.items():
            if not isinstance(at, list) or len(at) != 2 or not all(
                    type(n) in (int, float) and math.isfinite(n) for n in at):
                raise ValueError('Expected a finite label position [x, y]')
            labels[key]['at'] = at
            layer.get('label_positions', {}).pop(key, None)
    if (layer.get('background_sha256', digest) != digest
            or sha256(image_source(base, old['generated_png'])) != digest):
        raise ValueError('Overlay background changed; recheck registration')
    return dict(old, overlay=dict(layer, background_sha256=digest))


def check_retry_inputs(previous, document, base):
    """Avoid spending a pipeline attempt on an identical deterministic render error."""
    if not any(row.get('attempts') and row['attempts'][-1].get('validation_status') == 'render_error'
               for group in previous['records'] for row in group.get('subfigures') or [group]):
        return
    proposed = {f['figure_id']: f for f in figures(materialize(deepcopy(document), isolate=True))}
    for group in previous['records']:
        fid = group['figure_id']
        if fid not in proposed or group.get('composite_retry'):
            continue
        figure = proposed[fid]
        items = {i.get('subfigure_id'): i for i in figure.get('subfigures') or [figure]}
        for row in group.get('subfigures') or [group]:
            item = items.get(row.get('subfigure_id'))
            if not item or not row.get('attempts') or row.get('state') != 'needs_retry':
                continue
            last = row['attempts'][-1]
            key = last.get('reuse_key')
            if key and last.get('validation_status') == 'render_error':
                current = _definition_key(item, figure, base, last['source_sha256'], key['renderer'])
                if key == current:
                    raise ValueError(f'{fid}: identical render error input, correct the drawing before retry')


def item_format(item, image_format, automatic):
    """Auto tasks stay per-item: an SVG chosen for the first scenes must not forbid a later host picture."""
    if automatic and image_format == 'svg' and resolve_format([dict(item, relation='main', subfigures=None)]) == 'png':
        return 'png'
    return image_format


def drawing_plan(candidates, strategy, image_format, host_image='unknown', automatic=False):
    profiles = {}
    for item in candidates:
        if not (eligible(item) or skipped_photo(item)):
            continue
        fid = item['figure_id']
        profiles[fid] = drawing_profile(item, strategy, image_format if item.get('subfigures') else
                                        item_format(item, image_format, automatic), host_image)
        for sub in item.get('subfigures', []):
            profiles[f"{fid}:{sub['subfigure_id']}"] = drawing_profile(
                sub, strategy, item_format(sub, image_format, automatic), host_image)
    return profiles


def plan(document, *, mode=None, response=None, redraw_strategy=None, image_format='auto', automatic=None):
    candidates = figures(document)
    automatic = image_format == 'auto' if automatic is None else automatic
    image_format = resolve_format(candidates, image_format)
    if mode not in {None,'ignore','preserve','redraw'}:
        raise ValueError('Unknown image mode')
    reply = parse(response, ['image']) if response is not None else {}
    if reply.get('ambiguous'):
        raise ValueError('请明确插图选项')
    answered = reply.get('image_mode')
    if redraw_strategy and answered == 'redraw' and redraw_strategy != reply['redraw_strategy']:
        raise ValueError('重绘策略与回复冲突')
    if mode is not None and answered is not None and mode!=answered:
        raise ValueError('Conflicting current-task image choices')
    choice = mode or answered
    valid = [f['figure_id'] for f in candidates if eligible(f) or skipped_photo(f)]
    if choice is None and valid:
        menu = questions(len(valid))
        prompt = menu[0]['title'] + '\n' + '\n'.join(
            f"{item['id']}. {item['label']}" for item in menu[0]['options'])
        return {'task_id':document['figure_task']['task_id'],'status':'awaiting_confirmation',
                'image_mode':None,'prompt':prompt,'questions':menu,'figure_ids':valid}
    strategy = strategy_for(choice, redraw_strategy or reply.get('redraw_strategy'))
    host_image = document['figure_task'].get('host_image', 'unknown')
    profiles = drawing_plan(candidates, strategy, image_format, host_image, automatic) if strategy else {}
    warnings = []
    for item in candidates:
        if eligible(item) and item.get('figure_group_id') and not item.get('subfigures'):
            warnings.append(
                f"{item['figure_id']}: 设置了 figure_group_id={item['figure_group_id']!r} 但未拆分为 subfigures，"
                "建议按子图分区处理以免单一复杂子图拖垮整组"
            )
    undecided = undecided_photos(candidates) if choice == 'redraw' else []
    if undecided:
        warnings.append(f"{undecided}: 照片尚未判断。结构简单时设 simple_schematic:true 并绘制，"
                        "复杂照片设 simple_schematic:false；不判断则按已选方式保留原图或占位")
    result = {'task_id':document['figure_task']['task_id'],'status':'ready' if valid or choice=='preserve' else 'no_figures',
              'redraw_strategy':strategy, 'drawing_plan':profiles, 'image_format':image_format,
              'image_fallback':reply.get('image_fallback'),
              'image_mode':choice or 'ignore','prompt':None,'figure_ids':valid,
              'uncertain_figures':[f['figure_id'] for f in candidates if f['relation']=='unknown' or f['figure_type']=='unknown']}
    if choice == 'redraw':
        jobs = []
        for figure in candidates:
            for item in figure.get('subfigures') or [figure]:
                key = figure['figure_id']
                if item.get('subfigure_id'):
                    key += ':' + item['subfigure_id']
                profile = profiles.get(key, {})
                if (profile.get('preferred') != 'host_image_generation'
                        or profiles[figure['figure_id']]['preferred'] == 'fallback'):
                    continue
                jobs.append({'id': key, 'source': item.get('source_path') or figure['source_path'],
                             'check_capability': profile['host_image'] == 'unknown',
                             'background_only': 'overlay' in profile['dependencies'],
                             'strategy': strategy, 'verify': profile['focus'],
                             'facts': item.get('understanding', {}), 'result_field': 'drawing.generated_png'})
        result['host_image_jobs'] = jobs
    if undecided:
        result['undecided_photos'] = undecided
    if warnings:
        result['warnings'] = warnings
    return result


def _strip_drawings(figure):
    """Return figure dict with drawing stripped (including inside subfigures) for retry immutability check."""
    out = {k: deepcopy(v) for k, v in figure.items() if k != 'drawing'}
    if isinstance(out.get('subfigures'), list):
        out['subfigures'] = [{k: v for k, v in s.items() if k != 'drawing'} for s in out['subfigures']]
    return out


def _handwriting_blocks_original(item, ledger_disallow):
    """V1.1 Section 5.1: if output forbids handwriting and item has handwriting, use placeholder unless explicitly excepted."""
    disallow = bool(ledger_disallow or item.get('disallow_handwriting_fallback'))
    if not disallow:
        return False
    return bool(item.get('has_handwriting')) and item.get('allow_handwriting_original_exception') is not True


def load_reuse(path, base):
    path = Path(path).resolve()
    previous = read_json(path)
    if 'records' in previous:
        return previous, Path(previous.get('asset_base', base)).resolve()
    old_base = Path(previous['base']).resolve()
    files = previous['files']
    ledger_path = files.get('reviewed_ledger') or files['ledger']
    return read_json(local_path(old_base, ledger_path)), old_base


def render_fingerprint(font_path, disallow_hw, image_format='svg', outline_text=True):
    fmt = normalize_image_format(image_format)
    paths = set(drawing_engine.CJK_FONTS + drawing_engine.SANS_FONTS)
    for variants in drawing_engine.SERIF_FONTS.values():
        paths.update(map(str, variants))
    if font_path:
        paths.add(str(Path(font_path).resolve()))
    files = {str(path): sha256(path) for path in map(Path, sorted(paths)) if path.is_file()}
    scripts = Path(__file__).resolve().parent
    code = {path.name: sha256(path) for path in scripts.glob('figure_*.py')}
    from PIL import __version__ as pillow_version
    import fontTools
    return fingerprint({'font': str(Path(font_path).resolve()) if font_path else None,
                        'fonts': files, 'scale': 3, 'pillow': pillow_version,
                        'fonttools': getattr(fontTools, '__version__', 'unknown'),
                        'image_format': fmt, 'outline_text': bool(outline_text),
                        'code': code, 'disallow_handwriting_fallback': bool(disallow_hw)})


def _resolve_preview_dir(base, output_dir, task_id, preview_dir=None):
    base_p = Path(base).resolve()
    out_p = Path(output_dir).resolve()
    if preview_dir is None:
        return (out_p.parent / f'.{out_p.name}-review-previews').resolve()
    prv_p = Path(preview_dir).resolve()
    if not prv_p.is_relative_to(base_p):
        raise ValueError('Keep review previews inside the input directory')
    if prv_p == out_p or prv_p.is_relative_to(out_p):
        raise ValueError('Review preview directory must be separate from deliverable output directory')
    return prv_p


def _verified_labels_from_scene(expanded_scene):
    seen = set()
    ordered = []
    for element in expanded_scene.get('elements', []):
        if isinstance(element, dict) and element.get('kind') == 'label':
            text = element.get('text')
            if not isinstance(text, str) and isinstance(element.get('runs'), list):
                # Outlined labels keep their semantics here (incl. sub/superscripts) for leak audits.
                text = ''.join(str(r.get('text', '')) for r in element['runs'] if isinstance(r, dict))
            if isinstance(text, str) and text and text not in seen:
                seen.add(text)
                ordered.append(text)
    return ordered


def _collect_raw_elements(scene):
    elements = list(scene.get('elements', [])) if isinstance(scene, dict) else []
    templates = scene.get('templates') if isinstance(scene, dict) else None
    out = []
    for el in elements:
        if not isinstance(el, dict):
            continue
        if el.get('kind') == 'instance' and isinstance(templates, dict):
            tpl = templates.get(el.get('template'))
            if isinstance(tpl, list):
                out.extend(t for t in tpl if isinstance(t, dict))
        else:
            out.append(el)
    return out


def _validate_key_facts(item, raw_scene, expanded_scene, *, enforce=False):
    understanding = item.get('understanding')
    if not isinstance(understanding, dict):
        return
    if 'tube_depths' in understanding:
        from figure_exam import verify_tube_depths
        verify_tube_depths(expanded_scene, understanding['tube_depths'])
    if enforce:
        phys_elec = {'phys_battery', 'phys_knife_switch', 'phys_lamp_holder', 'phys_meter',
                     'phys_rheostat', 'phys_rotary_rheostat', 'phys_resistor'}
        sym_elec = {'battery', 'switch', 'switch_spdt', 'lamp', 'resistor', 'rheostat', 'ammeter', 'voltmeter', 'motor'}
        raw_els = _collect_raw_elements(raw_scene)
        wires = [e for e in raw_els if e.get('kind') == 'wire']
        comps = [e for e in raw_els if e.get('kind') == 'component']
        comp_types = {e.get('type') for e in comps}
        if wires and (comp_types & phys_elec):
            if not understanding.get('terminal_connections'):
                raise ValueError('实物电路含导线时必须在 understanding.terminal_connections 写明端子级连接真值')
        elif (item.get('figure_type') == 'circuit' and (wires or (comp_types & sym_elec))):
            if not understanding.get('connections') and not understanding.get('terminal_connections'):
                raise ValueError('电路图必须在 understanding 中写明 connections 或 terminal_connections')
        has_reading_comp = any(
            (e.get('type') == 'meter_dial' and ('needle' in (e.get('params') or {}) or 'needle_index' in (e.get('params') or {})))
            or (e.get('type') == 'phys_meter' and 'needle' in (e.get('params') or {}))
            or (e.get('type') in {'thermometer', 'clinical_thermometer'} and 'value' in (e.get('params') or {}))
            for e in comps
        )
        if has_reading_comp and not (understanding.get('data_space') or {}).get('readings'):
            raise ValueError('带指针或液柱示数的仪表图必须在 understanding.data_space.readings 写明期待读数')
        has_quant_axes = any(
            e.get('type') == 'axes' and ('x_range' in (e.get('params') or {}) or 'y_range' in (e.get('params') or {}))
            for e in comps
        )
        has_plot_data = any(
            e.get('kind') in {'line', 'polyline', 'curve', 'data_curve'} and e.get('object_id') not in {None, 'ax', 'axes'}
            for e in raw_els
        )
        if has_quant_axes and has_plot_data and not (understanding.get('data_space') or {}).get('key_points'):
            raise ValueError('定量坐标曲线图必须在 understanding.data_space.key_points 写明关键数据点真值')

    kf = understanding.get('key_facts')
    if not isinstance(kf, dict):
        return
    labels = {e.get('text') for e in expanded_scene.get('elements', [])
              if isinstance(e, dict) and e.get('kind') == 'label' and isinstance(e.get('text'), str)}
    for req in kf.get('required_labels', []):
        if req not in labels:
            raise ValueError(f'Key fact check failed: missing required label {req!r}')
    expected_readings = kf.get('readings')
    if isinstance(expected_readings, dict):
        actual = {e.get('id'): e.get('reading', {}).get('value')
                  for e in expanded_scene.get('elements', [])
                  if isinstance(e, dict) and isinstance(e.get('reading'), dict)}
        for eid, exp in expected_readings.items():
            if eid not in actual or actual[eid] is None:
                raise ValueError(f'Key fact check failed: missing reading for {eid}')
            if abs(number(actual[eid]) - number(exp)) > 1e-6:
                raise ValueError(f'Key fact check failed for {eid}: expected {exp}, got {actual[eid]}')


def _attachment_lost(item, base):
    generated = (item.get('drawing') or {}).get('generated_png')
    if not generated:
        return False
    try:
        image_source(base, generated)
    except (ValueError, OSError):
        return True
    return False


def _definition_key(item, figure, base, source_hash, renderer):
    definition = {key: value for key, value in item.items() if key not in ('source_path', 'subfigures')}
    association = {key: figure.get(key) for key in
                   ('figure_id', 'source_page', 'source_bbox', 'parent_block_id', 'figure_type',
                    'relation', 'figure_group_id', 'group_dependency')}
    generated = definition.get('drawing', {}).get('generated_png')
    drawing_hash = fingerprint([definition.get('drawing'), sha256(image_source(base, generated)) if generated else None])
    return {'association': association, 'definition_sha256': fingerprint(definition),
            'understanding_sha256': fingerprint(definition.get('understanding')),
            'drawing_sha256': drawing_hash, 'source_sha256': source_hash, 'renderer': renderer,
            'subfigure_id': item.get('subfigure_id')}


def _reuse_candidate(old, current_key, source, old_base, base, output_dir, stem, *, preview_dir=None):
    if not old or old.get('reuse_key') != current_key or old.get('validation_status') not in ACCEPTED:
        return None
    copied = deepcopy(old)
    try:
        if list(_verify_evidence(old, old_base)) or sha256(image_source(base, source)) != current_key['source_sha256']:
            return None
        receipt = old.get('review')
        if (not isinstance(receipt, dict) or receipt.get('figure_id') != current_key['association']['figure_id']
                or receipt.get('subfigure_id') != current_key.get('subfigure_id')
                or (receipt.get('scope') == 'group') != ('tiles' in current_key)
                or review_candidate(old, receipt, old_base) not in ACCEPTED):
            return None
        output_dir.mkdir(parents=True, exist_ok=True)
        for fmt in ('png', 'svg'):
            field = f'{fmt}_path'
            if not old.get(field):
                continue
            target = output_dir / f'{stem}.{fmt}'
            with target.open('xb') as stream, local_path(old_base, old[field]).open('rb') as original:
                shutil.copyfileobj(original, stream)
            copied[field] = target.relative_to(base).as_posix()
            if sha256(target) != old[f'{fmt}_sha256']:
                raise ValueError(f'{fmt} changed while copying accepted evidence')
        if old.get('review_preview_path'):
            prv_base = preview_dir or output_dir.parent / f'.{stem}-review-previews'
            prv_base.mkdir(parents=True, exist_ok=True)
            prv_target = prv_base / f'{stem}.preview.png'
            with prv_target.open('xb') as stream, local_path(old_base, old['review_preview_path']).open('rb') as original:
                shutil.copyfileobj(original, stream)
            copied['review_preview_path'] = prv_target.relative_to(base).as_posix()
            if sha256(prv_target) != old['review_preview_sha256']:
                raise ValueError('review preview changed while copying accepted evidence')
        if old.get('internal_svg_path'):
            prv_base = preview_dir or output_dir.parent / f'.{stem}-review-previews'
            prv_base.mkdir(parents=True, exist_ok=True)
            int_target = prv_base / f'{stem}.internal.svg'
            with int_target.open('xb') as stream, local_path(old_base, old['internal_svg_path']).open('rb') as original:
                shutil.copyfileobj(original, stream)
            copied['internal_svg_path'] = int_target.relative_to(base).as_posix()
            if sha256(int_target) != old['internal_svg_sha256']:
                raise ValueError('internal group-source SVG changed while copying accepted evidence')
    except (OSError, ValueError, KeyError, TypeError):
        for field in ('png_path', 'svg_path', 'review_preview_path', 'internal_svg_path'):
            if copied.get(field) and copied.get(field) != old.get(field):
                local_path(base, copied[field]).unlink(missing_ok=True)
        return None
    copied['reused'] = True
    return copied


def _reuse_original(old, key, base, old_base, *, output_dir, fid, record):
    if old.get('reuse_key') != key or old.get('state') not in {'skipped_photo', 'preserved'}:
        return False
    try:
        original = image_source(old_base, old.get('output_path') or old['source_path'])
        if sha256(original) != key['source_sha256']:
            return False
        output_dir.mkdir(parents=True, exist_ok=True)
        output = output_dir / f'figure-{fid}-original{original.suffix}'
        with output.open('xb') as stream:
            stream.write(original.read_bytes())
        if sha256(output) != key['source_sha256']:
            output.unlink()
            return False
    except (OSError, ValueError, KeyError):
        return False
    record['output_path'] = output.relative_to(base).as_posix()
    return True


def _accepted_attempt(record, key='attempts'):
    if record and record.get(key):
        entry = record[key][-1]
        if entry.get('validation_status') in ACCEPTED:
            return entry
    return None


@timed('candidate')
def _generate_or_reuse(item, record, figure, base, output_dir, font_path, renderer, reuse=None, *, route=None,
                       image_format='svg', preview_dir=None, enforce_key_facts=False, print_target='standalone'):
    sid = item.get('subfigure_id')
    width = item.get('target_width_mm') or _print_width_mm(figure, sid, print_target)
    environment = renderer
    renderer = fingerprint([renderer, image_format, print_target, width, bool(enforce_key_facts)])
    source = item.get('source_path') or figure['source_path']
    if record.get('state') == 'validated':
        # A layout-only retry can change the physical scale without changing any pixels.
        entry = record['attempts'][-1]
        if _attachment_lost(item, base):
            return  # The accepted output has its own digest; a lost background cannot undo its review.
        key = _definition_key(item, figure, base, sha256(image_source(base, source)), renderer)
        if entry.get('reuse_key') != key:
            scene = item.get('drawing', {}).get('scene')
            if scene and (enforce_key_facts or scene.get('enforce_readability')):
                report = check_print_readability(scene, font_path=font_path, target_width_mm=width)
                if not report['ok']:
                    raise ValueError('; '.join(report['issues']))
            entry['reuse_key'] = key
        return
    if record.get('state') in {'pending', None}:
        source_hash = sha256(image_source(base, source))
        key = None if _attachment_lost(item, base) else _definition_key(item, figure, base, source_hash, renderer)
        if reuse and key:
            old, old_base = reuse
            fid = figure['figure_id']
            stem = f'figure-{fid}-{sid}-reused' if sid else f'figure-{fid}-reused'
            accepted = _reuse_candidate(old, key, source, old_base, base, output_dir, stem, preview_dir=preview_dir)
            if accepted:
                record['attempts'] = [accepted]
                record.update(state='validated', validated=True, generated=True, failed=False,
                              understood=True, redrawable=True, source_sha256=source_hash)
                return
    count = len(record['attempts'])
    _generate_one_item(item, record, figure['figure_id'], sid, base, output_dir, font_path, figure['source_path'],
                       image_format=image_format, preview_dir=preview_dir, enforce_key_facts=enforce_key_facts,
                       print_width_mm=width, environment=environment, route=route)
    if len(record['attempts']) > count:
        record['attempts'][-1]['reuse_key'] = _definition_key(item, figure, base, record['source_sha256'], renderer)


def figure_activity(ledger):
    reused, redrawn = [], []
    for record in ledger['records']:
        fid = record['figure_id']
        objects = [(fid, record.get('composite_attempts' if record.get('is_group') else 'attempts', []))]
        objects.extend((f'{fid}:{sub["subfigure_id"]}', sub['attempts']) for sub in record.get('subfigures', []))
        for label, attempts in objects:
            if attempts:
                (reused if attempts[-1].get('reused') else redrawn).append(label)
            elif label == fid and record['state'] in {'skipped_photo', 'preserved'} and record.get('reused'):
                reused.append(label)
    return {'reused_figures': reused, 'redrawn_figures': redrawn}


WORD_TEXT_WIDTH_MM = 166.0  # export_docx: A4 with 2.2 cm side margins


def _scene_width(definition):
    scene = (definition.get('drawing') or {}).get('scene') or {}
    try:
        return float(scene.get('width'))
    except (TypeError, ValueError):
        return None


def _print_width_mm(figure, subfigure_id=None, print_target='standalone'):
    """Equivalent print width for readability (requirements 4.1).

    Word deliveries use the width the picture is actually shown at (100 units = 1 inch, capped by the
    text column); standalone images use 80 mm for a single figure and a share of 150 mm for a group.
    """
    explicit = (figure.get('drawing') or {}).get('target_width_mm') or figure.get('target_width_mm')
    layout = figure.get('layout') or {}
    subs = figure.get('subfigures') or []
    n = len(subs)
    mode = layout.get('mode', 'horizontal')
    cols = n if mode == 'horizontal' else 1 if mode == 'vertical' else int(layout.get('cols') or math.ceil(math.sqrt(n or 1)))
    if subfigure_id is None or not subs:
        if explicit:
            return float(explicit)
        natural = _scene_width(figure)
        if print_target == 'word' and natural:
            return min(WORD_TEXT_WIDTH_MM, natural / 100 * 25.4)
        return SINGLE_PRINT_WIDTH_MM
    widths = [_scene_width(s) for s in subs]
    own = next((w for s, w in zip(subs, widths) if s.get('subfigure_id') == subfigure_id), None)
    if print_target == 'word' and own and all(widths):
        gap, pad = int(layout.get('gap', 36)) / 3, int(layout.get('padding', 24)) / 3
        rows = [widths[i:i + max(1, cols)] for i in range(0, n, max(1, cols))]
        total = max(sum(r) + gap * (len(r) - 1) for r in rows) + 2 * pad
        display = min(float(explicit) if explicit else WORD_TEXT_WIDTH_MM, total / 100 * 25.4)
        return own / total * display
    return float(explicit or GROUP_PRINT_WIDTH_MM) / max(1, cols)


def _host_attachment(base, drawing, source, source_hash):
    try:
        generated = image_source(base, drawing['generated_png'])
        digest = sha256(generated)
    except (ValueError, OSError) as exc:
        raise AttachmentError(f'Host attachment missing or unreadable: {type(exc).__name__}') from exc
    if generated.resolve() == source.resolve() or digest == source_hash:
        raise ValueError('A crop or copy is not a generated illustration')
    if 'generated_sha256' in drawing and drawing['generated_sha256'] != digest:
        raise AttachmentError('Host attachment digest mismatch')
    try:
        check_black_white(generated)
    except (ValueError, OSError, SyntaxError) as exc:
        raise AttachmentError(f'Host attachment is truncated or not normalized black and white: {exc}') from exc
    return generated, digest


@stage("candidate")
def _generate_one_item(item, record, fid, subid, base, output_dir, font_path, parent_source_path, *,
                       image_format='svg', preview_dir=None, enforce_key_facts=False,
                       print_width_mm=SINGLE_PRINT_WIDTH_MM, environment=None, preflight=False, route=None):
    """Generate one attempt for a single figure or a single subfigure partition."""
    image_format = normalize_image_format(image_format)
    source_rel = item.get('source_path') or parent_source_path
    source = image_source(base, source_rel)
    source_hash = sha256(source)
    if record.get('source_sha256', source_hash) != source_hash:
        raise ValueError('Original figure changed during the task')
    record['source_sha256'] = source_hash
    if record.get('state') in {'validated', 'failed', 'skipped_photo'}:
        return
    if (record['attempts'] and not record.pop('composite_child_retry', False)
            and record['attempts'][-1].get('validation_status') not in {'major_issue', 'render_error'}):
        raise ValueError('Review the current candidate before trying again')
    if len(record['attempts']) >= MAX_ATTEMPTS:
        raise ValueError('Figure retry limit reached')
    if item.get('figure_type') == 'photo' and item.get('simple_schematic') is not True and item.get('allow_generative') is not True:
        record.update(state='skipped_photo', failed=False)
        return
    # Critical uncertainty or unredrawable goes straight to fallback without consuming attempts (V1.1 5.1)
    if not item.get('understanding') or item.get('redrawable') is not True or item.get('critical_uncertainty') is not False:
        raise ValueError('Figure structure cannot be reliably understood or redrawn')
    record.update(understood=True, redrawable=True)
    drawing = item.get('drawing', {})
    # Cross-host degradation: host explicitly reports image generation tool unavailable (V1.1 4.1)
    if 'recipe_error' in drawing:
        raise ValueError('Invalid recipe: ' + drawing['recipe_error'])
    if (drawing.get('tool_unavailable') is True
            or (not drawing and (route or {}).get('reason') == 'host_unavailable')):
        raise ValueError('tool_unavailable: 当前宿主无可用图像生成工具，已按策略降级')
    if 'scene' in drawing and ('overlay' in drawing or 'generated_png' in drawing):
        raise ValueError('Use overlay with generated_png, not a competing scene')
    structured = (route['method'] != 'scene_or_generated_png' if route and image_format != 'svg'
                  else not allows_generative(item))
    if structured and 'scene' not in drawing:
        raise ValueError('Technical diagrams require structured drawing')
    if image_format == 'svg' and 'scene' not in drawing:
        raise ValueError('纯 SVG 模式下无结构化 scene 的非技术插图不支持生成位图；请切换 png/both 或按回退策略处理')
    attempt = len(record['attempts']) + 1
    stem = f'figure-{fid}-{subid}-a{attempt}' if subid else f'figure-{fid}-a{attempt}'
    png = (output_dir / f'{stem}.png') if image_format in {'png', 'both'} else None
    svg = (output_dir / f'{stem}.svg') if image_format in {'svg', 'both'} else None
    prv = None
    internal_svg = None
    if image_format == 'svg':
        prv_root = _resolve_preview_dir(base, output_dir, record.get('task_id', fid), preview_dir)
        prv = prv_root / f'{stem}.preview.png'
    elif image_format == 'png' and subid and 'scene' in drawing:
        # PNG-only groups are rasterized from one vector composite (Q01); this SVG is private work
        # evidence next to the review previews and is never copied to a deliverable directory.
        prv_root = _resolve_preview_dir(base, output_dir, record.get('task_id', fid), preview_dir)
        internal_svg = prv_root / f'{stem}.internal.svg'
    verified_labels = []
    if 'scene' in drawing:
        try:
            from figure_components import expand_scene
            expanded = expand_scene(drawing['scene'], understanding=item['understanding'], font_path=font_path)
            _validate_key_facts(item, drawing['scene'], expanded, enforce=enforce_key_facts)
            verified_labels = _verified_labels_from_scene(expanded)
            if enforce_key_facts or drawing['scene'].get('enforce_readability'):
                rd = check_print_readability(expanded, _expanded=True, font_path=font_path,
                                             target_width_mm=item.get('target_width_mm') or print_width_mm)
                if not rd['ok']:
                    raise ValueError('; '.join(rd['issues']))
            targets = {k: v for k, v in [('scene.svg', svg or internal_svg), ('scene.png', png),
                                         ('preview.png', prv)] if v is not None}
            hashes = None
            cache_key = None
            root = cache_root(base)
            if environment and (preflight or (root and root.is_dir())):
                cache_key = fingerprint([environment, source_hash, expanded, item['understanding'], sorted(targets)])
                # Width-sensitive checks above run even on hits. Pixel scaling here is scene-based.
                if root and (root / cache_key).is_dir():
                    drawing_engine.validate_scene(expanded, item['understanding'])
                    hashes = restore(base, cache_key, targets)
            if hashes is None:
                hashes = render(expanded, svg or internal_svg, png, preview_png_path=prv, _expanded=True,
                                understanding=item['understanding'], font_path=font_path, outline_text=True)
            if preflight and cache_key and not hashes.get('preview_reused'):
                remember(base, cache_key, targets, hashes)
            if internal_svg is not None:
                hashes['internal_svg_sha256'] = hashes.pop('svg_sha256')
            check_target = png or prv
            # restore() checks every bitmap and verifies identical bytes after copying.
            if check_target is not None and not hashes.get('preview_reused'):
                check_black_white(check_target)
        except (ValueError, KeyError, TypeError) as exc:
            for cleanup in (png, svg, prv, internal_svg):
                if cleanup is not None:
                    cleanup.unlink(missing_ok=True)
            record['attempts'].append({'attempt': attempt, 'source_sha256': source_hash,
                                       'drawing_method': 'structured', 'validation_status': 'render_error',
                                       'error': str(exc)})
            record.update(state='needs_retry' if attempt < MAX_ATTEMPTS else 'failed',
                          generated=False, failed=attempt >= MAX_ATTEMPTS, reason=str(exc))
            return
        svg_relative = svg.relative_to(base).as_posix() if svg is not None else None
        method = 'structured'
    else:
        if 'generated_png' not in drawing:
            raise ValueError('Non-technical figure requires scene, generated_png or tool_unavailable')
        if (item['figure_type'] == 'force' or item['understanding'].get('overlay_facts')) and 'overlay' not in drawing:
            raise ValueError('Missing required precision overlay')
        try:
            generated, digest = _host_attachment(base, drawing, source, source_hash)
        except AttachmentError as exc:
            # Nothing was drawn, so the drawing budget is untouched. A bounded number of re-submissions
            # lets a lost or truncated (already paid) picture be restored before the fallback applies.
            lost = record['attachment_errors'] = record.get('attachment_errors', 0) + 1
            record.update(state='needs_retry' if lost < MAX_ATTEMPTS else 'failed', generated=False,
                          failed=lost >= MAX_ATTEMPTS, reason=str(exc))
            return
        png.parent.mkdir(parents=True, exist_ok=True)
        if 'overlay' in drawing:
            try:
                expanded = blend_overlay(generated, png, drawing, item['understanding'], print_width_mm,
                                         font_path, force=item['figure_type'] == 'force')
            except (ValueError, KeyError, TypeError, AttributeError, IndexError, ArithmeticError) as exc:
                record['attempts'].append(dict(attempt=attempt, source_sha256=source_hash,
                                               drawing_method='hybrid', validation_status='render_error',
                                               error=str(exc), background_sha256=digest))
                record.update(state='needs_retry' if attempt < MAX_ATTEMPTS else 'failed',
                              generated=False, failed=attempt >= MAX_ATTEMPTS, reason=str(exc))
                return
            verified_labels = _verified_labels_from_scene(expanded)
            method = 'hybrid'
        else:
            with png.open('xb') as stream:
                stream.write(generated.read_bytes())
            method = 'generative'
        hashes = {'png_sha256': sha256(png), 'background_sha256': digest}
        if (hashes['png_sha256'] if method == 'generative' else sha256(generated)) != digest:
            png.unlink(missing_ok=True)
            raise ValueError('Host attachment changed during rendering')
        if method == 'hybrid':
            hashes['registration'] = expanded['registration']
        svg_relative = None
        image_format = 'png'
        check_black_white(png)
    if 'blank_regions' in item['understanding']:
        from figure_exam import verify_blanks
        try:
            verify_blanks(png or prv, item['understanding'])
        except ValueError as exc:
            for artifact in (png, svg, prv, internal_svg):
                if artifact is not None:
                    artifact.unlink(missing_ok=True)
            record['attempts'].append(dict(attempt=attempt, source_sha256=source_hash,
                                           drawing_method=method, validation_status='render_error',
                                           error=str(exc)))
            record.update(state='needs_retry' if attempt < MAX_ATTEMPTS else 'failed',
                          generated=False, failed=attempt >= MAX_ATTEMPTS, reason=str(exc))
            return
    entry = {'attempt': attempt, 'image_format': image_format,
             'png_path': png.relative_to(base).as_posix() if png is not None else None,
             'svg_path': svg_relative, 'source_sha256': source_hash,
             'drawing_method': method, 'verified_labels': verified_labels,
             **hashes, 'validation_status': 'pending'}
    if prv is not None:
        entry['review_preview_path'] = prv.relative_to(base).as_posix()
        entry['review_preview_sha256'] = sha256(prv)
    if internal_svg is not None and internal_svg.is_file():
        entry['internal_svg_path'] = internal_svg.relative_to(base).as_posix()
    record['attempts'].append(entry)
    record.update(state='awaiting_validation', generated=True, failed=False)
    record.pop('reason', None)


def _verify_untouched_subfigures(base, prev, new):
    """Local repair: untouched subfigures must be byte-identical vector subtrees (scale-free), and when both
    composites share one pixel scale also pixel-identical. Paths in `new` are already resolved."""
    ids = prev['untouched_ids']
    old_svg = prev.get('svg_path') or prev.get('internal_svg_path')
    new_svg = new.get('svg_path') or new.get('internal_svg_path')
    checked = False
    if old_svg and new_svg:
        verify_unchanged_svg_regions(local_path(base, old_svg), prev.get('subfigure_regions_svg'),
                                     new_svg, new.get('subfigure_regions_svg'), ids)
        checked = True
    old_ras = prev.get('png_path') or prev.get('review_preview_path')
    new_ras = new.get('png_path') or new.get('review_preview_path')
    same_scale = True
    if prev.get('size') and prev.get('viewbox_size') and new.get('size') and new.get('viewbox_size'):
        same_scale = abs(prev['size'][0] / prev['viewbox_size'][0] - new['size'][0] / new['viewbox_size'][0]) < 1e-6
    if old_ras and new_ras and prev.get('subfigure_regions') and (same_scale or not checked):
        verify_unchanged_regions(local_path(base, old_ras), prev['subfigure_regions'],
                                 new_ras, new['subfigure_regions'], ids)


@timed('compose')
@stage("composition")
def _compose_group_if_ready(figure, record, base, output_dir, fallback, disallow_hw, font_path, *,
                            reuse=None, renderer=None, image_format='svg', preview_dir=None,
                            clean_fallback=False):
    """Once all subfigures are terminal, apply dependency rules and compose the group SVG/PNG."""
    image_format = normalize_image_format(image_format)
    sub_defs = {s['subfigure_id']: s for s in figure['subfigures']}
    sub_recs = record['subfigures']
    if any(sr['state'] in {'awaiting_validation', 'needs_retry', 'pending'} for sr in sub_recs):
        return

    # 1. Dependency-aware failure propagation (V1.1 Section 5.1)
    for sr in sub_recs:
        if sr.pop('dependency_failed', False):
            prior = _accepted_attempt(sr)
            definition = sub_defs[sr['subfigure_id']]
            source = definition.get('source_path') or figure['source_path']
            if (not prior or list(_verify_evidence(prior, base, source))
                    or review_candidate(prior, prior.get('review'), base) not in ACCEPTED):
                raise ValueError(f'{figure["figure_id"]}:{sr["subfigure_id"]}: stale dependency evidence')
            sr.update(state='validated', failed=False, validated=True)
            sr.pop('reason', None)
    failed_subs = [sr for sr in sub_recs if sr['state'] in {'failed', 'skipped_photo'}]
    if failed_subs:
        if figure.get('group_dependency') == 'strong' or any(sub_defs[sr['subfigure_id']].get('strong_dependency') for sr in failed_subs):
            record.update(state='failed', failed=True, validated=False,
                          reason='强依赖子图失败，整个图组回退：' + ','.join(sr['subfigure_id'] for sr in failed_subs))
            return
        # Propagate within shared dependency_group
        broken_groups = {sub_defs[sr['subfigure_id']].get('dependency_group') for sr in failed_subs} - {None}
        if broken_groups:
            for sr in sub_recs:
                dg = sub_defs[sr['subfigure_id']].get('dependency_group')
                if dg in broken_groups and sr['state'] == 'validated':
                    sr.update(state='failed', failed=True, validated=False, dependency_failed=True,
                              reason=f'同依赖组 {dg} 中其他子图失败')

    if all(sr['state'] in {'failed', 'skipped_photo'} for sr in sub_recs):
        record.update(state='failed', failed=True, validated=False, reason='图组全部子图失败或跳过')
        return

    # 2. Build tiles for composition
    fid = figure['figure_id']
    comp_attempt = len(record.get('composite_attempts', [])) + 1
    prv_root = _resolve_preview_dir(base, output_dir, record.get('task_id', fid), preview_dir) if image_format == 'svg' else None
    tiles = []
    sub_svgs = {}
    partial_fallbacks = []
    verified_labels = []
    seen_labels = set()
    for sr in sub_recs:
        sid = sr['subfigure_id']
        sdef = sub_defs[sid]
        if sr['state'] == 'validated':
            entry = sr['attempts'][-1]
            for lbl in entry.get('verified_labels', []):
                if lbl not in seen_labels:
                    seen_labels.add(lbl)
                    verified_labels.append(lbl)
            tile = {
                'subfigure_id': sid,
                'png_path': local_path(base, entry['png_path']) if entry.get('png_path') else None,
                'preview_png_path': local_path(base, entry['review_preview_path']) if entry.get('review_preview_path') else None,
                'label': sdef.get('label'),
                'is_original_fallback': False,
            }
            if entry.get('svg_path'):
                tile['svg_path'] = local_path(base, entry['svg_path'])
                sub_svgs[sid] = {'svg_path': entry['svg_path'], 'svg_sha256': entry['svg_sha256']}
            elif entry.get('internal_svg_path'):
                tile['svg_path'] = local_path(base, entry['internal_svg_path'])
            tiles.append(tile)
        else:
            reason = 'photo' if sr['state'] == 'skipped_photo' else 'failed'
            use_orig = (fallback == 'original' and not _handwriting_blocks_original(sdef, disallow_hw))
            if use_orig:
                src_rel = sdef.get('source_path') or figure['source_path']
                src_path = image_source(base, src_rel)
                cur_hash = sha256(src_path)
                if sr.get('source_sha256') and cur_hash == sr['source_sha256']:
                    fb_png = src_path
                    fb_meta = {'subfigure_id': sid, 'mode': 'original', 'reason': reason, 'source_sha256': cur_hash}
                    if clean_fallback:
                        clean_path = output_dir / f'fallback-clean-{fid}-{sid}-c{comp_attempt}.png'
                        cleaned = drawing_engine.clean_scan_image(src_path, clean_path, mode=_clean_mode(sdef), overwrite=True)
                        fb_png = clean_path
                        fb_meta.update(cleaned=True, cleaned_sha256=cleaned['sha256'])
                    tiles.append({'subfigure_id': sid, 'png_path': fb_png,
                                  'label': sdef.get('label'), 'is_original_fallback': True})
                    partial_fallbacks.append(fb_meta)
                    continue
            ph_label = sdef.get('placeholder_label') or sdef.get('label') or sid
            ph_text = f'{ph_label}（照片）：未重绘' if reason == 'photo' else f'{ph_label}：无法可靠重绘'
            if ph_text not in seen_labels:
                seen_labels.add(ph_text)
                verified_labels.append(ph_text)
            if image_format == 'svg':
                ph_svg = output_dir / f'figure-{fid}-{sid}-placeholder-c{comp_attempt}.svg'
                ph_prv = prv_root / f'figure-{fid}-{sid}-placeholder-c{comp_attempt}.preview.png'
                render_placeholder_svg_tile(ph_text, ph_svg, preview_png=ph_prv, font_path=font_path)
                tiles.append({'subfigure_id': sid, 'svg_path': ph_svg, 'preview_png_path': ph_prv,
                              'label': sdef.get('label'), 'is_original_fallback': False})
            else:
                if image_format == 'both':
                    ph_svg = output_dir / f'figure-{fid}-{sid}-placeholder-c{comp_attempt}.svg'
                else:
                    ph_svg = (_resolve_preview_dir(base, output_dir, record.get('task_id', fid), preview_dir)
                              / f'figure-{fid}-{sid}-placeholder-c{comp_attempt}.internal.svg')
                render_placeholder_svg_tile(ph_text, ph_svg, font_path=font_path)
                tile = {'subfigure_id': sid, 'svg_path': ph_svg, 'label': sdef.get('label'), 'is_original_fallback': False}
                tiles.append(tile)
            partial_fallbacks.append({'subfigure_id': sid, 'mode': 'placeholder', 'reason': reason,
                                      'handwriting_blocked_original': bool(fallback == 'original' and _handwriting_blocks_original(sdef, disallow_hw))})

    if (figure.get('layout') or {}).get('caption_position', 'none') != 'none':
        for t in tiles:
            if t.get('label') and str(t['label']) not in seen_labels:
                seen_labels.add(str(t['label']))
                verified_labels.append(str(t['label']))
    gcap = (figure.get('layout') or {}).get('group_caption')
    if isinstance(gcap, str) and gcap.strip() and gcap.strip() not in seen_labels:
        seen_labels.add(gcap.strip())
        verified_labels.append(gcap.strip())

    has_original_fb = any(t.get('is_original_fallback') for t in tiles)
    all_svg_tiles = all('svg_path' in t and t['svg_path'] is not None for t in tiles) and not has_original_fb
    if image_format == 'svg' and all_svg_tiles:
        comp_png = None
        comp_svg = output_dir / f'figure-{fid}-group-c{comp_attempt}.svg'
        comp_prv = prv_root / f'figure-{fid}-group-c{comp_attempt}.preview.png'
        eff_fmt = 'svg'
    elif image_format == 'svg':
        # Partial original-crop fallback cannot be purely vectorized without raster embedding.
        comp_png = output_dir / f'figure-{fid}-group-c{comp_attempt}.png'
        comp_svg = None
        comp_prv = None
        eff_fmt = 'png'
    elif image_format == 'png':
        comp_png = output_dir / f'figure-{fid}-group-c{comp_attempt}.png'
        comp_svg = None
        comp_prv = None
        eff_fmt = 'png'
    else:
        comp_png = output_dir / f'figure-{fid}-group-c{comp_attempt}.png'
        comp_svg = (output_dir / f'figure-{fid}-group-c{comp_attempt}.svg') if all_svg_tiles else None
        comp_prv = None
        eff_fmt = 'both' if comp_svg else 'png'

    renderer = renderer or render_fingerprint(font_path, disallow_hw, image_format=image_format)
    key = _definition_key(figure, figure, base, record['source_sha256'], renderer)
    key['tiles'] = [[tile['subfigure_id'], tile.get('label'), tile['is_original_fallback'],
                     sha256(tile.get('png_path') or tile.get('preview_png_path'))
                     if (tile.get('png_path') or tile.get('preview_png_path')) else None,
                     sha256(tile['svg_path']) if tile.get('svg_path') else None]
                    for tile in tiles]
    key['fallback'] = fallback
    prior_composite = record.get('previous_composite', {})
    previous = prior_composite.get('entry')
    previous, previous_base = reuse or (previous, base)
    accepted = _reuse_candidate(previous, key, figure['source_path'], previous_base, base,
                                output_dir, f'figure-{fid}-group-reused', preview_dir=prv_root)
    if accepted:
        if prior_composite.get('untouched_ids'):
            _verify_untouched_subfigures(base, prior_composite, {
                **accepted,
                'png_path': local_path(base, accepted['png_path']) if accepted.get('png_path') else None,
                'review_preview_path': (local_path(base, accepted['review_preview_path'])
                                        if accepted.get('review_preview_path') else None),
                'svg_path': local_path(base, accepted['svg_path']) if accepted.get('svg_path') else None,
                'internal_svg_path': (local_path(base, accepted['internal_svg_path'])
                                      if accepted.get('internal_svg_path') else None)})
            accepted['unchanged_regions_verified'] = list(prior_composite['untouched_ids'])
        if sub_svgs:
            accepted['subfigure_svgs'] = sub_svgs
        record['composite_attempts'] = [accepted]
        record.update(state='validated', validated=True, generated=True, failed=False)
        return
    comp_internal = None
    if comp_svg is None:
        # The vector composite every group PNG is rasterized from is kept as private work evidence.
        int_root = _resolve_preview_dir(base, output_dir, record.get('task_id', fid), preview_dir)
        comp_internal = int_root / f'figure-{fid}-group-c{comp_attempt}.internal.svg'
    comp = compose_group_tiles(tiles, comp_png, output_svg=comp_svg, preview_png=comp_prv,
                               layout=figure.get('layout'), font_path=font_path, outline_text=True,
                               internal_svg=comp_internal)

    # If this is a local repair, verify identity of untouched subfigures!
    prev_comp = record.get('previous_composite')
    if prev_comp and prev_comp.get('untouched_ids'):
        _verify_untouched_subfigures(base, prev_comp, {
            'png_path': comp_png, 'review_preview_path': comp_prv, 'svg_path': comp_svg,
            'internal_svg_path': comp_internal if comp_internal is not None and comp_internal.is_file() else None,
            'size': comp['size'], 'viewbox_size': comp.get('viewbox_size'),
            'subfigure_regions': comp['subfigure_regions'], 'subfigure_regions_svg': comp.get('subfigure_regions_svg')})
        comp['unchanged_regions_verified'] = list(prev_comp['untouched_ids'])

    methods = {sr['attempts'][-1]['drawing_method'] for sr in sub_recs if sr['state'] == 'validated'}
    method = 'hybrid' if len(methods) > 1 or partial_fallbacks else (next(iter(methods)) if methods else 'structured')
    comp_entry = {
        'attempt': comp_attempt,
        'image_format': eff_fmt,
        'reuse_key': key,
        'png_path': comp_png.relative_to(base).as_posix() if comp_png else None,
        'svg_path': comp_svg.relative_to(base).as_posix() if comp_svg else None,
        'source_sha256': record['source_sha256'],
        'drawing_method': method,
        'verified_labels': verified_labels,
        'size': comp['size'],
        'viewbox_size': comp.get('viewbox_size'),
        'subfigure_regions': comp['subfigure_regions'],
        'subfigure_regions_svg': comp.get('subfigure_regions_svg'),
        'contains_original_fallback': comp['contains_original_fallback'],
        'partial_fallbacks': partial_fallbacks,
        'validation_status': 'pending',
    }
    if comp_prv is not None:
        comp_entry['review_preview_path'] = comp_prv.relative_to(base).as_posix()
        comp_entry['review_preview_sha256'] = sha256(comp_prv)
    if comp_internal is not None and comp_internal.is_file():
        comp_entry['internal_svg_path'] = comp_internal.relative_to(base).as_posix()
        comp_entry['internal_svg_sha256'] = sha256(comp_internal)
    if 'png_sha256' in comp:
        comp_entry['png_sha256'] = comp['png_sha256']
    if comp.get('font_fallback') or any(
            sr['attempts'][-1].get('font_fallback') for sr in sub_recs if sr['state'] == 'validated'):
        comp_entry['font_fallback'] = True
    if 'svg_sha256' in comp:
        comp_entry['svg_sha256'] = comp['svg_sha256']
    if sub_svgs:
        comp_entry['subfigure_svgs'] = sub_svgs
    if 'unchanged_regions_verified' in comp:
        comp_entry['unchanged_regions_verified'] = comp['unchanged_regions_verified']
    record.setdefault('composite_attempts', []).append(comp_entry)
    record.update(state='awaiting_composite_validation', generated=True, failed=False)
    record.pop('composite_retry', None)


def generate(document, base, output_dir, *, mode=None, response=None, previous=None, font_path=None,
             image_fallback=None, redraw_strategy=None, disallow_handwriting_fallback=False, reuse_from=None,
             image_format='auto', preview_dir=None, enforce_key_facts=True, print_target='standalone',
             clean_fallback=False):
    if any('recipe' in (item.get('drawing') or {}) for f in figures(document)
           for item in f.get('subfigures') or [f]):
        document = materialize(deepcopy(document), isolate=True)
    automatic = previous.get('auto_format', False) if previous else image_format == 'auto'
    if previous and image_format == 'auto':
        image_format = previous.get('image_format', 'svg')
    if previous and mode is None and response is None:
        mode = previous['image_mode']
    if previous and redraw_strategy is None and response is None and mode == 'redraw':
        redraw_strategy = previous.get('redraw_strategy', 'faithful')
    choice = plan(document,mode=mode,response=response,redraw_strategy=redraw_strategy,image_format=image_format,
                  automatic=automatic)
    if choice['status']=='awaiting_confirmation':
        raise ValueError(choice['prompt'])
    strategy = strategy_for(choice['image_mode'], choice['redraw_strategy'] if response is not None else redraw_strategy, previous)
    if image_fallback is None:
        image_fallback = choice['image_fallback'] or (previous or {}).get('image_fallback')
    elif choice['image_fallback'] and image_fallback != choice['image_fallback']:
        raise ValueError('图片回退方式与回复冲突')
    fallback = fallback_choice(choice['image_mode'],image_fallback)
    image_format = choice['image_format']
    base, output_dir = Path(base).resolve(),Path(output_dir).resolve()
    if not output_dir.is_relative_to(base):
        raise ValueError('Keep generated figures inside the input directory')
    prv_dir = (_resolve_preview_dir(base, output_dir, choice['task_id'], preview_dir)
               if (image_format == 'svg' or (automatic and image_format == 'both')) and choice['image_mode'] == 'redraw' else None)
    ledger = {'schema_version':1,'auto_format':automatic,'task_id':choice['task_id'],'image_mode':choice['image_mode'],
              'drawing_plan': choice['drawing_plan'],
              'image_format':image_format,
              'image_fallback':fallback,
              'clean_fallback':bool(clean_fallback),
              'disallow_handwriting_fallback':bool(disallow_handwriting_fallback),
              'enforce_key_facts':bool(enforce_key_facts),
              'print_target': print_target if print_target in {'standalone', 'word'} else 'standalone',
              'output_dir':output_dir.relative_to(base).as_posix(),
              'text_hash':fingerprint(text_document(document)),'document':deepcopy(document),'records':[]}
    if prv_dir is not None:
        ledger['preview_dir'] = prv_dir.relative_to(base).as_posix()
    candidates = figures(document)
    renderer = render_fingerprint(font_path, disallow_handwriting_fallback, image_format=image_format) if choice['image_mode'] == 'redraw' else None
    ledger.update(redraw_strategy=strategy, asset_base=str(base), renderer=renderer, font_path=str(font_path) if font_path else None)
    reused_records, reuse_base = {}, base
    reused_defs = {}
    if reuse_from:
        old_ledger, reuse_base = load_reuse(reuse_from, base)
        if (old_ledger.get('image_mode') == choice['image_mode']
                and strategy_for(choice['image_mode'], previous=old_ledger) == strategy
                and old_ledger.get('print_target') == print_target
                and old_ledger.get('enforce_key_facts') == bool(enforce_key_facts)
                and old_ledger.get('image_fallback', 'placeholder') == fallback):
            reused_records = {r['figure_id']: r for r in old_ledger['records']}
            reused_defs = {f['figure_id']: f for f in figures(old_ledger['document'])}
    if previous:
        if (previous.get('renderer') is not None and previous['renderer'] != renderer
                or previous.get('disallow_handwriting_fallback', False) != bool(disallow_handwriting_fallback)):
            raise ValueError('Retry renderer or handwriting policy changed; start a new run with --reuse-from')
        if (previous.get('print_target', 'standalone') != print_target
                or previous.get('enforce_key_facts', False) != bool(enforce_key_facts)):
            raise ValueError('Retry validation context changed; start a new run')
        check_filled(deepcopy(previous), [], base)
        if (previous.get('task_id')!=ledger['task_id'] or previous.get('image_mode')!=ledger['image_mode']
                or previous.get('text_hash')!=ledger['text_hash']):
            raise ValueError('A retry cannot change task, mode or completed text')
        if previous.get('image_fallback','placeholder')!=fallback:
            raise ValueError('重试不能改变 image_fallback')
        old = {f['figure_id']: _strip_drawings(f) for f in figures(previous['document'])}
        new = {f['figure_id']: _strip_drawings(f) for f in candidates}
        for record in previous['records']:
            fid = record['figure_id']
            if record.get('composite_retry'):
                for definitions in (old, new):
                    definitions[fid].pop('layout', None)
        if old != new:
            raise ValueError('A correction cannot change source understanding or figure association')
        previous_defs = {f['figure_id']: f for f in figures(previous['document'])}
        allowed = set(previous.get('needs_retry', []))
        composite_targets = {r['figure_id'] for r in previous['records'] if r.get('composite_retry')}
        for figure in candidates:
            fid = figure['figure_id']
            old_figure = previous_defs[fid]
            if figure.get('drawing') != old_figure.get('drawing') and fid not in allowed:
                raise ValueError(f'{fid} is outside the retry targets')
            for before, after in zip(old_figure.get('subfigures', []), figure.get('subfigures', [])):
                sid = after['subfigure_id']
                if (before.get('drawing') != after.get('drawing')
                        and f'{fid}:{sid}' not in allowed and fid not in composite_targets):
                    raise ValueError(f'{fid}:{sid} is outside the retry targets')
    old_records = {r['figure_id']: r for r in previous['records']} if previous else {}
    for figure in candidates:
        fid = figure['figure_id']
        reusable = reused_records.get(fid, {})
        prior_def = reused_defs.get(fid, {})
        record = deepcopy(old_records.get(fid,{'figure_id':fid,'figure_type':figure['figure_type'],
            'source_page':figure['source_page'],'source_bbox':figure['source_bbox'],
            'parent_block_id':figure['parent_block_id'],'figure_group_id':figure.get('figure_group_id'),
            'detected':True,'classified':True,'understood':False,'redrawable':False,
            'generated':False,'validated':False,'failed':False,'attempts':[]}))
        ledger['records'].append(record)
        if ledger['image_mode']=='redraw' and skipped_photo(figure):
            try:
                source_hash = sha256(image_source(base,figure['source_path']))
                if record.get('source_sha256',source_hash)!=source_hash:
                    raise ValueError('Original figure changed during the task')
                record.update(state='skipped_photo',source_sha256=source_hash)
                key = _definition_key(figure, figure, base, source_hash, renderer)
                record.update(reuse_key=key, source_path=figure['source_path'])
                record['reused'] = fallback == 'original' and _reuse_original(
                    reusable, key, base, reuse_base, output_dir=output_dir, fid=fid, record=record)
            except (ValueError,KeyError,TypeError,OSError) as exc:
                record.update(state='failed',failed=True,reason=str(exc))
            continue
        if ledger['image_mode']=='ignore' or not (preservable(figure) if ledger['image_mode']=='preserve' else eligible(figure)):
            record.update(state='ignored')
            continue
        try:
            source = image_source(base,figure['source_path'])
            source_hash = sha256(source)
            if record.get('source_sha256',source_hash)!=source_hash:
                raise ValueError('Original figure changed during the task')
            record['source_sha256'] = source_hash
            if ledger['image_mode']=='preserve':
                key = _definition_key(figure, figure, base, source_hash, renderer)
                record.update(state='preserved', output_path=figure['source_path'],
                              source_path=figure['source_path'], reuse_key=key)
                record['reused'] = _reuse_original(reusable, key, base, reuse_base, output_dir=output_dir,
                                                   fid=fid, record=record)
                continue
            if record.get('state') in {'validated','failed'}:
                continue
            if figure.get('subfigures'):
                if ledger['drawing_plan'][fid]['preferred'] == 'fallback':
                    raise ValueError('Group cannot be reliably redrawn')
                record['is_group'] = True
                old_subs = {s['subfigure_id']: s for s in record.get('subfigures', [])}
                reuse_subs = {s['subfigure_id']: s for s in reusable.get('subfigures', [])}
                prior_subs = {s['subfigure_id']: s for s in prior_def.get('subfigures', [])}
                retry_subs = {s['subfigure_id']: s for s in previous_defs[fid].get('subfigures', [])} if previous else {}
                sub_records = []
                for sub in figure['subfigures']:
                    sid = sub['subfigure_id']
                    sr = deepcopy(old_subs.get(sid, {
                        'subfigure_id': sid, 'figure_type': sub['figure_type'],
                        'label': sub.get('label'), 'dependency_group': sub.get('dependency_group'),
                        'understood': False, 'redrawable': False,
                        'generated': False, 'validated': False, 'failed': False, 'attempts': [],
                    }))
                    if record.get('composite_retry') and retry_subs[sid].get('drawing') != sub.get('drawing'):
                        if len(sr['attempts']) >= MAX_ATTEMPTS:
                            raise ValueError(f'{fid}:{sid}: subfigure retry budget exhausted')
                        sr.update(state='needs_retry', validated=False, composite_child_retry=True)
                    old_source = prior_subs.get(sid, {}).get('source_path') or prior_def.get('source_path')
                    try:
                        candidate = _accepted_attempt(reuse_subs.get(sid))
                        if candidate and (not old_source or list(_verify_evidence(candidate, reuse_base, old_source))):
                            candidate = None
                        _generate_or_reuse(sub, sr, figure, base, output_dir, font_path, renderer,
                                           (candidate, reuse_base), route=ledger['drawing_plan'][f'{fid}:{sid}'],
                                           image_format=item_format(sub, image_format, automatic), preview_dir=prv_dir,
                                           enforce_key_facts=enforce_key_facts, print_target=print_target)
                    except (ValueError, KeyError, TypeError, OSError) as exc:
                        sr.update(state='failed', failed=True, reason=str(exc))
                    sub_records.append(sr)
                record['subfigures'] = sub_records
                if any(sr['state'] == 'awaiting_validation' for sr in sub_records):
                    record.update(state='awaiting_validation', understood=True, redrawable=True, generated=True, failed=False)
                elif any(sr['state'] == 'needs_retry' for sr in sub_records):
                    record.update(state='needs_retry', generated=False, failed=False,
                                  reason='; '.join(f'{sr["subfigure_id"]}: {sr.get("reason")}' for sr in sub_records if sr['state'] == 'needs_retry'))
                else:
                    candidate = _accepted_attempt(reusable, 'composite_attempts')
                    if candidate and list(_verify_evidence(candidate, reuse_base, prior_def['source_path'])):
                        candidate = None
                    _compose_group_if_ready(figure, record, base, output_dir, fallback,
                                            disallow_handwriting_fallback, font_path, renderer=renderer,
                                            reuse=(candidate, reuse_base) if candidate else None,
                                            image_format=image_format, preview_dir=prv_dir,
                                            clean_fallback=bool(clean_fallback))
            else:
                candidate = _accepted_attempt(reusable)
                if candidate and list(_verify_evidence(candidate, reuse_base, prior_def['source_path'])):
                    candidate = None
                _generate_or_reuse(figure, record, figure, base, output_dir, font_path, renderer,
                                   (candidate, reuse_base), route=ledger['drawing_plan'][fid],
                                   image_format=resolve_format([figure]) if automatic else image_format,
                                   preview_dir=prv_dir,
                                   enforce_key_facts=enforce_key_facts, print_target=print_target)
        except (ValueError,KeyError,TypeError,OSError) as exc:
            record.update(state='failed',failed=True,reason=str(exc))
    ledger.update(figure_activity(ledger))
    return ledger


def allowed_statuses(entry):
    return list(REVIEW_STATUSES[1:] if entry.get('font_fallback') else REVIEW_STATUSES)


class ReviewSubmissionError(ValueError):
    """A recoverable review submission failure, with an optional invalidated ledger."""

    def __init__(self, errors, *, ledger=None):
        self.errors = errors
        self.ledger = ledger
        super().__init__('; '.join(f"{e['figure_id']} {e['field']}: {e['reason']}" for e in errors))

    def payload(self):
        return {'kind': 'evidence_changed' if self.ledger is not None else 'invalid_review',
                'issues': self.errors}


def review_key(row):
    return (row.get('figure_id'), row.get('subfigure_id'), row.get('attempt'),
            row.get('scope') == 'group')


def _review_rows(ledger):
    """Yield the source, current attempt, and owning records for pending/accepted evidence."""
    definitions = {f['figure_id']: f for f in figures(ledger['document'])}
    for parent in ledger['records']:
        fid = parent['figure_id']
        definition = definitions[fid]
        source = definition.get('source_path')
        if parent.get('is_group'):
            sub_sources = {s['subfigure_id']: s.get('source_path') or source
                           for s in definition['subfigures']}
            for sub in parent['subfigures']:
                sid = sub['subfigure_id']
                if sub['state'] in {'awaiting_validation', 'validated'}:
                    entry = sub['attempts'][-1]
                    yield (fid, sid, entry['attempt'], False), sub_sources[sid], entry, sub, parent
            if parent['state'] in {'awaiting_composite_validation', 'validated'}:
                entry = parent['composite_attempts'][-1]
                yield (fid, None, entry['attempt'], True), source, entry, parent, parent
        elif parent['state'] in {'awaiting_validation', 'validated'}:
            entry = parent['attempts'][-1]
            yield (fid, None, entry['attempt'], False), source, entry, parent, parent


def review_groups(kind, group=False, hybrid=False):
    focus = '顺序、编号、裁切、跨图关系' if group else drawing_engine.PROFILE_FOCUS.get(kind, '结构与题意')
    if hybrid:
        focus += '、底图锚点、标注对齐'
    return {focus: ['scientific_meaning', 'connections', 'geometry', 'coordinates', 'arrow_directions'],
            '主体、标注与相对位置': ['subject_count', 'labels', 'relative_positions'],
            '黑白、完整性与杂项': ['black_white', 'completeness', 'no_unrelated_elements']}


def review_template(ledger):
    rows = []
    strategy = strategy_for(ledger['image_mode'], previous=ledger)
    profiles = ledger.get('drawing_plan')
    if profiles is None:
        profiles = drawing_plan(figures(ledger['document']), strategy, ledger.get('image_format', 'svg')) if strategy else {}
    for (fid, sid, attempt, group), source, entry, record, _ in _review_rows(ledger):
        if record['state'] == 'validated':
            continue
        review_png = entry.get('png_path') or entry.get('review_preview_path')
        row = {'figure_id': fid, 'attempt': attempt, 'reviewed_by': 'host_vision',
               'review_groups': review_groups(record.get('figure_type'), group, entry.get('drawing_method') == 'hybrid'),
               'status': None, 'notes': [], 'checks': dict.fromkeys(CHECKS),
               'allowed_statuses': allowed_statuses(entry),
               'view_files': {'source': source, 'png': review_png}}
        key = fid if sid is None else f'{fid}:{sid}'
        if key in profiles:
            row['drawing_profile'] = profiles[key]
        if sid is not None or group:
            row['subfigure_id'] = sid
        if group:
            row['scope'] = 'group'
        for name in ('source_sha256', 'png_sha256', 'svg_sha256', 'review_preview_sha256'):
            if name in entry:
                row[name] = entry[name]
        if entry.get('svg_path'):
            row['view_files']['svg'] = entry['svg_path']
        if entry.get('review_preview_path'):
            row['view_files']['review_preview'] = entry['review_preview_path']
        if entry.get('font_fallback'):
            row['font_fallback'] = True
            row['notes'].append('font_fallback: review status is capped at minor_issue')
        rows.append(row)
    return {'reviews': rows}


def _review_error(key, entry, field, reason):
    fid, sid, attempt, group = key
    return {'figure_id': f'{fid}:{sid}' if sid else fid, 'attempt': attempt,
            'scope': 'group' if group else 'figure', 'field': field, 'reason': reason,
            'allowed_statuses': allowed_statuses(entry)}


def _submission_checks(entry, row):
    checks = [
        ('source_sha256', True),
        ('png_sha256', 'png_sha256' in entry or bool(entry.get('png_path'))),
        ('svg_sha256', 'svg_sha256' in entry or bool(entry.get('svg_path'))),
        ('review_preview_sha256', 'review_preview_sha256' in entry or bool(entry.get('review_preview_path'))),
    ]
    yield from ((key, 'must match the ledger SHA-256') for key, required in checks
                if (required or key in row) and (not entry.get(key) or row.get(key) != entry.get(key)))
    if row.get('reviewed_by') != 'host_vision':
        yield 'reviewed_by', 'must attest host_vision comparison'
    if not isinstance(row.get('notes'), list):
        yield 'notes', 'must be a list'
    status, checks = row.get('status'), row.get('checks')
    if status not in allowed_statuses(entry):
        yield 'status', ('font_fallback requires minor_issue or a failing assessment'
                         if status == 'pass' else 'must name an allowed review status')
    if not isinstance(checks, dict) or set(checks) != set(CHECKS):
        yield 'checks', f'must contain exactly {len(CHECKS)} critical checks'
    else:
        for name, value in checks.items():
            if type(value) is not bool:
                yield f'checks.{name}', 'must be true or false'
            elif not value and status in ('pass', 'minor_issue'):
                yield f'checks.{name}', 'a failed critical check cannot pass'


def _verify_evidence(entry, base, source=None):
    files = [
        ('png_sha256', entry.get('png_path')),
        ('svg_sha256', entry.get('svg_path')),
        ('review_preview_sha256', entry.get('review_preview_path')),
        ('internal_svg_sha256', entry.get('internal_svg_path')),
    ]
    if source is not None:
        files.insert(0, ('source_sha256', source))
    for key, name in files:
        if key in entry or (name is not None):
            try:
                if key in entry and sha256(local_path(base, name)) == entry[key]:
                    continue
            except (ValueError, OSError):
                pass
            yield key, 'file missing or changed; restore the recorded bytes or regenerate from verified source'


def review_candidate(entry, review, base):
    if not isinstance(review, dict) or type(review.get('attempt')) is not int or review['attempt'] != entry['attempt']:
        raise ValueError('Review must identify the generated attempt')
    findings = [*_submission_checks(entry, review), *_verify_evidence(entry, base)]
    if findings:
        field, reason = findings[0]
        raise ValueError(f'{field}: {reason}')
    raster_rel = entry.get('png_path') or entry.get('review_preview_path')
    if raster_rel and not entry.get('contains_original_fallback'):
        check_black_white(local_path(base, raster_rel))
    if entry.get('svg_path'):
        safe_svg(local_path(base, entry['svg_path']))
    return review['status']


def check_filled(ledger, reviews, base):
    """Validate all rows before accepting any. Repeated accepted rows must agree with their saved receipt."""
    rows = reviews.get('reviews') if isinstance(reviews, dict) else reviews
    if not isinstance(rows, list):
        raise ReviewSubmissionError([_review_error((None, None, None, False), {}, 'reviews', 'must be a list')])
    current = {key: (source, entry, record, parent)
               for key, source, entry, record, parent in _review_rows(ledger)}
    submitted, errors = {}, []
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get('figure_id'), str)
                or (row.get('subfigure_id') is not None and not isinstance(row['subfigure_id'], str))
                or type(row.get('attempt')) is not int or row.get('scope') not in (None, 'group')):
            errors.append(_review_error((row.get('figure_id') if isinstance(row, dict) else None,
                                         None, None, False), {}, 'identity', 'invalid figure, scope or attempt'))
            continue
        key = review_key(row)
        match = current.get(key)
        if match is None or key in submitted:
            errors.append(_review_error(key, {}, 'identity', 'unknown, stale or duplicate review'))
            continue
        _, entry, record, _ = match
        if 'group_checks' in row:
            groups = review_groups(record.get('figure_type'), key[3], entry.get('drawing_method') == 'hybrid')
            answers = row['group_checks']
            checks = row.get('checks', {})
            if (not isinstance(answers, dict) or set(answers) != set(groups)
                    or any(type(value) is not bool for value in answers.values())
                    or not isinstance(checks, dict) or any(v is not None for v in checks.values())):
                errors.append(_review_error(key, entry, 'group_checks', 'Explicitly attest each group once'))
                continue
            row = dict(row, checks={field: answers[name] for name, fields in groups.items() for field in fields})
            row.pop('group_checks')
        submitted[key] = row
        errors.extend(_review_error(key, entry, field, reason)
                      for field, reason in _submission_checks(entry, row))
        if record['state'] == 'validated' and any(
                row.get(field) != entry.get('review', {}).get(field) for field in ('status', 'notes', 'checks')):
            errors.append(_review_error(key, entry, 'review', 'an accepted receipt cannot be rewritten'))
    if errors:
        raise ReviewSubmissionError(errors)

    invalid = []
    affected_groups = {}
    for key, (source, entry, record, parent) in current.items():
        changed = list(_verify_evidence(entry, base, source))
        if not changed and record['state'] == 'validated':
            receipt = entry.get('review')
            if not isinstance(receipt, dict) or review_key(receipt) != key:
                changed = [('review', 'stored review identity is invalid')]
            else:
                changed = list(_submission_checks(entry, receipt))
                if receipt.get('status') not in ACCEPTED:
                    changed.append(('status', 'stored review was never accepted'))
        if not changed:
            try:
                raster_rel = entry.get('png_path') or entry.get('review_preview_path')
                if raster_rel and not entry.get('contains_original_fallback'):
                    check_black_white(local_path(base, raster_rel))
                if entry.get('svg_path'):
                    safe_svg(local_path(base, entry['svg_path']))
            except (ValueError, OSError) as exc:
                changed = [('candidate', str(exc))]
        if changed:
            invalid.extend(_review_error(key, entry, field, reason) for field, reason in changed)
            entry['validation_status'] = 'evidence_changed'
            entry.pop('review', None)
            record['validated'] = False
            record['state'] = 'awaiting_composite_validation' if key[3] else 'awaiting_validation'
            if parent is not record:
                affected_groups[parent['figure_id']] = parent
    for parent in affected_groups.values():
        parent.update(state='awaiting_validation', validated=False)
        for composite in parent.get('composite_attempts', [])[-1:]:
            composite['validation_status'] = 'evidence_changed'
            composite.pop('review', None)
            parent['recheck_composite'] = True
    if invalid:
        ledger['status'] = 'awaiting_validation'
        ledger['pending_reviews'] = [f"{row['figure_id']}:{row['subfigure_id']}" if row.get('subfigure_id')
                                     else row['figure_id'] for row in review_template(ledger)['reviews']]
        raise ReviewSubmissionError(invalid, ledger=ledger)
    return submitted


def failed_figures(ledger):
    return [key for record in ledger['records']
            for key in ([record['figure_id']] if record.get('failed') else []) +
            [f"{record['figure_id']}:{sub['subfigure_id']}" for sub in record.get('subfigures', [])
             if sub.get('failed')]]


@stage("review_and_assembly")
def complete(ledger, reviews, base, *, font_path=None):
    ledger = deepcopy(ledger)
    base = Path(base).resolve()
    review_map = check_filled(ledger, reviews, base)
    pending, retries = [], []
    definitions = {f['figure_id']: f for f in figures(ledger['document'])}
    fallback = ledger.get('image_fallback', 'placeholder')
    disallow_hw = ledger.get('disallow_handwriting_fallback', False)
    image_format = normalize_image_format(ledger.get('image_format', 'svg'))
    if font_path is None:
        font_path = ledger.get('font_path')
    out_dir = local_path(base, ledger['output_dir']) if ledger.get('output_dir') else base / 'images'
    prv_dir = (local_path(base, ledger['preview_dir']) if ledger.get('preview_dir')
               else _resolve_preview_dir(base, out_dir, ledger['task_id']) if image_format == 'svg' else None)

    def apply(record, entry, key):
        fid, sid, _, _ = key
        label = f'{fid}:{sid}' if sid else fid
        row = review_map.get(key)
        if row is None:
            pending.append(label)
            return
        status = row['status']
        entry.update(validation_status=status, review=deepcopy(row))
        if status in ACCEPTED:
            record.update(state='validated', validated=True, failed=False)
        elif status == 'major_issue' and entry['attempt'] < MAX_ATTEMPTS:
            record.update(state='needs_retry', validated=False, reason='Visual review: ' + status)
            retries.append(label)
        else:
            record.update(state='failed', failed=True, validated=False, reason='Visual review: ' + status)

    for record in ledger['records']:
        fid = record['figure_id']
        state = record['state']
        if state == 'needs_retry' and (not record.get('is_group') or record.get('composite_retry') and not any(
                sub['state'] == 'needs_retry' for sub in record.get('subfigures', []))):
            retries.append(fid)
            continue
        if record.get('is_group'):
            if state in {'awaiting_validation', 'needs_retry', 'pending'}:
                for sub in record['subfigures']:
                    sid = sub['subfigure_id']
                    if sub['state'] == 'needs_retry':
                        retries.append(f'{fid}:{sid}')
                    elif sub['state'] == 'awaiting_validation':
                        entry = sub['attempts'][-1]
                        apply(sub, entry, (fid, sid, entry['attempt'], False))
                states = {sub['state'] for sub in record['subfigures']}
                if 'awaiting_validation' in states:
                    record['state'] = 'awaiting_validation'
                    continue
                if 'needs_retry' in states:
                    record['state'] = 'needs_retry'
                    continue
                try:
                    if record.pop('recheck_composite', False) and states == {'validated'}:
                        record['state'] = 'awaiting_composite_validation'
                    else:
                        _compose_group_if_ready(definitions[fid], record, base, out_dir, fallback, disallow_hw,
                                                font_path, renderer=ledger.get('renderer'),
                                                image_format=image_format, preview_dir=prv_dir,
                                                clean_fallback=bool(ledger.get('clean_fallback', False)))
                except (ValueError, OSError, KeyError, TypeError) as exc:
                    record.update(state='failed', failed=True, validated=False, reason=str(exc))
            if record['state'] == 'awaiting_composite_validation':
                entry = record['composite_attempts'][-1]
                apply(record, entry, (fid, None, entry['attempt'], True))
                if record['state'] == 'needs_retry':
                    record['composite_retry'] = True
        elif state == 'awaiting_validation':
            entry = record['attempts'][-1]
            apply(record, entry, (fid, None, entry['attempt'], False))
    ledger['pending_reviews'],ledger['needs_retry'] = pending,retries
    ledger['status'] = 'awaiting_validation' if pending else 'needs_retry' if retries else 'completed'
    ledger.update(figure_activity(ledger))
    if pending or retries: return None,ledger
    result = deepcopy(ledger['document'])
    result.pop('figure_task')
    records = {r['figure_id']:r for r in ledger['records']}
    blocks=[]
    ordinal=0
    used_fallback, fallback_errors = [], {}
    for block in result['blocks']:
        if block.get('type')!='image':
            blocks.append(block)
            continue
        record = records[block['figure_id']]
        if record['state']=='ignored': continue
        # Reader-facing order counts only positions that remain visible in the document.
        ordinal+=1
        fdef = definitions[record['figure_id']]
        if record['state'] in {'failed','skipped_photo'}:
            reason = 'photo' if record['state']=='skipped_photo' else 'failed'
            hw_blocked = (_handwriting_blocks_original(fdef, disallow_hw) or any(
                _handwriting_blocks_original(sub, disallow_hw) for sub in fdef.get('subfigures', [])))
            if fallback=='original' and not hw_blocked:
                try:
                    current = sha256(image_source(base,fdef['source_path']))
                    if not record.get('source_sha256') or current!=record['source_sha256']:
                        raise ValueError('原图在回退前被修改或无法核对')
                    block.pop('svg_path',None)
                    fb_meta = {'reason': reason, 'source_sha256': current}
                    if ledger.get('clean_fallback'):
                        clean_rel = Path(ledger.get('output_dir', '.')) / f'fallback-clean-{record["figure_id"]}.png'
                        clean_abs = base / clean_rel
                        cleaned = drawing_engine.clean_scan_image(image_source(base, fdef['source_path']), clean_abs,
                                                                  mode=_clean_mode(fdef), overwrite=True)
                        block['path'] = clean_rel.as_posix()
                        fb_meta.update(cleaned=True, cleaned_sha256=cleaned['sha256'])
                    elif record.get('output_path'):
                        copied = image_source(base, record['output_path'])
                        if sha256(copied) != current:
                            raise ValueError('Copied original figure changed')
                        block['path'] = record['output_path']
                    block['fallback'] = fb_meta
                    blocks.append(block)
                    used_fallback.append(record['figure_id'])
                    continue
                except (ValueError,OSError,KeyError) as exc:
                    fallback_errors[record['figure_id']] = str(exc)
            label = fdef.get('placeholder_label') or f'第{ordinal}张插图'
            text = f'[{label}（照片）：未重绘]' if reason=='photo' else f'[{label}：无法可靠重绘]'
            placeholder = {'type':'text','text':text,'layout':deepcopy(block.get('layout',{}))}
            # V1.0: keep the block id/role so question indexes and review gates still find the figure.
            for key in ('id','role'):
                if key in block: placeholder[key]=block[key]
            ph_meta = {'figure_id':record['figure_id'],'reason':reason}
            if hw_blocked and fallback == 'original':
                ph_meta['handwriting_blocked_original'] = True
            placeholder['figure_placeholder'] = ph_meta
            blocks.append(placeholder)
            continue
        if record['state']=='preserved':
            if record.get('output_path') != fdef['source_path'] and record.get('output_path'):
                image = image_source(base, record['output_path'])
                if sha256(image) != record['source_sha256']:
                    raise ValueError(f'{record["figure_id"]}: preserved copy changed')
                block['path'] = record['output_path']
            blocks.append(block)
        elif record['state']=='validated':
            entry = record['composite_attempts'][-1] if record.get('is_group') else record['attempts'][-1]
            eff_fmt = entry.get('image_format') or image_format
            if entry.get('png_path'):
                block['path'] = entry['png_path']
                if entry.get('svg_path'):
                    block['svg_path'] = entry['svg_path']
            elif entry.get('svg_path'):
                block['path'] = entry['svg_path']
                block['svg_path'] = entry['svg_path']
            else:
                raise ValueError(f'插图 {record["figure_id"]} 缺少可交付图像路径')
            block['redraw'] = {k: deepcopy(entry[k]) for k in ('source_sha256', 'drawing_method', 'review')}
            block['redraw']['image_format'] = eff_fmt
            width = (fdef.get('drawing') or {}).get('target_width_mm') or fdef.get('target_width_mm')
            if width is not None:
                block['redraw']['target_width_mm'] = width
            if entry.get('png_sha256'):
                block['redraw']['png_sha256'] = entry['png_sha256']
            if entry.get('verified_labels'):
                block['redraw']['verified_labels'] = deepcopy(entry['verified_labels'])
            for opt in ('svg_sha256', 'font_fallback', 'contains_original_fallback', 'partial_fallbacks',
                        'subfigure_svgs', 'subfigure_regions', 'subfigure_regions_svg',
                        'unchanged_regions_verified', 'viewbox_size'):
                if entry.get(opt):
                    block['redraw'][opt] = deepcopy(entry[opt])
            block['figure'] = {k:deepcopy(record[k]) for k in ('figure_id','source_page','source_bbox','parent_block_id','figure_type','figure_group_id')}
            if record.get('is_group'):
                block['figure']['subfigures'] = [
                    {'subfigure_id': sr['subfigure_id'], 'state': sr['state'], 'label': sr.get('label')}
                    for sr in record['subfigures']
                ]
            blocks.append(block)
        else:
            raise ValueError(f'插图 {record["figure_id"]} 处于未完成状态 {record["state"]}')
    if ledger['image_mode'] != 'ignore':
        required = {fid for fid, definition in definitions.items()
                    if (preservable(definition) if ledger['image_mode'] == 'preserve'
                        else eligible(definition) or skipped_photo(definition))}
        def positions(rows):
            return [fid for block in rows
                    if (fid := (block.get('figure_placeholder') or {}).get('figure_id')
                        or (block.get('figure_id') if block.get('type') == 'image' else None)) in required]
        before, after = positions(result['blocks']), positions(blocks)
        if before != after or set(after) != required:
            raise ValueError('Missing, duplicated or reordered teaching figures')
    result['blocks']=blocks
    manifest = []
    for record in ledger['records']:
        accepted = _accepted_attempt(record, 'composite_attempts' if record.get('is_group') else 'attempts') or {}
        fid = record['figure_id']
        manifest.append({'figure_id': fid, 'state': record['state'],
                         'format': accepted.get('image_format'),
                         'method': accepted.get('drawing_method', record['state']),
                         'fallback': ('original' if fid in used_fallback else
                                      'placeholder' if record['state'] in {'failed', 'skipped_photo'} else None),
                         'reason': fallback_errors.get(fid) or record.get('reason') or
                                   ('photo' if record['state'] == 'skipped_photo' else None),
                         'preview_reused': bool(accepted.get('preview_reused')),
                         'tiles': [{'id': sub['subfigure_id'], 'state': sub['state'],
                                    'method': (_accepted_attempt(sub) or {}).get('drawing_method'),
                                    'format': (_accepted_attempt(sub) or {}).get('image_format'),
                                    'reason': sub.get('reason')} for sub in record.get('subfigures', [])]})
    result['figure_processing']={'assets':manifest,'task_id':ledger['task_id'],'image_mode':ledger['image_mode'],
                                'image_format':image_format,'status':'completed',
                                 'redraw_strategy':strategy_for(ledger['image_mode'], previous=ledger),
                                'image_fallback':fallback,
                                'failed_figures':[r['figure_id'] for r in ledger['records'] if r['failed']],
                                'skipped_photos':[r['figure_id'] for r in ledger['records'] if r['state']=='skipped_photo'],
                                'fallback_figures':used_fallback}
    if ledger.get('drawing_plan'):
        result['figure_processing']['drawing_plan'] = deepcopy(ledger['drawing_plan'])
    if ledger.get('task_version'):
        result['figure_processing']['task_version'] = ledger['task_version']
    if fallback_errors:
        result['figure_processing']['fallback_errors']=fallback_errors
    return result,ledger


def prepare_repair(previous_ledger, base, output_dir, *, targets, updated_drawings=None,
                   fact_correction=None, font_path=None, updated_layouts=None, preview_dir=None):
    """Create a new task-version ledger repairing only specified figure/subfigure targets (V1.1 Section 5.2).

    - Untouched figures and untouched subfigures reuse their validated outputs directly without regenerating.
    - Targeted figure/subfigure(s) receive a fresh MAX_ATTEMPTS=2 budget.
    - Appearance repair locks understanding unchanged; fact_correction requires reason + evidence and increments fact_version.
    """
    if previous_ledger.get('status') != 'completed':
        raise ValueError('只能对已完成交付的台账发起局部返修')
    if not targets:
        raise ValueError('局部返修必须指定至少一个目标（figure_id 或 figure_id:subfigure_id）')
    updated_drawings = updated_drawings or {}
    updated_layouts = updated_layouts or {}
    if not (set(updated_drawings) | set(updated_layouts)) <= set(targets):
        raise ValueError('Patch may only change the requested repair targets')
    base, output_dir = Path(base).resolve(), Path(output_dir).resolve()
    if not output_dir.is_relative_to(base):
        raise ValueError('Keep generated figures inside the input directory')

    check_filled(deepcopy(previous_ledger), [], base)
    image_format = normalize_image_format(previous_ledger.get('image_format', 'svg'))
    enforce_key_facts = bool(previous_ledger.get('enforce_key_facts', False))
    print_target = previous_ledger.get('print_target', 'standalone')
    renderer = render_fingerprint(font_path, previous_ledger.get('disallow_handwriting_fallback', False),
                                  image_format=image_format)
    doc = deepcopy(previous_ledger['document'])
    fig_map = {f['figure_id']: f for f in doc['figure_task']['figures']}
    rec_map = {r['figure_id']: deepcopy(r) for r in previous_ledger['records']}

    # Parse targets into {fid: set_of_subids_or_None}
    parsed = {}
    for target in targets:
        fid, sep, sid = target.partition(':')
        if fid not in fig_map:
            raise ValueError(f'局部返修目标不存在：{target}')
        if sep:
            subs = {s['subfigure_id'] for s in fig_map[fid].get('subfigures', [])}
            if sid not in subs:
                raise ValueError(f'局部返修子图目标不存在：{target}')
            if fid in parsed and parsed[fid] is None:
                raise ValueError(f'Overlapping repair targets: {fid}, {target}')
            parsed.setdefault(fid, set()).add(sid)
        else:
            if fid in parsed:
                raise ValueError(f'Overlapping repair targets: {fid}')
            parsed[fid] = None

    if fact_correction is not None:
        if (not isinstance(fact_correction, dict)
                or not isinstance(fact_correction.get('reason'), str) or not fact_correction['reason'].strip()
                or not isinstance(fact_correction.get('evidence'), str) or not fact_correction['evidence'].strip()
                or not isinstance(fact_correction.get('updates'), dict) or not fact_correction['updates']):
            raise ValueError('事实纠正必须提供 reason、evidence 和 updates')
        for tkey in fact_correction['updates']:
            if tkey not in targets:
                raise ValueError(f'事实纠正目标 {tkey} 不在本次返修目标 {targets} 中')

    new_version = int(previous_ledger.get('task_version', 1)) + 1
    prv_dir = (_resolve_preview_dir(base, output_dir, f"{previous_ledger['task_id']}-v{new_version}", preview_dir)
               if (image_format == 'svg' or previous_ledger.get('auto_format') and image_format == 'both') and previous_ledger['image_mode'] == 'redraw' else None)
    new_ledger = {
        'auto_format': previous_ledger.get('auto_format', False),
        'schema_version': 1, 'asset_base': str(base), 'renderer': renderer,
        'font_path': str(font_path) if font_path else None,
        'task_id': previous_ledger['task_id'],
        'task_version': new_version,
        'parent_task_version': int(previous_ledger.get('task_version', 1)),
        'repaired_targets': list(targets),
        'image_mode': previous_ledger['image_mode'],
        'image_format': image_format,
        'redraw_strategy': strategy_for(previous_ledger['image_mode'], previous=previous_ledger),
        'image_fallback': previous_ledger.get('image_fallback', 'placeholder'),
        'disallow_handwriting_fallback': previous_ledger.get('disallow_handwriting_fallback', False),
        'clean_fallback': bool(previous_ledger.get('clean_fallback', False)),
        'enforce_key_facts': enforce_key_facts,
        'print_target': print_target,
        'output_dir': output_dir.relative_to(base).as_posix(),
        'text_hash': previous_ledger['text_hash'],
        'document': doc,
        'records': [],
    }
    if prv_dir is not None:
        new_ledger['preview_dir'] = prv_dir.relative_to(base).as_posix()
    if fact_correction is not None:
        new_ledger['fact_correction'] = {'reason': fact_correction['reason'], 'evidence': fact_correction['evidence'],
                                         'targets': sorted(fact_correction['updates'])}

    for figure in doc['figure_task']['figures']:
        fid = figure['figure_id']
        record = rec_map[fid]
        new_ledger['records'].append(record)
        if fid not in parsed:
            for item in [record, *record.get('subfigures', [])]:
                for field in ('attempts', 'composite_attempts'):
                    if _accepted_attempt(item, field):
                        item[field][-1]['reused'] = True
            continue  # Untouched figure: keep validated record verbatim

        sub_targets = parsed[fid]
        if record.get('is_group'):
            if fid in updated_drawings:
                raise ValueError('Patch group layout at the parent, or drawing at a named subfigure')
            if fid in updated_layouts:
                figure['layout'] = deepcopy(updated_layouts[fid])
            sub_targets = sub_targets or set()

            if not record.get('is_group'):
                raise ValueError(f'插图 {fid} 不是图组，不能按子图返修')
            prev_comp_entry = record['composite_attempts'][-1] if record.get('composite_attempts') else None
            untouched = [sr['subfigure_id'] for sr in record['subfigures']
                         if sr['subfigure_id'] not in sub_targets and (sr['state'] == 'validated' or sr.get('dependency_failed'))]
            if prev_comp_entry:
                record['previous_composite'] = {
                    'png_path': prev_comp_entry.get('png_path'),
                    'review_preview_path': prev_comp_entry.get('review_preview_path'),
                    'svg_path': prev_comp_entry.get('svg_path'),
                    'internal_svg_path': prev_comp_entry.get('internal_svg_path'),
                    'size': prev_comp_entry.get('size'),
                    'viewbox_size': prev_comp_entry.get('viewbox_size'),
                    'subfigure_regions': prev_comp_entry.get('subfigure_regions'),
                    'subfigure_regions_svg': prev_comp_entry.get('subfigure_regions_svg'),
                    'untouched_ids': untouched,
                    'entry': prev_comp_entry,
                }
            record['composite_attempts'] = []
            record.update(state='pending', validated=False, failed=False)
            sub_def_map = {s['subfigure_id']: s for s in figure['subfigures']}
            for sr in record['subfigures']:
                sid = sr['subfigure_id']
                if sid not in sub_targets:
                    if _accepted_attempt(sr):
                        if sr['state'] == 'validated':
                            _generate_or_reuse(sub_def_map[sid], sr, figure, base, output_dir, font_path, renderer,
                                               image_format=image_format, preview_dir=prv_dir,
                                               enforce_key_facts=enforce_key_facts, print_target=print_target)
                        sr['attempts'][-1]['reused'] = True
                    continue
                tkey = f'{fid}:{sid}'
                sdef = sub_def_map[sid]
                if fact_correction and tkey in fact_correction['updates']:
                    old_ver = int((sdef.get('understanding') or {}).get('fact_version', 1))
                    new_u = deepcopy(fact_correction['updates'][tkey])
                    new_u['fact_version'] = old_ver + 1
                    changes = list((sdef.get('understanding') or {}).get('fact_changes', []))
                    changes.append({'version': old_ver + 1, 'reason': fact_correction['reason'],
                                    'evidence': fact_correction['evidence'], 'target': tkey})
                    new_u['fact_changes'] = changes
                    sdef['understanding'] = new_u
                if tkey in updated_drawings:
                    sdef['drawing'] = deepcopy(updated_drawings[tkey])
                    materialize(doc, isolate=True)
                sr.update(state='pending', validated=False, failed=False, generated=False, attempts=[])
                sr.pop('reason', None)
                sr.pop('dependency_failed', None)
                try:
                    _generate_or_reuse(sdef, sr, figure, base, output_dir, font_path, renderer,
                                       image_format=item_format(sdef, image_format, new_ledger['auto_format']), preview_dir=prv_dir,
                                       enforce_key_facts=enforce_key_facts, print_target=print_target)
                except (ValueError, KeyError, TypeError, OSError) as exc:
                    sr.update(state='failed', failed=True, reason=str(exc))
            if any(sr['state'] == 'awaiting_validation' for sr in record['subfigures']):
                record['state'] = 'awaiting_validation'
            elif any(sr['state'] == 'needs_retry' for sr in record['subfigures']):
                record['state'] = 'needs_retry'
            else:
                _compose_group_if_ready(figure, record, base, output_dir, new_ledger['image_fallback'],
                                        new_ledger['disallow_handwriting_fallback'], font_path, renderer=renderer,
                                        image_format=image_format, preview_dir=prv_dir,
                                        clean_fallback=bool(new_ledger.get('clean_fallback', False)))
        else:
            if sub_targets or fid in updated_layouts:
                raise ValueError(f'{fid} is not a group')
            if fact_correction and fid in fact_correction['updates']:
                old_ver = int((figure.get('understanding') or {}).get('fact_version', 1))
                new_u = deepcopy(fact_correction['updates'][fid])
                new_u['fact_version'] = old_ver + 1
                changes = list((figure.get('understanding') or {}).get('fact_changes', []))
                changes.append({'version': old_ver + 1, 'reason': fact_correction['reason'],
                                'evidence': fact_correction['evidence'], 'target': fid})
                new_u['fact_changes'] = changes
                figure['understanding'] = new_u
            if fid in updated_drawings:
                figure['drawing'] = deepcopy(updated_drawings[fid])
                materialize(doc, isolate=True)
            record.update(state='pending', validated=False, failed=False, generated=False, attempts=[])
            record.pop('reason', None)
            try:
                _generate_or_reuse(figure, record, figure, base, output_dir, font_path, renderer,
                                   image_format=resolve_format([figure]) if new_ledger['auto_format'] else image_format,
                                   preview_dir=prv_dir,
                                   enforce_key_facts=enforce_key_facts, print_target=print_target)
            except (ValueError, KeyError, TypeError, OSError) as exc:
                record.update(state='failed', failed=True, reason=str(exc))
    new_ledger['drawing_plan'] = drawing_plan(figures(doc), new_ledger['redraw_strategy'], image_format,
                                              doc['figure_task'].get('host_image', 'unknown'),
                                              new_ledger['auto_format'])
    new_ledger.update(figure_activity(new_ledger))
    return new_ledger



def main():
    if hasattr(sys.stdout,'reconfigure'): sys.stdout.reconfigure(encoding='utf-8')
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    for command in ('plan','generate','complete'):
        p=sub.add_parser(command)
        p.add_argument('source',help='Reviewed document with host figure_task annotations')
        if command!='complete':
            p.add_argument('--image-mode',choices=['ignore','preserve','redraw'])
            p.add_argument('--image-format',choices=('auto', *IMAGE_FORMATS),default='auto')
            p.add_argument('--redraw-strategy',choices=STRATEGIES)
            p.add_argument('--response',help='Actual reply to the active image question')
        if command=='plan': p.add_argument('--text-output',help='Save independent text/formula/table result')
        elif command=='generate':
            p.add_argument('--output-dir',required=True)
            p.add_argument('--ledger',required=True)
            p.add_argument('--preview-dir',help='Optional internal preview directory outside output-dir')
            p.add_argument('--reuse-from')
            p.add_argument('--disallow-handwriting-fallback', action='store_true')
            p.add_argument('--clean-fallback', action='store_true',
                           help='Remove gray paper background and bleed-through from original fallback crops')
            p.add_argument('--enforce-key-facts', action='store_true', default=True, help='Always enabled')
            p.add_argument('--print-target', choices=('standalone', 'word'), default='standalone')
            p.add_argument('--previous',help='Reviewed ledger of the first failed attempt')
            p.add_argument('--font',help='Font supporting the original labels')
            p.add_argument('--review-template',help='Also write a review template with prefilled hashes and null judgements')
            p.add_argument('--image-fallback',choices=FALLBACKS,
                           help='redraw only: placeholder (default) or original crop for failed figures and photos')
        else:
            p.add_argument('--ledger',required=True)
            p.add_argument('--reviews',required=True)
            p.add_argument('--next-ledger',required=True)
            p.add_argument('--output',required=True)
    args=parser.parse_args()
    source=Path(args.source).resolve()
    document=json.loads(source.read_text(encoding='utf-8'))
    if args.command in {'plan', 'generate'} and any(
            'figure_file' in fig for fig in document.get('figure_task', {}).get('figures', [])):
        from pipeline import inline_figure_files
        inline_figure_files(document, source.parent)
    if args.command=='plan':
        result=plan(document,mode=args.image_mode,response=args.response,redraw_strategy=args.redraw_strategy,image_format=args.image_format)
        if args.text_output: write_json(args.text_output,text_document(document))
        print(json.dumps(result,ensure_ascii=False,indent=2))
    elif args.command=='generate':
        if Path(args.ledger).exists(): raise FileExistsError(args.ledger)
        if args.review_template and Path(args.review_template).exists(): raise FileExistsError(args.review_template)
        previous=json.loads(Path(args.previous).read_text(encoding='utf-8')) if args.previous else None
        ledger=generate(document,source.parent,args.output_dir,mode=args.image_mode,response=args.response,redraw_strategy=args.redraw_strategy,
                        previous=previous,font_path=args.font,image_fallback=args.image_fallback,
                        reuse_from=args.reuse_from, disallow_handwriting_fallback=args.disallow_handwriting_fallback,
                        image_format=args.image_format, preview_dir=args.preview_dir,
                        enforce_key_facts=args.enforce_key_facts, print_target=args.print_target,
                        clean_fallback=args.clean_fallback)
        write_json(args.ledger,ledger)
        if args.review_template: write_json(args.review_template,review_template(ledger))
        print(json.dumps({'ledger':args.ledger,'states':{r['figure_id']:r['state'] for r in ledger['records']}},ensure_ascii=False))
    else:
        if Path(args.next_ledger).exists() or Path(args.output).exists(): raise FileExistsError('Output already exists')
        if Path(args.output).resolve().parent!=source.parent:
            raise ValueError('Final JSON must stay beside the source to preserve image paths')
        ledger=json.loads(Path(args.ledger).read_text(encoding='utf-8'))
        if ledger['task_id']!=document['figure_task']['task_id'] or ledger['text_hash']!=fingerprint(text_document(document)):
            raise ValueError('Ledger does not match the current task')
        reviews=json.loads(Path(args.reviews).read_text(encoding='utf-8'))
        try:
            result,ledger=complete(ledger,reviews,source.parent)
        except ReviewSubmissionError as exc:
            if exc.ledger is not None:
                replace_atomic(args.next_ledger, exc.ledger)
            print(json.dumps(exc.payload(), ensure_ascii=False))
            sys.exit(1)
        replace_atomic(args.next_ledger, ledger)
        if result is not None: write_json(args.output,result)
        print(json.dumps({'status':ledger['status'],'needs_retry':ledger['needs_retry'],'pending_reviews':ledger['pending_reviews'],
                          'output':args.output if result is not None else None},ensure_ascii=False))


if __name__=='__main__': main()
