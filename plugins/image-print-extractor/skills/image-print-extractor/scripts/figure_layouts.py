"""Bounded layouts for verified branch circuits, real wiring and quantitative graphs."""
from copy import deepcopy
import math


def component(obj, x, y):
    return dict(id=obj['id'], object_id=obj['id'], kind='component', type=obj['kind'],
                params=deepcopy(obj.get('params', {})), at=[x, y])


def wire(elements, a, b, via=()):
    edge = {'id': f'link_{len(elements)}', 'kind': 'wire', 'from': a, 'to': b}
    if via:
        edge.update(route='manual', via=via)
    elements.append(edge)


def parallel(spec, facts):
    """One source row plus 2–5 parallel loads. L/R are independent source junctions."""
    rows = spec['parallel']
    if not isinstance(rows, list) or not 3 <= len(rows) <= 6 or any(
            not isinstance(row, list) or not 1 <= len(row) <= 5 for row in rows):
        raise ValueError('parallel requires 3–6 rows of 1–5 elements')
    objects = {o['id']: o for o in facts['objects']}
    ids = sum(rows, [])
    if (not facts.get('connections') or len(set(ids)) != len(ids) or set(ids) & {'L', 'R'}
            or set(ids) | {'L', 'R'} != set(objects)
            or any(objects[j]['kind'] != 'node' for j in ('L', 'R'))):
        raise ValueError('Declare L/R nodes, connections and every branch component exactly once')
    width = max(map(len, rows)) * 84 + 72
    result = []
    for k, row in enumerate(rows):
        y = 38 + 72 * k
        prev = 'L'
        for i, ident in enumerate(row):
            obj = objects[ident]
            if obj['kind'] not in {'battery', 'lamp', 'resistor', 'switch', 'ammeter', 'voltmeter', 'motor'}:
                raise ValueError('Unsupported branch component')
            result.append(component(obj, width/2 + (i - (len(row)-1)/2)*84, y))
            # Rail taps share an object, but each wire ends on its own geometric junction.
            if i == 0:
                prev = f'L{k}'
            wire(result, prev, ident + '.a')
            prev = ident + '.b'
        wire(result, prev, f'R{k}')
    for side, x in [('L', 18), ('R', width-18)]:
        for k in range(len(rows)):
            y = 38 + 72*k
            result.append(dict(id=f'{side}{k}', kind='junction', at=[x,y], object_id=side, radius=2.6))
            if k:
                result.append(dict(id=f'rail_{side}{k}', kind='line', object_id=side,
                                   points=[[x,y-72],[x,y]], stroke_width=1.25))
    return dict(width=width, height=len(rows)*72+4, elements=result, structure=deepcopy(facts))


def physical(spec, facts):
    """Single row, bottom lanes. Never infer posts or polarities."""
    from figure_components import expand_component, PHYSICAL_ELECTRICAL_TYPES
    order = spec['physical']
    objects = {o['id']: o for o in facts['objects']}
    if (not isinstance(order, list) or not 2 <= len(order) <= 7 or len(set(order)) != len(order)
            or set(order) != set(objects) or not facts.get('terminal_connections')):
        raise ValueError('physical needs 2–7 devices and verified terminal pairs')
    els, posts = [], {}
    for i, ident in enumerate(order):
        if objects[ident]['kind'] not in PHYSICAL_ELECTRICAL_TYPES:
            raise ValueError('Use physical components only')
        el = component(objects[ident], 70+i*128, 90)
        _, anchors = expand_component(el, None, None)
        posts.update({ident+'.'+key: xy for key, xy in anchors.items()})
        els.append(el)
    pairs = facts['terminal_connections']
    if len(pairs) > 16:
        raise ValueError('Too many wires for automatic bottom lanes')
    for i, pair in enumerate(pairs):
        a, b = (pair['from'], pair['to']) if isinstance(pair, dict) else pair
        if a not in posts or b not in posts:
            raise ValueError('Unknown physical post')
        xa, xb = posts[a][0], posts[b][0]
        if abs(xa-xb) < 5:
            raise ValueError('Ambiguous posts; specify a manual route')
        lane = 172 + i*16
        wire(els, a, b, [[xa,lane], [xb,lane]])
    return dict(width=140+128*(len(order)-1), height=180+16*len(pairs), elements=els, structure=deepcopy(facts))


def graph(spec, facts):
    """Use measured points or explicit coefficients; never evaluate user expressions."""
    axes = spec['axes']
    curves = spec['plots']
    if not facts.get('data_space', {}).get('key_points') or not isinstance(curves, list) or not curves:
        raise ValueError('Quantitative plots require independently recorded key points')
    if 'length' in axes or len(curves) > 8:
        raise ValueError('Use fixed plot dimensions and at most eight curves')
    covered = {point['element_id'] for point in facts['data_space']['key_points']}
    if covered != {plot['id'] for plot in curves}:
        raise ValueError('Record independent key points for every curve')
    x0, x1 = axes['x_range']
    y0, y1 = axes['y_range']
    if x0 != 0 or y0 != 0:
        raise ValueError('Automatic axes require a true origin at (0,0); use an explicit scene')
    if not x0 < x1 or not y0 < y1:
        raise ValueError('Invalid plot ranges')
    elements = [dict(id='ax', object_id='ax', kind='component', type='axes', at=[50, 218],
                     params={**axes, 'length':[300,180]})]
    for plot in curves:
        ident = plot['id']
        if set(plot) == {'id', 'coefficients'}:
            coeffs = plot['coefficients']
            if not isinstance(coeffs, list) or not 1 <= len(coeffs) <= 4:
                raise ValueError('Expected polynomial coefficients, highest power first')
            points = []
            for i in range(129):
                x = x0 + (x1-x0)*i/128
                y = 0
                for c in coeffs:
                    y = y*x+c
                points.append([x,y])
        elif set(plot) == {'id', 'points'}:
            points = plot['points']
        else:
            raise ValueError('Use points or coefficients for each plot')
        if not 2 <= len(points) <= 512 or any(
                not math.isfinite(x) or not math.isfinite(y) or not x0 <= x <= x1 or not y0 <= y <= y1
                for x,y in points):
            raise ValueError('Plot outside declared domain or range')
        if any(right[0] <= left[0] for left,right in zip(points,points[1:])):
            raise ValueError('Function abscissas must increase')
        elements.append(dict(id=ident, object_id=ident, kind='data_curve', axes='ax', points=points))
    return dict(width=400, height=265, structure=deepcopy(facts), elements=elements)
