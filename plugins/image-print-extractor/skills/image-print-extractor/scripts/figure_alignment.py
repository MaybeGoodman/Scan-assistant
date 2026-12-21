"""Constrained registration for host illustrations; never guess the scientific direction."""
from copy import deepcopy
import math


def align(scene, layer, bw, font):
    from figure_components import check_label_element_collisions, check_label_overlaps, label_ink_box
    scene = deepcopy(scene)
    elements = scene['elements']
    by_id = {e['id']: e for e in elements}
    scale = bw.width / scene['width']
    sy = bw.height / scene['height']
    anchors = []

    # Search outwards from the shaft tip towards its approximate origin. The
    # first ink along this axis is the only permitted surface, within a bounded ROI.
    seen = set()
    for spec in layer.get('snap', []):
        line = by_id[spec['id']]
        radius = spec.get('radius', 8)
        if (line['id'] in seen or line['kind'] != 'line' or line.get('arrow') != 'end'
                or len(line['points']) != 2 or not 0 < radius <= 24):
            raise ValueError('Snap requires a unique, directed line and a radius in (0,24]')
        seen.add(line['id'])
        (x, y), (tx, ty) = line['points']
        length = math.hypot(tx-x, ty-y)
        if length <= 2*radius:
            raise ValueError('Arrow too short for the requested anchor search')
        dx, dy = (tx-x)/length, (ty-y)/length
        limit = math.ceil(radius*max(scale, sy))
        hit, gap = None, 0
        for j in range(limit, -limit-1, -1):
            d = radius*j/limit
            pos = [x+d*dx, y+d*dy]
            px, py = int(pos[0]*scale), int(pos[1]*sy)
            if not (0 <= px < bw.width and 0 <= py < bw.height):
                continue
            if bw.getpixel((px, py)) <= 100:
                if j == limit:
                    raise ValueError('Anchor search starts in ink; narrow the source region')
                if hit is None:
                    hit = pos
                elif gap >= 2:
                    raise ValueError('Ambiguous registration contours; narrow the radius or set an anchor')
                gap = 0
            elif hit is not None:
                gap += 1
        if hit is None:
            raise ValueError('No registration ink near the selected arrow')
        line['points'][0] = hit
        anchors.append(hit)

    # Meaning and identity are fixed. The host only authorizes alternate label locations.
    for name, choices in layer.get('label_positions', {}).items():
        label = by_id[name]
        if label['kind'] != 'label' or not isinstance(choices, list) or len(choices) > 16:
            raise ValueError('Expected at most 16 candidate locations per label')
        for at in [label['at'], *choices]:
            label['at'] = at
            x1, y1, x2, y2 = label_ink_box(label, font)
            pad = label.get('size', 18)*.25
            box = (math.floor((x1-pad)*scale), math.floor((y1-pad)*sy),
                   math.ceil((x2+pad)*scale), math.ceil((y2+pad)*sy))
            if box[0] < 0 or box[1] < 0 or box[2] > bw.width or box[3] > bw.height:
                continue
            if bw.crop(box).getextrema()[0] < 200:
                continue
            if any(name in pair for pair in check_label_overlaps(elements, font, pad=pad)):
                continue
            if any(name in pair for pair in check_label_element_collisions(elements, font)):
                continue
            break
        else:
            raise ValueError('No clear label position for ' + name)
    return scene, anchors
