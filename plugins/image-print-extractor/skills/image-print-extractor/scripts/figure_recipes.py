"""Small declarative drawings with independent source facts and explicit template overrides."""
from copy import deepcopy
from figure_layouts import graph, parallel, physical


def series_loop(recipe, facts):
    """Place a left-to-right chain with an outside return. Source polarity stays explicit."""
    objects = {obj['id']: obj for obj in facts['objects']}
    order = recipe['series']
    if (not isinstance(order, list) or not 2 <= len(order) <= 8 or len(set(order)) != len(order)
            or set(order) != set(objects)):
        raise ValueError('series must name each of 2–8 source components once')
    if not facts.get('connections'):
        raise ValueError('series requires independent source connections')
    els = []
    for i, ident in enumerate(order):
        obj = objects[ident]
        kind = obj['kind']
        if kind not in ('battery', 'lamp', 'resistor', 'switch', 'ammeter', 'motor'):
            raise ValueError('Unsupported series component: ' + kind)
        els.append(dict(kind='component', id=ident, type=kind, object_id=ident,
                        params=deepcopy(obj.get('params', {})), at=[62 + i * 88, 48]))
    width = 124 + (len(order) - 1) * 88
    for i, ident in enumerate(order):
        wire = {'kind': 'wire', 'id': f'return_{i}', 'from': ident + '.b',
                'to': order[(i + 1) % len(order)] + '.a'}
        if i == len(order) - 1:
            wire.update(route='manual', via=[[width - 16, 48], [width - 16, 124], [16, 124], [16, 48]])
        els.append(wire)
    return dict(width=width, height=144, elements=els, structure=deepcopy(facts))


def materialize(document, *, isolate=False):
    """Resolve concise recipes into ordinary, auditable scenes. Never overwrite original facts."""
    task = document.get('figure_task', {})
    templates = task.get('scene_templates', {})
    for fig in task.get('figures', []):
        for item in fig.get('subfigures') or [fig]:
            drawing = item.get('drawing') or {}
            if 'recipe' not in drawing:
                continue
            try:
                spec = drawing['recipe']
                facts = item.get('understanding') or {}
                if len(drawing) != 1 or not isinstance(spec, dict) or not facts.get('objects'):
                    raise ValueError('recipe requires source facts and cannot override another drawing')
                if set(spec) == {'series'} and item.get('figure_type') == 'circuit':
                    scene = series_loop(spec, facts)
                elif set(spec) == {'parallel'} and item.get('figure_type') == 'circuit':
                    scene = parallel(spec, facts)
                elif set(spec) == {'physical'} and item.get('figure_type') == 'circuit':
                    scene = physical(spec, facts)
                elif set(spec) == {'pulley_pair'} and item.get('figure_type') in ('force', 'motion'):
                    from figure_exam import pulley_pair
                    scene = pulley_pair(spec, facts)
                elif set(spec) == {'bars'} and item.get('figure_type') == 'coordinates':
                    from figure_exam import bars
                    scene = bars(spec, facts)
                elif set(spec) == {'axes', 'plots'} and item.get('figure_type') in ('function', 'coordinates'):
                    scene = graph(spec, facts)
                elif 'template' in spec and set(spec) <= {'template', 'params'}:
                    scene = deepcopy(templates.get(spec['template']))
                    if not scene or 'structure' in scene:
                        raise ValueError('Provide a scene template without source facts')
                    by_id = {e['id']: e for e in scene['elements'] if e['kind'] == 'component'}
                    for component, params in spec.get('params', {}).items():
                        if component not in by_id or not isinstance(params, dict):
                            raise ValueError('Unknown template component or invalid params')
                        by_id[component].setdefault('params', {}).update(params)
                    scene['structure'] = deepcopy(facts)
                else:
                    raise ValueError('Unknown figure recipe')
                item['drawing'] = {'scene': scene}
            except (KeyError, TypeError, ValueError, AttributeError, IndexError, ArithmeticError) as exc:
                if not isolate:
                    raise
                item['drawing'] = {'recipe_error': str(exc)}
    return document


def blend_overlay(path, output, drawing, facts, width_mm, font, *, force=False):
    """Align a checked line/label layer to black registration points on a generated background."""
    from PIL import Image, ImageChops
    from io import BytesIO
    from figure_drawing import render_to_png_bytes, check_print_readability, check_black_white
    from _common import sha256
    from figure_components import expand_scene
    layer = drawing['overlay']
    if not isinstance(layer, dict) or not isinstance(layer.get('scene'), dict):
        raise ValueError('Invalid overlay scene')
    if layer.get('background_sha256') != sha256(path):
        raise ValueError('Overlay background changed; recheck registration')
    scene = layer['scene']
    truth = facts.get('overlay_facts')
    anchors = list(layer.get('anchors') or [])
    if not isinstance(truth, dict) or not truth.get('objects') or not (anchors or layer.get('snap')):
        raise ValueError('Missing overlay facts or registration anchors')
    w, h = scene['width'], scene['height']
    if not (50 <= w <= 1200 and 50 <= h <= 1200) or 'fit' in scene:
        raise ValueError('Overlay requires a fixed canvas')
    with Image.open(path) as original:
        bw = original.convert('L')
    if abs((bw.width / bw.height) / (w / h) - 1) > .005:
        raise ValueError('Overlay aspect ratio mismatch')
    from figure_alignment import align
    scene, resolved = align(scene, layer, bw, font)
    anchors.extend(resolved)
    expanded = expand_scene(scene, understanding=truth, font_path=font)
    rd = check_print_readability(expanded, _expanded=True, target_width_mm=width_mm, font_path=font)
    if not rd['ok']:
        raise ValueError('; '.join(rd['issues']))
    # Registration points must touch a real overlay endpoint as well as background ink.
    points = [pt for el in expanded['elements'] for pt in el.get('points', [])]
    points.extend(el['at'] for el in expanded['elements'] if 'at' in el)
    if force:
        arrows = {spec['element_id'] for spec in truth['arrows']}
        for el in expanded['elements']:
            if el['id'] in arrows:
                if el['kind'] != 'line' or el.get('arrow') != 'end':
                    raise ValueError('Force overlay requires a directed line for each force')
                x, y = el['points'][0]
                if not any(abs(ax-x) < .5 and abs(ay-y) < .5 for ax, ay in anchors):
                    raise ValueError('Registration required at every force application point')
    for x, y in anchors:
        if not (0 <= x < w and 0 <= y < h):
            raise ValueError('Registration point outside image')
        if not any(abs(ax-x) < .5 and abs(ay-y) < .5 for ax, ay in points):
            raise ValueError('Registration point misses the overlay')
        px, py = int(x * bw.width / w), int(y * bw.height / h)
        box = (max(0, px-2), max(0, py-2), min(bw.width, px+3), min(bw.height, py+3))
        if bw.crop(box).getextrema()[0] > 100:
            raise ValueError('Registration point misses background ink')
    data = render_to_png_bytes(expanded, _expanded=True, understanding=truth, font_path=font, target_width_mm=width_mm)
    with Image.open(BytesIO(data)) as mask:
        result = ImageChops.darker(bw.resize(mask.size, Image.Resampling.LANCZOS), mask.convert('L'))
    with output.open('xb') as stream:
        result.save(stream, format='PNG', dpi=(result.width * 25.4 / width_mm,) * 2)
    try:
        check_black_white(output)
    except Exception:
        output.unlink(missing_ok=True)
        raise
    expanded['registration'] = dict(anchors=anchors, labels={
        el['id']: el['at'] for el in scene['elements'] if el['kind'] == 'label'})
    return expanded
