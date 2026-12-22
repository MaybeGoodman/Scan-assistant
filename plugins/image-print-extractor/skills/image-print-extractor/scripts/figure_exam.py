"""Data-space chart layouts for scanned papers. Never infer missing measurements."""
from copy import deepcopy
import math


def measured_axes(p, q):
    from figure_components import pt, num
    x0, x1 = pt(q['x_range'], 'x_range')
    y0, y1 = pt(q['y_range'], 'y_range')
    if not x0 <= 0 < x1 or not y0 <= 0 < y1:
        raise ValueError('Measured axes must include zero and a positive span')
    w, h = pt(q.get('length', [300, 180]), 'length')
    if w <= 0 or h <= 0:
        raise ValueError('Invalid plot dimensions')
    ticks = q['data_ticks']
    if not isinstance(ticks, dict) or set(ticks) != {'x', 'y'} or set(q) - {
            'length', 'x_range', 'y_range', 'data_ticks', 'origin_label', 'x_label', 'y_label',
            'guides', 'grid_step', 'decimals', 'frame_ticks'}:
        raise ValueError('Use only measured axes options with data_ticks')
    p.meta['data_space'] = dict(x_range=[x0, x1], y_range=[y0, y1], plot_width=w, plot_height=h)

    def xy(x, y):
        if not x0 <= x <= x1 or not y0 <= y <= y1:
            raise ValueError('Outside measured axes')
        return (x-x0)*w/(x1-x0), -(y-y0)*h/(y1-y0)

    ox, oy = xy(0, 0)
    p.line('x_axis', (0, oy), (w+14, oy), arrow='end')
    p.line('y_axis', (ox, 0), (ox, -h-14), arrow='end')
    p.text('origin', (ox-10, oy+12), q.get('origin_label', '0'), 12)
    if 'x_label' in q:
        p.text('x_label', (w+14, oy+14), q['x_label'], 12, 'start')
    if 'y_label' in q:
        p.text('y_label', (ox+8, -h-16), q['y_label'], 12, 'start')
    p.terminals.update(origin=(ox, oy), x_end=(w+14, oy), y_end=(ox, -h-14))
    if 'grid_step' in q:
        dx, dy = pt(q['grid_step'], 'grid_step')
        for axis, span, step in [('x', x1-x0, dx), ('y', y1-y0, dy)]:
            if step <= 0 or span/step > 60 or span/step < 1 or abs(span/step-round(span/step)) > 1e-8:
                raise ValueError('Grid must evenly divide the range into 1–60 cells')
            n = round(span/step)
            for i in range(n+1):
                x, y = w*i/n, -h*i/n
                if axis == 'x' and abs(x-ox) > .01:
                    p.line(f'gx{i}', (x, 0), (x, -h), width=.7)
                if axis == 'y' and abs(y-oy) > .01:
                    p.line(f'gy{i}', (0, y), (w, y), width=.7)
    frame = q.get('frame_ticks', False)
    if not isinstance(frame, bool):
        raise ValueError('frame_ticks must be boolean')
    if frame and x0 < 0:
        p.line('left_scale', (0, 0), (0, -h), width=.8)
    if frame and y0 < 0:
        p.line('bottom_scale', (0, 0), (w, 0), width=.8)
    for axis, values in ticks.items():
        if not isinstance(values, list) or len(values) > 40 or len(set(values)) != len(values):
            raise ValueError('Invalid or repeated ticks')
        digits = q.get('decimals', {}).get(axis)
        if digits is not None and (type(digits) is not int or not 0 <= digits <= 6):
            raise ValueError('Invalid tick precision')
        for i, value in enumerate(values):
            v = num(value, 'tick')
            if v == 0:
                continue
            label = f'{v:.{digits}f}' if digits is not None else f'{v:g}'
            if float(label) != v:
                raise ValueError('Tick precision would change source data')
            x, y = xy(v, 0) if axis == 'x' else xy(0, v)
            if frame:
                x, y = (x, 0) if axis == 'x' else (0, y)
            end = (x, y-4) if axis == 'x' else (x+4, y)
            p.line(f'{axis}_tick{i}', (x, y), end, width=1)
            at = (x, y+13) if axis == 'x' else (x-6, y)
            p.text(f'{axis}_num{i}', at, label, 12, 'middle' if axis == 'x' else 'end')
    horizontal = set()
    for i, pair in enumerate(q.get('guides', [])):
        x, y = xy(*pt(pair, 'guide'))
        if x != ox and y not in horizontal:
            horizontal.add(y)
            p.line(f'guide_h{i}', (ox, y), (x, y), width=1, dash=[3, 3])
        if y != oy:
            p.line(f'guide_v{i}', (x, oy), (x, y), width=1, dash=[3, 3])


def bars(spec, facts):
    """Bar widths are visual. Heights, category order and labels come from source facts."""
    data = facts['data_space']
    rows = data['bars']
    maximum = data['maximum']
    if (not isinstance(rows, list) or not 1 <= len(rows) <= 8 or not math.isfinite(maximum)
            or maximum <= 0 or spec['bars'] != [row['id'] for row in rows]):
        raise ValueError('Missing or reordered bars')
    elements = [dict(id='frame', kind='rect', at=[45, 40], width=300, height=192,
                     stroke_width=1.3, object_id='ax')]
    labels = {label['id']: label for label in facts['labels']}

    def label(key, target, at, anchor='middle'):
        src = labels[key]
        elements.append(dict(kind='label', id='label_'+key, label_id=key, object_id=target,
                             at=at, anchor=anchor, size=14, **{k: src[k] for k in ('text','runs') if k in src}))

    label('title', 'ax', [45, 24], 'start')
    step = 300 / len(rows)
    if 'minor' in data:
        step_y = data['minor']
        if not 0 < step_y <= maximum or maximum/step_y > 50:
            raise ValueError('Invalid bar scale increment')
        for i in range(1, math.ceil(maximum/step_y)):
            y = 232 - i*step_y*192/maximum
            elements.append(dict(id=f'tick{i}', object_id='ax', kind='line',
                                 points=[[45,y],[50,y]], stroke_width=1))
    heights = {}
    for i, row in enumerate(rows):
        key, value = row['id'], row['value']
        if not 0 < value <= maximum or key == 'ax':
            raise ValueError('Bar outside scale')
        x = 45 + step*(i+.5)
        y = 232 - value*192/maximum
        elements.append(dict(id=key, object_id=key, kind='rect', at=[x-step*.16,y],
                             width=step*.32, height=232-y, stroke_width=1.5))
        label(key, key, [x, 255])
        heights.setdefault(value, (key, x-step*.16, y))
    for value, (key, x, y) in heights.items():
        if float(labels['tick_'+key]['text']) != value:
            raise ValueError('Tick contradicts bar height')
        label('tick_'+key, 'ax', [38, y+4], 'end')
        elements.append(dict(id='guide_'+key, object_id='ax', kind='line', points=[[45,y],[x,y]],
                             dash=[3,3], stroke_width=1))
    return dict(width=370, height=275, structure=deepcopy(facts), elements=elements)


def pulley_pair(spec, facts):
    """A ceiling tie, under a moving wheel then over a fixed one, free end down."""
    moving, fixed, rope = spec['pulley_pair']
    objects = {o['id']: o for o in facts['objects']}
    if (len({moving, fixed, rope}) != 3 or set(objects) != {moving, fixed, rope}
            or objects[rope]['kind'] != 'rope'
            or facts.get('rope_path') != ['ceiling', moving, fixed, 'down']
            or facts.get('supporting_strands') != 2):
        raise ValueError('Check the source tie, wheel order, free end and supporting strands')
    elements = []
    path = [[50, 20]]
    for key, mount, x, y, sign in [(moving, 'moving', 70, 150, 1), (fixed, 'fixed', 110, 54, -1)]:
        params = objects[key]['params']
        if objects[key]['kind'] != 'pulley' or params.get('mount') != mount or params.get('radius', 20) != 20:
            raise ValueError('Expected a standard moving/fixed pair')
        elements.append(dict(id=key, kind='component', type='pulley', object_id=key,
                             at=[x,y], params=deepcopy(params)))
        for i in range(33):
            angle = math.pi*i/32
            path.append([x-20*math.cos(angle), y+sign*20*math.sin(angle)])
    path.append([130, 186])
    elements.extend([dict(id='ceiling', kind='line', object_id=fixed, points=[[30,20],[165,20]]),
                     dict(id='tie', kind='circle', object_id=rope, center=[50,20], radius=3, fill='black'),
                     dict(id=rope, kind='polyline', object_id=rope, points=path, stroke_width=2)])
    return dict(width=190, height=200, structure=deepcopy(facts), elements=elements)


def verify_blanks(path, facts):
    """Check interiors only, excluding the printed frame, labels and connector ends."""
    from PIL import Image
    if 'blank_regions' not in facts:
        return
    boxes = facts['blank_regions']
    if not isinstance(boxes, list) or not 1 <= len(boxes) <= 32:
        raise ValueError('Expected 1–32 protected blank rectangles')
    with Image.open(path) as image:
        for i, box in enumerate(boxes):
            if (not isinstance(box, list) or len(box) != 4
                    or any(type(x) not in (float, int) or not 0 <= x <= 1 for x in box)):
                raise ValueError('Blank regions require normalized coordinates')
            l, t, r, b = [round(v*size) for v, size in zip(box, image.size*2)]
            if r-l < 2 or b-t < 2:
                raise ValueError('Empty protected rectangle')
            part = image.crop((l,t,r,b)).convert('RGBA')
            white = Image.new('RGB', part.size, 'white')
            white.paste(part, mask=part.getchannel('A'))
            if white.convert('L').getextrema()[0] < 160:
                raise ValueError(f'Protected blank {i+1} contains ink')


def verify_tube_depths(scene, checks):
    """Compare specified tube ends to their own liquid line, even in intentionally wrong options."""
    if not isinstance(checks, list) or not checks:
        raise ValueError('Expected tube_depths checks')
    elements = {e['id']: e for e in scene['elements']}
    for check in checks:
        if not isinstance(check, dict):
            raise ValueError('Invalid tube_depths check')
        tube = elements.get(check.get('tube'))
        level = elements.get(check.get('surface'))
        end = check.get('end', 'last')
        if (not tube or not level or tube is level or end not in ('first', 'last')
                or type(check.get('submerged')) is not bool
                or any(e['kind'] not in ('line', 'polyline') for e in (tube, level))
                or len(level.get('points', [])) != 2 or len(tube.get('points', [])) < 2):
            raise ValueError('Expected a tube endpoint and a horizontal liquid surface')
        (left, height), (right, other) = level['points']
        x, y = tube['points'][0 if end == 'first' else -1]
        if (height != other or not min(left, right) < x < max(left, right)
                or y == height or (y > height) != check['submerged']):
            raise ValueError(f"Tube depth mismatch: {tube['id']} / {level['id']}")
