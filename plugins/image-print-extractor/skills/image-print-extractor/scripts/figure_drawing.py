"""Render host-understood diagrams as white/black SVG and PNG; never infer a scene."""
from copy import deepcopy
import functools
from io import BytesIO
import math
from pathlib import Path
import re
import xml.etree.ElementTree as ET
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps
from _common import sha256

SVG = 'http://www.w3.org/2000/svg'
ET.register_namespace('', SVG)
KINDS = {'line', 'polyline', 'polygon', 'circle', 'ellipse', 'rect', 'arc', 'curve', 'label'}
CHECKS = ('subject_count', 'connections', 'labels', 'arrow_directions', 'relative_positions',
          'geometry', 'coordinates', 'black_white', 'completeness', 'no_unrelated_elements', 'scientific_meaning')
# The host labels the source. These profiles guide drawing and host review,
# never replace the scene validator or attest that a fact was verified.
PROFILE_FOCUS = {
    'circuit': '端子、极性、串并联和原题错误接线',
    'geometry': '共线、角标、等量、虚实线和比例条件',
    'coordinates': '轴向、单位、刻度与关键点',
    'function': '坐标、趋势、定义域与交点',
    'wave': '周期、相位、轴向与振幅',
    'trajectory': '起终点、轨迹与运动方向',
    'motion': '参照物、运动方向、相对位置与状态',
    'force': '作用点、方向、支点、接触与约束',
    'optics': '光路、箭头、法线和成像位置',
    'apparatus': '装置连接、器材状态、量程、刻度与读数',
    'structure': '部件连接、接触和位置关系',
    'flowchart': '节点、分支和箭头方向',
    'biology': '层次、结构、指示线和标注',
    'illustration': '主体、动作、状态与相对关系',
    'photo': '可辨事实与遮挡，回退前核对手写内容',
}


def allows_generative(item):
    kind = item.get('figure_type')
    facts = item.get('understanding') or {}
    if kind != 'illustration' and item.get('allow_generative') is not True:
        return False
    if ('tube_depths' in facts or any(facts.get(k) for k in (
            'data_space', 'terminal_connections', 'state_checks', 'geometry', 'curves'))):
        return False
    if kind == 'force':
        layer = facts.get('overlay_facts')
        return bool(isinstance(layer, dict) and layer.get('arrows')
                    and all(not facts.get(k) or facts[k] == layer.get(k)
                            for k in ('arrows', 'labels', 'connections')))
    return kind in {'illustration', 'photo', 'apparatus', 'motion', 'structure', 'biology'}


def resolve_format(figures, requested='auto'):
    """Resolve before rendering. Persist only concrete formats in ledgers."""
    if requested != 'auto':
        return normalize_image_format(requested)
    items = [i for f in figures if f.get('relation') in ('main', 'supporting')
             for i in (f.get('subfigures') or [f])]
    host = [allows_generative(i) and not {'scene', 'recipe'} & set(i.get('drawing') or {})
            and not (i.get('drawing') or {}).get('tool_unavailable')
            and i.get('redrawable') is not False and not i.get('critical_uncertainty') for i in items]
    return ('png' if all(host) else 'both') if any(host) else 'svg'


def drawing_profile(item, strategy, image_format, host_image='unknown'):
    if host_image not in ('available', 'unavailable', 'unknown'):
        raise ValueError('Invalid figure_task.host_image')
    kind = item['figure_type']
    method = 'scene'
    if item.get('critical_uncertainty') or item.get('redrawable') is False:
        method = 'fallback'
    elif item.get('subfigures'):
        method = 'group'
    elif kind == 'photo' and not (item.get('simple_schematic') or item.get('allow_generative')):
        method = 'fallback'
    elif allows_generative(item):
        method = ('component_scene' if kind == 'apparatus' else 'scene') if image_format == 'svg' else 'scene_or_generated_png'
    elif kind in {'apparatus', 'circuit', 'structure', 'force'}:
        method = 'component_scene'
    elif kind not in PROFILE_FOCUS:
        method = 'review'
    drawing = item.get('drawing') or {}
    facts = item.get('understanding') or {}
    layered = bool(facts.get('overlay_facts')) or 'overlay' in drawing
    preferred, reason = method, 'exact_facts'
    alternatives = []
    if method in ('fallback', 'review', 'group'):
        reason = method
    elif drawing.get('tool_unavailable'):
        preferred, reason = 'fallback', 'host_unavailable'
    elif any(field in drawing for field in ('scene', 'recipe', 'recipe_error')):
        preferred, reason = ('component_scene' if method == 'component_scene' else 'scene'), 'provided_scene'
    elif method == 'scene_or_generated_png':
        if drawing.get('generated_png'):
            preferred, reason = ('hybrid' if layered else 'generative'), 'verify_attachment'
        elif host_image == 'unavailable':
            preferred, reason = 'scene', 'host_unavailable'
        else:
            preferred = 'host_image_generation'
            reason = 'host_available' if host_image == 'available' else 'check_capability'
            alternatives.append('scene')
    elif image_format == 'svg' and allows_generative(item):
        reason = 'vector_requested'
    if preferred not in ('fallback', 'review'):
        alternatives.append('configured_fallback')
    layers = ['source']
    if method == 'group':
        layers.extend(sub['subfigure_id'] for sub in item['subfigures'])
    elif preferred in ('generative', 'hybrid', 'host_image_generation'):
        layers.append('background')
        if layered:
            layers.extend(['registration', 'overlay'])
    elif preferred in ('scene', 'component_scene'):
        layers.append('scene')
    if facts.get('blank_regions'):
        layers.append('protected_blank')
    return {'strategy': strategy, 'method': method, 'preferred': preferred,
            'host_image': host_image, 'reason': reason, 'dependencies': layers, 'alternatives': alternatives,
            'focus': PROFILE_FOCUS.get(kind, '先确认图种和关键事实'),
            'layout': 'match_source' if strategy == 'faithful' else 'preserve_problem_facts'}


MIN_PNG = (200, 150)  # Smallest accepted figure PNG (width, height) in pixels.
MAX_SVG_BYTES = 5_000_000
STYLES = {'italic', 'upright'}
IMAGE_FORMATS = ('svg', 'png', 'both')


def normalize_image_format(image_format=None):
    fmt = 'svg' if image_format is None else str(image_format).strip().lower()
    if fmt not in IMAGE_FORMATS:
        raise ValueError(f'image_format 只能为 {IMAGE_FORMATS}，收到 {image_format!r}')
    return fmt
# Label typography (REQUIREMENTS 25.1): bundled OFL serif first, then system serif fonts, then the
# former sans-serif list as a flagged fallback. CJK runs keep the system CJK fonts.
FONT_DIR = Path(__file__).resolve().parent.parent / 'assets' / 'fonts'
SERIF_FONTS = {
    'upright': [FONT_DIR / 'STIXTwoText-Regular.ttf', 'C:/Windows/Fonts/times.ttf',
                '/usr/share/texmf/fonts/opentype/public/lm/lmroman10-regular.otf',
                '/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf',
                '/usr/share/fonts/truetype/liberation2/LiberationSerif-Regular.ttf'],
    'italic': [FONT_DIR / 'STIXTwoText-Italic.ttf', 'C:/Windows/Fonts/timesi.ttf',
               '/usr/share/texmf/fonts/opentype/public/lm/lmroman10-italic.otf',
               '/usr/share/fonts/truetype/liberation/LiberationSerif-Italic.ttf',
               '/usr/share/fonts/truetype/liberation2/LiberationSerif-Italic.ttf'],
}
SANS_FONTS = ['C:/Windows/Fonts/arial.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
              '/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf', 'DejaVuSans.ttf']
CJK_FONTS = [
    'C:/Windows/Fonts/msyh.ttc',
    'C:/Windows/Fonts/simsun.ttc',
    '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',
    '/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc',
    '/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc',
    '/usr/share/fonts/truetype/wqy/wqy-microhei.ttc',
    '/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf',
    '/System/Library/Fonts/Supplemental/Songti.ttc',
    '/System/Library/Fonts/STHeiti Light.ttc',
]
SVG_FONT_FAMILY = 'STIX Two Text,Times New Roman,Latin Modern Roman,Liberation Serif,Noto Sans CJK SC,Microsoft YaHei,serif'
# Multi-letter tokens that are set upright even though they are all letters (units, function names).
UPRIGHT_WORDS = {'cm', 'mm', 'km', 'kg', 'mL', 'ml', 'min', 'Pa', 'kPa', 'Hz', 'kW', 'kN', 'sin', 'cos', 'tan',
                 'lg', 'ln', 'log', 'max', 'const'}
ELEMENTS = {
    'H', 'He', 'Li', 'Be', 'B', 'C', 'N', 'O', 'F', 'Ne', 'Na', 'Mg', 'Al', 'Si', 'P', 'S', 'Cl', 'Ar',
    'K', 'Ca', 'Sc', 'Ti', 'V', 'Cr', 'Mn', 'Fe', 'Co', 'Ni', 'Cu', 'Zn', 'Ga', 'Ge', 'As', 'Se', 'Br', 'Kr',
    'Rb', 'Sr', 'Y', 'Zr', 'Nb', 'Mo', 'Tc', 'Ru', 'Rh', 'Pd', 'Ag', 'Cd', 'In', 'Sn', 'Sb', 'Te', 'I', 'Xe',
    'Cs', 'Ba', 'La', 'Ce', 'Pr', 'Nd', 'Pm', 'Sm', 'Eu', 'Gd', 'Tb', 'Dy', 'Ho', 'Er', 'Tm', 'Yb', 'Lu',
    'Hf', 'Ta', 'W', 'Re', 'Os', 'Ir', 'Pt', 'Au', 'Hg', 'Tl', 'Pb', 'Bi', 'Po', 'At', 'Rn',
    'Fr', 'Ra', 'Ac', 'Th', 'Pa', 'U', 'Np', 'Pu', 'Am', 'Cm', 'Bk', 'Cf', 'Es', 'Fm', 'Md', 'No', 'Lr',
    'Rf', 'Db', 'Sg', 'Bh', 'Hs', 'Mt', 'Ds', 'Rg', 'Cn', 'Nh', 'Fl', 'Mc', 'Lv', 'Ts', 'Og',
}
SUB_SCALE, SUB_SHIFT, SUP_SHIFT = .7, .25, -.4
TRANSFORM_RE = re.compile(
    r'^\s*(?:translate\(\s*[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[\s,]+[-+]?(?:\d+(?:\.\d*)?|\.\d+))?\s*\)\s*)?'
    r'(?:scale\(\s*[+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[\s,]+[+]?(?:\d+(?:\.\d*)?|\.\d+))?\s*\)\s*)?$'
)


def number(value):
    if type(value) not in {int, float} or not math.isfinite(value):
        raise ValueError('Coordinates and dimensions must be finite numbers')
    return float(value)


def point(value):
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError('A point must contain x and y')
    return tuple(number(v) for v in value)


def label_runs(element):
    if ('text' in element) == ('runs' in element):
        raise ValueError('A label needs exactly one of text or runs')
    from_text = 'text' in element
    runs = element.get('runs', [{'text': element.get('text'), 'script': 'normal'}])
    if not isinstance(runs, list) or not runs:
        raise ValueError('Label runs must not be empty')
    for run in runs:
        if (not isinstance(run, dict) or not isinstance(run.get('text'), str)
                or not run['text']
                or (not from_text and '\n' in run['text'])
                or (from_text and '\r' in run['text'])
                or run.get('script', 'normal') not in {'normal', 'sub', 'sup'}
                or run.get('style', 'upright') not in STYLES
                or set(run) - {'text', 'script', 'style'}):
            raise ValueError('Invalid label run')
    if from_text and any(not line for line in element['text'].split('\n')):
        raise ValueError('Multiline label must not contain empty lines')
    if element.get('style', 'upright') not in STYLES:
        raise ValueError('Label style must be italic or upright')
    # Content only: style is typography and never part of the source-label comparison.
    return [{'text': run['text'], 'script': run.get('script', 'normal')} for run in runs]


def auto_style(text):
    """Textbook convention: letter symbols italic; digits, units, punctuation and CJK upright."""
    stripped = text.strip()
    if not stripped or stripped in UPRIGHT_WORDS:
        return 'upright'
    if all(('A' <= c <= 'Z') or ('a' <= c <= 'z') or ('α' <= c <= 'ω') for c in stripped):
        return 'italic'
    return 'upright'


def _element_tokens(word):
    """Return IUPAC element tokens if word consists solely of element symbols, else None."""
    if not word or word in UPRIGHT_WORDS or not ('A' <= word[0] <= 'Z'):
        return None
    tokens = re.findall(r'[A-Z][a-z]?', word)
    if ''.join(tokens) != word or any(tok not in ELEMENTS for tok in tokens):
        return None
    return tokens


# Unambiguous textbook reagents made only of one-letter symbols; other letter pairs stay geometry labels.
PLAIN_FORMULAS = {'KI', 'KOH', 'KSCN'}


def looks_chemical(runs):
    """Element symbols stay upright. Recognised: two-letter IUPAC element symbols (Na, Cl, Fe),
    multi-element groups before a numeric subscript (CO2, SO4), or an element followed by a numeric
    subscript and another element (H2O, H2SO4, Ca(OH)2). Math/physics labels like v0t, R1+R2, x2+y,
    F1=F2, AB1 stay italic. Single-letter formulas such as O2 still need style: "upright"."""
    for index, run in enumerate(runs):
        text, script = run['text'], run.get('script', 'normal')
        if script == 'normal':
            for word in re.findall(r'[A-Za-z]+', text):
                tokens = _element_tokens(word)
                if word in PLAIN_FORMULAS or tokens and any(len(tok) == 2 for tok in tokens):
                    return True
            following = runs[index + 1] if index + 1 < len(runs) else None
            if (following and following.get('script', 'normal') == 'sub'
                    and following['text'].strip().isdigit()):
                cleaned = re.sub(r'^[\s\d()\[\]·]+|[\s()\[\]·]+$', '', text)
                tokens = _element_tokens(cleaned)
                if tokens and len(tokens) >= 2:
                    return True
        elif script == 'sub' and text.strip().isdigit() and 0 < index < len(runs) - 1:
            prev, nxt = runs[index - 1], runs[index + 1]
            if prev.get('script', 'normal') == 'normal' and nxt.get('script', 'normal') == 'normal':
                prev_tail = re.sub(r'[\s)\]]+$', '', prev['text'])
                nxt_head = re.sub(r'^[\s(\[·]+', '', nxt['text'])
                prev_match = re.search(r'[A-Za-z]+$', prev_tail)
                nxt_match = re.match(r'[A-Za-z]+', nxt_head)
                if prev_match and nxt_match and _element_tokens(prev_match[0]) and _element_tokens(nxt_match[0]):
                    return True
    return False


def label_styles(element):
    """Per-run style: run.style, else element.style, else the automatic convention."""
    runs = element.get('runs', [{'text': element.get('text')}])
    default = element.get('style') or ('upright' if looks_chemical(runs) else None)
    return [run.get('style') or default or auto_style(run['text']) for run in runs]


def samples(element):
    kind = element['kind']
    if kind in {'line', 'polyline', 'polygon'}:
        points = [point(p) for p in element['points']]
        return points + [points[0]] if kind == 'polygon' else points
    if kind == 'curve':
        p = [point(v) for v in element['points']]
        n_segs = (len(p) - 1) // 3
        steps = 160 if n_segs == 1 else 48
        pts = []
        for seg in range(n_segs):
            b0, b1, b2, b3 = p[seg * 3], p[seg * 3 + 1], p[seg * 3 + 2], p[seg * 3 + 3]
            start_i = 0 if seg == 0 else 1
            for i in range(start_i, steps + 1):
                t = i / steps
                pts.append(tuple(
                    (1 - t) ** 3 * b0[a] + 3 * (1 - t) ** 2 * t * b1[a]
                    + 3 * (1 - t) * t * t * b2[a] + t ** 3 * b3[a]
                    for a in (0, 1)
                ))
        return pts
    if kind in {'circle', 'ellipse', 'arc'}:
        x, y = point(element['center'])
        rx = number(element.get('radius', element.get('rx', 0)))
        ry = number(element.get('radius', element.get('ry', 0)))
        start, end = (number(element.get('start', 0)), number(element.get('end', 360)))
        return [(x + rx * math.cos(math.radians(start + (end - start) * i / 180)),
                 y + ry * math.sin(math.radians(start + (end - start) * i / 180))) for i in range(181)]
    if kind == 'rect':
        x, y = point(element['at'])
        w, h = number(element['width']), number(element['height'])
        return [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]
    return [point(element['at'])]


def arrow_triangle(points, width, start=False):
    tip, back = (points[0], points[1]) if start else (points[-1], points[-2])
    dx, dy = tip[0] - back[0], tip[1] - back[1]
    length = math.hypot(dx, dy)
    if length < 1e-8:
        raise ValueError('Arrow direction must not be zero')
    ux, uy = dx / length, dy / length
    size = max(7, width * 4)
    return [tip, (tip[0] - size * ux + size * .4 * uy, tip[1] - size * uy - size * .4 * ux),
            (tip[0] - size * ux - size * .4 * uy, tip[1] - size * uy + size * .4 * ux)]


def validate_scene(scene, understanding=None):
    if not isinstance(scene, dict) or set(scene) - {'width', 'height', 'elements', 'structure'}:
        raise ValueError('Unsupported scene field')
    w, h = number(scene['width']), number(scene['height'])
    if not (50 <= w <= 1200 and 50 <= h <= 1200):
        raise ValueError('Canvas dimensions must be between 50 and 1200')
    elements = scene['elements']
    if not isinstance(elements, list) or not 1 <= len(elements) <= 1000:
        raise ValueError('Scene must contain 1 to 1000 elements')
    ids = set()
    allowed = {'id', 'kind', 'object_id', 'points', 'center', 'radius', 'rx', 'ry', 'at', 'width',
               'height', 'start', 'end', 'fill', 'stroke_width', 'dash', 'arrow', 'text', 'runs',
               'size', 'anchor', 'label_id', 'connection', 'symbol', 'style', 'small', 'avoid_needle',
               'leader_for'}
    for element in elements:
        if not isinstance(element, dict) or set(element) - allowed:
            extra = sorted(set(element) - allowed) if isinstance(element, dict) else []
            raise ValueError(f'Unsupported drawing attribute {extra}; only black/white primitives are allowed')
        eid = element.get('id')
        if not isinstance(eid, str) or not eid or eid in ids:
            raise ValueError(f'Every drawing element must have a unique id（重复或无效：{eid!r}）')
        ids.add(eid)
        if 'symbol' in element and (element['symbol'] is not True or '/' not in eid
                                    or not (element['kind'] == 'label' or element.get('arrow', 'none') != 'none')):
            raise ValueError(f'元素 {eid}：symbol 只用于组件展开产生的固定文字或箭头，不能手写')
        kind = element['kind']
        if kind not in KINDS or element.get('fill', 'none') not in {'none', 'black', 'white'}:
            raise ValueError('Unsupported primitive or non-black/white fill')
        stroke = number(element.get('stroke_width', 1.5))
        if not .5 <= stroke <= 12:
            raise ValueError('Line width must be printable')
        if kind in {'line', 'polyline', 'polygon', 'curve'}:
            pts = element.get('points')
            minimum = 4 if kind == 'curve' else (3 if kind == 'polygon' else 2)
            if (not isinstance(pts, list) or not minimum <= len(pts) <= 2000
                    or kind == 'line' and len(pts) != 2
                    or kind == 'curve' and (len(pts) < 4 or (len(pts) - 1) % 3 != 0)):
                raise ValueError('Invalid primitive point count')
        if kind in {'circle', 'ellipse', 'arc'}:
            for key in (('radius',) if kind == 'circle' else ('rx', 'ry')):
                if not 0 < number(element[key]) <= 1200:
                    raise ValueError('Invalid radius')
        if kind == 'rect' and any(number(element[k]) <= 0 for k in ('width', 'height')):
            raise ValueError('Rectangle dimensions must be positive')
        if kind == 'arc' and not 0 < abs(number(element['end']) - number(element['start'])) <= 360:
            raise ValueError('Invalid arc span')
        arrow = element.get('arrow', 'none')
        if arrow not in {'none', 'start', 'end', 'both'} or arrow != 'none' and kind not in {'line', 'polyline', 'curve', 'arc'}:
            raise ValueError('Unsupported arrow')
        dash = element.get('dash', [])
        if not isinstance(dash, list) or len(dash) > 8 or any(not 0 < number(d) <= 100 for d in dash):
            raise ValueError('Invalid dash pattern')
        if kind == 'label':
            label_runs(element)
            if not 8 <= number(element.get('size', 18)) <= 72 or element.get('anchor', 'start') not in {'start', 'middle', 'end'}:
                raise ValueError('Invalid label size or anchor')
        base_pts = samples(element)
        pts = list(base_pts)
        if arrow in {'start', 'both'}:
            pts += arrow_triangle(base_pts, stroke, True)
        if arrow in {'end', 'both'}:
            pts += arrow_triangle(base_pts, stroke)
        margin = 0 if kind == 'label' else stroke / 2
        if any(not (margin <= x <= w - margin and margin <= y <= h - margin) for x, y in pts):
            box = [round(min(x for x, _ in pts) - margin, 1), round(min(y for _, y in pts) - margin, 1),
                   round(max(x for x, _ in pts) + margin, 1), round(max(y for _, y in pts) + margin, 1)]
            raise ValueError(f'Drawing would be clipped by the canvas：元素 {eid} 越界，外框 {box}，'
                             f'画布 {w:g}×{h:g}；可加 fit 或调整坐标')
    if understanding is not None:
        validate_structure(scene, understanding)
    return scene


UNDERSTANDING_META_KEYS = frozenset({
    'fact_version', 'fact_changes', 'stem_context', 'source_context',
    'evidence', 'design_allowances', 'uncertainties', 'verification_targets',
})


SEMANTIC_DIRECTIONS = {
    'right': (1.0, 0.0),
    'left': (-1.0, 0.0),
    'up': (0.0, -1.0),
    'down': (0.0, 1.0),
    'up_right': (1.0, -1.0),
    'up_left': (-1.0, -1.0),
    'down_right': (1.0, 1.0),
    'down_left': (-1.0, 1.0),
}


def _check_arrow_direction(ax, ay, spec):
    a_len = math.hypot(ax, ay)
    if a_len == 0:
        raise ValueError('Arrow direction differs from source')
    if isinstance(spec, str):
        if spec not in SEMANTIC_DIRECTIONS:
            raise ValueError(f'Unknown semantic arrow direction {spec!r}; use {sorted(SEMANTIC_DIRECTIONS)} or [dx, dy]')
        dx, dy = SEMANTIC_DIRECTIONS[spec]
        d_len = math.hypot(dx, dy)
        cos = (ax * dx + ay * dy) / (a_len * d_len)
        if cos < math.cos(math.radians(45)) - 1e-6:
            raise ValueError(f'Arrow direction differs from source (expected {spec})')
        return
    dx, dy = point(spec)
    if math.hypot(dx, dy) == 0 or ax * dx + ay * dy <= 0 or abs(ax * dy - ay * dx) > .02 * a_len * math.hypot(dx, dy):
        raise ValueError('Arrow direction differs from source')


def _structural_view(data):
    return {k: v for k, v in data.items() if k not in UNDERSTANDING_META_KEYS} if isinstance(data, dict) else data


def validate_structure(scene, expected):
    """Check declared source invariants plus actual labels/arrows/geometry; visual review is separate."""
    if not isinstance(expected, dict) or not expected.get('objects'):
        raise ValueError('A structured source understanding is required')
    actual_struct = scene.get('structure')
    if actual_struct != expected:
        if not isinstance(actual_struct, dict) or _structural_view(actual_struct) != _structural_view(expected):
            raise ValueError('Candidate structure differs from source understanding')
        # Any metadata key that IS present in scene.structure must still match expected
        for key in UNDERSTANDING_META_KEYS:
            if key in actual_struct and actual_struct[key] != expected.get(key):
                raise ValueError('Candidate structure differs from source understanding')
    objects = expected['objects']
    if not isinstance(objects, list) or any(not isinstance(o, dict) or not o.get('id') for o in objects):
        raise ValueError('Invalid source objects')
    ids = {o['id'] for o in objects}
    drawn = {e.get('object_id') for e in scene['elements']} - {None}
    if len(ids) != len(objects):
        raise ValueError('Object count or identity differs from source：原图理解中对象 id 重复')
    if drawn != ids:
        raise ValueError(f'Object count or identity differs from source：原图理解有而图中缺少 {sorted(ids - drawn)}；'
                         f'图中多出 {sorted(drawn - ids)}')
    for obj in objects:
        shapes = [e for e in scene['elements'] if e.get('object_id') == obj['id'] and e['kind'] != 'label']
        if obj.get('kind') == 'circle' and (not any(e['kind'] == 'circle' for e in shapes) or any(e['kind'] == 'ellipse' for e in shapes)):
            raise ValueError('A source circle must not become an ellipse')
        if obj.get('kind') == 'square' and not any(e['kind'] == 'rect' and abs(e['width'] - e['height']) <= .005 * max(e['width'], e['height']) for e in shapes):
            raise ValueError('A source square must preserve equal side lengths')
    by_id = {e['id']: e for e in scene['elements']}
    labels = expected.get('labels', [])
    # Fixed component text (meter letters, scale numbers) comes from component params, not source labels.
    actual_labels = [e for e in scene['elements'] if e['kind'] == 'label' and not e.get('symbol')]
    if len(labels) != len(actual_labels):
        wanted = sorted(str(label.get('id')) for label in labels)
        have = sorted(str(e.get('label_id')) for e in actual_labels)
        raise ValueError(f'Label count differs from source：原图理解 {len(labels)} 个，图中 {len(actual_labels)} 个；'
                         f'缺少 {sorted(set(wanted) - set(have))}，多出 {sorted(set(have) - set(wanted))}')
    for label in labels:
        matches = [e for e in actual_labels if e.get('label_id') == label['id']]
        if (len(matches) != 1 or matches[0].get('object_id') != label['target']
                or label_runs(matches[0]) != label_runs(label)):
            raise ValueError(f'Label content, script or target differs from source：标注 {label["id"]}')
    connections = expected.get('connections', [])
    for connection in connections:
        if not isinstance(connection, list) or len(connection) != 2 or not set(connection) <= ids:
            raise ValueError('Unknown connection endpoint')
    actual_connections = [e['connection'] for e in scene['elements'] if 'connection' in e]
    expected_pairs = sorted((str(c[0]), str(c[1])) for c in connections)
    actual_pairs = sorted(
        (str(c[0]), str(c[1])) if isinstance(c, list) and len(c) == 2 else (str(c),)
        for c in actual_connections
    )
    if expected_pairs != actual_pairs:
        missing = [list(c) for c in expected_pairs if expected_pairs.count(c) > actual_pairs.count(c)]
        extra = [list(c) for c in actual_pairs if actual_pairs.count(c) > expected_pairs.count(c)]
        raise ValueError(f'Connection topology differs from source：缺少 {missing}，多出 {extra}')
    arrows = expected.get('arrows', [])
    wanted = {a['element_id'] for a in arrows}
    have = {e['id'] for e in scene['elements'] if e.get('arrow', 'none') != 'none' and not e.get('symbol')}
    if wanted != have:
        raise ValueError(f'Arrow count differs from source：缺少 {sorted(wanted - have)}，多出 {sorted(have - wanted)}')
    for arrow in arrows:
        element = by_id[arrow['element_id']]
        pts = samples(element)
        if element.get('arrow') == 'both':
            if arrow.get('both') is not True:
                raise ValueError('Unexpected two-ended arrow')
            if isinstance(arrow.get('direction'), str) and arrow['direction'] not in SEMANTIC_DIRECTIONS:
                raise ValueError(f'Unknown semantic arrow direction {arrow["direction"]!r}')
        else:
            p, q = (pts[1], pts[0]) if element.get('arrow') == 'start' else (pts[-2], pts[-1])
            ax, ay = q[0] - p[0], q[1] - p[1]
            _check_arrow_direction(ax, ay, arrow['direction'])
    for relation in expected.get('geometry', []):
        a, b = [by_id[name] for name in relation['elements']]
        kind = relation['kind']
        if kind in {'parallel', 'perpendicular', 'equal_length'}:
            pa, pb = samples(a), samples(b)
            va = (pa[-1][0] - pa[0][0], pa[-1][1] - pa[0][1])
            vb = (pb[-1][0] - pb[0][0], pb[-1][1] - pb[0][1])
            la, lb = math.hypot(*va), math.hypot(*vb)
            if la * lb == 0:
                raise ValueError('Degenerate geometry')
            error = abs(va[0] * vb[1] - va[1] * vb[0]) / (la * lb) if kind == 'parallel' else abs(va[0] * vb[0] + va[1] * vb[1]) / (la * lb) if kind == 'perpendicular' else abs(la - lb) / max(la, lb)
            if error > .005:
                raise ValueError('Geometry invariant violated: ' + kind)
        else:
            raise ValueError('Unsupported automatic geometry relation; keep it in source facts and visual review')
    for curve in expected.get('curves', []):
        pts = samples(by_id[curve['element_id']])
        xd, yd = number(curve.get('x_direction', 1)), number(curve.get('y_direction', -1))
        if xd not in {-1, 1} or yd not in {-1, 1} or curve.get('trend') not in {'increasing', 'decreasing'}:
            raise ValueError('Unsupported automatic curve trend')
        sign = 1 if curve['trend'] == 'increasing' else -1
        if any((q[0] - p[0]) * xd < -.001 or (q[1] - p[1]) * yd * sign < -.001 for p, q in zip(pts, pts[1:])):
            raise ValueError('Curve trend differs from source')


@functools.lru_cache(maxsize=128)
def _truetype(path_str, size):
    font = ImageFont.truetype(path_str, size)
    return font, bytes(font.getmask('\U0010ffff'))


@functools.lru_cache(maxsize=32)
def _ttfont(path_str, font_index=0):
    from fontTools.ttLib import TTFont
    # Close lazily loaded font files on eviction and interpreter shutdown.
    tt = TTFont(path_str, fontNumber=font_index, lazy=True)
    import weakref
    weakref.finalize(tt, tt.reader.close)
    return tt, tt.getBestCmap() or {}, tt.getGlyphSet(), tt['hmtx'], tt['head'].unitsPerEm


def _load(candidates, size, text):
    for candidate in candidates:
        if not candidate:
            continue
        try:
            font, missing = _truetype(str(candidate), size)
            if any(not char.isspace() and bytes(font.getmask(char)) == missing for char in text):
                continue
            return font
        except OSError:
            continue
    return None


def _is_cjk(char):
    return ('\u2e80' <= char <= '\u9fff'
            or '\uf900' <= char <= '\ufaff'
            or '\uff00' <= char <= '\uffef'
            or '\u2460' <= char <= '\u24ff'
            or '\u2160' <= char <= '\u217f')


def pick_font(size, text, font_path=None, style='upright'):
    """Return (font, fallback). An explicit font_path is final and never falls back. Otherwise CJK
    text uses the system CJK fonts; other text uses the bundled/system serif of the wanted style and
    only then the sans-serif list, which is reported as fallback=True (REQUIREMENTS 25.1)."""
    if font_path:
        font = _load([font_path], size, text)
        if font is None:
            raise ValueError('No font supports the labels; provide --font (CJK labels need a CJK font)')
        return font, False
    if any(_is_cjk(char) for char in text):
        font = _load(CJK_FONTS, size, text)
        if font is None:
            raise ValueError('No font supports the labels; provide --font (CJK labels need a CJK font)')
        return font, False
    if style not in STYLES:
        raise ValueError('Label style must be italic or upright')
    font = _load(SERIF_FONTS[style], size, text)
    if font is not None:
        return font, False
    font = _load(SANS_FONTS, size, text)
    if font is None:
        raise ValueError('No font supports the labels; provide --font (CJK labels need a CJK font)')
    return font, True


def get_font(size, text, font_path=None, style='upright'):
    return pick_font(size, text, font_path, style)[0]


def _split_mixed_runs(runs, styles, explicit_element_style, font_path):
    """Split mixed CJK + ASCII/Greek runs so CJK stays upright CJK and Latin variables get serif italic."""
    if font_path is not None:
        return list(zip(runs, styles))
    expanded = []
    for run, style in zip(runs, styles):
        text = run['text']
        has_cjk = any(_is_cjk(c) for c in text)
        has_non_cjk = any(not _is_cjk(c) and not c.isspace() for c in text)
        if not (has_cjk and has_non_cjk):
            expanded.append((run, style))
            continue
        # Split contiguous CJK vs non-CJK fragments
        buf = [text[0]]
        cur_cjk = _is_cjk(text[0])
        parts = []
        for ch in text[1:]:
            ch_cjk = cur_cjk if ch.isspace() else _is_cjk(ch)
            if ch_cjk == cur_cjk:
                buf.append(ch)
            else:
                parts.append((cur_cjk, ''.join(buf)))
                buf = [ch]
                cur_cjk = _is_cjk(ch)
        parts.append((cur_cjk, ''.join(buf)))
        explicit_run = run.get('style') or explicit_element_style
        for is_cjk_part, seg in parts:
            sub_run = {**run, 'text': seg}
            if is_cjk_part:
                sub_style = 'upright'
            else:
                sub_style = explicit_run or ('upright' if looks_chemical([{'text': seg, 'script': run.get('script', 'normal')}]) else auto_style(seg))
            expanded.append((sub_run, sub_style))
    return expanded


def layout_label(element, font_path=None, scale=1):
    """Shared by render and canvas fitting: fonts, per-run x offsets, baseline shifts (in scaled pixels).
    Supports plain-text multiline labels via '\\n' while keeping single-line layout identical.
    Returns {'x', 'y', 'runs': [{'text','script','style','font','dx','dy','width'}], 'fallback'}."""
    x, y = point(element['at'])
    size = element.get('size', 18)
    anchor = element.get('anchor', 'start')
    anchor_frac = {'start': 0, 'middle': .5, 'end': 1}[anchor]
    if 'text' in element and '\n' in element['text']:
        line_texts = element['text'].split('\n')
        line_step = size * scale * 1.25
        laid, fallback = [], False
        explicit_style = element.get('style')
        for li, ltxt in enumerate(line_texts):
            sub_el = {'text': ltxt, 'at': element['at'], 'size': size, 'anchor': anchor}
            if explicit_style:
                sub_el['style'] = explicit_style
            sub_runs, sub_styles = label_runs(sub_el), label_styles(sub_el)
            pairs = _split_mixed_runs(sub_runs, sub_styles, explicit_style, font_path)
            line_laid, widths = [], []
            for run, style in pairs:
                run_size = max(1, round(size * scale))
                font, fell = pick_font(run_size, run['text'], font_path, style)
                fallback = fallback or fell
                w = font.getlength(run['text'])
                widths.append(w)
                line_laid.append({**run, 'style': style, 'font': font, 'width': w,
                                  'dy': li * line_step, 'line_index': li})
            cursor = x * scale - sum(widths) * anchor_frac
            for r in line_laid:
                r['dx'] = cursor
                cursor += r['width']
            laid.extend(line_laid)
        return {'x': x, 'y': y, 'size': size, 'runs': laid, 'fallback': fallback, 'multiline': True}
    runs, styles = label_runs(element), label_styles(element)
    pairs = _split_mixed_runs(runs, styles, element.get('style'), font_path)
    laid, fallback, widths = [], False, []
    for run, style in pairs:
        run_size = max(1, round(size * scale * (1 if run['script'] == 'normal' else SUB_SCALE)))
        font, fell = pick_font(run_size, run['text'], font_path, style)
        fallback = fallback or fell
        widths.append(font.getlength(run['text']))
        laid.append({**run, 'style': style, 'font': font, 'width': widths[-1],
                     'dy': 0 if run['script'] == 'normal' else size * scale * (SUB_SHIFT if run['script'] == 'sub' else SUP_SHIFT)})
    cursor = x * scale - sum(widths) * anchor_frac
    for run in laid:
        run['dx'] = cursor
        cursor += run['width']
    return {'x': x, 'y': y, 'size': size, 'runs': laid, 'fallback': fallback}


def _round_svg_path(d):
    return re.sub(r'-?\d+\.\d+', lambda m: f'{float(m.group(0)):.2f}'.rstrip('0').rstrip('.') or '0', d)


def _outline_run_paths(run, x_scene, y_scene, run_size_scene, pil_font, scale):
    """Extract crisp vector <path> d-strings for one laid-out label run using fonttools."""
    from fontTools.pens.svgPathPen import SVGPathPen
    from fontTools.pens.transformPen import TransformPen

    font_path = getattr(pil_font, 'path', None)
    if not font_path or not Path(font_path).is_file():
        return None
    tt, cmap, glyph_set, hmtx, upem = _ttfont(str(font_path), getattr(pil_font, 'index', 0) or 0)
    s = run_size_scene / upem
    text = run['text']
    cx = x_scene
    paths = []
    for idx, ch in enumerate(text):
        # Match Pillow's exact string advance placement while transforming glyph outlines.
        gx = x_scene + pil_font.getlength(text[:idx]) / scale
        gid = cmap.get(ord(ch))
        if gid is None or gid not in glyph_set:
            continue
        pen = SVGPathPen(glyph_set)
        tpen = TransformPen(pen, (s, 0, 0, -s, gx, y_scene))
        glyph_set[gid].draw(tpen)
        d = pen.getCommands()
        if d:
            paths.append(_round_svg_path(d))
    return paths


def _append_svg_label(parent, element, laid, scale, *, outline_text=True, elem_id=None):
    x, y, size = laid['x'], laid['y'], laid['size']
    attrs = {'fill': 'black', 'font-size': str(size), 'font-family': SVG_FONT_FAMILY,
             'text-anchor': element.get('anchor', 'start')}
    if elem_id:
        attrs['id'] = elem_id
    if outline_text:
        group_attrs = {'data-role': 'label'}
        if elem_id:
            group_attrs['id'] = elem_id
        if element.get('label_id'):
            group_attrs['data-label-id'] = str(element['label_id'])
        grp = ET.SubElement(parent, '{' + SVG + '}g', group_attrs)
        all_outlined = True
        pending_paths = []
        for run in laid['runs']:
            run_size = size * (1 if run['script'] == 'normal' else SUB_SCALE)
            run_x = run['dx'] / scale
            run_y = y + run['dy'] / scale
            paths = _outline_run_paths(run, run_x, run_y, run_size, run['font'], scale)
            if paths is None:
                all_outlined = False
                break
            pending_paths.extend(paths)
        if all_outlined:
            for d in pending_paths:
                ET.SubElement(grp, '{' + SVG + '}path', {'d': d, 'fill': 'black', 'fill-rule': 'nonzero'})
            return grp
        parent.remove(grp)
    text_attrs = {'x': str(x), 'y': str(y), 'fill': 'black', 'font-size': str(size),
                  'font-family': SVG_FONT_FAMILY, 'text-anchor': element.get('anchor', 'start')}
    if elem_id:
        text_attrs['id'] = elem_id
    text_el = ET.SubElement(parent, '{' + SVG + '}text', text_attrs)
    prev_line = None
    for run in laid['runs']:
        span_attrs = {'baseline-shift': {'normal': 'baseline', 'sub': 'sub', 'sup': 'super'}[run['script']],
                      'font-size': str(size * (1 if run['script'] == 'normal' else SUB_SCALE))}
        if run['style'] == 'italic':
            span_attrs['font-style'] = 'italic'
        if laid.get('multiline'):
            li = run.get('line_index', 0)
            if li != prev_line:
                span_attrs['x'] = str(x)
                span_attrs['y'] = str(round(y + run['dy'] / scale, 4))
                prev_line = li
        span = ET.SubElement(text_el, '{' + SVG + '}tspan', span_attrs)
        span.text = run['text']
    return text_el


def dashed_segments(points, dash):
    if not dash:
        return [points]
    result, index, remaining, visible = [], 0, dash[0], True
    for p, q in zip(points, points[1:]):
        length = math.dist(p, q)
        if not length:
            continue
        offset = 0
        while offset < length - 1e-8:
            step = min(remaining, length - offset)
            if visible:
                result.append([(p[0] + (q[0] - p[0]) * offset / length, p[1] + (q[1] - p[1]) * offset / length),
                               (p[0] + (q[0] - p[0]) * (offset + step) / length, p[1] + (q[1] - p[1]) * (offset + step) / length)])
            offset += step
            remaining -= step
            if remaining < 1e-8:
                index = (index + 1) % len(dash)
                remaining, visible = dash[index], not visible
    return result


def _draw_scene_raster(scene, scale, font_path, *, supersample=3):
    """Render an already-expanded & validated scene onto a crisp anti-aliased neutral-gray RGB Image."""
    w, h = scene['width'], scene['height']
    out_w, out_h = round(w * scale), round(h * scale)
    ss = max(1, int(supersample))
    rs = scale * ss
    canvas = Image.new('L', (out_w * ss, out_h * ss), 255)
    draw = ImageDraw.Draw(canvas)

    def scaled(pts):
        return [(round(x * rs), round(y * rs)) for x, y in pts]

    font_fallback = False
    for element in scene['elements']:
        kind, pts = element['kind'], samples(element)
        stroke = element.get('stroke_width', 1.5)
        if kind == 'label':
            laid = layout_label(element, font_path, rs)
            font_fallback = font_fallback or laid['fallback']
            y = laid['y']
            for run in laid['runs']:
                origin = (run['dx'], y * rs + run['dy'])
                box = draw.textbbox(origin, run['text'], font=run['font'], anchor='ls')
                if box[0] < 0 or box[1] < 0 or box[2] > canvas.width or box[3] > canvas.height:
                    raise ValueError(f'Label would be clipped; enlarge canvas or move the label：元素 {element["id"]}，'
                                     f'外框 {[round(v / rs, 1) for v in box]}，画布 {w:g}×{h:g}')
                draw.text(origin, run['text'], font=run['font'], fill=0, anchor='ls')
            continue
        if kind in {'polygon', 'rect', 'circle', 'ellipse'} and element.get('fill', 'none') != 'none':
            fill_l = 0 if element['fill'] == 'black' else 255
            draw.polygon(scaled(pts), fill=fill_l)
        paths = dashed_segments(pts, element.get('dash', []))
        line_w = max(1, round(stroke * rs))
        for path in paths:
            draw.line(scaled(path), fill=0, width=line_w, joint='curve')
        for start in ([True, False] if element.get('arrow') == 'both'
                      else [True] if element.get('arrow') == 'start'
                      else [False] if element.get('arrow') == 'end' else []):
            triangle = arrow_triangle(pts, stroke, start)
            draw.polygon(scaled(triangle), fill=0)
    if ss > 1:
        canvas = canvas.resize((out_w, out_h), Image.Resampling.BOX)
    return canvas.convert('RGB'), font_fallback


def _build_svg_tree(scene, font_path, *, outline_text=True):
    w, h = scene['width'], scene['height']
    root = ET.Element('{' + SVG + '}svg', {'width': str(w), 'height': str(h), 'viewBox': f'0 0 {w} {h}'})
    ET.SubElement(root, '{' + SVG + '}rect', {'width': '100%', 'height': '100%', 'fill': 'white'})
    check_draw = ImageDraw.Draw(Image.new('L', (1, 1)))
    check_scale = 4
    font_fallback = False
    for element in scene['elements']:
        kind, pts = element['kind'], samples(element)
        stroke = element.get('stroke_width', 1.5)
        if kind == 'label':
            laid = layout_label(element, font_path, check_scale)
            font_fallback = font_fallback or laid['fallback']
            y = laid['y']
            for run in laid['runs']:
                origin = (run['dx'], y * check_scale + run['dy'])
                box = check_draw.textbbox(origin, run['text'], font=run['font'], anchor='ls')
                if box[0] < 0 or box[1] < 0 or box[2] > w * check_scale or box[3] > h * check_scale:
                    raise ValueError(f'Label would be clipped; enlarge canvas or move the label：元素 {element["id"]}，'
                                     f'外框 {[round(v / check_scale, 1) for v in box]}，画布 {w:g}×{h:g}')
            _append_svg_label(root, element, laid, check_scale, outline_text=outline_text, elem_id=element['id'])
            continue
        attrs = {'id': element['id'], 'fill': element.get('fill', 'none'), 'stroke': 'black',
                 'stroke-width': str(stroke), 'stroke-linejoin': 'round', 'stroke-linecap': 'round'}
        if element.get('dash'):
            attrs['stroke-dasharray'] = ' '.join(map(str, element['dash']))
        if kind == 'curve':
            p = [point(v) for v in element['points']]
            segs = []
            for seg in range((len(p) - 1) // 3):
                c1, c2, c3 = p[seg * 3 + 1], p[seg * 3 + 2], p[seg * 3 + 3]
                segs.append(f'C {c1[0]} {c1[1]} {c2[0]} {c2[1]} {c3[0]} {c3[1]}')
            attrs['d'] = f'M {p[0][0]} {p[0][1]} ' + ' '.join(segs)
            ET.SubElement(root, '{' + SVG + '}path', attrs)
        elif kind in {'circle', 'ellipse'}:
            x, y = point(element['center'])
            attrs.update(cx=str(x), cy=str(y))
            if kind == 'circle':
                attrs['r'] = str(element['radius'])
            else:
                attrs.update(rx=str(element['rx']), ry=str(element['ry']))
            ET.SubElement(root, '{' + SVG + '}' + kind, attrs)
        else:
            attrs['points'] = ' '.join(f'{x},{y}' for x, y in pts)
            ET.SubElement(root, '{' + SVG + '}' + ('polygon' if kind == 'polygon' else 'polyline'), attrs)
        for start in ([True, False] if element.get('arrow') == 'both'
                      else [True] if element.get('arrow') == 'start'
                      else [False] if element.get('arrow') == 'end' else []):
            triangle = arrow_triangle(pts, stroke, start)
            ET.SubElement(root, '{' + SVG + '}polygon',
                          {'points': ' '.join(f'{x},{y}' for x, y in triangle), 'fill': 'black'})
    return root, font_fallback


def _png_scale(w, h, scale, target_width_mm=None):
    """Integer px-per-unit: >= scale, >= MIN_PNG and >= the print width (default 80 mm) at 300 dpi."""
    width_mm = number(target_width_mm) if target_width_mm is not None else SINGLE_PRINT_WIDTH_MM
    req_px = math.ceil(width_mm / 25.4 * 300)
    return max(scale, math.ceil(MIN_PNG[0] / w), math.ceil(MIN_PNG[1] / h), math.ceil(req_px / w))


from figure_accel import stage


@stage("render")
def render(scene, svg_path=None, png_path=None, *, preview_png_path=None, understanding=None, scale=3,
           font_path=None, outline_text=True, target_width_mm=None, _expanded=False):
    """Expand & validate once, then emit SVG and/or supersampled PNG from the single expanded scene."""
    if svg_path is None and png_path is None and preview_png_path is None:
        raise ValueError('At least one of svg_path, png_path or preview_png_path must be specified')
    from figure_components import expand_scene
    if not _expanded:
        scene = expand_scene(scene, understanding=understanding, font_path=font_path)
    scene = deepcopy(validate_scene(scene, understanding))
    if type(scale) is not int or not 2 <= scale <= 6:
        raise ValueError('PNG scale must be 2 to 6')
    w, h = scene['width'], scene['height']
    # Small valid canvases are upscaled to reach MIN_PNG; explicit target_width_mm honours >= 300 DPI.
    eff_scale = _png_scale(w, h, scale, target_width_mm)

    svg_p = Path(svg_path) if svg_path is not None else None
    png_p = Path(png_path) if png_path is not None else None
    prv_p = Path(preview_png_path) if preview_png_path is not None else None
    targets = [p for p in (svg_p, png_p, prv_p) if p is not None]
    if len({p.resolve() for p in targets}) != len(targets):
        raise FileExistsError('Drawing outputs must be separate new files')
    for p in targets:
        if p.exists():
            raise FileExistsError(f'Drawing output already exists: {p}')

    result = {'viewbox_size': [w, h]}
    font_fallback = False
    created = []
    try:
        if svg_p is not None:
            root, svg_fb = _build_svg_tree(scene, font_path, outline_text=outline_text)
            font_fallback = font_fallback or svg_fb
            svg_p.parent.mkdir(parents=True, exist_ok=True)
            svg_bytes = ET.tostring(root, encoding='utf-8', xml_declaration=True)
            safe_svg_bytes(svg_bytes)
            with svg_p.open('xb') as stream:
                created.append(svg_p)
                stream.write(svg_bytes)
            result['svg_sha256'] = sha256(svg_p)

        if png_p is not None or prv_p is not None:
            image, ras_fb = _draw_scene_raster(scene, eff_scale, font_path, supersample=3)
            font_fallback = font_fallback or ras_fb
            dpi = 100 * eff_scale
            for dst in (png_p, prv_p):
                if dst is None:
                    continue
                dst.parent.mkdir(parents=True, exist_ok=True)
                with dst.open('xb') as stream:
                    created.append(dst)
                    image.save(stream, format='PNG', dpi=(dpi, dpi))
            if png_p is not None:
                result['png_sha256'] = sha256(png_p)
            result['size'] = list(image.size)
    except Exception:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    if font_fallback:
        result['font_fallback'] = True  # serif fonts unavailable; review may not pass as 'pass'
    return result


def render_to_png_bytes(scene, *, understanding=None, scale=3, font_path=None, target_width_mm=None, _expanded=False):
    """In-memory PNG rasterization from a validated scene (zero disk PNG side effects)."""
    from figure_components import expand_scene
    if not _expanded:
        scene = expand_scene(scene, understanding=understanding, font_path=font_path)
    scene = deepcopy(validate_scene(scene, understanding))
    w, h = scene['width'], scene['height']
    eff_scale = _png_scale(w, h, scale, target_width_mm)
    image, _ = _draw_scene_raster(scene, eff_scale, font_path, supersample=3)
    buf = BytesIO()
    dpi = 100 * eff_scale
    image.save(buf, format='PNG', dpi=(dpi, dpi))
    return buf.getvalue()


def check_black_white(path):
    """Verify opaque, pure-white-background, strictly neutral-gray/black PNG (allows AA gray edges)."""
    with Image.open(path) as image:
        if image.format != 'PNG' or image.width < MIN_PNG[0] or image.height < MIN_PNG[1]:
            raise ValueError('Expected a sufficiently large PNG')
        rgba = image.convert('RGBA')
        r, g, b, a = rgba.split()
        if a.getextrema() != (255, 255):
            raise ValueError('Figure must be opaque pure white and black')
        if ImageChops.difference(r, g).getbbox() is not None or ImageChops.difference(r, b).getbbox() is not None:
            raise ValueError('Figure must be opaque pure white and black')
        hist = r.histogram()
        total = image.width * image.height
        white_ratio = hist[255] / total
        black_pixels = sum(hist[:33])
        mid_gray_ratio = sum(hist[64:224]) / total
        if white_ratio < 0.70 or mid_gray_ratio >= 0.25:
            raise ValueError('Figure must be opaque pure white and black')
        if black_pixels == 0:
            raise ValueError('Figure must contain both white background and black content')
    return True


def validate_redraw_metadata(block):
    data = block.get('redraw')
    if not isinstance(data, dict):
        raise ValueError('Invalid redraw metadata')
    review = data.get('review', {})
    checks = review.get('checks', {})
    if (review.get('status') not in {'pass', 'minor_issue'} or review.get('reviewed_by') != 'host_vision'
            or set(checks) != set(CHECKS) or any(v is not True for v in checks.values())):
        raise ValueError('Redrawn images require a complete passing host visual review')

    def _valid_hex(val):
        return isinstance(val, str) and len(val) == 64 and all(c in '0123456789abcdef' for c in val)

    img_fmt = data.get('image_format')
    if img_fmt not in (None, *IMAGE_FORMATS):
        raise ValueError('Invalid redraw image_format')
    src = data.get('source_sha256')
    if not _valid_hex(src) or review.get('source_sha256') != src:
        raise ValueError('Redraw review must bind source and generated hashes')

    need_png = img_fmt in {'png', 'both'} or img_fmt is None
    need_svg = img_fmt in {'svg', 'both'} or bool(block.get('svg_path'))
    if need_png:
        png_h = data.get('png_sha256')
        if not _valid_hex(png_h) or review.get('png_sha256') != png_h:
            raise ValueError('Redraw review must bind source and generated hashes')
    if need_svg:
        svg_h = data.get('svg_sha256')
        if not _valid_hex(svg_h) or review.get('svg_sha256') != svg_h:
            raise ValueError('SVG review hash is missing or mismatched')


def safe_svg_bytes(data):
    if len(data) > MAX_SVG_BYTES or b'<!' in data:
        raise ValueError('SVG declarations and external entities are forbidden')
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise ValueError('Invalid SVG XML') from exc
    tags = {'svg', 'g', 'rect', 'polygon', 'polyline', 'path', 'circle', 'ellipse', 'line', 'text', 'tspan'}
    attrs = {'width', 'height', 'viewBox', 'fill', 'fill-rule', 'stroke', 'stroke-width', 'stroke-linejoin',
             'stroke-linecap', 'stroke-dasharray', 'id', 'points', 'd', 'cx', 'cy', 'r', 'rx', 'ry',
             'x', 'y', 'x1', 'y1', 'x2', 'y2', 'transform', 'font-size', 'font-family', 'text-anchor',
             'baseline-shift', 'font-style', 'data-subfigure-id', 'data-label-id', 'data-role'}
    if root.tag != '{' + SVG + '}svg':
        raise ValueError('Expected SVG root')
    vb = root.get('viewBox')
    if vb is not None:
        parts = vb.split()
        if len(parts) != 4:
            raise ValueError('Invalid SVG viewBox')
        vals = [float(v) for v in parts]
        if any(not math.isfinite(v) for v in vals) or vals[2] <= 0 or vals[3] <= 0:
            raise ValueError('Invalid SVG viewBox dimensions')
    seen_ids = set()
    for element in root.iter():
        if element.tag not in {'{' + SVG + '}' + tag for tag in tags} or set(element.attrib) - attrs:
            raise ValueError('SVG supports only local inert drawing primitives')
        eid = element.get('id')
        if eid is not None:
            if not eid or eid in seen_ids:
                raise ValueError(f'Duplicate or empty SVG element id: {eid!r}')
            seen_ids.add(eid)
        for attribute in ('stroke', 'fill'):
            if element.get(attribute, 'none') not in {'black', 'white', 'none'}:
                raise ValueError('SVG must use only black and white')
        if 'fill-rule' in element.attrib and element.attrib['fill-rule'] not in {'nonzero', 'evenodd'}:
            raise ValueError('Unsupported SVG fill-rule')
        if 'transform' in element.attrib:
            tr = element.attrib['transform']
            if not TRANSFORM_RE.fullmatch(tr):
                raise ValueError('SVG transform only allows translate and uniform scale')
            m_scale = re.search(r'scale\(([^)]+)\)', tr)
            if m_scale:
                nums = [float(v) for v in re.split(r'[\s,]+', m_scale.group(1).strip()) if v]
                if not nums or any(v <= 0 for v in nums) or (len(nums) == 2 and abs(nums[0] - nums[1]) > 1e-6) or len(nums) > 2:
                    raise ValueError('Non-uniform or non-positive SVG scale is forbidden')
    return root


def safe_svg(path):
    safe_svg_bytes(Path(path).read_bytes())
    return path


def _svg_dimensions(svg_path):
    root = ET.fromstring(Path(svg_path).read_bytes())
    vb = root.get('viewBox')
    if vb:
        parts = [float(v) for v in vb.split()]
        if len(parts) == 4 and parts[2] > 0 and parts[3] > 0:
            return parts[2], parts[3], root
    return float(root.attrib['width']), float(root.attrib['height']), root


PRINT_MIN_LABEL_MM = 1.8        # main labels at equivalent print width (requirements 4.1)
PRINT_MIN_SMALL_LABEL_MM = 1.3  # sub/superscripts and dial / tick numbers
PRINT_MIN_STROKE_MM = 0.12
LABEL_CLEARANCE_RATIO = 0.25
GROUP_PRINT_WIDTH_MM = 150.0
SINGLE_PRINT_WIDTH_MM = 80.0


@stage("print_check")
def check_print_readability(scene, *, font_path=None, target_width_mm=SINGLE_PRINT_WIDTH_MM,
                            min_label_mm=PRINT_MIN_LABEL_MM, min_small_label_mm=PRINT_MIN_SMALL_LABEL_MM,
                            min_stroke_mm=PRINT_MIN_STROKE_MM, clearance_ratio=LABEL_CLEARANCE_RATIO, _expanded=False):
    """Deterministic print-readability check at equivalent print width (requirements 4.1).

    Main labels >= 1.8 mm, sub/superscripts and labels flagged ``small`` (dial/tick numbers) >= 1.3 mm,
    thinnest drawn stroke >= 0.12 mm, and every label keeps >= 0.25 × its font size of clear space from
    other labels and from every wire/curve/outline/terminal.
    """
    from figure_components import check_label_element_collisions, check_label_overlaps, expand_scene, label_ink_box
    expanded = scene if _expanded else expand_scene(scene, font_path=font_path)
    width = number(expanded['width'])
    mm_per_unit = target_width_mm / width
    labels = [e for e in expanded['elements'] if isinstance(e, dict) and e.get('kind') == 'label']
    issues = []
    small_sizes, main_sizes = [], []
    for e in labels:
        size = number(e.get('size', 18))
        (small_sizes if e.get('small') else main_sizes).append((size, e['id']))
        if any(run.get('script', 'normal') != 'normal' for run in label_runs(e)):
            small_sizes.append((size * SUB_SCALE, e['id']))
    min_main = min(main_sizes, default=None)
    min_small = min(small_sizes, default=None)
    min_mm = round(min(s for s, _ in main_sizes + small_sizes) * mm_per_unit, 2) if labels else None
    if min_main is not None and min_main[0] * mm_per_unit < min_label_mm - 1e-9:
        issues.append(f'标注 {min_main[1]} 在 {target_width_mm:g} mm 宽度下字高仅 {min_main[0] * mm_per_unit:.2f} mm'
                      f'（主标注阈值 {min_label_mm:g} mm）')
    if min_small is not None and min_small[0] * mm_per_unit < min_small_label_mm - 1e-9:
        issues.append(f'标注 {min_small[1]} 的上下标/表盘小字在 {target_width_mm:g} mm 宽度下仅 '
                      f'{min_small[0] * mm_per_unit:.2f} mm（阈值 {min_small_label_mm:g} mm）')
    drawn = [e for e in expanded['elements'] if isinstance(e, dict) and e.get('kind') != 'label'
             and number(e.get('stroke_width', 1.5)) > 0]
    thinnest = min(drawn, key=lambda e: number(e.get('stroke_width', 1.5)), default=None)
    min_stroke_actual_mm = round(number(thinnest.get('stroke_width', 1.5)) * mm_per_unit, 3) if thinnest else None
    if min_stroke_actual_mm is not None and min_stroke_actual_mm < min_stroke_mm - 1e-9:
        issues.append(f'最细线条 {thinnest["id"]} 在 {target_width_mm:g} mm 宽度下仅 {min_stroke_actual_mm:.3f} mm'
                      f'（低于 {min_stroke_mm:g} mm 阈值）')
    overlaps = check_label_overlaps(expanded['elements'], font_path=font_path)
    boxes = {e['id']: (label_ink_box(e, font_path), number(e.get('size', 18))) for e in labels}
    ids = list(boxes)
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            (ba, sa), (bb, sb) = boxes[a], boxes[b]
            pad = clearance_ratio * min(sa, sb)
            if ba[0] - pad < bb[2] and ba[2] + pad > bb[0] and ba[1] - pad < bb[3] and ba[3] + pad > bb[1]:
                if (a, b) not in overlaps and (b, a) not in overlaps:
                    overlaps.append((a, b))
    collisions = check_label_element_collisions(expanded['elements'], font_path=font_path,
                                                clearance_ratio=clearance_ratio, details=True)
    if overlaps:
        issues.append(f'标注之间重叠或净空不足：{overlaps}')
    if collisions:
        issues.append('标注与线条/器材净空不足（需 ≥ %g×字号）：%s' % (
            clearance_ratio, [(c['label'], c['element'], c['gap']) for c in collisions]))
    return {
        'ok': not issues,
        'target_width_mm': target_width_mm,
        'canvas_size': [expanded['width'], expanded['height']],
        'min_label_mm': min_mm,
        'min_stroke_mm': min_stroke_actual_mm,
        'label_overlaps': overlaps,
        'label_collisions': [(c['label'], c['element']) for c in collisions],
        'label_collision_details': collisions,
        'issues': issues,
    }


def render_placeholder_tile(label_text, output_png, *, width_px=600, height_px=450, dpi=300, font_path=None):
    """Render a crisp B/W framed placeholder tile for partial subfigure fallback inside a figure group."""
    output_png = Path(output_png)
    if output_png.exists():
        raise FileExistsError(output_png)
    image = Image.new('RGB', (width_px, height_px), 'white')
    draw = ImageDraw.Draw(image)
    pad = 12
    draw.rectangle((pad, pad, width_px - pad, height_px - pad), outline='black', width=3)
    text = f'[{label_text}]' if not (label_text.startswith('[') and label_text.endswith(']')) else label_text
    font_size = max(18, min(32, width_px // max(12, len(text) + 2)))
    try:
        font, _ = pick_font(font_size, text, font_path=font_path, style='upright')
    except ValueError:
        ascii_only = ''.join(ch for ch in label_text if 32 <= ord(ch) < 127).strip(' :[]') or 'figure'
        text = f'[{ascii_only}: fallback]'
        font_size = max(18, min(32, width_px // max(12, len(text) + 2)))
        font, _ = pick_font(font_size, text, font_path=font_path, style='upright')
    bbox = draw.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    tx = max(pad + 8, (width_px - tw) // 2)
    ty = max(pad + 8, (height_px - th) // 2)
    draw.text((tx, ty), text, font=font, fill='black')
    image = image.convert('L').point(lambda p: 255 if p >= 160 else 0).convert('RGB')
    output_png.parent.mkdir(parents=True, exist_ok=True)
    with output_png.open('xb') as stream:
        image.save(stream, format='PNG', dpi=(dpi, dpi))
    return {'png_sha256': sha256(output_png), 'size': [width_px, height_px]}


def render_placeholder_svg_tile(label_text, output_svg, *, preview_png=None, width=200, height=150,
                                font_path=None, outline_text=True):
    """Render a self-contained pure-vector placeholder SVG tile (with optional internal review preview)."""
    text = f'[{label_text}]' if not (label_text.startswith('[') and label_text.endswith(']')) else label_text
    font_size = max(10, min(14, round(width / max(12, len(text) + 2))))
    try:
        pick_font(font_size * 3, text, font_path=font_path, style='upright')
    except ValueError:
        ascii_only = ''.join(ch for ch in label_text if 32 <= ord(ch) < 127).strip(' :[]') or 'figure'
        text = f'[{ascii_only}: fallback]'
        font_size = max(10, min(14, round(width / max(12, len(text) + 2))))
    scene = {
        'width': width, 'height': height,
        'elements': [
            {'id': 'ph_frame', 'kind': 'rect', 'at': [6, 6], 'width': width - 12, 'height': height - 12, 'stroke_width': 1.2},
            {'id': 'ph_text', 'kind': 'label', 'at': [width / 2, height / 2 + font_size * 0.35],
             'anchor': 'middle', 'size': font_size, 'text': text, 'style': 'upright'},
        ],
    }
    return render(scene, svg_path=output_svg, preview_png_path=preview_png, font_path=font_path, outline_text=outline_text)


def _prefix_svg_ids(el, prefix):
    out = deepcopy(el)
    for node in out.iter():
        if 'id' in node.attrib:
            node.attrib['id'] = f'{prefix}__{node.attrib["id"]}'
    return out


def group_png_width(viewbox_width):
    """Group PNG width: an integer >= 3 px per scene unit, reaching >= 150 mm at 300 dpi (1772 px)."""
    ppu = max(3, math.ceil(math.ceil(GROUP_PRINT_WIDTH_MM / 25.4 * 300) / viewbox_width))
    return round(viewbox_width * ppu)


def compose_group_tiles(tiles, output_png=None, *, output_svg=None, preview_png=None, layout=None,
                        font_path=None, outline_text=True, internal_svg=None):
    """Compose subfigure tiles with one deterministic layout in scene units.

    The vector composite (each subfigure in a translated <g>, outlined captions) is the single source:
    the SVG is written from it and every PNG (explicit or internal preview) is a rasterization of that
    same tree, so captions, positions and scale cannot drift between formats (requirements Q01).
    Raster-only tiles (an authorised original-crop fallback, or a legacy PNG-only tile) are pasted into
    their region of the rasterized composite; a composite containing an original crop is never written
    as SVG. PNG width is >= 1772 px (150 mm at 300 dpi) and its dpi keeps 100 scene units = 1 inch.

    Returns {'size', 'viewbox_size', 'subfigure_regions' (px), 'subfigure_regions_svg' (units),
             'svg_sha256'?, 'png_sha256'?, 'contains_original_fallback'}.
    """
    from svg_raster import rasterize_svg_bytes
    if not tiles:
        raise ValueError('图组至少需要一个子图分区')
    if output_png is None and output_svg is None and preview_png is None:
        raise ValueError('图组合成至少需要一种输出路径')
    layout = layout or {}
    mode = layout.get('mode', 'horizontal')
    if mode not in {'horizontal', 'vertical', 'grid'}:
        raise ValueError('图组 layout.mode 只能为 horizontal、vertical 或 grid')
    unit = 3.0  # layout gap / padding are given in 300-dpi pixels (3 px per scene unit)
    gap = int(layout.get('gap', 36)) / unit
    padding = int(layout.get('padding', 24)) / unit
    caption_pos = layout.get('caption_position', 'none')
    if caption_pos not in {'none', 'bottom', 'top'}:
        raise ValueError('图组 layout.caption_position 只能为 none、bottom 或 top')

    loaded = []
    has_original_fallback = False
    for tile in tiles:
        svg_src = tile.get('svg_path')
        raster_src = tile.get('png_path') or tile.get('preview_png_path')
        if svg_src is not None and not tile.get('is_original_fallback'):
            sw, sh, sub_root = _svg_dimensions(svg_src)
            image = None
        elif raster_src is not None:
            with Image.open(Path(raster_src)) as im:
                im.load()
                image = im.convert('RGB')
            sw, sh, sub_root = round(image.width / unit, 4), round(image.height / unit, 4), None
        else:
            raise ValueError(f'子图 {tile.get("subfigure_id")} 缺少可用的 SVG 或 PNG 资源')
        if tile.get('is_original_fallback'):
            has_original_fallback = True
        loaded.append({**tile, 'image': image, 'sw': sw, 'sh': sh, 'sub_root': sub_root})

    has_captions = caption_pos != 'none' and any(t.get('label') for t in loaded)
    caption_h = 44 / unit if has_captions else 0.0
    group_caption = str(layout['group_caption']).strip() if layout.get('group_caption') else None
    group_cap_h = 40 / unit if group_caption else 0.0
    n = len(loaded)
    if mode == 'horizontal':
        cols = n
    elif mode == 'vertical':
        cols = 1
    else:
        cols = int(layout.get('cols', math.ceil(math.sqrt(n))))
        if cols < 1:
            raise ValueError('layout.cols 必须为正整数')
    rows = math.ceil(n / cols)
    if mode in {'horizontal', 'grid'}:
        for r in range(rows):
            row_tiles = loaded[r * cols:min(n, (r + 1) * cols)]
            vec_heights = [t['sh'] for t in row_tiles if t['sub_root'] is not None]
            if not vec_heights:
                continue
            vec_heights.sort()
            target_h = vec_heights[len(vec_heights) // 2]
            for t in row_tiles:
                if t['sub_root'] is not None or t['sh'] <= 0:
                    continue
                if 0.85 * target_h <= t['sh'] <= 1.15 * target_h:
                    continue
                scale_f = target_h / t['sh']
                if t['sw'] * scale_f > target_h * 2.5:
                    scale_f = (target_h * 2.5) / t['sw']
                t['sw'] = round(t['sw'] * scale_f, 4)
                t['sh'] = round(t['sh'] * scale_f, 4)
    col_w, row_h = [0.0] * cols, [0.0] * rows
    for idx, t in enumerate(loaded):
        r, c = divmod(idx, cols)
        col_w[c] = max(col_w[c], t['sw'])
        row_h[r] = max(row_h[r], t['sh'] + caption_h)
    svg_w = round(padding * 2 + sum(col_w) + gap * (cols - 1), 2)
    svg_h = round(padding * 2 + sum(row_h) + gap * (rows - 1) + group_cap_h, 2)

    regions_svg, captions = {}, []
    y_cursor = padding
    for r in range(rows):
        x_cursor = padding
        row_content_h = row_h[r] - caption_h
        for c in range(cols):
            idx = r * cols + c
            if idx >= n:
                break
            t = loaded[idx]
            tx = round(x_cursor + (col_w[c] - t['sw']) / 2, 2)
            ty = round(y_cursor + (caption_h if caption_pos == 'top' else 0) + (row_content_h - t['sh']) / 2, 2)
            regions_svg[t['subfigure_id']] = [tx, ty, round(t['sw'], 2), round(t['sh'], 2)]
            if caption_h and t.get('label'):
                cy = (y_cursor + caption_h - 10 / unit) if caption_pos == 'top' else (y_cursor + row_content_h + 28 / unit)
                captions.append((t, round(tx + t['sw'] / 2, 2), round(cy, 2)))
            x_cursor += col_w[c] + gap
        y_cursor += row_h[r] + gap

    out_png_p = Path(output_png) if output_png is not None else None
    prv_png_p = Path(preview_png) if preview_png is not None else None
    out_svg_p = Path(output_svg) if output_svg is not None else None
    int_svg_p = Path(internal_svg) if internal_svg is not None else None
    for p_ in (out_png_p, prv_png_p, out_svg_p, int_svg_p):
        if p_ is not None and p_.exists():
            raise FileExistsError(p_)

    # 1. Single vector source
    font_fallback = False
    root = ET.Element('{' + SVG + '}svg', {'width': str(svg_w), 'height': str(svg_h), 'viewBox': f'0 0 {svg_w} {svg_h}'})
    ET.SubElement(root, '{' + SVG + '}rect', {'width': '100%', 'height': '100%', 'fill': 'white'})
    for t in loaded:
        if t['sub_root'] is None:
            continue
        sid = t['subfigure_id']
        tx, ty, _, _ = regions_svg[sid]
        grp = ET.SubElement(root, '{' + SVG + '}g', {'id': f'sub__{sid}', 'data-subfigure-id': sid,
                                                     'transform': f'translate({tx:g},{ty:g})'})
        for child in t['sub_root']:
            if child.tag == '{' + SVG + '}rect' and child.attrib.get('width') == '100%' and child.attrib.get('height') == '100%':
                continue
            grp.append(_prefix_svg_ids(child, sid))
    for t, cx, cy in captions:
        cap_el = {'id': f'caption__{t["subfigure_id"]}', 'kind': 'label', 'at': [cx, cy], 'size': 12,
                  'anchor': 'middle', 'text': str(t['label'])}
        laid = layout_label(cap_el, font_path, 4)
        font_fallback |= laid['fallback']
        _append_svg_label(root, cap_el, laid, 4, outline_text=outline_text, elem_id=f'caption__{t["subfigure_id"]}')
    if group_caption:
        gcap_el = {'id': 'group_caption', 'kind': 'label',
                   'at': [round(svg_w / 2, 2), round(svg_h - max(4.0, padding * 0.4), 2)],
                   'size': 13, 'anchor': 'middle', 'text': group_caption, 'style': 'upright'}
        glaid = layout_label(gcap_el, font_path, 4)
        font_fallback |= glaid['fallback']
        _append_svg_label(root, gcap_el, glaid, 4, outline_text=outline_text, elem_id='group_caption')
    svg_bytes = ET.tostring(root, encoding='utf-8', xml_declaration=True)
    safe_svg_bytes(svg_bytes)

    png_w = group_png_width(svg_w)
    ppu = png_w / svg_w
    regions_px = {sid: [round(v * ppu) for v in reg] for sid, reg in regions_svg.items()}
    result = {
        'size': [png_w, round(svg_h * ppu)],
        'viewbox_size': [svg_w, svg_h],
        'subfigure_regions': regions_px,
        'subfigure_regions_svg': regions_svg,
        'contains_original_fallback': has_original_fallback,
    }
    created = []
    try:
        # 2. Every raster is the rasterization of that same tree (+ raster-only tiles in their regions)
        if out_png_p is not None or prv_png_p is not None:
            canvas = rasterize_svg_bytes(svg_bytes, px_per_unit=ppu, font_path=font_path)
            for t in loaded:
                if t['sub_root'] is not None:
                    continue
                x, y, w, h = regions_px[t['subfigure_id']]
                canvas.paste(t['image'].resize((max(1, w), max(1, h)), Image.Resampling.LANCZOS), (x, y))
            result['size'] = list(canvas.size)
            dpi = round(ppu * 100, 2)
            for dst in (out_png_p, prv_png_p):
                if dst is None:
                    continue
                dst.parent.mkdir(parents=True, exist_ok=True)
                with dst.open('xb') as stream:
                    created.append(dst)
                    canvas.save(stream, format='PNG', dpi=(dpi, dpi))
            if out_png_p is not None:
                result['png_sha256'] = sha256(out_png_p)
        # 3. Vector output only when every tile is vector (an original crop is never wrapped in SVG)
        if out_svg_p is not None and all(t['sub_root'] is not None for t in loaded) and not has_original_fallback:
            out_svg_p.parent.mkdir(parents=True, exist_ok=True)
            with out_svg_p.open('xb') as stream:
                created.append(out_svg_p)
                stream.write(svg_bytes)
            result['svg_sha256'] = sha256(out_svg_p)
        if int_svg_p is not None:
            int_svg_p.parent.mkdir(parents=True, exist_ok=True)
            with int_svg_p.open('xb') as stream:
                created.append(int_svg_p)
                stream.write(svg_bytes)
    except Exception:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    if font_fallback:
        result['font_fallback'] = True
    return result


def verify_unchanged_regions(old_png, old_regions, new_png, new_regions, untouched_ids):
    """Verify pixel-for-pixel identity of untouched subfigures after local repair & re-composition (V1.1 5.2)."""
    with Image.open(old_png) as old_im, Image.open(new_png) as new_im:
        old_rgb = old_im.convert('RGB')
        new_rgb = new_im.convert('RGB')
        for sid in untouched_ids:
            if sid not in old_regions or sid not in new_regions:
                raise ValueError(f'局部返修对比缺少未修改分区 {sid} 的区域信息')
            ox, oy, ow, oh = old_regions[sid]
            nx, ny, nw, nh = new_regions[sid]
            if (ow, oh) != (nw, nh):
                raise ValueError(f'未修改分区 {sid} 尺寸发生变化：{ow}×{oh} -> {nw}×{nh}')
            crop_old = old_rgb.crop((ox, oy, ox + ow, oy + oh))
            crop_new = new_rgb.crop((nx, ny, nx + nw, ny + nh))
            if crop_old.tobytes() != crop_new.tobytes():
                raise ValueError(f'未修改分区 {sid} 的像素内容在局部返修后发生变化')
    return True


def verify_unchanged_svg_regions(old_svg, old_regions_svg, new_svg, new_regions_svg, untouched_ids):
    """Verify untouched subfigure <g> subtrees and dimensions in pure-SVG local repair."""
    def _groups(svg_path):
        root = ET.fromstring(Path(svg_path).read_bytes())
        found = {}
        for el in root.iter('{' + SVG + '}g'):
            sid = el.get('data-subfigure-id')
            if sid:
                found[sid] = el
        return found

    old_groups = _groups(old_svg)
    new_groups = _groups(new_svg)
    for sid in untouched_ids:
        if sid not in old_groups or sid not in new_groups:
            raise ValueError(f'局部返修对比缺少未修改 SVG 分区 {sid}')
        if old_regions_svg and new_regions_svg:
            if sid not in old_regions_svg or sid not in new_regions_svg:
                raise ValueError(f'局部返修对比缺少未修改 SVG 分区 {sid} 的区域信息')
            if old_regions_svg[sid][2:] != new_regions_svg[sid][2:]:
                raise ValueError(f'未修改 SVG 分区 {sid} 尺寸发生变化')
        og = deepcopy(old_groups[sid])
        ng = deepcopy(new_groups[sid])
        og.attrib.pop('transform', None)
        ng.attrib.pop('transform', None)
        if ET.tostring(og, encoding='utf-8') != ET.tostring(ng, encoding='utf-8'):
            raise ValueError(f'未修改 SVG 分区 {sid} 的矢量几何内容在局部返修后发生变化')
    return True


def clean_scan_image(source_path, output_path, *, mode='fallback', overwrite=False):
    """Remove paper gray background / reverse-side bleed-through (fallback), normalize AI line art (generated),
    or only neutralize the colour cast of a photo and stretch its range linearly (photo keeps every gray tone).

    Uses pure Pillow (no extra dependencies). Output is always an opaque neutral-gray RGB PNG.
    """
    if mode not in {'fallback', 'generated', 'photo'}:
        raise ValueError(f'clean_scan_image mode 只能为 fallback、generated 或 photo，收到 {mode!r}')
    source_path, output_path = Path(source_path), Path(output_path)
    if output_path.exists() and not overwrite:
        raise FileExistsError(output_path)
    with Image.open(source_path) as raw:
        gray = raw.convert('L')
        w, h = gray.size
        if mode == 'fallback':
            # Downsample background estimation for speed and smooth illumination modeling.
            ds_w = max(8, w // 4)
            ds_h = max(8, h // 4)
            radius = max(5, min(20, min(ds_w, ds_h) // 4))
            bg_small = gray.resize((ds_w, ds_h), Image.Resampling.BOX).filter(ImageFilter.BoxBlur(radius=radius))
            bg = bg_small.resize((w, h), Image.Resampling.BILINEAR)
            src_b = gray.tobytes()
            bg_b = bg.tobytes()
            # Precompute soft-threshold LUT after illumination division (paper/bleed-through -> 255, ink -> 0).
            lo, hi = 145, 205
            span = hi - lo
            norm_lut = [0 if v <= lo else 255 if v >= hi else round((v - lo) * 255 / span) for v in range(256)]
            # Division + contrast LUT indexed by (s, b) is O(1) via bytes table (65 KB).
            out_buf = bytearray(len(src_b))
            for i, (sv, bv) in enumerate(zip(src_b, bg_b)):
                denom = bv if bv > 24 else 24
                nv = 255 if sv >= denom else (sv * 255) // denom
                out_buf[i] = norm_lut[nv]
            cleaned = Image.frombytes('L', (w, h), bytes(out_buf))
            # Mild isolated-speck cleanup on very small single dark pixels via gentle median isn't applied
            # so thin punctuation / ticks / dots remain untouched.
        elif mode == 'photo':
            cleaned = ImageOps.autocontrast(gray, cutoff=1)  # Thresholding would turn halftones into noise.
        else:
            lo, hi = 90, 230
            span = hi - lo
            lut = [0 if v <= lo else 255 if v >= hi else round((v - lo) * 255 / span) for v in range(256)]
            cleaned = gray.point(lut)
        rgb = cleaned.convert('RGB')
        dpi = raw.info.get('dpi')
        output_path.parent.mkdir(parents=True, exist_ok=True)
        save_kwargs = {'format': 'PNG'}
        if isinstance(dpi, tuple) and len(dpi) == 2 and all(isinstance(v, (int, float)) and v > 0 for v in dpi):
            save_kwargs['dpi'] = dpi
        if overwrite:
            rgb.save(output_path, **save_kwargs)
        else:
            with output_path.open('xb') as stream:
                rgb.save(stream, **save_kwargs)
    return {'path': str(output_path), 'sha256': sha256(output_path), 'size': [w, h], 'mode': mode}
