"""Expand host-described components, wires and junctions into the existing black/white primitives.

The host still decides what the original figure contains (understanding) and where each part
goes; this module only turns "a lamp at (x, y)" or "a wire from B1.b to S1.a" into lines,
circles and labels, optionally fits the canvas to the content, and then hands the result to the
unchanged validate_scene/validate_structure/render. It never infers scientific content.

Standard sizes (scene units, size=1, orientation "h"; the local origin is the component centre,
except axes, whose origin is the axis origin):
  Circuit symbols follow the textbook style of docs/style-reference/circuit-sample.png
  (REQUIREMENTS 19.1), all drawn with CIRCUIT_STROKE:
  lamp r=12 with an x reaching the circle; resistor 36x12; rheostat 48x12 with a 24-high slider
  ending in a solid arrowhead touching the body; battery: per cell a short thick line then a long
  thin line, 6 apart, no link wires, 8 leads; switch: hollow pivot circle at -16, lead ends at +16,
  open blade rises ~28 degrees; switch_spdt pivot at -16, contacts at +16/-12 and +16/+12;
  ammeter/voltmeter/motor r=15.5 with an upright serif letter; junction default r=2;
  meter_dial arc radius 60 over 210-330 degrees;
  beaker 60x72; test_tube 16x78; flask bulb r=28, neck 14 wide; alcohol_lamp 52 wide;
  iron_stand base 90x10, rod 132 high; thermometer tube 8 wide, 105 long, bulb r=7;
  asbestos_net 70x6; axes 160x110 by default.
"""
import argparse
from copy import deepcopy
import json
import math
from pathlib import Path
import sys

ORIENTATIONS = {'h': (0, False), 'h-flip': (0, True), 'v': (90, False), 'v-flip': (90, True)}
EXTENDED = {'component', 'wire', 'junction', 'data_curve', 'glass_tube'}
ROUTES = {'direct', 'hv', 'vh', 'manual', 'curve'}
GLASS_TUBE_ROUTES = {'direct', 'hv', 'vh', 'manual', 'arch'}
WIRE_KEYS = {'id', 'kind', 'from', 'to', 'route', 'via', 'connection', 'stroke_width', 'dash', 'arrow'}
GLASS_TUBE_KEYS = {'id', 'kind', 'from', 'to', 'route', 'via', 'connection', 'stroke_width', 'tube_width', 'rubber_joint'}
COMPONENT_KEYS = {'id', 'kind', 'type', 'object_id', 'at', 'orientation', 'size', 'params'}
DATA_CURVE_KEYS = {'id', 'kind', 'axes', 'object_id', 'points', 'stroke_width', 'dash', 'arrow', 'markers'}
CIRCUIT_STROKE = 1.0       # wires and circuit symbols share one width; only the battery's short line is thicker
CIRCUIT_TYPES = {'lamp', 'resistor', 'rheostat', 'battery', 'switch', 'switch_spdt', 'ammeter', 'voltmeter', 'motor'}
PHYSICAL_ELECTRICAL_TYPES = {
    'phys_meter', 'phys_knife_switch', 'phys_rheostat', 'phys_rotary_rheostat',
    'phys_lamp_holder', 'phys_battery', 'phys_resistor', 'binding_post',
}
JUNCTION_KEYS = {'id', 'kind', 'at', 'object_id', 'radius'}
COMPONENT_TEMPLATE_VERSION = '1.4.1'


def num(value, what):
    if type(value) not in {int, float} or not math.isfinite(value):
        raise ValueError(f'{what} 必须是有限数值')
    return float(value)


def pt(value, what):
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError(f'{what} 必须是 [x, y]')
    return [num(value[0], what), num(value[1], what)]


def runs_of(value, what):
    """A label value may be plain text or runs with sub/sup, like scene labels."""
    if isinstance(value, str) and value:
        return {'text': value}
    if isinstance(value, list) and value and all(isinstance(r, dict) and isinstance(r.get('text'), str) for r in value):
        return {'runs': deepcopy(value)}
    raise ValueError(f'{what} 必须是非空文字或 runs 列表')


# ---------------------------------------------------------------- local drawing helpers
class Parts:
    def __init__(self):
        self.items, self.terminals, self.meta = [], {}, {}

    def add(self, name, kind, **fields):
        self.items.append((name, dict(kind=kind, **fields)))

    def line(self, name, *points, width=1.5, arrow=None, dash=None):
        fields = {'points': [list(p) for p in points], 'stroke_width': width}
        if arrow:
            fields['arrow'] = arrow
        if dash:
            fields['dash'] = dash
        self.add(name, 'line' if len(points) == 2 else 'polyline', **fields)

    def circle(self, name, center, radius, fill=None, width=1.5):
        fields = {'center': list(center), 'radius': radius, 'stroke_width': width}
        if fill:
            fields['fill'] = fill
        self.add(name, 'circle', **fields)

    def text(self, name, at, value, size=15, anchor='middle', centre=True, style=None, **extra):
        """Fixed component text. With centre=True, at is the visual centre and the baseline is placed
        below it after rotation, so letters stay centred and upright in rotated components.
        style: 'upright' / 'italic', or None for the automatic convention (letters italic, digits upright)."""
        fields = dict(at=list(at), size=size, anchor=anchor, symbol=True, baseline=size * .35 if centre else 0)
        if style:
            fields['style'] = style
        fields.update(extra)
        self.add(name, 'label', **fields, **runs_of(value, name))


def letter_meter(parts, letter, subscript, size=20):
    """Meter: circle r=15.5 (about 1.3 lamp diameters) with an upright serif letter (19.1, 25.1)."""
    parts.circle('circle', (0, 0), 15.5, width=CIRCUIT_STROKE)
    value = letter if not subscript else [{'text': letter}, {'text': str(subscript), 'script': 'sub'}]
    parts.text('letter', (0, 0), value, size, style='upright')
    parts.terminals.update(a=(-15.5, 0), b=(15.5, 0))


def c_lamp(p, _):
    d = 12 * math.sqrt(.5)
    p.circle('circle', (0, 0), 12, width=CIRCUIT_STROKE)
    p.line('x1', (-d, -d), (d, d), width=CIRCUIT_STROKE)
    p.line('x2', (-d, d), (d, -d), width=CIRCUIT_STROKE)
    p.terminals.update(a=(-12, 0), b=(12, 0))


def c_resistor(p, _):
    p.add('body', 'rect', at=[-18, -6], width=36, height=12, stroke_width=CIRCUIT_STROKE)
    p.terminals.update(a=(-18, 0), b=(18, 0))


def c_rheostat(p, q):
    slider = num(q.get('slider', .5), 'rheostat.slider')
    if not 0 <= slider <= 1:
        raise ValueError('rheostat.slider 应在 0–1 之间')
    x = -24 + 48 * slider
    p.add('body', 'rect', at=[-24, -6], width=48, height=12, stroke_width=CIRCUIT_STROKE)
    # Slider: a vertical line one lamp-diameter high ending in a slim solid arrowhead whose tip touches the body.
    p.line('slider', (x, -30), (x, -15), width=CIRCUIT_STROKE)
    p.add('slider_head', 'polygon', points=[[x, -6], [x - 3, -16], [x + 3, -16]], fill='black', stroke_width=.5)
    p.terminals.update(a=(-24, 0), b=(24, 0), p=(x, -30))


def c_battery(p, q):
    cells = q.get('cells', 1)
    if type(cells) is not int or not 1 <= cells <= 6:
        raise ValueError('battery.cells 应为 1–6 的整数')
    positive = q.get('positive', 'a')
    if positive not in {'a', 'b'}:
        raise ValueError('battery.positive 只能为 a 或 b')
    # Textbook cell (19.1): long thin line = positive, short thick line = negative, 6 apart; cells sit
    # side by side at the same pitch with no link wires; leads touch the outermost lines.
    inner = 12 * cells - 6
    half = inner / 2 + 8
    left = -half + 8
    for k in range(cells):
        x0, x1 = left + 12 * k, left + 12 * k + 6
        long_x, short_x = (x0, x1) if positive == 'a' else (x1, x0)
        p.line(f'long{k + 1}', (long_x, -10.5), (long_x, 10.5), width=CIRCUIT_STROKE)
        p.line(f'short{k + 1}', (short_x, -5.5), (short_x, 5.5), width=3 * CIRCUIT_STROKE)
    p.line('lead_a', (-half, 0), (left, 0), width=CIRCUIT_STROKE)
    p.line('lead_b', (left + inner, 0), (half, 0), width=CIRCUIT_STROKE)
    if q.get('mark_positive'):
        p.text('plus', ((-half + 4) if positive == 'a' else (half - 4), -16), '+', 12, style='upright')
    p.terminals.update(a=(-half, 0), b=(half, 0))


PIVOT_R = 3          # hollow pivot circle of a switch (19.1)
BLADE_ANGLE = 28     # degrees above the lead line when open
BLADE_LENGTH = 32    # about the pivot-to-lead gap, as in the reference figure


def contact(p, name, at):
    p.circle(name, at, 2.2, fill='black', width=1)


def pivot(p, at=(-16, 0)):
    p.circle('pivot', at, PIVOT_R, fill='white', width=CIRCUIT_STROKE)


def blade(p, angle, length=BLADE_LENGTH, start=(-16, 0)):
    """Blade from the pivot circle's edge; angle in degrees, negative y is up."""
    t = math.radians(angle)
    x0, y0 = start[0] + PIVOT_R * math.cos(t), start[1] + PIVOT_R * math.sin(t)
    p.line('blade', (round(x0, 4), round(y0, 4)),
           (round(x0 + length * math.cos(t), 4), round(y0 + length * math.sin(t), 4)), width=CIRCUIT_STROKE)


def c_switch(p, q):
    state, side = q.get('state', 'open'), q.get('blade_side', 'up')
    if state not in {'open', 'closed'} or side not in {'up', 'down'}:
        raise ValueError('switch.state 只能为 open/closed，blade_side 只能为 up/down')
    pivot(p)
    if state == 'closed':
        blade(p, 0, 16 + 16 - PIVOT_R)
    else:
        blade(p, -BLADE_ANGLE if side == 'up' else BLADE_ANGLE)
    p.terminals.update(a=(-16 - PIVOT_R, 0), b=(16, 0))


def c_switch_spdt(p, q):
    to = q.get('to', 'b')
    if to not in {'b', 'c'}:
        raise ValueError('switch_spdt.to 只能为 b 或 c')
    pivot(p)
    contact(p, 'contact_b', (16, -12))
    contact(p, 'contact_c', (16, 12))
    angle = math.degrees(math.atan2(-12 if to == 'b' else 12, 32))
    blade(p, angle, math.hypot(32, 12) - PIVOT_R - 2.2)
    p.terminals.update(a=(-16 - PIVOT_R, 0), b=(16, -12), c=(16, 12))


def c_ammeter(p, q):
    letter_meter(p, 'A', q.get('subscript'))


def c_voltmeter(p, q):
    letter_meter(p, 'V', q.get('subscript'))


def c_motor(p, _):
    letter_meter(p, 'M', None)


def polar(r, degrees):
    t = math.radians(degrees)
    return (r * math.cos(t), r * math.sin(t))


def c_meter_dial(p, q):
    ranges = q.get('ranges', [[0, 3]])
    if (not isinstance(ranges, list) or not 1 <= len(ranges) <= 2
            or any(not isinstance(r, list) or len(r) != 2 or num(r[1], 'range') <= num(r[0], 'range') for r in ranges)):
        raise ValueError('meter_dial.ranges 应为 1–2 组 [最小, 最大]')
    major, minor = q.get('major_ticks', 3), q.get('minor_ticks', 10)
    if type(major) is not int or type(minor) is not int or not 1 <= major <= 20 or not 1 <= minor <= 10:
        raise ValueError('meter_dial.major_ticks 应为 1–20，minor_ticks 应为 1–10 的整数')
    radius, a0, a1 = 60, 210, 330
    p.add('scale', 'arc', center=[0, 0], rx=radius, ry=radius, start=a0, end=a1, stroke_width=1.5)
    divisions = major * minor
    mid_ticks = q.get('mid_ticks', True)
    for i in range(divisions + 1):
        angle = a0 + (a1 - a0) * i / divisions
        is_major = (i % minor == 0)
        is_mid = (bool(mid_ticks) and minor >= 2 and minor % 2 == 0 and i % minor == minor // 2)
        length = 9.5 if is_major else (6.8 if is_mid else 4.2)
        width = 1.5 if is_major else (1.2 if is_mid else 0.9)
        p.line(f'tick{i}', polar(radius, angle), polar(radius + length, angle), width=width)

    def fmt(value):
        return str(int(value)) if float(value).is_integer() else f'{value:g}'

    placement = q.get('range_placement', 'auto')
    if placement not in {'auto', 'outer_first', 'inner_first'}:
        raise ValueError('meter_dial.range_placement 只能为 auto、outer_first 或 inner_first')
    if placement == 'auto':
        # Textbook convention: the larger range sits outside (above) the arc, the smaller one inside.
        spans = [num(h, 'range') - num(l, 'range') for l, h in ranges]
        outer_index = spans.index(max(spans)) if len(ranges) == 2 else 0
    else:
        outer_index = 0 if placement == 'outer_first' else 1
    for index, (low, high) in enumerate(ranges):
        inner_offset = num(q.get('inner_label_offset', 14), 'meter_dial.inner_label_offset')
        label_size = num(q.get('scale_label_size', 11), 'meter_dial.scale_label_size')
        if not 8 <= inner_offset <= 24 or not 8 <= label_size <= 14:
            raise ValueError('meter_dial.inner_label_offset 应在 8–24，scale_label_size 应在 8–14 之间')
        if len(ranges) == 1:
            r = radius + 20
        else:
            r = radius + 21 if index == outer_index else radius - inner_offset
        for k in range(major + 1):
            angle = a0 + (a1 - a0) * k / major
            p.text(f'value{index}_{k}', polar(r, angle), fmt(low + (high - low) * k / major), label_size,
                   style='upright', small=True)

    if 'needle' in q or 'needle_index' in q:
        which = q.get('needle_range', 0)
        if type(which) is not int or not 0 <= which < len(ranges):
            raise ValueError('meter_dial.needle_range 超出 ranges')
        low, high = ranges[which]
        if 'needle_index' in q:
            idx_val = num(q['needle_index'], 'meter_dial.needle_index')
            if not 0 <= idx_val <= divisions:
                raise ValueError('meter_dial.needle_index 超出总分度')
            value = low + (high - low) * idx_val / divisions
            if 'needle' in q and abs(num(q['needle'], 'meter_dial.needle') - value) > 1e-6:
                raise ValueError('meter_dial.needle 与 needle_index 不一致')
        else:
            value = num(q['needle'], 'meter_dial.needle')
        if not low <= value <= high:
            raise ValueError('meter_dial.needle 超出所选量程')
        angle = a0 + (a1 - a0) * (value - low) / (high - low)
        p.line('needle', polar(radius * .12, angle), polar(radius - 2, angle), width=1.6)
        p.circle('pivot', (0, 0), 2.2, fill='black', width=0.8)
        p.meta['reading'] = {
            'kind': 'meter_dial', 'min': low, 'max': high, 'value': value, 'a0': a0, 'a1': a1,
            'min_division': (high - low) / divisions, 'ranges': ranges, 'needle_range': which,
            'wired_terminals': q.get('wired_terminals'),
        }

    unit = q.get('unit')
    if unit is not None:
        # Below the pivot: the needle only sweeps the upper sector, so the unit letter is never crossed.
        p.text('unit', (0, 11), unit, 13, style='upright', avoid_needle=True)
    names = q.get('terminals', [])
    if (not isinstance(names, list) or len(names) > 4 or len(set(names)) != len(names)
            or any(not isinstance(n, str) or not n for n in names)):
        raise ValueError('meter_dial.terminals 应为最多 4 个互不相同的名称，如 ["-", "0.6", "3"]')
    wired = q.get('wired_terminals', [])
    if not isinstance(wired, list) or any(w not in names for w in wired):
        raise ValueError('meter_dial.wired_terminals 必须全部属于 meter_dial.terminals')
    for k, name in enumerate(names):
        x = 0 if len(names) == 1 else -40 + 80 * k / (len(names) - 1)
        _post(p, f'post{k}', (x, 30))
        p.text(f'post{k}_name', (x, 44), display_terminal(name), 11, style='upright')
        p.terminals[name] = (x, 30)
        if name in wired:
            dx = -12 if x <= 0 else 12
            p.add(f'lead_{k}', 'curve', points=[[x, 30], [x + dx * 0.4, 24], [x + dx, 24], [x + dx * 1.3, 34]],
                  stroke_width=1.4)


def display_terminal(name):
    """Printed text for a terminal name: a bare minus uses the true minus sign U+2212."""
    return '\u2212' if name in {'-', '\u2212'} else name


def liquid_level(q, what):
    if 'liquid' not in q:
        return None
    value = num(q['liquid'], what)
    if not 0 < value < 1:
        raise ValueError(f'{what} 应在 0–1 之间（不含端点）')
    return value


def c_lens(p, q):
    style = q.get('style', 'convex')
    if style not in ('convex', 'concave'):
        raise ValueError('lens.style must be convex or concave')
    for side in (-1, 1):
        path = []
        for y in range(-42, 43, 2):
            depth = (1 - (y / 42)**2)
            width = 1 + 10*depth if style == 'convex' else 12 - 8*depth
            path.append((side*width, y))
        p.line('left' if side < 0 else 'right', *path)
    end = 1 if style == 'convex' else 12
    for y, name in [(-42, 'top'), (42, 'bottom')]:
        p.line(name, (-end, y), (end, y))
    p.terminals.update(center=(0, 0), top=(0, -42), bottom=(0, 42))


def c_lever(p, q):
    pivot = num(q.get('pivot', .5), 'lever.pivot')
    if not 0 < pivot < 1:
        raise ValueError('lever.pivot must be inside the bar')
    x = 120*pivot - 60
    p.line('bar', (-60, 0), (60, 0), width=3)
    p.line('support', (x-10, 14), (x, 1), (x+10, 14), (x-10, 14))
    p.terminals.update(left=(-60, 0), right=(60, 0), pivot=(x, 0))


def c_electrolytic_cell(p, q):
    level = liquid_level(q, 'electrolytic_cell.liquid')
    if level is None:
        raise ValueError('Electrolyte level required')
    surface = 32-60*level
    p.line('vessel', (-44,-32), (-44,32), (44,32), (44,-32))
    p.line('surface', (-44,surface), (44,surface))
    for name, x in [('left', -22), ('right', 22)]:
        depth = num(q.get(name+'_end', 22), name+'_end')
        if not -30 <= depth <= 30:
            raise ValueError('Electrode end outside vessel')
        immersed = q.get(name+'_immersed')
        if immersed is not None and immersed is not (depth > surface):
            raise ValueError('Electrode immersion contradicts source')
        p.add(name, 'rect', at=[x-4,-46], width=8, height=46+depth, fill='white', stroke_width=1.5)
        p.terminals[name] = (x, -46)


def c_reagent_bottle(p, q):
    if q.get('mouth', 'wide') not in ('wide', 'narrow'):
        raise ValueError('mouth must be wide or narrow')
    n = 9 if q.get('mouth') == 'narrow' else 21
    p.line('body', (-n, -44), (-n, -31), (-28, -24), (-28, 37), (-25, 41),
           (25, 41), (28, 37), (28, -24), (n, -31), (n, -44))
    for sign, name in [(-1, 'left'), (1, 'right')]:
        p.line(name, (n*sign, -44), ((n+3)*sign, -44), ((n+3)*sign, -40), (n*sign, -40))
    if q.get('stopper'):
        p.line('stopper', (-n+2, -31), (-n, -49), (n, -49), (n-2, -31), (-n+2, -31))
    level = liquid_level(q, 'reagent_bottle.liquid')
    if level:
        p.line('liquid', (-28, 37-60*level), (28, 37-60*level))
    p.terminals.update(mouth=(0, -44), base=(0, 41))


def c_four_stroke(p, q):
    """Ideal textbook cycle. Override valves only to preserve explicit source states."""
    stroke = q.get('stroke')
    stages = ('intake', 'compression', 'power', 'exhaust')
    if stroke not in stages:
        raise ValueError('four_stroke.stroke must name a stroke')
    fraction = num(q.get('progress', .5), 'four_stroke.progress')
    if not 0 <= fraction <= 1:
        raise ValueError('progress must be between 0 and 1')
    angle = math.pi * (stages.index(stroke) + fraction)
    radius, rod = 22, 62
    x, y = radius * math.sin(angle), 48 - radius * math.cos(angle)
    pin_y = y - math.sqrt(rod**2 - x**2)
    p.line('wall', (-32, 20), (-32, -65), (-23, -65))
    p.line('head', (-9, -65), (9, -65))
    p.line('right', (23, -65), (32, -65), (32, 20))
    for ident, cx, opened in [('inlet', -16, stroke == 'intake'), ('outlet', 16, stroke == 'exhaust')]:
        value = q.get(ident, opened)
        if type(value) is not bool:
            raise ValueError('Valve states must be boolean')
        vy = -58 if value else -65
        p.line(ident, (cx-8, vy), (cx+8, vy), width=2.5)
        p.line(ident+'stem', (cx, vy), (cx, -79))
    p.line('piston', (-31, pin_y+7), (-31, pin_y-8), (31, pin_y-8), (31, pin_y+7), (-31, pin_y+7))
    p.line('ring', (-31, pin_y-4), (31, pin_y-4))
    p.circle('wheel', (0, 48), radius)
    p.line('arm', (0, 48), (x, y), width=3)
    p.line('rod', (x, y), (0, pin_y), width=2.5)
    for name, point in [('shaft', (0, 48)), ('crank', (x, y)), ('pin', (0, pin_y))]:
        p.circle(name, point, 3, fill='white')
        p.terminals[name] = point


def c_pulley(p, q):
    r = num(q.get('radius', 20), 'pulley.radius')
    if not 10 <= r <= 60 or q.get('mount', 'fixed') not in ('fixed', 'moving'):
        raise ValueError('Invalid pulley radius or mount')
    side = 1 if q.get('mount') == 'moving' else -1
    p.circle('rim', (0, 0), r)
    p.circle('hub', (0, 0), 3)
    p.line('support', (0, side*3), (0, side*(r+14)))
    p.line('pin', (-7, side*(r+14)), (7, side*(r+14)))
    p.terminals.update(left=(-r, 0), right=(r, 0), axle=(0, 0), pin=(0, side*(r+14)))


def c_right_angle(p, q):
    size = num(q.get('size', 10), 'right_angle.size')
    if not 4 <= size <= 40:
        raise ValueError('right_angle.size outside 4–40')
    p.line('corner', (size, 0), (size, -size), (0, -size))


def c_beaker(p, q):
    if q.get('spout'):
        p.line('wall', (-36, -40), (-30, -35), (-30, 36), (30, 36), (30, -36), (33, -40))
    else:
        p.line('wall', (-34, -40), (-30, -36), (-30, 36), (30, 36), (30, -36), (34, -40))
    level = liquid_level(q, 'beaker.liquid')
    if level is not None:
        y = 36 - 72 * level
        p.line('liquid', (-30, y), (30, y), width=1.2)
        if q.get('water_ticks'):
            # Textbook dashed water-texture ticks below the liquid surface
            rows = max(2, int((32 - y) // 9))
            for r_idx in range(rows):
                ty = y + 6 + r_idx * ((30 - y) / max(1, rows))
                if ty >= 33:
                    break
                offset = 4 if r_idx % 2 else 0
                p.line(f'wtick{r_idx}', (-26 + offset, round(ty, 2)), (26 - offset, round(ty, 2)),
                       width=0.7, dash=[4, 4])
    top_y = -36
    lid = q.get('lid')
    if lid:
        p.add('lid', 'rect', at=[-33, -42], width=66, height=4, fill='white', stroke_width=1.4)
        holes = list(lid.get('holes', [])) if isinstance(lid, dict) else []
        if isinstance(lid, dict) and lid.get('vent_x') is not None:
            holes.append({'x': lid['vent_x']})
        if not isinstance(holes, list):
            raise ValueError('beaker.lid.holes 应为孔位列表')
        for idx_h, hole in enumerate(holes):
            spec = hole if isinstance(hole, dict) else {'x': hole}
            hx = num(spec.get('x'), 'beaker.lid.holes.x')
            if not -28 <= hx <= 28:
                raise ValueError('beaker.lid.holes.x 应在 -28–28 之间')
            if spec.get('kind') == 'thermometer':
                continue  # the thermometer tube itself fills this hole
            name = 'lid_vent' if idx_h == 0 and len(holes) == 1 else f'lid_hole{idx_h}'
            p.circle(name, (hx, -40), num(spec.get('r', 1.8), 'beaker.lid.holes.r'), fill='white', width=1.0)
        if isinstance(lid, dict) and lid.get('steam'):
            for idx_s, sx in enumerate((-16, 14)):
                p.add(f'steam{idx_s}', 'curve',
                      points=[[sx, -44], [sx - 3, -50], [sx + 3, -54], [sx, -60]], stroke_width=0.9)
        top_y = -42
    p.terminals.update(top=(0, top_y), bottom=(0, 36))


def c_test_tube(p, q):
    p.line('left', (-8, -40), (-8, 30))
    p.line('right', (8, -40), (8, 30))
    p.add('bottom', 'arc', center=[0, 30], rx=8, ry=8, start=0, end=180, stroke_width=1.5)
    level = liquid_level(q, 'test_tube.liquid')
    liq_y = None
    if level is not None:
        if num(q.get('angle', 0), 'test_tube.angle') != 0:
            raise ValueError('倾斜试管的液面请用基础图元按原图绘制（液面应保持水平）')
        liq_y = 38 - 78 * level
        half = 8 if liq_y <= 30 else math.sqrt(max(0, 64 - (liq_y - 30) ** 2))
        p.line('liquid', (-half, liq_y), (half, liq_y), width=1.1)
        if q.get('water_ticks'):
            rows = max(2, int((30 - liq_y) // 8))
            for idx_w in range(rows):
                ty = liq_y + 5 + idx_w * ((30 - liq_y) / max(1, rows))
                if ty >= 30:
                    break
                p.line(f'wtick{idx_w}', (-5.5, round(ty, 2)), (5.5, round(ty, 2)), width=0.65, dash=[3, 2])
    if q.get('strip'):
        # Diagonal litmus / cloth strip resting inside the tube (e.g. dry vs moist red cloth in Cl2 tests).
        p.add('strip', 'polygon', points=[[-5, 29], [2, 8], [5.5, 9.5], [-1.5, 30.5]], fill='white', stroke_width=1.1)
    top_y = -40
    in_depth = q.get('in_depth', 'none')
    out_depth = q.get('out_depth', 'none')
    if in_depth not in {'none', 'deep', 'shallow'} or out_depth not in {'none', 'deep', 'shallow'}:
        raise ValueError('test_tube.in_depth/out_depth 只能为 none/deep/shallow')
    if q.get('stopper'):
        p.add('stopper', 'polygon', points=[[-9, -46], [9, -46], [8, -37], [-8, -37]], fill='white', stroke_width=1.4)
        p.line('stopper_hatch', (-8, -42), (8, -42), width=0.6, dash=[2, 2])
        top_y = -46
        if in_depth != 'none':
            end_y = 26 if in_depth == 'deep' else -29
            p.line('in_tube_l', (-4.2, -52), (-4.2, end_y), width=1.0)
            p.line('in_tube_r', (-1.8, -52), (-1.8, end_y), width=1.0)
            p.terminals['inlet'] = (-3.0, -52)
        if out_depth != 'none':
            end_y = 26 if out_depth == 'deep' else -29
            p.line('out_tube_l', (1.8, -52), (1.8, end_y), width=1.0)
            p.line('out_tube_r', (4.2, -52), (4.2, end_y), width=1.0)
            p.terminals['outlet'] = (3.0, -52)
    p.terminals.update(top=(0, top_y), bottom=(0, 38))


def c_flask(p, q):
    r, cy = 28, 10
    neck = 7
    y_join = cy - math.sqrt(r * r - neck * neck)
    angle = math.degrees(math.atan2(y_join - cy, neck))
    # From the right neck joint clockwise round the bottom to the left joint, leaving the neck open.
    p.add('bulb', 'arc', center=[0, cy], rx=r, ry=r, start=angle, end=180 - angle, stroke_width=1.5)
    p.line('neck_left', (-neck, -40), (-neck, y_join))
    p.line('neck_right', (neck, -40), (neck, y_join))
    top = -40
    if q.get('stopper'):
        p.add('stopper', 'rect', at=[-9, -48], width=18, height=10, stroke_width=1.5)
        top = -48
    level = liquid_level(q, 'flask.liquid')
    if level is not None:
        y = cy + r - 2 * r * level
        half = math.sqrt(max(0, r * r - (y - cy) ** 2))
        p.line('liquid', (-half, y), (half, y))
    p.terminals.update(top=(0, top), bottom=(0, cy + r))


def c_alcohol_lamp(p, q):
    p.add('body', 'polygon', points=[[-26, 30], [26, 30], [22, 2], [-22, 2]], stroke_width=1.5)
    if q.get('base'):
        p.add('base', 'rect', at=[-30, 30], width=60, height=5, stroke_width=1.5)
    level = liquid_level(q, 'alcohol_lamp.liquid')
    if level is not None:
        y = 30 - 28 * level
        half = 26 - 4 * level
        p.line('liquid', (-half, y), (half, y), width=1.1, dash=[4, 2])
    p.line('shoulder', (-22, 2), (-8, -6), (8, -6), (22, 2))
    p.add('neck', 'rect', at=[-5, -14], width=10, height=8, stroke_width=1.5)
    p.line('wick', (0, -14), (0, -20))
    top = -20
    if q.get('lit'):
        p.add('flame_left', 'curve', points=[[0, -20], [-10, -26], [-6, -38], [0, -46]], stroke_width=1.5)
        p.add('flame_right', 'curve', points=[[0, -20], [10, -26], [6, -38], [0, -46]], stroke_width=1.5)
        if q.get('inner_flame'):
            p.add('inner_flame_left', 'curve', points=[[0, -21], [-5, -26], [-3, -33], [0, -37]], stroke_width=1.0)
            p.add('inner_flame_right', 'curve', points=[[0, -21], [5, -26], [3, -33], [0, -37]], stroke_width=1.0)
        top = -46
    bottom = 35 if q.get('base') else 30
    p.terminals.update(top=(0, top), bottom=(0, bottom), fuel=(20, 16))


def c_iron_stand(p, q):
    """Iron stand assembled coaxially: x = 0 is the apparatus axis (ring, net, beaker, lamp, hanger, clamp).

    The rod stands at rod_x (default -58), clear of a 70-wide asbestos net, a spouted beaker and the lamp,
    so supports never pierce the vessels. The base (default 110 wide) spans the rod foot and the lamp
    position; base_top (y = 52) is where the alcohol lamp's bottom rests.
    """
    base_w = num(q.get('base_width', 110), 'iron_stand.base_width')
    rod_x = num(q.get('rod_x', -58), 'iron_stand.rod_x')
    if not -90 <= rod_x <= -40:
        raise ValueError('iron_stand.rod_x 应在 -90–-40 之间（立杆须位于器材外侧）')
    base_x = rod_x - 12
    if base_x + base_w < 34:
        raise ValueError('iron_stand.base_width 太小：底座需覆盖立杆与酒精灯（至少到 x=34）')
    rod_top = num(q.get('rod_top', -70), 'iron_stand.rod_top')
    if not -200 <= rod_top <= -40:
        raise ValueError('iron_stand.rod_top 应在 -200–-40 之间')
    p.add('base', 'rect', at=[base_x, 52], width=base_w, height=10, stroke_width=1.5)
    p.line('rod', (rod_x, 52), (rod_x, rod_top), width=2)
    for key, name in (('clamp_y', 'clamp'), ('clamp2_y', 'clamp2'), ('ring_y', 'ring'), ('shelf_y', 'shelf')):
        if key not in q:
            continue
        y = num(q[key], f'iron_stand.{key}')
        if not rod_top + 2 <= y <= 48:
            raise ValueError(f'iron_stand.{key} 应在立杆范围内（{rod_top + 2:g}–48）')
        if name in {'clamp', 'clamp2'}:
            jaw_x = num(q.get(f'{name}_x', 0 if name == 'clamp' else 20), f'iron_stand.{name}_x')
            p.circle(f'{name}_boss', (rod_x, y), 2.4, fill='black', width=1.0)
            p.line(f'{name}_arm', (rod_x, y), (jaw_x - 5, y), width=1.6)
            p.line(f'{name}_jaw_top', (jaw_x - 5, y - 3), (jaw_x + 5, y - 3), width=1.4)
            p.line(f'{name}_jaw_bottom', (jaw_x - 5, y + 3), (jaw_x + 5, y + 3), width=1.4)
            p.terminals[name] = (jaw_x, y)
        elif name == 'ring':
            rx = num(q.get('ring_rx', 36), 'iron_stand.ring_rx')
            if not 20 <= rx <= -rod_x - 6:
                raise ValueError('iron_stand.ring_rx 应不小于 20，且铁圈不能碰到立杆')
            p.circle('ring_boss', (rod_x, y), 2.4, fill='black', width=1.0)
            p.line('ring_arm', (rod_x, y), (-rx, y), width=1.6)
            p.add('ring', 'ellipse', center=[0, y], rx=rx, ry=4, stroke_width=1.5)
            p.terminals['ring'] = (0, y - 4)
        else:
            p.circle('shelf_boss', (rod_x, y), 2.5, fill='black', width=1.0)
            p.line('shelf_arm', (rod_x, y), (-36, y), width=1.6)
            p.add('shelf_plate', 'rect', at=[-36, y - 4], width=72, height=4, fill='white', stroke_width=1.3)
            p.terminals['shelf'] = (0, y - 4)
    if q.get('hanger'):
        hcfg = q['hanger'] if isinstance(q['hanger'], dict) else {}
        hy = num(hcfg.get('y', rod_top + 4), 'iron_stand.hanger.y')
        hx = num(hcfg.get('x', 0), 'iron_stand.hanger.x')
        if not rod_top + 2 <= hy <= 48:
            raise ValueError('iron_stand.hanger.y 应在立杆范围内')
        p.circle('hanger_boss', (rod_x, hy), 2.4, fill='black', width=1.0)
        p.line('hanger_arm', (rod_x, hy), (hx + 8, hy), width=1.6)
        p.line('hanger_hook', (hx, hy), (hx, hy + 6), width=1.2)
        p.terminals['hanger'] = (hx, hy + 6)
    p.terminals.update(base=(0, 62), base_top=(0, 52), top=(rod_x, rod_top))


def c_thermometer(p, q):
    low, high = num(q.get('min', 0), 'thermometer.min'), num(q.get('max', 100), 'thermometer.max')
    if high <= low:
        raise ValueError('thermometer.max 必须大于 min')
    y_low, y_high = 40, -55

    def y_of(value):
        return y_low + (y_high - y_low) * (value - low) / (high - low)
    p.line('left', (-4, -60), (-4, 46))
    p.line('right', (4, -60), (4, 46))
    p.add('cap', 'arc', center=[0, -60], rx=4, ry=4, start=180, end=360, stroke_width=1.5)
    p.circle('bulb', (0, 52), 7, fill='black')
    major = q.get('major')
    if major is not None:
        step = num(major, 'thermometer.major')
        if step <= 0:
            raise ValueError('thermometer.major must be positive')
        count = (high - low) / step
        if count > 40 or round(count) < 1 or abs(count - round(count)) > 1e-9:
            raise ValueError('thermometer.major 必须整除量程且刻度不超过 40 格')
        for k in range(int(round(count)) + 1):
            value = low + step * k
            y = y_of(value)
            p.line(f'tick{k}', (4, y), (12, y), width=1)
            if q.get('labels', True):
                p.text(f'label{k}', (15, y), f'{value:g}', 10, 'start')
    if 'value' in q:
        value = num(q['value'], 'thermometer.value')
        if not low <= value <= high:
            raise ValueError('thermometer.value 超出量程')
        top = y_of(value)
        p.add('column', 'rect', at=[-2, top], width=4, height=46 - top, fill='black', stroke_width=.5)
        p.meta['reading'] = {'kind': 'thermometer', 'min': low, 'max': high, 'value': value,
                             'axis': 'y', 'p_low': [0, y_low], 'p_high': [0, y_high]}
    p.terminals.update(top=(0, -64), bulb=(0, 52))


def c_clinical_thermometer(p, q):
    """Horizontal clinical thermometer (default 35–42 ℃, 0.1 ℃ minor ticks); never prints the reading answer."""
    low, high = num(q.get('min', 35), 'clinical_thermometer.min'), num(q.get('max', 42), 'clinical_thermometer.max')
    if high <= low:
        raise ValueError('clinical_thermometer.max 必须大于 min')
    major = num(q.get('major', 1), 'clinical_thermometer.major')
    minor = q.get('minor', 10)
    if type(minor) is not int or not 1 <= minor <= 10:
        raise ValueError('clinical_thermometer.minor 应为 1–10 的整数')
    count = (high - low) / major
    if major <= 0 or count > 20 or abs(count - round(count)) > 1e-9:
        raise ValueError('clinical_thermometer.major 必须整除量程且主刻度不超过 20 格')
    x_low, x_high = -120.0, 125.0

    def x_of(val):
        return x_low + (x_high - x_low) * (val - low) / (high - low)

    # Metallic bulb on left + constriction neck + glass body + rounded right tip
    p.add('bulb', 'polygon', points=[[-168, -5], [-146, -5], [-146, 5], [-168, 5]], fill='black', stroke_width=1.2)
    p.circle('bulb_cap', (-168, 0), 5, fill='black', width=1.2)
    p.line('top_wall', (-146, -13), (138, -13), width=1.4)
    p.line('bottom_wall', (-146, 13), (138, 13), width=1.4)
    p.line('left_wall', (-146, -13), (-146, 13), width=1.4)
    p.add('right_cap', 'arc', center=[138, 0], rx=13, ry=13, start=-90, end=90, stroke_width=1.4)
    # Capillary & constriction bend
    p.line('constriction', (-146, 0), (-140, 0), (-137, -3), (-134, 0), (-120, 0), width=1.2)
    p.line('capillary_top', (-120, -2), (134, -2), width=0.7)
    p.line('capillary_bot', (-120, 2), (134, 2), width=0.7)

    # Ticks: major (1.0), mid (0.5 if minor is even), minor (0.1)
    total_minor = int(round(count)) * minor
    for i in range(total_minor + 1):
        val = low + (high - low) * i / total_minor
        x = round(x_of(val), 4)
        is_major = (i % minor == 0)
        is_mid = (minor % 2 == 0 and i % (minor // 2) == 0 and not is_major)
        length = 9 if is_major else (6.5 if is_mid else 4)
        w = 1.2 if is_major else (0.9 if is_mid else 0.7)
        p.line(f'tick{i}', (x, -2), (x, -2 - length), width=w)
        if is_major and q.get('labels', True):
            p.text(f'label{i}', (x, 8), f'{val:g}', 10, 'middle', style='upright')

    unit = q.get('unit', '℃')
    if unit:
        p.text('unit', (-133, 8), unit, 9, 'middle', style='upright')

    if 'value' in q:
        val = num(q['value'], 'clinical_thermometer.value')
        if not low <= val <= high:
            raise ValueError('clinical_thermometer.value 超出量程')
        x_end = round(x_of(val), 4)
        p.add('column', 'rect', at=[-146, -2], width=round(x_end - (-146), 4), height=4, fill='black', stroke_width=0.5)
        p.meta['reading'] = {'kind': 'clinical_thermometer', 'min': low, 'max': high, 'value': val,
                             'axis': 'x', 'p_low': [x_low, 0.0], 'p_high': [x_high, 0.0]}
    p.terminals.update(bulb=(-168, 0), tip=(151, 0))


def c_asbestos_net(p, _):
    p.add('net', 'rect', at=[-35, -3], width=70, height=6, stroke_width=1.5)
    p.line('mesh', (-31, 0), (31, 0), width=.8, dash=[3, 2])
    p.terminals.update(top=(0, -3), bottom=(0, 3))


# ---------------------------------------------------------------- chemistry apparatus library (v1.5.1)
def _rot_pts(pts, deg):
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    return [[round(x * c - y * s, 4), round(x * s + y * c, 4)] for x, y in pts]


def c_funnel(p, q):
    stem_len = num(q.get('stem_length', 30), 'funnel.stem_length')
    if not 10 <= stem_len <= 60:
        raise ValueError('funnel.stem_length 应在 10–60 之间')
    p.line('cone_l', (-20, -18), (-2.5, 4), width=1.5)
    p.line('cone_r', (20, -18), (2.5, 4), width=1.5)
    p.line('stem_l', (-2.5, 4), (-2.5, 4 + stem_len), width=1.3)
    p.line('stem_r', (2.5, 4), (2.5, 4 + stem_len - 4), width=1.3)
    p.line('stem_tip', (-2.5, 4 + stem_len), (2.5, 4 + stem_len - 4), width=1.2)
    if q.get('filter_paper', True):
        p.line('paper_l', (-16, -16), (-1.5, 2), width=0.9, dash=[3, 2])
        p.line('paper_r', (16, -16), (1.5, 2), width=0.9, dash=[3, 2])
    p.terminals.update(top=(0, -18), rim=(-18, -18), stem=(2.5, 4 + stem_len - 2))


def c_separatory_funnel(p, q):
    # Pear-shaped separatory funnel with optional stopper, two liquid layers, and stopcock.
    p.line('neck_l', (-5, -42), (-5, -30), width=1.4)
    p.line('neck_r', (5, -42), (5, -30), width=1.4)
    p.line('rim', (-7, -42), (7, -42), width=1.4)
    p.add('body_l', 'curve', points=[[-5, -30], [-20, -14], [-18, 6], [-2.5, 18]], stroke_width=1.5)
    p.add('body_r', 'curve', points=[[5, -30], [20, -14], [18, 6], [2.5, 18]], stroke_width=1.5)
    p.line('stem_l', (-2.5, 18), (-2.5, 42), width=1.3)
    p.line('stem_r', (2.5, 18), (2.5, 42 - 3), width=1.3)
    p.line('stem_tip', (-2.5, 42), (2.5, 39), width=1.2)
    # Stopcock
    stopcock = q.get('stopcock', 'closed')
    if stopcock not in {'open', 'closed'}:
        raise ValueError('separatory_funnel.stopcock 只能为 open 或 closed')
    p.add('cock_body', 'polygon', points=[[-6, 22], [6, 22], [6, 27], [-6, 27]], fill='white', stroke_width=1.2)
    if stopcock == 'closed':
        p.line('cock_handle', (6, 24.5), (12, 24.5), width=2.0)
    else:
        p.line('cock_handle', (6, 24.5), (10, 19.5), width=2.0)
    top_y = -42
    if q.get('stopper', True):
        p.add('stopper', 'polygon', points=[[-6, -49], [6, -49], [4.5, -41], [-4.5, -41]], fill='white', stroke_width=1.4)
        top_y = -49
    liq = liquid_level(q, 'separatory_funnel.liquid')
    if liq is not None:
        y = 14 - 38 * liq
        half = max(3.5, 14.5 - abs(y + 6) * 0.45)
        p.line('liquid', (-half, round(y, 2)), (half, round(y, 2)), width=1.1)
    liq2 = q.get('liquid2')
    if liq2 is not None:
        v2 = num(liq2, 'separatory_funnel.liquid2')
        if not 0 < v2 < 1:
            raise ValueError('separatory_funnel.liquid2 应在 0–1 之间')
        y2 = 14 - 38 * v2
        half2 = max(3.5, 14.5 - abs(y2 + 6) * 0.45)
        p.line('liquid2', (-half2, round(y2, 2)), (half2, round(y2, 2)), width=1.0, dash=[3, 2])
    p.terminals.update(top=(0, top_y), neck=(0, -36), stem=(0, 41))


def c_thistle_funnel(p, q):
    stem_len = num(q.get('stem_length', 62), 'thistle_funnel.stem_length')
    if not 30 <= stem_len <= 110:
        raise ValueError('thistle_funnel.stem_length 应在 30–110 之间')
    p.line('cup_l', (-13, -30), (-3, -10), width=1.4)
    p.line('cup_r', (13, -30), (3, -10), width=1.4)
    p.line('rim', (-13, -30), (13, -30), width=1.4)
    p.line('stem_l', (-2.5, -10), (-2.5, -10 + stem_len), width=1.2)
    p.line('stem_r', (2.5, -10), (2.5, -10 + stem_len), width=1.2)
    p.terminals.update(top=(0, -30), stem=(0, -10 + stem_len))


def c_distillation_flask(p, q):
    side = q.get('side', 'right')
    if side not in {'right', 'left'}:
        raise ValueError('distillation_flask.side 只能为 right 或 left')
    sgn = 1 if side == 'right' else -1
    r, cy, neck = 26, 12, 7
    y_join = cy - math.sqrt(r * r - neck * neck)
    angle = math.degrees(math.atan2(y_join - cy, neck))
    p.add('bulb', 'arc', center=[0, cy], rx=r, ry=r, start=angle, end=180 - angle, stroke_width=1.5)
    p.line('neck_l', (-neck, -40), (-neck, y_join), width=1.5)
    p.line('neck_r', (neck, -40), (neck, y_join), width=1.5)
    # Side-arm branch tube sloping slightly downward (~15 deg)
    bx0 = sgn * neck
    by0 = -24
    bx1 = sgn * 32
    by1 = -18
    p.line('branch_top', (bx0, by0 - 2.5), (bx1, by1 - 2.5), width=1.3)
    p.line('branch_bot', (bx0, by0 + 2.5), (bx1, by1 + 2.5), width=1.3)
    top_y = -40
    if q.get('stopper'):
        p.add('stopper', 'polygon', points=[[-8.5, -47], [8.5, -47], [7, -38], [-7, -38]], fill='white', stroke_width=1.4)
        top_y = -47
    level = liquid_level(q, 'distillation_flask.liquid')
    if level is not None:
        y = cy + r - 2 * r * level
        half = math.sqrt(max(0, r * r - (y - cy) ** 2))
        p.line('liquid', (-half, round(y, 2)), (half, round(y, 2)), width=1.1, dash=[4, 2])
    p.terminals.update(top=(0, top_y), branch=(bx1, by1), bottom=(0, cy + r), bulb_center=(0, cy))


def c_condenser(p, q):
    """Straight or bulb condenser with optional water flow arrows (bottom_in | top_in | none)."""
    length = num(q.get('length', 96), 'condenser.length')
    if not 50 <= length <= 160:
        raise ValueError('condenser.length 应在 50–160 之间')
    angle = num(q.get('angle', 14), 'condenser.angle')
    style = q.get('style', 'straight')
    if style not in {'straight', 'bulb'}:
        raise ValueError('condenser.style 只能为 straight 或 bulb')
    water_flow = q.get('water_flow', 'bottom_in')
    if water_flow not in {'bottom_in', 'top_in', 'none'}:
        raise ValueError('condenser.water_flow 只能为 bottom_in、top_in 或 none')
    hl = length / 2.0
    jl = hl * 0.78  # outer jacket half-length
    # Inner vapor tube
    if style == 'straight':
        p.line('inner_top', *_rot_pts([[-hl, -3], [hl, -3]], angle), width=1.1)
        p.line('inner_bot', *_rot_pts([[-hl, 3], [hl, 3]], angle), width=1.1)
    else:
        for seg_i, sx in enumerate((-jl * 0.55, 0.0, jl * 0.55)):
            p.circle(f'bulb{seg_i}', _rot_pts([[sx, 0]], angle)[0], 5.5, width=1.0)
        p.line('inner_l_t', *_rot_pts([[-hl, -3], [-jl * 0.55 - 4.5, -3]], angle), width=1.1)
        p.line('inner_l_b', *_rot_pts([[-hl, 3], [-jl * 0.55 - 4.5, 3]], angle), width=1.1)
        p.line('inner_r_t', *_rot_pts([[jl * 0.55 + 4.5, -3], [hl, -3]], angle), width=1.1)
        p.line('inner_r_b', *_rot_pts([[jl * 0.55 + 4.5, 3], [hl, 3]], angle), width=1.1)
    # Outer water jacket (no rect so arbitrary rotation works!)
    p.add('jacket', 'polygon', points=_rot_pts([[-jl, -9], [jl, -9], [jl, 9], [-jl, 9]], angle), stroke_width=1.4)
    # Water nozzles: high (left-upper) and low (right-lower)
    hi_x, lo_x = -jl + 10, jl - 10
    p.line('nozzle_hi_l', *_rot_pts([[hi_x - 2.5, -9], [hi_x - 2.5, -18]], angle), width=1.2)
    p.line('nozzle_hi_r', *_rot_pts([[hi_x + 2.5, -9], [hi_x + 2.5, -18]], angle), width=1.2)
    p.line('nozzle_lo_l', *_rot_pts([[lo_x - 2.5, 9], [lo_x - 2.5, 18]], angle), width=1.2)
    p.line('nozzle_lo_r', *_rot_pts([[lo_x + 2.5, 9], [lo_x + 2.5, 18]], angle), width=1.2)
    if water_flow == 'bottom_in':
        p.line('w_arrow_lo', *_rot_pts([[lo_x, 28], [lo_x, 19]], angle), width=1.1, arrow='end')
        p.line('w_arrow_hi', *_rot_pts([[hi_x, -19], [hi_x, -28]], angle), width=1.1, arrow='end')
    elif water_flow == 'top_in':
        p.line('w_arrow_hi', *_rot_pts([[hi_x, -28], [hi_x, -19]], angle), width=1.1, arrow='end')
        p.line('w_arrow_lo', *_rot_pts([[lo_x, 19], [lo_x, 28]], angle), width=1.1, arrow='end')
    inlet = _rot_pts([[-hl, 0]], angle)[0]
    outlet = _rot_pts([[hl, 0]], angle)[0]
    water_hi = _rot_pts([[hi_x, -18]], angle)[0]
    water_lo = _rot_pts([[lo_x, 18]], angle)[0]
    p.terminals.update(inlet=tuple(inlet), outlet=tuple(outlet), water_high=tuple(water_hi), water_low=tuple(water_lo), clamp=(0, 0))


def c_adapter(p, q):
    """Curved distillation receiving adapter (牛角管)."""
    angle = num(q.get('angle', 0), 'adapter.angle')
    p.add('top', 'curve', points=_rot_pts([[-14, -10], [-2, -7], [6, 0], [8, 18]], angle), stroke_width=1.3)
    p.add('bot', 'curve', points=_rot_pts([[-15, -4], [-4, -1], [2, 5], [3, 18]], angle), stroke_width=1.3)
    p.terminals.update(inlet=tuple(_rot_pts([[-14.5, -7]], angle)[0]), outlet=tuple(_rot_pts([[5.5, 18]], angle)[0]))


def c_conical_flask(p, q):
    p.line('neck_l', (-7, -34), (-7, -18), width=1.5)
    p.line('neck_r', (7, -34), (7, -18), width=1.5)
    p.line('rim', (-9, -34), (9, -34), width=1.5)
    p.line('body_l', (-7, -18), (-24, 24), width=1.5)
    p.line('body_r', (7, -18), (24, 24), width=1.5)
    p.add('bl', 'arc', center=[-19, 24], rx=5, ry=5, start=90, end=180, stroke_width=1.5)
    p.add('br', 'arc', center=[19, 24], rx=5, ry=5, start=0, end=90, stroke_width=1.5)
    p.line('base', (-19, 29), (19, 29), width=1.5)
    top_y = -34
    if q.get('stopper'):
        p.add('stopper', 'polygon', points=[[-9, -40], [9, -40], [7.5, -31], [-7.5, -31]], fill='white', stroke_width=1.4)
        p.line('in_l', (-4.2, -46), (-4.2, -26), width=1.0)
        p.line('in_r', (-1.8, -46), (-1.8, -26), width=1.0)
        p.line('out_l', (1.8, -46), (1.8, -26), width=1.0)
        p.line('out_r', (4.2, -46), (4.2, -26), width=1.0)
        p.terminals.update(inlet=(-3.0, -46), outlet=(3.0, -46))
        top_y = -40
    level = liquid_level(q, 'conical_flask.liquid')
    if level is not None:
        y = 29 - 47 * level
        frac = max(0.0, min(1.0, (29 - y) / 47))
        half = 24 - 17 * frac
        p.line('liquid', (-half, round(y, 2)), (half, round(y, 2)), width=1.1, dash=[4, 2])
    if q.get('drop'):
        p.add('drop', 'polygon', points=[[0, -14], [-2.5, -8], [0, -5.5], [2.5, -8]], fill='black', stroke_width=0.6)
    p.terminals.update(top=(0, top_y), bottom=(0, 29))


def c_evaporating_dish(p, q):
    p.add('bowl', 'arc', center=[0, -6], rx=26, ry=16, start=10, end=170, stroke_width=1.5)
    p.line('rim_l', (-26, -3), (-29, -5), width=1.4)
    p.line('rim_r', (26, -3), (29, -5), width=1.4)
    level = liquid_level(q, 'evaporating_dish.liquid')
    if level is not None:
        y = 9 - 11 * level
        ry_frac = max(0.0, min(0.99, (y + 6) / 16))
        half = 26 * math.sqrt(max(0.0, 1 - ry_frac * ry_frac))
        p.line('liquid', (-half, round(y, 2)), (half, round(y, 2)), width=1.1)
    if q.get('steam', False):
        for i, sx in enumerate((-11, 0, 11)):
            p.add(f'steam{i}', 'curve', points=[[sx, -8], [sx - 3, -15], [sx + 3, -21], [sx, -28]], stroke_width=0.9)
    p.terminals.update(top=(0, -6), bottom=(0, 10))


def c_wash_bottle(p, q):
    """Wide-mouth gas washing bottle with double-holed stopper and configurable in/out tube depth."""
    p.line('neck_l', (-10, -34), (-10, -24), width=1.5)
    p.line('neck_r', (10, -34), (10, -24), width=1.5)
    p.add('sh_l', 'arc', center=[-10, -14], rx=10, ry=10, start=180, end=270, stroke_width=1.5)
    p.add('sh_r', 'arc', center=[10, -14], rx=10, ry=10, start=270, end=360, stroke_width=1.5)
    p.line('wall_l', (-20, -14), (-20, 26), width=1.5)
    p.line('wall_r', (20, -14), (20, 26), width=1.5)
    p.add('bl', 'arc', center=[-14, 26], rx=6, ry=6, start=90, end=180, stroke_width=1.5)
    p.add('br', 'arc', center=[14, 26], rx=6, ry=6, start=0, end=90, stroke_width=1.5)
    p.line('base', (-14, 32), (14, 32), width=1.5)
    in_depth = q.get('in_depth', 'deep')
    out_depth = q.get('out_depth', 'shallow')
    if in_depth not in {'deep', 'shallow'} or out_depth not in {'deep', 'shallow'}:
        raise ValueError('wash_bottle.in_depth/out_depth 只能为 deep 或 shallow')
    level = liquid_level(q, 'wash_bottle.liquid')
    liq_y = None
    if level is not None:
        liq_y = 32 - 46 * level
        p.line('liquid', (-20, round(liq_y, 2)), (20, round(liq_y, 2)), width=1.2)
        if q.get('water_ticks', True):
            rows = max(2, int((30 - liq_y) // 7))
            for r_idx in range(rows):
                ty = liq_y + 5 + r_idx * ((28 - liq_y) / max(1, rows))
                if ty >= 30:
                    break
                p.line(f'wtick{r_idx}', (-16, round(ty, 2)), (16, round(ty, 2)), width=0.65, dash=[4, 3])
    if q.get('stopper', True):
        p.add('stopper', 'polygon', points=[[-12, -41], [12, -41], [10, -31], [-10, -31]], fill='white', stroke_width=1.4)
        p.line('stopper_hatch', (-10, -36), (10, -36), width=0.6, dash=[2, 2])
    in_end_y = 26 if in_depth == 'deep' else -22
    out_end_y = 26 if out_depth == 'deep' else -22
    for label, depth in [('in', in_end_y), ('out', out_end_y)]:
        if label+'_immersed' in q and (liq_y is None or q[label+'_immersed'] is not (depth > liq_y)):
            raise ValueError('Tube immersion contradicts the recorded liquid surface')
    p.line('in_l', (-5.5, -47), (-5.5, in_end_y), width=1.1)
    p.line('in_r', (-2.5, -47), (-2.5, in_end_y), width=1.1)
    p.line('out_l', (2.5, -47), (2.5, out_end_y), width=1.1)
    p.line('out_r', (5.5, -47), (5.5, out_end_y), width=1.1)
    p.terminals.update(inlet=(-4.0, -47), outlet=(4.0, -47),
                       liquid_top=(0, round(liq_y, 2) if liq_y is not None else 10), bottom=(0, 32))


def c_combustion_tube(p, q):
    length = num(q.get('length', 120), 'combustion_tube.length')
    if not 60 <= length <= 220:
        raise ValueError('combustion_tube.length 应在 60–220 之间')
    hl = length / 2.0
    p.line('top', (-hl, -8), (hl, -8), width=1.5)
    p.line('bot', (-hl, 8), (hl, 8), width=1.5)
    if q.get('solid'):
        p.add('solid', 'polygon', points=[[-22, 8], [-12, -1], [0, -2], [12, 1], [22, 8]], fill='black', stroke_width=0.8)
    if q.get('cotton'):
        p.circle('cotton', (0, 0), 6.5, fill='white', width=1.1)
        p.line('cotton_w1', (-4, -2), (3, -2), width=0.6, dash=[2, 2])
        p.line('cotton_w2', (-3, 2), (4, 2), width=0.6, dash=[2, 2])
    left_x, right_x = -hl, hl
    if q.get('stoppers', True):
        p.add('stop_l', 'polygon', points=[[-hl - 6, -9.5], [-hl + 3, -8], [-hl + 3, 8], [-hl - 6, 9.5]], fill='white', stroke_width=1.3)
        p.add('stop_r', 'polygon', points=[[hl + 6, -9.5], [hl - 3, -8], [hl - 3, 8], [hl + 6, 9.5]], fill='white', stroke_width=1.3)
        p.line('tip_l_t', (-hl - 12, -2), (-hl - 6, -2), width=1.1)
        p.line('tip_l_b', (-hl - 12, 2), (-hl - 6, 2), width=1.1)
        p.line('tip_r_t', (hl + 6, -2), (hl + 12, -2), width=1.1)
        p.line('tip_r_b', (hl + 6, 2), (hl + 12, 2), width=1.1)
        left_x, right_x = -hl - 12, hl + 12
    p.terminals.update(left=(left_x, 0), right=(right_x, 0), center=(0, 0),
                       clamp_left=(-hl * 0.72, 0), clamp_right=(hl * 0.72, 0))


def c_glass_rod(p, q):
    length = num(q.get('length', 96), 'glass_rod.length')
    if not 30 <= length <= 220:
        raise ValueError('glass_rod.length 应在 30–220 之间')
    angle = num(q.get('angle', 0), 'glass_rod.angle')
    hl = length / 2.0
    p.line('left', *_rot_pts([[-1.8, -hl], [-1.8, hl]], angle), width=1.2)
    p.line('right', *_rot_pts([[1.8, -hl], [1.8, hl]], angle), width=1.2)
    p.line('cap_t', *_rot_pts([[-1.8, -hl], [1.8, -hl]], angle), width=1.2)
    p.line('cap_b', *_rot_pts([[-1.8, hl], [1.8, hl]], angle), width=1.2)
    top = _rot_pts([[0, -hl]], angle)[0]
    bot = _rot_pts([[0, hl]], angle)[0]
    p.terminals.update(top=tuple(top), bottom=tuple(bot), mid=(0, 0))


def c_graduated_cylinder(p, q):
    p.line('wall', (-16, -54), (-11, -50), (-11, 48), (11, 48), (11, -54), (-16, -54), width=1.4)
    p.add('base', 'polygon', points=[[-16, 54], [16, 54], [11, 48], [-11, 48]], stroke_width=1.4)
    ticks = q.get('ticks', 20)
    if type(ticks) is not int or not 2 <= ticks <= 40:
        raise ValueError('graduated_cylinder.ticks 应为 2–40 的整数')
    for i in range(ticks):
        yt = 42 - i * (82 / max(1, ticks - 1))
        ln = 9 if i % 5 == 0 else 5
        p.line(f't{i}', (-11, round(yt, 2)), (-11 + ln, round(yt, 2)), width=0.8)
    level = liquid_level(q, 'graduated_cylinder.liquid')
    if level is not None:
        y = 48 - 96 * level
        p.line('liquid', (-11, round(y, 2)), (11, round(y, 2)), width=1.1)
    p.terminals.update(top=(0, -54), bottom=(0, 54))


def c_dropper(p, q):
    filled = q.get('filled_bulb', True)
    p.circle('bulb', (0, -34), 6.5, fill='black' if filled else 'white', width=1.2)
    p.add('collar', 'polygon', points=[[-3, -29], [3, -29], [3, -12], [-3, -12]],
          fill='black' if filled else 'white', stroke_width=1.0)
    p.line('tube', (-3, -12), (-3, 24), (0, 38), (3, 24), (3, -12), width=1.3)
    p.terminals.update(top=(0, -40.5), tip=(0, 38))


def _post(p, name, at, label=None, label_dy=12):
    """Reusable physical binding post (knurled double-circle) with exact center anchor."""
    x, y = at
    p.circle(f'{name}_outer', (x, y), 4.0, fill='white', width=1.2)
    p.circle(f'{name}_inner', (x, y), 1.6, fill='black', width=0.8)
    if label:
        p.text(f'{name}_lbl', (x, y + label_dy), label, 10, 'middle', style='upright')


def c_binding_post(p, q):
    _post(p, 'post', (0, 0), q.get('label'))
    p.terminals.update(p=(0, 0))


def c_phys_meter(p, q):
    """Physical pointer ammeter/voltmeter with sloped casing, dial arc, pointer and traceable posts.
    Never invents range numbers unless `ranges` is explicitly supplied."""
    kind = q.get('kind', 'A')
    if kind not in {'A', 'V'}:
        raise ValueError('phys_meter.kind 只能为 A 或 V')
    # Sloped desk-meter casing
    p.add('casing', 'polygon', points=[[-34, -36], [34, -36], [38, 12], [-38, 12]], stroke_width=1.5)
    p.add('panel', 'polygon', points=[[-38, 12], [38, 12], [44, 34], [-44, 34]], stroke_width=1.5)
    p.add('window', 'rect', at=[-28, -30], width=56, height=38, stroke_width=1.1)
    p.meta['keepout_polygons'] = [[[-28, -30], [28, -30], [28, 8], [-28, 8]]]
    # Dial arc & ticks (pivot raised so the letter sits below it, outside the needle sweep)
    cx, cy, r = 0.0, -6.0, 19.0
    a0, a1 = 215.0, 325.0
    p.add('scale', 'arc', center=[cx, cy], rx=r, ry=r, start=a0, end=a1, stroke_width=1.1)
    major = q.get('major_ticks', 3)
    minor = q.get('minor_ticks', 5)
    if type(major) is not int or type(minor) is not int or not 1 <= major <= 15 or not 1 <= minor <= 10:
        raise ValueError('phys_meter.major_ticks 应为 1–15，minor_ticks 应为 1–10 的整数')
    divs = major * minor
    mid_ticks = q.get('mid_ticks', True)
    for i in range(divs + 1):
        ang = a0 + (a1 - a0) * i / divs
        is_major = (i % minor == 0)
        is_mid = (bool(mid_ticks) and minor >= 2 and minor % 2 == 0 and i % minor == minor // 2)
        tick_len = 4.5 if is_major else (3.4 if is_mid else 2.3)
        p0 = polar(r, ang)
        p1 = polar(r + tick_len, ang)
        p.line(f'tick{i}', (cx + p0[0], cy + p0[1]), (cx + p1[0], cy + p1[1]),
               width=1.0 if is_major else (0.85 if is_mid else 0.7))
    ranges = q.get('ranges', [])
    if ranges:
        if (not isinstance(ranges, list) or not 1 <= len(ranges) <= 2
                or any(not isinstance(rg, list) or len(rg) != 2 or num(rg[1], 'range') <= num(rg[0], 'range') for rg in ranges)):
            raise ValueError('phys_meter.ranges 应为 1–2 组 [最小, 最大]')
        if q.get('show_scale_numbers', False):
            for idx, (lo, hi) in enumerate(ranges):
                rr = r + 8.5 if idx == 0 else r - 6.5
                for k in range(major + 1):
                    ang = a0 + (a1 - a0) * k / major
                    pt_lbl = polar(rr, ang)
                    val = lo + (hi - lo) * k / major
                    txt = str(int(val)) if float(val).is_integer() else f'{val:g}'
                    p.text(f'val{idx}_{k}', (cx + pt_lbl[0], cy + pt_lbl[1]), txt, 8, 'middle', style='upright',
                           small=True)
    # Needle
    if 'needle' in q:
        which = q.get('needle_range', 0)
        if ranges:
            if type(which) is not int or not 0 <= which < len(ranges):
                raise ValueError('phys_meter.needle_range 超出 ranges')
            lo, hi = ranges[which]
        else:
            lo, hi = 0.0, 1.0
        val = num(q['needle'], 'phys_meter.needle')
        if not lo <= val <= hi:
            raise ValueError('phys_meter.needle 超出所选量程')
        ang = a0 + (a1 - a0) * (val - lo) / (hi - lo)
        p.meta['reading'] = {
            'kind': 'phys_meter', 'min': lo, 'max': hi, 'value': val, 'a0': a0, 'a1': a1,
            'min_division': (hi - lo) / divs, 'ranges': ranges, 'needle_range': which,
        }
    else:
        ang = a0 + (a1 - a0) * 0.22
    tip = polar(r - 1.5, ang)
    p.line('needle', (cx, cy), (cx + tip[0], cy + tip[1]), width=1.2)
    p.circle('pivot', (cx, cy), 2.0, fill='black', width=0.8)
    # Meter letter centered cleanly in window
    p.text('letter', (0, 2.6), kind, 10, 'middle', style='upright', avoid_needle=True)
    # Binding posts
    names = q.get('terminals', ['-', 'pos1', 'pos2'])
    if (not isinstance(names, list) or not 2 <= len(names) <= 4 or len(set(names)) != len(names)
            or any(not isinstance(n, str) or not n for n in names)):
        raise ValueError('phys_meter.terminals 应为 2–4 个互不相同的端子名称')
    for k, name in enumerate(names):
        x = -26.0 + 52.0 * k / (len(names) - 1)
        # Only print explicit short labels like '-', '0.6', '3', '15', '+'; generic 'pos1'/'pos2' stay unmarked
        lbl = None if name.startswith('pos') else name
        _post(p, f'post{k}', (x, 26.0), display_terminal(lbl) if lbl else None, label_dy=-9)
        p.terminals[name] = (x, 26.0)


def c_phys_knife_switch(p, q):
    """Physical single-pole knife switch: insulating plinth stays below terminals so it never looks like a short."""
    state, side = q.get('state', 'open'), q.get('blade_side', 'up')
    if state not in {'open', 'closed'} or side not in {'up', 'down'}:
        raise ValueError('phys_knife_switch.state 只能为 open/closed，blade_side 只能为 up/down')
    # Insulating base plinth below the contact line (open top visually separates the two posts)
    p.add('base_box', 'rect', at=[-34, 8], width=68, height=10, fill='white', stroke_width=1.4)
    p.line('base_foot', (-38, 18), (38, 18), width=1.5)
    # Left pivot post (a) and right static contact clip (b)
    _post(p, 'post_a', (-22, 0))
    _post(p, 'post_b', (22, 0))
    p.line('jaw_l', (19, -5), (19, 4), width=1.3)
    p.line('jaw_r', (25, -5), (25, 4), width=1.3)
    if state == 'closed':
        p.line('blade', (-18, 0), (22, 0), width=2.2)
        p.circle('handle', (28, 0), 3.2, fill='black', width=1.0)
    else:
        ang = math.radians(-40 if side == 'up' else 40)
        bx, by = -18 + 38 * math.cos(ang), 38 * math.sin(ang)
        hx, hy = -18 + 43 * math.cos(ang), 43 * math.sin(ang)
        p.line('blade', (-18, 0), (round(bx, 4), round(by, 4)), width=2.2)
        p.circle('handle', (round(hx, 4), round(hy, 4)), 3.2, fill='black', width=1.0)
        p.meta['gap_box'] = [-12.0, -10.0, 17.0, 6.0]
    p.terminals.update(a=(-22, 0), b=(22, 0))


def c_phys_rheostat(p, q):
    """Physical sliding rheostat with ceramic cylinder, coil windings, metal slide rod, slider P and posts A/B/C/D."""
    slider = num(q.get('slider', 0.5), 'phys_rheostat.slider')
    if not 0 <= slider <= 1:
        raise ValueError('phys_rheostat.slider 应在 0–1 之间')
    # Support legs
    p.line('leg_l', (-48, 18), (-54, 28), (-42, 28), width=1.5)
    p.line('leg_r', (48, 18), (54, 28), (42, 28), width=1.5)
    # Ceramic cylinder & coil windings
    p.add('coil_body', 'rect', at=[-44, -4], width=88, height=22, stroke_width=1.5)
    for k in range(1, 15):
        wx = -44 + k * (88 / 15)
        p.line(f'wind{k}', (round(wx, 3), -4), (round(wx, 3), 18), width=0.7)
    # Top slide rod & end supports
    p.line('post_sup_l', (-48, -20), (-48, 18), width=1.5)
    p.line('post_sup_r', (48, -20), (48, 18), width=1.5)
    p.line('rod', (-48, -20), (48, -20), width=2.0)
    # Slider block P
    sx = round(-36 + 72 * slider, 4)
    p.add('slider_knob', 'rect', at=[sx - 7, -30], width=14, height=10, fill='white', stroke_width=1.4)
    p.line('slider_wiper', (sx, -20), (sx, -4), width=1.6)
    p.add('slider_tip', 'polygon', points=[[sx, -4], [sx - 3, -9], [sx + 3, -9]], fill='black', stroke_width=0.6)
    # 4 binding posts: A, B (bottom coil ends), C, D (top rod ends)
    post_coords = {'A': (-52, 14), 'B': (52, 14), 'C': (-52, -20), 'D': (52, -20)}
    active = q.get('terminals', ['A', 'B', 'C', 'D'])
    if not isinstance(active, list) or not active or set(active) - set(post_coords):
        raise ValueError('phys_rheostat.terminals 只能包含 A、B、C、D')
    for name in active:
        cx, cy = post_coords[name]
        _post(p, f'post_{name}', (cx, cy))
        p.terminals[name] = (cx, cy)
    p.terminals['P'] = (sx, -30)


def c_phys_rotary_rheostat(p, q):
    """Physical rotary potentiometer/rheostat (R10): circular resistance wire, wiper, axle, knob, A/B/C posts."""
    angle = num(q.get('angle', 270), 'phys_rotary_rheostat.angle')
    if not 140 <= angle <= 400:
        raise ValueError('phys_rotary_rheostat.angle 应在 140–400 度之间')
    # Outer housing
    p.circle('casing', (0, 0), 40, width=1.5)
    # Resistive wire arc (140 deg to 400 deg)
    p.add('res_wire', 'arc', center=[0, 0], rx=27, ry=27, start=140, end=400, stroke_width=3.2)
    # Optional knob ring
    if q.get('show_knob', True):
        p.circle('knob', (0, 0), 13, width=1.1)
    # Central axle & wiper arm
    p.circle('axle', (0, 0), 4.5, fill='white', width=1.3)
    p.circle('axle_dot', (0, 0), 1.6, fill='black', width=0.8)
    w_tip = polar(27, angle)
    p.line('wiper', (0, 0), (round(w_tip[0], 4), round(w_tip[1], 4)), width=1.8)
    p.circle('wiper_contact', (round(w_tip[0], 4), round(w_tip[1], 4)), 2.5, fill='black', width=0.8)
    # Internal leads from arc ends and axle to posts A, B, C
    a_arc = polar(27, 140)
    c_arc = polar(27, 400)
    p.line('lead_A', (round(a_arc[0], 4), round(a_arc[1], 4)), (-28, 44), width=1.3)
    p.line('lead_B', (0, 4.5), (0, 48), width=1.3)
    p.line('lead_C', (round(c_arc[0], 4), round(c_arc[1], 4)), (28, 44), width=1.3)
    _post(p, 'post_A', (-28, 44))
    _post(p, 'post_B', (0, 48))
    _post(p, 'post_C', (28, 44))
    w_mid = polar(16, angle)
    wire_ref = polar(27, 210 if angle > 240 else 330)
    p.terminals.update(
        A=(-28, 44), B=(0, 48), C=(28, 44),
        knob=(13, 0), wiper=(round(w_mid[0], 4), round(w_mid[1], 4)),
        wire=(round(wire_ref[0], 4), round(wire_ref[1], 4)),
    )


def c_phys_lamp_holder(p, q):
    """Physical small lamp holder with base, screw socket, glass bulb, filament and binding posts a/b."""
    p.add('base', 'ellipse', center=[0, 14], rx=26, ry=9, stroke_width=1.5)
    p.add('socket', 'rect', at=[-9, -3], width=18, height=14, fill='white', stroke_width=1.4)
    p.line('thread1', (-9, 2), (9, 2), width=0.8)
    p.line('thread2', (-9, 6), (9, 6), width=0.8)
    p.circle('bulb', (0, -17), 14, fill='white', width=1.4)
    p.line('filament', (-4, -3), (-4, -15), (-2, -19), (0, -16), (2, -19), (4, -15), (4, -3), width=1.0)
    post_labels = q.get('post_labels') or {}
    _post(p, 'post_a', (-19, 14), post_labels.get('a'), label_dy=15)
    _post(p, 'post_b', (19, 14), post_labels.get('b'), label_dy=15)
    if q.get('label'):
        p.text('lbl', (0, 31), q['label'], 11, 'middle')
    p.meta['keepout_circles'] = [[0.0, -17.0, 12.5]]
    p.meta['keepout_polygons'] = [[[round(26 * math.cos(2 * math.pi * k / 24), 3),
                                    round(14 + 9 * math.sin(2 * math.pi * k / 24), 3)] for k in range(24)]]
    p.terminals.update(a=(-19, 14), b=(19, 14))


def c_phys_battery(p, q):
    """Physical dry cell(s) / battery box / accumulator with traceable series polarity and pos/neg posts."""
    cells = q.get('cells', 2)
    if type(cells) is not int or not 1 <= cells <= 4:
        raise ValueError('phys_battery.cells 应为 1–4 的整数')
    positive = q.get('positive', 'a')
    if positive not in {'a', 'b'}:
        raise ValueError('phys_battery.positive 只能为 a 或 b')
    arrangement = q.get('arrangement', 'horizontal')
    if arrangement not in {'horizontal', 'vertical_parallel', 'vertical_series'}:
        raise ValueError('phys_battery.arrangement 只能为 horizontal、vertical_parallel 或 vertical_series')
    style = q.get('style', 'box')
    if style not in {'box', 'cells', 'accumulator'}:
        raise ValueError('phys_battery.style 只能为 box、cells 或 accumulator')

    if arrangement == 'vertical_series':
        # Upright dry cells all positive-cap-up; each cell's bottom (−) is jumped to the next cell's cap (+).
        cw, ch, gap = 20.0, 36.0, 14.0
        total_w = cells * cw + (cells - 1) * gap
        left = -total_w / 2
        xcs = [left + k * (cw + gap) + cw / 2 for k in range(cells)]
        for k, xc in enumerate(xcs):
            x0 = xc - cw / 2
            p.add(f'cell{k}', 'rect', at=[round(x0, 4), -ch / 2], width=cw, height=ch, fill='white', stroke_width=1.4)
            p.add(f'top{k}', 'ellipse', center=[round(xc, 4), -ch / 2], rx=cw / 2, ry=3.5, fill='white',
                  stroke_width=1.2)
            p.add(f'cap{k}', 'rect', at=[round(xc - 3.5, 4), round(-ch / 2 - 4, 4)],
                  width=7, height=4, fill='black', stroke_width=0.8)
            p.text(f'plus{k}', (round(xc, 4), -7), '+', 10, 'middle', style='upright')
            p.text(f'minus{k}', (round(xc, 4), 9), '\u2212', 10, 'middle', style='upright')
            if k < cells - 1:
                nx = xcs[k + 1]
                gx = xc + cw / 2 + gap / 2
                p.add(f'link{k}', 'curve', points=[
                    [round(xc, 4), ch / 2], [round(xc, 4), ch / 2 + 9], [round(gx, 4), ch / 2 + 9], [round(gx, 4), 0],
                    [round(gx, 4), -ch / 2 - 13], [round(nx, 4), -ch / 2 - 13], [round(nx, 4), -ch / 2 - 4]],
                    stroke_width=1.3)
        pos = (round(xcs[0], 4), round(-ch / 2 - 4, 4))
        neg = (round(xcs[-1], 4), ch / 2)
        pa, pb = (pos, neg) if positive == 'a' else (neg, pos)
        p.terminals.update(a=pa, b=pb, pos=pos, neg=neg)
        return

    if arrangement == 'vertical_parallel':
        cw, ch, gap = 20.0, 36.0, 12.0
        total_w = cells * cw + (cells - 1) * gap
        left = -total_w / 2
        for k in range(cells):
            x0 = left + k * (cw + gap)
            xc = x0 + cw / 2
            p.add(f'cell{k}', 'rect', at=[round(x0, 4), -ch / 2], width=cw, height=ch, fill='white', stroke_width=1.4)
            p.add(f'top{k}', 'ellipse', center=[round(xc, 4), -ch / 2], rx=cw / 2, ry=3.5, fill='white', stroke_width=1.2)
            # First cell top is positive cap; alternate series link bottom(k) -> top(k+1)
            is_top_pos = (k % 2 == 0) if positive == 'a' else (k % 2 == 1)
            if is_top_pos:
                p.add(f'cap{k}', 'rect', at=[round(xc - 3.5, 4), round(-ch / 2 - 4, 4)],
                      width=7, height=4, fill='black', stroke_width=0.8)
                p.text(f'plus{k}', (round(xc, 4), -6), '+', 10, 'middle', style='upright')
            else:
                p.text(f'minus{k}', (round(xc, 4), -6), '\u2212', 10, 'middle', style='upright')
            if k < cells - 1:
                next_xc = x0 + cw + gap + cw / 2
                if is_top_pos:
                    p.add(f'link{k}', 'curve',
                          points=[[round(xc, 4), ch / 2], [round(xc + 4, 4), ch / 2 + 12],
                                  [round(next_xc - 4, 4), ch / 2 + 12], [round(next_xc, 4), ch / 2]],
                          stroke_width=1.3)
                else:
                    p.add(f'link{k}', 'curve',
                          points=[[round(xc, 4), -ch / 2 - 4], [round(xc + 4, 4), -ch / 2 - 14],
                                  [round(next_xc - 4, 4), -ch / 2 - 14], [round(next_xc, 4), -ch / 2 - 4]],
                          stroke_width=1.3)
        pa = (round(left + cw / 2, 4), round(-ch / 2 - 4, 4) if positive == 'a' else round(ch / 2, 4))
        last_xc = left + (cells - 1) * (cw + gap) + cw / 2
        last_top_pos = ((cells - 1) % 2 == 0) if positive == 'a' else ((cells - 1) % 2 == 1)
        pb = (round(last_xc, 4), round(-ch / 2 - 4, 4) if last_top_pos else round(ch / 2, 4))
        p.terminals.update(a=pa, b=pb, pos=pa if positive == 'a' else pb, neg=pb if positive == 'a' else pa)
        return

    if style == 'accumulator':
        cw, ch, gap = 20.0, 42.0, 4.0
        total_w = cells * cw + (cells - 1) * gap
        left = -total_w / 2
        p.add('pack', 'rect', at=[round(left - 6, 4), round(-ch / 2, 4)], width=round(total_w + 12, 4),
              height=ch + 8, fill='white', stroke_width=1.5)
        for k in range(cells):
            x0 = left + k * (cw + gap)
            p.add(f'cell{k}', 'rect', at=[round(x0, 4), round(-ch / 2 + 4, 4)], width=cw, height=ch - 2,
                  fill='white', stroke_width=1.0)
            if k < cells - 1:
                p.line(f'strap{k}', (round(x0 + cw * 0.7, 4), round(-ch / 2 - 2, 4)),
                       (round(x0 + cw + gap + cw * 0.3, 4), round(-ch / 2 - 2, 4)), width=2.2)
        pa = (round(left + 6, 4), round(-ch / 2 - 4, 4))
        pb = (round(left + total_w - 6, 4), round(-ch / 2 - 4, 4))
        _post(p, 'post_a', pa)
        _post(p, 'post_b', pb)
        p.text('lbl_a', (pa[0] - 11, pa[1] - 4), '+' if positive == 'a' else '\u2212', 11, 'middle', style='upright')
        p.text('lbl_b', (pb[0] + 11, pb[1] - 4), '\u2212' if positive == 'a' else '+', 11, 'middle', style='upright')
        p.terminals.update(a=pa, b=pb, pos=pa if positive == 'a' else pb, neg=pb if positive == 'a' else pa)
        return

    cell_w, cell_h, gap = 36.0, 18.0, 6.0
    total_w = cells * cell_w + (cells - 1) * gap
    left = -total_w / 2
    if style == 'box':
        p.add('box', 'rect', at=[round(left - 8, 4), -16], width=round(total_w + 16, 4), height=32, stroke_width=1.5)
    for k in range(cells):
        x0 = left + k * (cell_w + gap)
        x1 = x0 + cell_w
        p.add(f'cell{k}', 'rect', at=[round(x0, 4), -cell_h / 2], width=cell_w, height=cell_h, stroke_width=1.3)
        # Positive cap on left if positive=='a', else on right
        if positive == 'a':
            p.add(f'cap{k}', 'rect', at=[round(x0 - 3, 4), -4], width=3, height=8, fill='black', stroke_width=0.8)
            p.text(f'plus{k}', (round(x0 + 7, 4), 0), '+', 10, 'middle', style='upright')
            p.text(f'minus{k}', (round(x1 - 7, 4), 0), '\u2212', 10, 'middle', style='upright')
        else:
            p.add(f'cap{k}', 'rect', at=[round(x1, 4), -4], width=3, height=8, fill='black', stroke_width=0.8)
            p.text(f'minus{k}', (round(x0 + 7, 4), 0), '\u2212', 10, 'middle', style='upright')
            p.text(f'plus{k}', (round(x1 - 7, 4), 0), '+', 10, 'middle', style='upright')
        if k > 0:
            p.line(f'link{k}', (round(x0 - gap, 4), 0), (round(x0, 4), 0), width=1.6)
    pa = (round(left - 14, 4), 0.0)
    pb = (round(left + total_w + 14, 4), 0.0)
    p.line('lead_a', (round(left, 4), 0), pa, width=1.3)
    p.line('lead_b', (round(left + total_w, 4), 0), pb, width=1.3)
    _post(p, 'post_a', pa)
    _post(p, 'post_b', pb)
    p.terminals.update(a=pa, b=pb, pos=pa if positive == 'a' else pb, neg=pb if positive == 'a' else pa)


def c_phys_resistor(p, q):
    """Physical fixed resistor board with ceramic resistor body and binding posts a/b."""
    p.add('board', 'rect', at=[-34, -13], width=68, height=26, stroke_width=1.4)
    p.add('body', 'rect', at=[-15, -6], width=30, height=12, fill='white', stroke_width=1.4)
    p.line('lead_a', (-25, 0), (-15, 0), width=1.3)
    p.line('lead_b', (15, 0), (25, 0), width=1.3)
    _post(p, 'post_a', (-25, 0))
    _post(p, 'post_b', (25, 0))
    if q.get('label'):
        p.text('lbl', (0, 0), q['label'], 10, 'middle')
    p.terminals.update(a=(-25, 0), b=(25, 0))


def c_axes(p, q):
    if 'data_ticks' in q:
        from figure_exam import measured_axes
        return measured_axes(p, q)
    if any(key in q for key in ('grid_step', 'guides', 'decimals', 'frame_ticks')):
        raise ValueError('Specify data_ticks with measured axes')
    size = q.get('length', [160, 110])
    width, height = pt(size, 'axes.length')
    if width <= 0 or height <= 0:
        raise ValueError('axes.length 必须为正数')
    p.line('x_axis', (0, 0), (width, 0), arrow='end')
    p.line('y_axis', (0, 0), (0, -height), arrow='end')
    p.text('origin', (-9, 11), q.get('origin_label', 'O'), 13)
    if 'x_label' in q:
        x_lbl_pos = pt(q['x_label_pos'], 'axes.x_label_pos') if 'x_label_pos' in q else [width + 6, 0]
        p.text('x_label', x_lbl_pos, q['x_label'], 12, 'start')
    if 'y_label' in q:
        y_lbl_pos = pt(q['y_label_pos'], 'axes.y_label_pos') if 'y_label_pos' in q else [6, -height - 6]
        p.text('y_label', y_lbl_pos, q['y_label'], 12, 'start')
    p.terminals.update(origin=(0, 0), x_end=(width, 0), y_end=(0, -height))

    # Optional data-space mapping for exact data-coordinate plotting (V1.1 Section 4.3 #2)
    x_range = q.get('x_range')
    y_range = q.get('y_range')
    if x_range is not None or y_range is not None:
        if x_range is None or y_range is None:
            raise ValueError('axes.x_range 与 axes.y_range 必须同时指定')
        x0, x1 = pt(x_range, 'axes.x_range')
        y0, y1 = pt(y_range, 'axes.y_range')
        if x1 <= x0 or y1 <= y0:
            raise ValueError('axes.x_range / y_range 必须为递增区间 [最小, 最大]')
        # Reserve 10% headroom before arrow tip so max tick does not collide with arrowhead
        plot_w = num(q.get('plot_width', width * 0.88), 'axes.plot_width')
        plot_h = num(q.get('plot_height', height * 0.88), 'axes.plot_height')
        if not 0 < plot_w <= width or not 0 < plot_h <= height:
            raise ValueError('axes.plot_width / plot_height 超出坐标轴长度')
        p.meta['data_space'] = {'x_range': [x0, x1], 'y_range': [y0, y1],
                                'plot_width': plot_w, 'plot_height': plot_h}

        def fmt_num(v):
            return str(int(round(v))) if abs(v - round(v)) < 1e-9 else f'{v:g}'

        grid = bool(q.get('grid', False))
        for axis, lo, hi, span, major_key, minor_key in (
            ('x', x0, x1, plot_w, 'x_major', 'x_minor'),
            ('y', y0, y1, plot_h, 'y_major', 'y_minor'),
        ):
            if major_key in q:
                step = num(q[major_key], f'axes.{major_key}')
                if step <= 0:
                    raise ValueError('Axis step must be positive')
                count = (hi - lo) / step
                if count > 40 or round(count) < 1 or abs(count - round(count)) > 1e-9:
                    raise ValueError(f'axes.{major_key} 必须整除量程且不超过 40 格')
                n_major = int(round(count))
                for k in range(n_major + 1):
                    val = lo + step * k
                    pos = round(span * k / n_major, 4)
                    if k == 0 and abs(val) < 1e-9:
                        continue  # origin already labelled
                    if axis == 'x':
                        if pos > 0:
                            p.line(f'dx_tick{k}', (pos, 0), (pos, -4), width=1)
                            if grid:
                                p.line(f'dx_grid{k}', (pos, 0), (pos, -plot_h), width=0.7, dash=[2, 2])
                        p.text(f'dx_lbl{k}', (pos, 13), fmt_num(val), 10, 'middle', style='upright')
                        p.terminals[f'x:{fmt_num(val)}'] = (pos, 0)
                    else:
                        if pos > 0:
                            p.line(f'dy_tick{k}', (0, -pos), (4, -pos), width=1)
                            if grid:
                                p.line(f'dy_grid{k}', (0, -pos), (plot_w, -pos), width=0.7, dash=[2, 2])
                        p.text(f'dy_lbl{k}', (-6, -pos), fmt_num(val), 10, 'end', style='upright')
                        p.terminals[f'y:{fmt_num(val)}'] = (0, -pos)
            if minor_key in q:
                mstep = num(q[minor_key], f'axes.{minor_key}')
                if mstep <= 0:
                    raise ValueError('Minor axis step must be positive')
                mcount = (hi - lo) / mstep
                if mcount > 100 or round(mcount) < 1 or abs(mcount - round(mcount)) > 1e-9:
                    raise ValueError(f'axes.{minor_key} 必须整除量程且不超过 100 格')
                for k in range(1, int(round(mcount)) + 1):
                    pos = round(span * k / round(mcount), 4)
                    if axis == 'x':
                        p.line(f'dx_mtick{k}', (pos, 0), (pos, -2.5), width=0.7)
                    else:
                        p.line(f'dy_mtick{k}', (0, -pos), (2.5, -pos), width=0.7)

    for axis in ('x', 'y'):
        ticks = q.get(f'{axis}_ticks', [])
        if not isinstance(ticks, list):
            raise ValueError(f'axes.{axis}_ticks 必须是 [[位置, 文字], ...]')
        for k, tick in enumerate(ticks):
            if not isinstance(tick, list) or len(tick) != 2 or not isinstance(tick[1], str):
                raise ValueError(f'axes.{axis}_ticks 每项应为 [位置, 文字]')
            at = num(tick[0], f'axes.{axis}_ticks')
            limit = width if axis == 'x' else height
            if not 0 < at <= limit:
                raise ValueError(f'axes.{axis}_ticks 位置 {at:g} 超出坐标轴')
            if axis == 'x':
                p.line(f'xtick{k}', (at, 0), (at, -4), width=1)
                if tick[1]:
                    p.text(f'xtick{k}_label', (at, 12), tick[1], 11)
                p.terminals[f'x:{tick[1] or k}'] = (at, 0)
            else:
                p.line(f'ytick{k}', (0, -at), (4, -at), width=1)
                if tick[1]:
                    p.text(f'ytick{k}_label', (-5, -at), tick[1], 11, 'end')
                p.terminals[f'y:{tick[1] or k}'] = (0, -at)


ANY = frozenset(ORIENTATIONS)
UPRIGHT = frozenset({'h', 'h-flip'})   # apparatus may be mirrored but never laid on its side
FIXED = frozenset({'h'})               # scales and axes would read backwards if mirrored or rotated
# type: (builder, allowed params, allowed orientations)
COMPONENTS = {
    'lamp': (c_lamp, set(), ANY), 'resistor': (c_resistor, set(), ANY),
    'rheostat': (c_rheostat, {'slider'}, ANY),
    'battery': (c_battery, {'cells', 'positive', 'mark_positive'}, ANY),
    'switch': (c_switch, {'state', 'blade_side'}, ANY), 'switch_spdt': (c_switch_spdt, {'to'}, ANY),
    'ammeter': (c_ammeter, {'subscript'}, ANY), 'voltmeter': (c_voltmeter, {'subscript'}, ANY),
    'motor': (c_motor, set(), ANY),
    'meter_dial': (c_meter_dial, {'ranges', 'major_ticks', 'minor_ticks', 'mid_ticks', 'needle', 'needle_index',
                                  'needle_range', 'unit', 'terminals', 'wired_terminals', 'range_placement',
                                  'inner_label_offset', 'scale_label_size'}, FIXED),
    'lens': (c_lens, {'style'}, UPRIGHT),
    'lever': (c_lever, {'pivot'}, UPRIGHT),
    'electrolytic_cell': (c_electrolytic_cell, {'liquid', 'left_end', 'right_end', 'left_immersed', 'right_immersed'}, UPRIGHT),
    'four_stroke': (c_four_stroke, {'stroke', 'progress', 'inlet', 'outlet'}, UPRIGHT),
    'pulley': (c_pulley, {'radius', 'mount'}, UPRIGHT),
    'right_angle': (c_right_angle, {'size'}, ANY),
    'reagent_bottle': (c_reagent_bottle, {'mouth', 'stopper', 'liquid'}, UPRIGHT),
    'beaker': (c_beaker, {'liquid', 'spout', 'water_ticks', 'lid'}, UPRIGHT),
    'test_tube': (c_test_tube, {'liquid', 'angle', 'stopper', 'in_depth', 'out_depth', 'strip', 'water_ticks'}, UPRIGHT),
    'flask': (c_flask, {'liquid', 'stopper'}, UPRIGHT),
    'alcohol_lamp': (c_alcohol_lamp, {'lit', 'liquid', 'inner_flame', 'base'}, UPRIGHT),
    'iron_stand': (c_iron_stand, {'clamp_y', 'clamp2_y', 'clamp_x', 'clamp2_x', 'ring_y', 'ring_rx', 'shelf_y', 'hanger',
                                  'base_width', 'rod_x', 'rod_top'}, UPRIGHT),
    'thermometer': (c_thermometer, {'min', 'max', 'major', 'value', 'labels'}, UPRIGHT),
    'clinical_thermometer': (c_clinical_thermometer, {'min', 'max', 'major', 'minor', 'value', 'labels', 'unit'}, FIXED),
    'asbestos_net': (c_asbestos_net, set(), UPRIGHT),
    # Chemistry apparatus library (v1.5.1)
    'funnel': (c_funnel, {'filter_paper', 'stem_length'}, UPRIGHT),
    'separatory_funnel': (c_separatory_funnel, {'liquid', 'liquid2', 'stopper', 'stopcock'}, UPRIGHT),
    'thistle_funnel': (c_thistle_funnel, {'stem_length'}, UPRIGHT),
    'distillation_flask': (c_distillation_flask, {'liquid', 'stopper', 'side'}, UPRIGHT),
    'condenser': (c_condenser, {'style', 'angle', 'length', 'water_flow'}, UPRIGHT),
    'adapter': (c_adapter, {'angle'}, UPRIGHT),
    'conical_flask': (c_conical_flask, {'liquid', 'stopper', 'drop'}, UPRIGHT),
    'evaporating_dish': (c_evaporating_dish, {'liquid', 'steam'}, UPRIGHT),
    'wash_bottle': (c_wash_bottle, {'in_immersed', 'out_immersed', 'liquid', 'water_ticks', 'in_depth', 'out_depth', 'stopper'}, UPRIGHT),
    'combustion_tube': (c_combustion_tube, {'length', 'solid', 'cotton', 'stoppers'}, UPRIGHT),
    'glass_rod': (c_glass_rod, {'length', 'angle'}, UPRIGHT),
    'graduated_cylinder': (c_graduated_cylinder, {'ticks', 'liquid'}, UPRIGHT),
    'dropper': (c_dropper, {'filled_bulb'}, UPRIGHT),
    'axes': (c_axes, {'length', 'x_label', 'y_label', 'x_label_pos', 'y_label_pos', 'origin_label',
                      'x_ticks', 'y_ticks', 'x_range', 'y_range', 'x_major', 'y_major', 'x_minor', 'y_minor',
                      'plot_width', 'plot_height', 'grid', 'data_ticks', 'guides', 'grid_step', 'decimals', 'frame_ticks'}, FIXED),
    # Physical electrical apparatus (V1.1 Section 4.2 / 1.4.0)
    'phys_meter': (c_phys_meter, {'kind', 'ranges', 'major_ticks', 'minor_ticks', 'mid_ticks', 'show_scale_numbers',
                                  'needle', 'needle_range', 'terminals'}, FIXED),
    'phys_knife_switch': (c_phys_knife_switch, {'state', 'blade_side'}, UPRIGHT),
    'phys_rheostat': (c_phys_rheostat, {'slider', 'terminals'}, UPRIGHT),
    'phys_rotary_rheostat': (c_phys_rotary_rheostat, {'angle', 'show_knob'}, FIXED),
    'phys_lamp_holder': (c_phys_lamp_holder, {'label', 'post_labels'}, UPRIGHT),
    'phys_battery': (c_phys_battery, {'cells', 'positive', 'style', 'arrangement'}, UPRIGHT),
    'phys_resistor': (c_phys_resistor, {'label'}, UPRIGHT),
    'binding_post': (c_binding_post, {'label'}, ANY),
}


# ---------------------------------------------------------------- placement
class Placement:
    """size, optional x-mirror, rotation (degrees, screen coordinates) and translation."""

    def __init__(self, at, size, rotation, mirror, owner):
        self.at, self.size, self.rotation, self.mirror, self.owner = at, size, rotation % 360, mirror, owner
        t = math.radians(self.rotation)
        self.cos, self.sin = round(math.cos(t), 12), round(math.sin(t), 12)

    def point(self, value):
        x, y = value[0] * self.size, value[1] * self.size
        if self.mirror:
            x = -x
        return [round(self.at[0] + x * self.cos - y * self.sin, 4), round(self.at[1] + x * self.sin + y * self.cos, 4)]

    def right_angle(self):
        return self.rotation % 90 == 0

    def element(self, name, item):
        kind = item['kind']
        out = deepcopy(item)
        for key in ('points',):
            if key in out:
                out[key] = [self.point(v) for v in out[key]]
        for key in ('center', 'at'):
            if key in out and kind != 'rect':
                out[key] = self.point(out[key])
        if kind == 'label':
            out['size'] = max(8, min(72, round(out.get('size', 18) * self.size, 2)))
            out['at'][1] = round(out['at'][1] + out.pop('baseline', 0) * self.size, 4)
        if kind == 'circle':
            out['radius'] = round(out['radius'] * self.size, 4)
        if kind in {'ellipse', 'arc'}:
            rx, ry = out['rx'] * self.size, out['ry'] * self.size
            if abs(rx - ry) > 1e-9 and not self.right_angle():
                raise ValueError(f'组件 {self.owner} 的椭圆部件只能按 90° 的整数倍旋转')
            if self.rotation % 180 == 90:
                rx, ry = ry, rx
            out['rx'], out['ry'] = round(rx, 4), round(ry, 4)
        if kind == 'arc':
            start, end = out['start'], out['end']
            if self.mirror:
                start, end = 180 - end, 180 - start
            out['start'], out['end'] = round(start + self.rotation, 6), round(end + self.rotation, 6)
        if kind == 'rect':
            if not self.right_angle():
                raise ValueError(f'组件 {self.owner} 含矩形部件，只能按 90° 的整数倍旋转')
            x, y = out['at']
            corners = [self.point(c) for c in ((x, y), (x + out['width'], y), (x, y + out['height']),
                                                (x + out['width'], y + out['height']))]
            xs, ys = [c[0] for c in corners], [c[1] for c in corners]
            out['at'] = [min(xs), min(ys)]
            out['width'], out['height'] = round(max(xs) - min(xs), 4), round(max(ys) - min(ys), 4)
        return out


def _expand_component_with_meta(element, understanding_kinds, understanding_params):
    cid = element['id']
    unknown = set(element) - COMPONENT_KEYS
    if unknown:
        raise ValueError(f'组件 {cid} 含不支持的字段 {sorted(unknown)}')
    ctype = element.get('type')
    if ctype not in COMPONENTS:
        raise ValueError(f'组件 {cid} 的 type={ctype!r} 不在组件库中；可用：{sorted(COMPONENTS)}')
    oid = element.get('object_id')
    if not isinstance(oid, str) or not oid:
        raise ValueError(f'组件 {cid} 必须指定 object_id')
    builder, allowed, orientations = COMPONENTS[ctype]
    params = element.get('params', {})
    if not isinstance(params, dict) or set(params) - allowed:
        raise ValueError(f'组件 {cid}（{ctype}）的 params 只能包含 {sorted(allowed)}')
    if understanding_kinds is not None:
        kind = understanding_kinds.get(oid)
        if kind in COMPONENTS and kind != ctype:
            raise ValueError(f'组件 {cid} 的 type={ctype} 与原图理解 kind={kind} 不一致')
        declared = understanding_params.get(oid) or {}
        for key, value in declared.items():
            if params.get(key) != value:
                raise ValueError(f'组件 {cid} 的 {key}={params.get(key)!r} 与原图理解 {value!r} 不一致')
    orientation = element.get('orientation', 'h')
    if orientation not in orientations:
        raise ValueError(f'组件 {cid}（{ctype}）的 orientation 只能为 {sorted(orientations)}')
    size = num(element.get('size', 1), f'组件 {cid} 的 size')
    if not .5 <= size <= 3:
        raise ValueError(f'组件 {cid} 的 size 应在 0.5–3 之间')
    rotation, mirror = ORIENTATIONS[orientation]
    if ctype == 'test_tube':
        angle = num(params.get('angle', 0), 'test_tube.angle')
        if not -90 <= angle <= 90:
            raise ValueError('test_tube.angle 应在 -90–90 之间')
        rotation += angle
    parts = Parts()
    builder(parts, params)
    place = Placement(pt(element.get('at'), f'组件 {cid} 的 at'), size, rotation, mirror, cid)
    expanded = []
    for name, item in parts.items:
        out = place.element(name, item)
        out['id'] = f'{cid}/{name}'
        out['object_id'] = oid
        if out.get('arrow') and out['kind'] != 'label':
            out['symbol'] = True
        expanded.append(out)
    terminals = {name: place.point(at) for name, at in parts.terminals.items()}
    meta = {'type': ctype, 'object_id': oid, 'version': COMPONENT_TEMPLATE_VERSION}
    if 'data_space' in parts.meta:
        ds = parts.meta['data_space']
        meta['data_space'] = {
            'origin': place.point([0.0, 0.0]),
            'x_range': ds['x_range'], 'y_range': ds['y_range'],
            'plot_width': round(ds['plot_width'] * size, 4),
            'plot_height': round(ds['plot_height'] * size, 4),
        }
    if 'reading' in parts.meta:
        rd = deepcopy(parts.meta['reading'])
        if 'p_low' in rd and 'p_high' in rd:
            rd['p_low'] = place.point(rd['p_low'])
            rd['p_high'] = place.point(rd['p_high'])
        meta['reading'] = rd
    if 'gap_box' in parts.meta:
        gx0, gy0, gx1, gy1 = parts.meta['gap_box']
        p0, p1 = place.point([gx0, gy0]), place.point([gx1, gy1])
        meta['gap_box'] = [min(p0[0], p1[0]), min(p0[1], p1[1]), max(p0[0], p1[0]), max(p0[1], p1[1])]
    if 'keepout_circles' in parts.meta:
        meta['keepout_circles'] = [
            [*place.point([cx, cy]), round(cr * size, 4)] for cx, cy, cr in parts.meta['keepout_circles']
        ]
    if 'keepout_polygons' in parts.meta:
        meta['keepout_polygons'] = [{'component': cid, 'points': [list(place.point(v)) for v in poly]}
                                    for poly in parts.meta['keepout_polygons']]
    return expanded, terminals, meta


def expand_component(element, understanding_kinds, understanding_params):
    expanded, terminals, _ = _expand_component_with_meta(element, understanding_kinds, understanding_params)
    return expanded, terminals


def _smooth_wire_curve_points(stops):
    """Build C1 cubic Bezier control points [p0, c1, c2, p1, ...] for physical curved wires."""
    pts = [list(map(float, p)) for p in stops]
    if len(pts) == 2:
        p0, p1 = pts[0], pts[1]
        dx, dy = p1[0] - p0[0], p1[1] - p0[1]
        dist = math.hypot(dx, dy)
        if dist < 1e-6:
            raise ValueError('导线起点与终点重合')
        # Gentle natural sag/bow perpendicular to chord so two-point physical wires look realistic
        ux, uy = dx / dist, dy / dist
        nx, ny = -uy, ux
        # Keep sag modest and downward-biased on near-horizontal leads
        if abs(dx) >= abs(dy):
            bow = min(18.0, dist * 0.14) * (1.0 if nx * 0 + ny >= 0 else -1.0)
        else:
            bow = min(14.0, dist * 0.10)
        c1 = [round(p0[0] + dx * 0.33 + nx * bow, 4), round(p0[1] + dy * 0.33 + ny * bow, 4)]
        c2 = [round(p0[0] + dx * 0.67 + nx * bow, 4), round(p0[1] + dy * 0.67 + ny * bow, 4)]
        return [p0, c1, c2, p1]
    out = [pts[0]]
    n = len(pts)
    for i in range(n - 1):
        p_prev = pts[i - 1] if i > 0 else pts[0]
        p_curr = pts[i]
        p_next = pts[i + 1]
        p_after = pts[i + 2] if i + 2 < n else pts[-1]
        c1 = [round(p_curr[0] + (p_next[0] - p_prev[0]) / 6.0, 4),
              round(p_curr[1] + (p_next[1] - p_prev[1]) / 6.0, 4)]
        c2 = [round(p_next[0] - (p_after[0] - p_curr[0]) / 6.0, 4),
              round(p_next[1] - (p_after[1] - p_curr[1]) / 6.0, 4)]
        out.extend([c1, c2, p_next])
    return out


def wire_points(start, end, route, via):
    stops = [start, *via, end]
    if route == 'curve':
        unique = [stops[0]]
        for q in stops[1:]:
            if math.dist(q, unique[-1]) > 1e-6:
                unique.append(q)
        if len(unique) < 2:
            raise ValueError('导线起点与终点重合')
        return _smooth_wire_curve_points(unique)
    points = [stops[0]]
    for q in stops[1:]:
        p = points[-1]
        if route in {'hv', 'vh'} and p[0] != q[0] and p[1] != q[1]:
            points.append([q[0], p[1]] if route == 'hv' else [p[0], q[1]])
        points.append(q)
    unique = [points[0]]
    for q in points[1:]:
        if q != unique[-1]:
            unique.append(q)
    if len(unique) < 2:
        raise ValueError('导线起点与终点重合')
    return unique


def map_data_point(ds, point_xy):
    """Map [data_x, data_y] into canvas coordinates using the axes data-space transform."""
    dx, dy = pt(point_xy, '数据点')
    x0, x1 = ds['x_range']
    y0, y1 = ds['y_range']
    ox, oy = ds['origin']
    cx = ox + (dx - x0) / (x1 - x0) * ds['plot_width']
    cy = oy - (dy - y0) / (y1 - y0) * ds['plot_height']
    return [round(cx, 4), round(cy, 4)]


def _point_to_segment_dist(p, a, b):
    """Euclidean distance from point p to line segment ab."""
    vx, vy = b[0] - a[0], b[1] - a[1]
    wx, wy = p[0] - a[0], p[1] - a[1]
    seg_len2 = vx * vx + vy * vy
    if seg_len2 < 1e-12:
        return math.hypot(wx, wy)
    t = max(0.0, min(1.0, (wx * vx + wy * vy) / seg_len2))
    proj_x, proj_y = a[0] + t * vx, a[1] + t * vy
    return math.hypot(p[0] - proj_x, p[1] - proj_y)


def _segments_intersect(a1, a2, b1, b2):
    """Return intersection point (x, y) if segments a1-a2 and b1-b2 cross strictly inside, else None."""
    x1, y1 = a1
    x2, y2 = a2
    x3, y3 = b1
    x4, y4 = b2
    denom = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
    if abs(denom) < 1e-9:
        return None
    t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / denom
    u = -((x1 - x2) * (y1 - y3) - (y1 - y2) * (x1 - x3)) / denom
    if 0.01 < t < 0.99 and 0.01 < u < 0.99:
        return (x1 + t * (x2 - x1), y1 + t * (y2 - y1))
    return None


def validate_terminal_connections(elements, anchors, understanding, *, keepouts=None):
    """Verify actual rendered wire geometry against declared terminal_connections (V1.1 4.3 #1 / 1.4.0 R03).

    Checks:
    - Each wire's actual start/end coordinates must land within TOL of a known terminal/junction anchor.
    - Intermediate segments must not accidentally pass through an unrelated terminal anchor.
    - Co-terminal wires sharing a post must separate cleanly rather than running collinearly on top of each other.
    - Non-connected crossing wires must not carry a junction dot at the crossing.
    - Wires must not cut across an open knife-switch gap or pierce a lamp-holder glass bulb.
    - Multiset of geometrically verified anchor pairs must match understanding['terminal_connections'].
    """
    expected_raw = understanding.get('terminal_connections')
    if expected_raw is None:
        return
    if not isinstance(expected_raw, list):
        raise ValueError('understanding.terminal_connections 必须是端子对列表')
    from figure_drawing import samples
    tol = 1.5
    pass_through_tol = 2.5
    expected_pairs = []
    for item in expected_raw:
        if isinstance(item, dict):
            a, b = item.get('from'), item.get('to')
        elif isinstance(item, list) and len(item) == 2:
            a, b = item[0], item[1]
        else:
            raise ValueError('terminal_connections 每项必须是 [端子A, 端子B] 或 {"from": ..., "to": ...}')
        if not isinstance(a, str) or not isinstance(b, str) or not a or not b:
            raise ValueError('terminal_connections 端子名必须是非空字符串')
        if a not in anchors:
            raise ValueError(f'terminal_connections 引用了不存在的端子或节点：{a}')
        if b not in anchors:
            raise ValueError(f'terminal_connections 引用了不存在的端子或节点：{b}')
        expected_pairs.append(tuple(sorted((a, b))))

    # Alias map: e.g. phys_battery exposes both 'pos'/'a' at identical coordinates; resolve to declared names
    declared_names = {name for pair in expected_pairs for name in pair}

    def match_anchor(coord, preferred=None):
        if preferred and preferred in anchors and math.dist(coord, anchors[preferred]) <= tol:
            return preferred
        matches = [name for name, pos in anchors.items() if math.dist(coord, pos) <= tol]
        if not matches:
            return None
        preferred_matches = [m for m in matches if m in declared_names]
        return preferred_matches[0] if preferred_matches else matches[0]

    keepouts = keepouts or {}
    gap_boxes = keepouts.get('gap_boxes', [])
    keepout_circles = keepouts.get('circles', [])
    junction_coords = keepouts.get('junctions', [])
    keepout_polys = keepouts.get('polygons', [])

    wire_elements = [e for e in elements if isinstance(e, dict) and 'connection' in e
                     and e.get('kind') in {'line', 'polyline', 'curve'}]
    actual_pairs = []
    wire_records = []
    for wire in wire_elements:
        pts = samples(wire)
        if len(pts) < 2:
            continue
        start_pt, end_pt = pts[0], pts[-1]
        a = match_anchor(start_pt)
        b = match_anchor(end_pt)
        if a is None:
            raise ValueError(f'导线 {wire["id"]} 起点 {start_pt} 悬空/虚接，未到达任何已知端子锚点')
        if b is None:
            raise ValueError(f'导线 {wire["id"]} 终点 {end_pt} 悬空/虚接，未到达任何已知端子锚点')
        if a == b:
            raise ValueError(f'导线 {wire["id"]} 起止两端落在同一端子 {a}')
        endpoint_coords = (anchors[a], anchors[b])
        for seg_a, seg_b in zip(pts, pts[1:]):
            for name, pos in anchors.items():
                if math.dist(pos, endpoint_coords[0]) <= tol or math.dist(pos, endpoint_coords[1]) <= tol:
                    continue
                if _point_to_segment_dist(pos, seg_a, seg_b) < pass_through_tol:
                    raise ValueError(f'导线 {wire["id"]} 路径误触无关端子 {name}，请改道避开')
        # Keepout checks on a densified path (skip points within 8 units of the wire's own terminals)
        for p in _densify(pts, 1.5):
            if math.dist(p, endpoint_coords[0]) <= 8.0 or math.dist(p, endpoint_coords[1]) <= 8.0:
                continue
            for gx0, gy0, gx1, gy1 in gap_boxes:
                if gx0 <= p[0] <= gx1 and gy0 <= p[1] <= gy1:
                    raise ValueError(f'导线 {wire["id"]} 穿越断开闸刀触点间隙区，请改道绕开')
            for cx, cy, cr in keepout_circles:
                if math.hypot(p[0] - cx, p[1] - cy) < cr:
                    raise ValueError(f'导线 {wire["id"]} 穿过小灯泡玻璃泡禁区，请从外侧绕行')
            for kp in keepout_polys:
                if _point_in_polygon(p, [tuple(v) for v in kp['points']]):
                    raise ValueError(f'导线 {wire["id"]} 穿过器材 {kp["component"]} 的主体禁区（灯座底座/电表视窗），请从外侧绕行')
        actual_pairs.append(tuple(sorted((a, b))))
        wire_records.append((wire, a, b, pts))

    # Co-terminal separability & non-junction crossing checks
    for i in range(len(wire_records)):
        w1, a1, b1, pts1 = wire_records[i]
        for j in range(i + 1, len(wire_records)):
            w2, a2, b2, pts2 = wire_records[j]
            shared = {a1, b1} & {a2, b2}
            if shared:
                # Requirements R03.2: at 6 units from the shared post the two wires must leave at >= 12°,
                # or their sampled trajectories may overlap for < 15%; any >= 35% overlap is always rejected.
                shorter, longer = (pts1, pts2) if len(pts1) <= len(pts2) else (pts2, pts1)
                mid_pts = [p for p in shorter if all(math.dist(p, anchors[s]) > 6.0 for s in shared)]
                ratio = 0.0
                if len(mid_pts) >= 4:
                    close = sum(1 for p in mid_pts if any(_point_to_segment_dist(p, s0, s1) <= 1.2
                                                          for s0, s1 in zip(longer, longer[1:])))
                    ratio = close / len(mid_pts)
                for s_name in shared:
                    angle = _departure_angle(pts1, pts2, anchors[s_name], 6.0)
                    if angle is not None and angle < 12.0 and ratio >= 0.15:
                        raise ValueError(f'共端导线 {w1["id"]} 与 {w2["id"]} 在端子 {s_name} 处出线夹角仅 {angle:.1f}°'
                                         f'（需 ≥ 12°）且轨迹重合 {ratio:.0%}，请分开出线')
                if ratio >= 0.35:
                    raise ValueError(f'共端导线 {w1["id"]} 与 {w2["id"]} 重叠难以追踪，请分开路由')
            elif junction_coords:
                for sa0, sa1 in zip(pts1, pts1[1:]):
                    for sb0, sb1 in zip(pts2, pts2[1:]):
                        ix = _segments_intersect(sa0, sa1, sb0, sb1)
                        if ix and any(math.dist(ix, jpos) <= 3.0 for jpos in junction_coords):
                            raise ValueError(f'无连接交叉导线 {w1["id"]} 与 {w2["id"]} 交点处不得画节点圆点')

    expected_sorted = sorted(expected_pairs)
    actual_sorted = sorted(actual_pairs)
    if expected_sorted != actual_sorted:
        missing = [list(c) for c in expected_sorted if expected_sorted.count(c) > actual_sorted.count(c)]
        extra = [list(c) for c in actual_sorted if actual_sorted.count(c) > expected_sorted.count(c)]
        raise ValueError(f'端子级接线与原图理解不一致：缺少 {missing}，多出/接错 {extra}')


def _densify(pts, step):
    out = [tuple(pts[0])]
    for a, b in zip(pts, pts[1:]):
        n = max(1, math.ceil(math.dist(a, b) / step))
        out.extend((a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(1, n + 1))
    return out


def _departure_angle(pts1, pts2, anchor, radius):
    """Angle (degrees) between two wires where each first reaches `radius` from their shared anchor."""
    def direction(pts):
        seq = pts if math.dist(pts[0], anchor) <= math.dist(pts[-1], anchor) else list(reversed(pts))
        for q in seq:
            if math.dist(q, anchor) >= radius:
                return (q[0] - anchor[0], q[1] - anchor[1])
        return None
    d1, d2 = direction(pts1), direction(pts2)
    if d1 is None or d2 is None:
        return None
    cos = (d1[0] * d2[0] + d1[1] * d2[1]) / ((math.hypot(*d1) * math.hypot(*d2)) or 1e-12)
    return math.degrees(math.acos(max(-1.0, min(1.0, cos))))


APPARATUS_BODY_TYPES = {'beaker', 'alcohol_lamp', 'asbestos_net', 'test_tube', 'flask'}
STAND_STRUCTURE_PARTS = ('rod', 'ring_arm', 'shelf_arm', 'hanger_arm')


def validate_apparatus_interference(elements, component_types):
    """Thermal apparatus must not interpenetrate (requirements 4.2 #5, R03.1).

    - iron_stand rod / ring arm / shelf arm / hanger arm must not pass through a beaker, lamp, net or tube body;
    - an alcohol-lamp flame must stay below the asbestos net (or the ring) it heats;
    - a lamp standing over the stand base must not sink into it, and a beaker must not sink into its net.
    """
    if not any(t == 'iron_stand' for t in component_types.values()):
        return
    from figure_drawing import samples

    def parts_of(cid):
        return [e for e in elements if isinstance(e, dict) and str(e.get('id', '')).startswith(cid + '/')]

    def box(els):
        pts = [q for e in els for q in samples(e)]
        if not pts:
            return None
        return [min(q[0] for q in pts), min(q[1] for q in pts), max(q[0] for q in pts), max(q[1] for q in pts)]

    bodies = {}
    for cid, ctype in component_types.items():
        if ctype not in APPARATUS_BODY_TYPES:
            continue
        els = [e for e in parts_of(cid) if e.get('kind') != 'label'
               and not any(k in e['id'] for k in ('/flame', '/inner_flame', '/steam', '/lid'))]
        b = box(els)
        if b:
            bodies[cid] = (ctype, b)
    for sid, stype in component_types.items():
        if stype != 'iron_stand':
            continue
        stand = {e['id'].split('/', 1)[1]: e for e in parts_of(sid)}
        for part in STAND_STRUCTURE_PARTS:
            el = stand.get(part)
            if el is None:
                continue
            pts = samples(el)
            for cid, (ctype, b) in bodies.items():
                inner = [b[0] + 1.5, b[1] + 1.5, b[2] - 1.5, b[3] - 1.5]
                if inner[0] >= inner[2] or inner[1] >= inner[3]:
                    continue
                if any(_segment_intersects_box(a, c, inner) for a, c in zip(pts, pts[1:])):
                    raise ValueError(f'铁架台 {sid} 的 {part} 穿入 {cid}（{ctype}）主体，请改用同轴装配或移开立杆')
        base = stand.get('base')
        if base is None:
            continue
        base_top = min(q[1] for q in samples(base))
        base_x0, base_x1 = min(q[0] for q in samples(base)), max(q[0] for q in samples(base))
        for cid, (ctype, b) in bodies.items():
            if ctype == 'alcohol_lamp' and b[0] < base_x1 and b[2] > base_x0 and b[3] > base_top + 0.75:
                raise ValueError(f'酒精灯 {cid} 底部（y={b[3]:.1f}）穿入铁架台 {sid} 底座（上沿 y={base_top:.1f}）')
    nets = [(cid, b) for cid, (t, b) in bodies.items() if t == 'asbestos_net']
    rings = [e for sid, t in component_types.items() if t == 'iron_stand'
             for e in parts_of(sid) if e['id'].endswith('/ring')]
    for cid, ctype in component_types.items():
        if ctype == 'alcohol_lamp':
            flames = [e for e in parts_of(cid) if '/flame' in e['id']]
            fb = box(flames)
            if not fb:
                continue
            supports = [b for _, b in nets] + [box([r]) for r in rings]
            for sb in supports:
                if sb and fb[0] < sb[2] and fb[2] > sb[0] and fb[1] < sb[3] - 0.75 and fb[3] > sb[1]:
                    raise ValueError(f'酒精灯 {cid} 火焰穿入上方石棉网/铁圈，请调整高度使外焰顶端贴近其底面')
        if ctype == 'beaker':
            b = bodies.get(cid, (None, None))[1]
            for _, nb in nets:
                if b and b[0] < nb[2] and b[2] > nb[0] and nb[1] < b[3] - 0.75 < nb[3]:
                    raise ValueError(f'烧杯 {cid} 底部穿入石棉网，请使杯底贴合网面')


def validate_data_space(elements, data_spaces, readings, understanding):
    """Verify rendered curves and instrument readings against data-space ground truth (V1.1 Section 4.3 #2)."""
    ds_spec = understanding.get('data_space')
    if not isinstance(ds_spec, dict):
        return
    from figure_drawing import samples
    by_id = {e['id']: e for e in elements if isinstance(e, dict) and 'id' in e}

    def point_on_element(el, target_xy, tol):
        pts = samples(el)
        if len(pts) == 1:
            return math.dist(pts[0], target_xy) <= tol
        return any(_point_to_segment_dist(target_xy, a, b) <= tol for a, b in zip(pts, pts[1:]))

    # 1. Key points on curves
    for kp in ds_spec.get('key_points', []):
        axes_id = kp.get('axes') or (next(iter(data_spaces)) if len(data_spaces) == 1 else None)
        if not axes_id or axes_id not in data_spaces:
            raise ValueError(f'data_space.key_points 找不到坐标系 {axes_id}')
        eid = kp.get('element_id')
        if eid not in by_id:
            raise ValueError(f'data_space.key_points 引用了不存在的元素：{eid}')
        target = map_data_point(data_spaces[axes_id], kp['point'])
        tol = num(kp.get('tolerance', 1.2), 'key_point.tolerance')
        if not point_on_element(by_id[eid], target, tol):
            raise ValueError(f'曲线 {eid} 未经过关键数据点 {kp["point"]}（画布期望 {target}）')

    # 2. Coincident segments (e.g. R06 boiling plateau overlap)
    for seg in ds_spec.get('coincident_segments', []):
        axes_id = seg.get('axes') or (next(iter(data_spaces)) if len(data_spaces) == 1 else None)
        if not axes_id or axes_id not in data_spaces:
            raise ValueError(f'data_space.coincident_segments 找不到坐标系 {axes_id}')
        tol = num(seg.get('tolerance', 1.2), 'coincident_segments.tolerance')
        for eid in seg.get('elements', []):
            if eid not in by_id:
                raise ValueError(f'data_space.coincident_segments 引用了不存在的元素：{eid}')
            for dp in seg.get('points', []):
                target = map_data_point(data_spaces[axes_id], dp)
                if not point_on_element(by_id[eid], target, tol):
                    raise ValueError(f'曲线 {eid} 在重合段未经过数据点 {dp}')

    # 3. Instrument readings (actual rendered column / needle geometry vs declared reading)
    for rd_spec in ds_spec.get('readings', []):
        cid = rd_spec.get('component_id')
        expected_val = num(rd_spec.get('value'), 'reading.value')
        if cid not in readings:
            raise ValueError(f'data_space.readings 找不到仪表/温度计组件：{cid}')
        rd = readings[cid]
        min_div = rd.get('min_division')
        if rd['kind'] in {'phys_meter', 'meter_dial'} and min_div is not None:
            default_tol = min(0.05, 0.25 * min_div)
            tol_val = num(rd_spec.get('tolerance', default_tol), 'reading.tolerance')
            if tol_val >= 0.5 * min_div:
                raise ValueError(f'仪表 {cid} 读数容差 {tol_val:g} 必须严格小于半个最小分度（{0.5 * min_div:g}）')
        else:
            tol_val = num(rd_spec.get('tolerance', 0.05), 'reading.tolerance')
        if rd['kind'] in {'thermometer', 'clinical_thermometer'}:
            col = by_id.get(f'{cid}/column')
            if col is None:
                raise ValueError(f'组件 {cid} 缺少液柱图元 {cid}/column')
            lo, hi = rd['min'], rd['max']
            if rd['axis'] == 'x':
                x_low, x_high = rd['p_low'][0], rd['p_high'][0]
                actual_end = col['at'][0] + col['width']
                actual_val = lo + (actual_end - x_low) / (x_high - x_low) * (hi - lo)
            else:
                y_low, y_high = rd['p_low'][1], rd['p_high'][1]
                actual_end = col['at'][1]
                actual_val = lo + (actual_end - y_low) / (y_high - y_low) * (hi - lo)
            if abs(actual_val - expected_val) > tol_val:
                raise ValueError(f'组件 {cid} 实际渲染液柱读数 {actual_val:.3f} 与期望 {expected_val:g} 偏差超过 {tol_val:g}')
        elif rd['kind'] in {'phys_meter', 'meter_dial'}:
            wired_terms = list(rd.get('wired_terminals') or [])
            for pair in understanding.get('terminal_connections') or []:
                ends = [pair.get('from'), pair.get('to')] if isinstance(pair, dict) else list(pair)
                for end_name in ends:
                    if isinstance(end_name, str) and end_name.startswith(cid + '.'):
                        term = end_name[len(cid) + 1:]
                        if term not in wired_terms:
                            wired_terms.append(term)
            ranges = rd.get('ranges') or []
            if len(ranges) == 2 and wired_terms:
                pos_terms = [t for t in wired_terms if t not in {'-', 'neg'}]
                if len(pos_terms) == 1:
                    try:
                        t_num = float(pos_terms[0])
                        active_hi = ranges[rd['needle_range']][1]
                        if abs(t_num - active_hi) > 1e-6:
                            raise ValueError(f'仪表 {cid} 接线端子 {pos_terms[0]} 与当前读数量程上限 {active_hi:g} 不符')
                    except ValueError as exc:
                        if '不符' in str(exc):
                            raise
            needle = by_id.get(f'{cid}/needle')
            if needle is None:
                raise ValueError(f'组件 {cid} 缺少指针图元 {cid}/needle')
            (x0, y0), (x1, y1) = needle['points'][0], needle['points'][-1]
            ang = math.degrees(math.atan2(y1 - y0, x1 - x0)) % 360
            a0, a1 = rd['a0'], rd['a1']
            lo, hi = rd['min'], rd['max']
            actual_val = lo + (ang - a0) / (a1 - a0) * (hi - lo)
            if abs(actual_val - expected_val) > tol_val:
                raise ValueError(f'仪表 {cid} 实际渲染指针读数 {actual_val:.3f} 与期望 {expected_val:g} 偏差超过 {tol_val:g}')


def validate_state_checks(elements, understanding, font_path=None):
    """Verify motion/state geometric invariants (relative position + gap, bubble size trend) (V1.1 Section 4.3 #3)."""
    checks = understanding.get('state_checks')
    if not isinstance(checks, list):
        return
    by_id = {e['id']: e for e in elements if isinstance(e, dict) and 'id' in e}

    def obj_box(oid):
        els = [e for e in elements if isinstance(e, dict) and e.get('object_id') == oid and e.get('kind') != 'label']
        if not els and oid in by_id:
            els = [by_id[oid]]
        if not els:
            raise ValueError(f'state_checks 找不到对象或元素：{oid}')
        boxes = [element_box(e, font_path) for e in els]
        return [min(b[0] for b in boxes), min(b[1] for b in boxes),
                max(b[2] for b in boxes), max(b[3] for b in boxes)]

    for chk in checks:
        kind = chk.get('kind')
        if kind == 'relative_position':
            ba, bb = obj_box(chk['a']), obj_box(chk['b'])
            rel = chk.get('relation')
            min_gap = num(chk.get('min_gap', 0), 'state_check.min_gap')
            if rel == 'left_of':
                gap = bb[0] - ba[2]
                if gap < min_gap:
                    raise ValueError(f'相对位置校验失败：{chk["a"]} 应在 {chk["b"]} 左侧且间隙 ≥ {min_gap:g}（实际 {gap:.1f}）')
            elif rel == 'right_of':
                gap = ba[0] - bb[2]
                if gap < min_gap:
                    raise ValueError(f'相对位置校验失败：{chk["a"]} 应在 {chk["b"]} 右侧且间隙 ≥ {min_gap:g}（实际 {gap:.1f}）')
            elif rel == 'above':
                gap = bb[1] - ba[3]
                if gap < min_gap:
                    raise ValueError(f'相对位置校验失败：{chk["a"]} 应在 {chk["b"]} 上方且间隙 ≥ {min_gap:g}（实际 {gap:.1f}）')
            elif rel == 'below':
                gap = ba[1] - bb[3]
                if gap < min_gap:
                    raise ValueError(f'相对位置校验失败：{chk["a"]} 应在 {chk["b"]} 下方且间隙 ≥ {min_gap:g}（实际 {gap:.1f}）')
            else:
                raise ValueError(f'不支持的 relative_position 关系：{rel}')
        elif kind == 'monotonic_radius':
            eids = chk.get('elements', [])
            if len(eids) < 2:
                raise ValueError('monotonic_radius 至少需要 2 个圆形元素')
            circles = []
            for eid in eids:
                el = by_id.get(eid)
                if not el or el.get('kind') != 'circle':
                    raise ValueError(f'monotonic_radius 元素 {eid} 必须是 circle')
                circles.append((el['center'][1], el['radius'], eid))
            liquid = by_id.get(chk['liquid']) if chk.get('liquid') else None
            if chk.get('liquid') and liquid is None:
                raise ValueError(f'monotonic_radius 引用的液面元素 {chk["liquid"]} 不存在')
            if liquid is None:
                surfaces = [e for e in elements if isinstance(e, dict) and str(e.get('id', '')).endswith('/liquid')
                            and e.get('kind') in {'line', 'polyline'}]
                xs = [by_id[eid]['center'][0] for eid in eids]
                surfaces = [e for e in surfaces if min(q[0] for q in e['points']) <= min(xs)
                            and max(q[0] for q in e['points']) >= max(xs)]
                liquid = surfaces[0] if len(surfaces) == 1 else None
            if liquid is not None:
                surface_y = min(q[1] for q in liquid['points'])
                for cy_, r_, eid_ in circles:
                    if cy_ - r_ < surface_y + 0.5:
                        raise ValueError(f'气泡 {eid_} 越出液面（顶端 y={cy_ - r_:.1f}，液面 y={surface_y:.1f}），'
                                         '应完整画在液体内部')
            # Sort from bottom (largest y) to top (smallest y) when direction=='up'
            direction = chk.get('direction', 'up')
            circles.sort(key=lambda c: -c[0] if direction == 'up' else c[0])
            trend = chk.get('trend')
            for (_, r0, id0), (_, r1, id1) in zip(circles, circles[1:]):
                if trend == 'increasing' and r1 <= r0:
                    raise ValueError(f'气泡大小趋势错误：上升方向 {id1}(r={r1}) 应大于 {id0}(r={r0})')
                if trend == 'decreasing' and r1 >= r0:
                    raise ValueError(f'气泡大小趋势错误：上升方向 {id1}(r={r1}) 应小于 {id0}(r={r0})')
        else:
            raise ValueError(f'不支持的 state_checks 类型：{kind}')


def check_label_overlaps(elements, font_path=None, pad=0.0):
    """Return list of (id_a, id_b) pairs whose label bounding boxes overlap."""
    labels = [(e['id'], label_box(e, font_path)) for e in elements if isinstance(e, dict) and e.get('kind') == 'label']
    overlaps = []
    for i in range(len(labels)):
        id_a, a = labels[i]
        for j in range(i + 1, len(labels)):
            id_b, b = labels[j]
            if a[0] - pad < b[2] and a[2] + pad > b[0] and a[1] - pad < b[3] and a[3] + pad > b[1]:
                overlaps.append((id_a, id_b))
    return overlaps


def _segment_intersects_box(a, b, box):
    x0, y0, x1, y1 = box
    if (a[0] < x0 and b[0] < x0) or (a[0] > x1 and b[0] > x1):
        return False
    if (a[1] < y0 and b[1] < y0) or (a[1] > y1 and b[1] > y1):
        return False
    steps = max(2, min(24, math.ceil(math.dist(a, b) / 2.0)))
    for i in range(steps + 1):
        t = i / steps
        px = a[0] + (b[0] - a[0]) * t
        py = a[1] + (b[1] - a[1]) * t
        if x0 <= px <= x1 and y0 <= py <= y1:
            return True
    return False


def _point_to_box_dist(p, box):
    dx = max(box[0] - p[0], 0.0, p[0] - box[2])
    dy = max(box[1] - p[1], 0.0, p[1] - box[3])
    return math.hypot(dx, dy)


INTERNAL_CLEARANCE_RATIO = 0.03


def label_ink_box(element, font_path=None, scale=4):
    """Tight glyph-ink bounding box of a label in scene units (measured at a fine raster scale)."""
    from figure_drawing import layout_label
    from PIL import Image, ImageDraw
    draw = ImageDraw.Draw(Image.new('L', (1, 1)))
    laid = layout_label(element, font_path, scale)
    boxes = [draw.textbbox((run['dx'], laid['y'] * scale + run['dy']), run['text'], font=run['font'], anchor='ls')
             for run in laid['runs'] if run['text'].strip()]
    if not boxes:
        x, y = point_of(element['at'])
        return [x, y, x, y]
    return [min(b[0] for b in boxes) / scale, min(b[1] for b in boxes) / scale,
            max(b[2] for b in boxes) / scale, max(b[3] for b in boxes) / scale]


def point_of(value):
    return float(value[0]), float(value[1])


def _segment_box_distance(a, b, box):
    """Exact Euclidean distance between segment ab and an axis-aligned box (0 when they touch)."""
    x0, y0, x1, y1 = box
    if _segment_intersects_box(a, b, box) or (x0 <= a[0] <= x1 and y0 <= a[1] <= y1):
        return 0.0
    best = min(_point_to_box_dist(a, box), _point_to_box_dist(b, box))
    for corner in ((x0, y0), (x1, y0), (x0, y1), (x1, y1)):
        best = min(best, _point_to_segment_dist(corner, a, b))
    return best


def check_label_element_collisions(elements, font_path=None, *, clearance_ratio=0.25, details=False):
    """Labels must keep >= clearance_ratio × font size of clear space from every drawn stroke.

    Measured from the label's glyph ink to the outer edge of each stroke (half stroke width).
    A component's own fixed text (``symbol`` labels) only has to stay clear of that component's fixed
    outline by INTERNAL_CLEARANCE_RATIO × size; against the moving needle, wires and every other part
    the full clearance applies. Leader lines ending beside their label are exempt. Returns (label_id, element_id) pairs, or dicts with
    the measured gap when ``details``.
    """
    from figure_drawing import samples
    labels = []
    for e in elements:
        if isinstance(e, dict) and e.get('kind') == 'label':
            size = float(e.get('size', 18))
            owner = e['id'].split('/', 1)[0] + '/' if e.get('symbol') and '/' in e['id'] else None
            labels.append((e['id'], label_ink_box(e, font_path), size * clearance_ratio, owner,
                           size * INTERNAL_CLEARANCE_RATIO))
    if not labels:
        return []
    avoid_needle = {e['id']: bool(e.get('avoid_needle')) for e in elements
                    if isinstance(e, dict) and e.get('kind') == 'label'}
    collisions = []
    for el in elements:
        if not isinstance(el, dict) or el.get('kind') == 'label':
            continue
        if '_grid' in str(el.get('id', '')):
            continue  # background grid of a coordinate system is not a wire, curve, outline or terminal
        pts = samples(el)
        if not pts:
            continue
        half = float(el.get('stroke_width', 1.5)) / 2
        is_open_line = el.get('kind') in {'line', 'polyline'} and not el.get('connection')
        filled = el.get('fill') == 'black'
        for lid, box, outer_clearance, owner, inner_clearance in labels:
            if el.get('leader_for') == lid:
                continue
            clearance = outer_clearance
            if owner and el['id'].startswith(owner):
                # A component's fixed text was laid out with its own outline: it only must not touch it.
                # Reading-driven parts (the needle) move, so they keep the full clearance.
                if not (el['id'].endswith('/needle') and avoid_needle.get(lid)):
                    clearance = inner_clearance
            if is_open_line and (_point_to_box_dist(pts[0], box) <= clearance + 6.0
                                 or _point_to_box_dist(pts[-1], box) <= clearance + 6.0):
                continue
            if len(pts) == 1:
                gap = _point_to_box_dist(pts[0], box) - half
            else:
                gap = min(_segment_box_distance(p0, p1, box) for p0, p1 in zip(pts, pts[1:])) - half
            if filled and len(pts) >= 3 and _point_in_polygon(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2), pts):
                gap = 0.0
            if gap < clearance - 1e-6:
                collisions.append({'label': lid, 'element': el['id'], 'gap': round(gap, 2),
                                   'required': round(clearance, 2)} if details else (lid, el['id']))
    return collisions


def _point_in_polygon(p, poly):
    x, y = p
    inside = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / ((y2 - y1) or 1e-12) + x1:
            inside = not inside
    return inside


def _expand_template_instances(scene):
    templates = scene.pop('templates', None)
    if not any(isinstance(e, dict) and e.get('kind') == 'instance' for e in scene['elements']):
        return scene['elements']
    if not isinstance(templates, dict):
        raise ValueError('使用 instance 时必须定义 scene.templates')
    out = []
    for el in scene['elements']:
        if not isinstance(el, dict) or el.get('kind') != 'instance':
            out.append(el)
            continue
        tname = el.get('template')
        if tname not in templates or not isinstance(templates[tname], list):
            raise ValueError(f'找不到模板 {tname!r}')
        dx, dy = pt(el.get('at', [0, 0]), f'instance {el.get("id")} 的 at')
        prefix = el.get('id_prefix') or f'{el.get("id", tname)}_'
        obj_map = el.get('object_map', {})
        param_ov = el.get('param_overrides', {})
        for tpl_item in templates[tname]:
            item = deepcopy(tpl_item)
            raw_id = item['id']
            item['id'] = f'{prefix}{raw_id}'
            if 'object_id' in item:
                item['object_id'] = obj_map.get(item['object_id'], f'{prefix}{item["object_id"]}')
            if raw_id in param_ov and isinstance(param_ov[raw_id], dict):
                item.setdefault('params', {}).update(param_ov[raw_id])
            if 'from' in item and isinstance(item['from'], str) and '.' in item['from']:
                c, t = item['from'].split('.', 1)
                item['from'] = f'{prefix}{c}.{t}'
            if 'to' in item and isinstance(item['to'], str) and '.' in item['to']:
                c, t = item['to'].split('.', 1)
                item['to'] = f'{prefix}{c}.{t}'
            if 'axes' in item and isinstance(item['axes'], str):
                item['axes'] = f'{prefix}{item["axes"]}'
            if 'via' in item and isinstance(item['via'], list):
                item['via'] = [[round(v[0] + dx, 4), round(v[1] + dy, 4)] for v in item['via']]
            shift(item, dx, dy)
            out.append(item)
    return out


def _offset_polyline(points, half_w):
    """Compute left and right parallel offset polylines with mitered corners (clamped)."""
    n = len(points)
    if n < 2:
        return points, points
    seg_normals = []
    for a, b in zip(points, points[1:]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = math.hypot(dx, dy)
        if length < 1e-9:
            seg_normals.append((0.0, 0.0))
        else:
            seg_normals.append((-dy / length, dx / length))
    left_pts, right_pts = [], []
    for i in range(n):
        if i == 0:
            nx, ny = seg_normals[0]
            scale = 1.0
        elif i == n - 1:
            nx, ny = seg_normals[-1]
            scale = 1.0
        else:
            n0, n1 = seg_normals[i - 1], seg_normals[i]
            bx, by = n0[0] + n1[0], n0[1] + n1[1]
            bl = math.hypot(bx, by)
            if bl < 1e-6:
                nx, ny, scale = n1[0], n1[1], 1.0
            else:
                nx, ny = bx / bl, by / bl
                dot = nx * n1[0] + ny * n1[1]
                scale = min(2.0, 1.0 / max(dot, 0.5))
        ox, oy = nx * half_w * scale, ny * half_w * scale
        px, py = points[i]
        left_pts.append([round(px + ox, 4), round(py + oy, 4)])
        right_pts.append([round(px - ox, 4), round(py - oy, 4)])
    return left_pts, right_pts


def expand_glass_tube(element, end_fn):
    tid = element.get('id')
    unknown = set(element) - GLASS_TUBE_KEYS
    if unknown:
        raise ValueError(f'玻璃导管 {tid} 含不支持的字段 {sorted(unknown)}')
    (start, a), (stop, b) = end_fn(element.get('from'), tid), end_fn(element.get('to'), tid)
    route = element.get('route', 'arch')
    if route not in GLASS_TUBE_ROUTES:
        raise ValueError(f'玻璃导管 {tid} 的 route 只能为 {sorted(GLASS_TUBE_ROUTES)}')
    via = [pt(v, f'玻璃导管 {tid} 的 via') for v in element.get('via', [])]
    if route == 'arch':
        # Default bridge rising above the higher endpoint to connect gas bottles/tubes cleanly.
        top_y = min(start[1], stop[1]) - 18
        centerline = [start, [start[0], top_y], [stop[0], top_y], stop] if not via else [start, *via, stop]
    else:
        centerline = wire_points(start, stop, 'direct' if route == 'manual' else route, via)
    connection = element.get('connection')
    if connection is None:
        if a is None or b is None:
            raise ValueError(f'玻璃导管 {tid} 有一端不是带 object_id 的组件端子，必须写 connection')
        if a == b:
            raise ValueError(f'玻璃导管 {tid} 两端属于同一对象 {a}，请检查端点')
        connection = [a, b]
    tw = num(element.get('tube_width', 3.2), f'玻璃导管 {tid} 的 tube_width')
    if not 1.5 <= tw <= 8:
        raise ValueError('glass_tube.tube_width 应在 1.5–8 之间')
    sw = num(element.get('stroke_width', 1.1), f'玻璃导管 {tid} 的 stroke_width')
    wa, wb = _offset_polyline(centerline, tw / 2.0)
    out = [
        {'id': f'{tid}/wall_a', 'kind': 'line' if len(wa) == 2 else 'polyline', 'points': wa,
         'connection': connection, 'stroke_width': sw},
        {'id': f'{tid}/wall_b', 'kind': 'line' if len(wb) == 2 else 'polyline', 'points': wb,
         'stroke_width': sw},
    ]
    if element.get('rubber_joint'):
        # Draw a short rubber-tubing sleeve on the longest horizontal segment (if any).
        horiz = [(p, q) for p, q in zip(centerline, centerline[1:]) if abs(p[1] - q[1]) < 1e-6 and abs(p[0] - q[0]) >= 14]
        if horiz:
            p0, p1 = max(horiz, key=lambda seg: abs(seg[1][0] - seg[0][0]))
            mx, my = (p0[0] + p1[0]) / 2.0, p0[1]
            jh = tw / 2.0 + 1.2
            jw = min(14.0, abs(p1[0] - p0[0]) * 0.45)
            out.append({'id': f'{tid}/joint', 'kind': 'polygon',
                        'points': [[round(mx - jw / 2, 4), round(my - jh, 4)],
                                   [round(mx + jw / 2, 4), round(my - jh, 4)],
                                   [round(mx + jw / 2, 4), round(my + jh, 4)],
                                   [round(mx - jw / 2, 4), round(my + jh, 4)]],
                        'fill': 'white', 'stroke_width': 1.1})
            out.append({'id': f'{tid}/joint_mid', 'kind': 'line',
                        'points': [[round(mx - jw / 2, 4), round(my, 4)], [round(mx + jw / 2, 4), round(my, 4)]],
                        'stroke_width': 0.8, 'dash': [2, 2]})
    return out


from figure_accel import stage


@stage("expand")
def expand_scene(scene, *, understanding=None, font_path=None):
    """Return a new scene containing only figure_drawing primitives; the input is not modified."""
    if not isinstance(scene, dict) or not isinstance(scene.get('elements'), list):
        return scene
    has_v11_checks = isinstance(understanding, dict) and bool(
        set(understanding) & {'terminal_connections', 'data_space', 'state_checks'}
    )
    has_templates = 'templates' in scene or any(
        isinstance(e, dict) and e.get('kind') == 'instance' for e in scene['elements']
    )
    if (not any(isinstance(e, dict) and e.get('kind') in EXTENDED for e in scene['elements'])
            and 'fit' not in scene and not has_v11_checks and not has_templates):
        return scene  # 0.6.0 scenes pass through untouched
    scene = deepcopy(scene)
    scene['elements'] = _expand_template_instances(scene)
    kinds = params = None
    if isinstance(understanding, dict) and isinstance(understanding.get('objects'), list):
        kinds = {o.get('id'): o.get('kind') for o in understanding['objects'] if isinstance(o, dict)}
        params = {o.get('id'): o.get('params') for o in understanding['objects'] if isinstance(o, dict)}
    for element in scene['elements']:
        eid = element.get('id') if isinstance(element, dict) else None
        if isinstance(eid, str) and '/' in eid:
            raise ValueError(f'元素 id 不能包含 "/"（保留给组件展开）：{eid}')
    terminals, owners, junctions, circuit_ids, physical_ids = {}, {}, {}, set(), set()
    component_types = {}
    data_spaces, readings = {}, {}
    gap_boxes, keepout_circles, keepout_polygons = [], [], []
    elements = []
    for element in scene['elements']:
        if not isinstance(element, dict):
            elements.append(element)
            continue
        if element.get('kind') == 'component':
            parts, points, meta = _expand_component_with_meta(element, kinds, params)
            component_types[element['id']] = element.get('type')
            elements.extend(parts)
            terminals[element['id']] = points
            owners[element['id']] = element['object_id']
            if 'data_space' in meta:
                data_spaces[element['id']] = meta['data_space']
            if 'reading' in meta:
                readings[element['id']] = meta['reading']
            if 'gap_box' in meta:
                gap_boxes.append(meta['gap_box'])
            if 'keepout_circles' in meta:
                keepout_circles.extend(meta['keepout_circles'])
            if 'keepout_polygons' in meta:
                keepout_polygons.extend(meta['keepout_polygons'])
            if element.get('type') in CIRCUIT_TYPES:
                circuit_ids.add(element['id'])
            if element.get('type') in PHYSICAL_ELECTRICAL_TYPES:
                physical_ids.add(element['id'])
        elif element.get('kind') == 'junction':
            unknown = set(element) - JUNCTION_KEYS
            if unknown:
                raise ValueError(f'节点 {element.get("id")} 含不支持的字段 {sorted(unknown)}')
            at = pt(element.get('at'), f'节点 {element.get("id")} 的 at')
            dot = {'id': element['id'], 'kind': 'circle', 'center': at,
                   'radius': num(element.get('radius', 2 * CIRCUIT_STROKE), '节点半径'), 'fill': 'black', 'stroke_width': 1}
            if element.get('object_id'):
                dot['object_id'] = element['object_id']
            junctions[element['id']] = (at, element.get('object_id'))
            circuit_ids.add(element['id'])
            elements.append(dot)
        else:
            elements.append(element)

    def end(value, wid):
        if isinstance(value, list):
            return pt(value, f'导线 {wid} 的端点'), None
        if not isinstance(value, str) or not value:
            raise ValueError(f'导线 {wid} 的端点应为 "组件.端子"、节点 id 或 [x, y]')
        if value in junctions:
            return junctions[value]
        cid, _, name = value.partition('.')
        if cid not in terminals:
            raise ValueError(f'导线 {wid} 引用了不存在的组件或节点：{cid}')
        if name not in terminals[cid]:
            raise ValueError(f'导线 {wid} 引用了组件 {cid} 不存在的端子 {name!r}；可用：{sorted(terminals[cid])}')
        return terminals[cid][name], owners[cid]

    result = []
    for element in elements:
        if not isinstance(element, dict):
            result.append(element)
            continue
        if element.get('kind') == 'data_curve':
            eid = element.get('id')
            unknown = set(element) - DATA_CURVE_KEYS
            if unknown:
                raise ValueError(f'数据曲线 {eid} 含不支持的字段 {sorted(unknown)}')
            axes_id = element.get('axes')
            if axes_id not in data_spaces:
                raise ValueError(f'数据曲线 {eid} 引用的坐标系 {axes_id!r} 未定义 x_range/y_range')
            raw_pts = element.get('points')
            if not isinstance(raw_pts, list) or len(raw_pts) < 2:
                raise ValueError(f'数据曲线 {eid} 至少需要 2 个数据点')
            mapped = [map_data_point(data_spaces[axes_id], p) for p in raw_pts]
            out = {'id': eid, 'kind': 'line' if len(mapped) == 2 else 'polyline',
                   'points': mapped, 'stroke_width': element.get('stroke_width', 1.6)}
            if element.get('object_id'):
                out['object_id'] = element['object_id']
            for key in ('dash', 'arrow'):
                if key in element:
                    out[key] = element[key]
            result.append(out)
            if element.get('markers') == 'dot':
                for idx, mp in enumerate(mapped):
                    dot = {'id': f'{eid}/pt{idx}', 'kind': 'circle', 'center': mp, 'radius': 2.2,
                           'fill': 'black', 'stroke_width': 0.8}
                    if element.get('object_id'):
                        dot['object_id'] = element['object_id']
                    result.append(dot)
            continue
        if element.get('kind') == 'glass_tube':
            result.extend(expand_glass_tube(element, end))
            continue
        if element.get('kind') != 'wire':
            result.append(element)
            continue
        wid = element.get('id')
        unknown = set(element) - WIRE_KEYS
        if unknown:
            raise ValueError(f'导线 {wid} 含不支持的字段 {sorted(unknown)}')
        (start, a), (stop, b) = end(element.get('from'), wid), end(element.get('to'), wid)
        route = element.get('route', 'hv')
        if route not in ROUTES:
            raise ValueError(f'导线 {wid} 的 route 只能为 {sorted(ROUTES)}')
        str_ends = [element[k].partition('.')[0] for k in ('from', 'to') if isinstance(element.get(k), str)]
        if route == 'curve' and str_ends and all(e in circuit_ids and e not in physical_ids for e in str_ends):
            raise ValueError(f'符号电路导线 {wid} 必须走横平竖直折线，不能使用 curve 曲线')
        via = element.get('via', [])
        if not isinstance(via, list):
            raise ValueError(f'导线 {wid} 的 via 必须是点列表')
        points = wire_points(start, stop, 'direct' if route == 'manual' else route,
                             [pt(v, f'导线 {wid} 的 via') for v in via])
        connection = element.get('connection')
        if connection is None:
            if a is None or b is None:
                raise ValueError(f'导线 {wid} 有一端不是带 object_id 的组件端子或节点，必须写 connection')
            if a == b:
                raise ValueError(f'导线 {wid} 两端属于同一对象 {a}，请写明 connection 或检查端点')
            connection = [a, b]
        # Circuit wires share the symbol stroke (19.1); apparatus connections keep the general 1.5.
        default_width = CIRCUIT_STROKE if str_ends and all(e in circuit_ids for e in str_ends) else 1.5
        out_kind = 'curve' if route == 'curve' else ('line' if len(points) == 2 else 'polyline')
        out = {'id': wid, 'kind': out_kind, 'points': points,
               'connection': connection, 'stroke_width': element.get('stroke_width', default_width)}
        for key in ('dash', 'arrow'):
            if key in element:
                out[key] = element[key]
        result.append(out)
    scene['elements'] = result
    dx, dy = 0.0, 0.0
    if 'fit' in scene:
        _, dx, dy = _fit_canvas_with_shift(scene, font_path)
    validate_apparatus_interference(scene['elements'], component_types)
    # Build shifted anchor/data-space/reading tables for geometric validation
    if isinstance(understanding, dict):
        if 'terminal_connections' in understanding:
            anchors = {}
            for cid, tmap in terminals.items():
                for tname, pos in tmap.items():
                    anchors[f'{cid}.{tname}'] = [round(pos[0] + dx, 4), round(pos[1] + dy, 4)]
            for jid, (pos, _) in junctions.items():
                anchors[jid] = [round(pos[0] + dx, 4), round(pos[1] + dy, 4)]
            shifted_keepouts = {
                'gap_boxes': [[round(b[0] + dx, 4), round(b[1] + dy, 4),
                               round(b[2] + dx, 4), round(b[3] + dy, 4)] for b in gap_boxes],
                'circles': [[round(c[0] + dx, 4), round(c[1] + dy, 4), c[2]] for c in keepout_circles],
                'junctions': [[round(pos[0] + dx, 4), round(pos[1] + dy, 4)] for pos, _ in junctions.values()],
                'polygons': [{'component': kp['component'],
                              'points': [[round(x + dx, 4), round(y + dy, 4)] for x, y in kp['points']]}
                             for kp in keepout_polygons],
            }
            validate_terminal_connections(scene['elements'], anchors, understanding, keepouts=shifted_keepouts)
        if 'data_space' in understanding:
            shifted_ds = {
                cid: {**ds, 'origin': [round(ds['origin'][0] + dx, 4), round(ds['origin'][1] + dy, 4)]}
                for cid, ds in data_spaces.items()
            }
            shifted_rd = {}
            for cid, rd in readings.items():
                rd_copy = deepcopy(rd)
                if 'p_low' in rd_copy and 'p_high' in rd_copy:
                    rd_copy['p_low'] = [round(rd_copy['p_low'][0] + dx, 4), round(rd_copy['p_low'][1] + dy, 4)]
                    rd_copy['p_high'] = [round(rd_copy['p_high'][0] + dx, 4), round(rd_copy['p_high'][1] + dy, 4)]
                shifted_rd[cid] = rd_copy
            validate_data_space(scene['elements'], shifted_ds, shifted_rd, understanding)
        if 'state_checks' in understanding:
            validate_state_checks(scene['elements'], understanding, font_path)
    return scene


def label_box(element, font_path):
    from figure_drawing import layout_label
    from PIL import Image, ImageDraw
    draw = ImageDraw.Draw(Image.new('L', (1, 1)))
    laid = layout_label(element, font_path)
    boxes = [draw.textbbox((run['dx'], laid['y'] + run['dy']), run['text'], font=run['font'], anchor='ls')
             for run in laid['runs']]
    return [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]


def element_box(element, font_path):
    from figure_drawing import arrow_triangle, samples
    if element['kind'] == 'label':
        return label_box(element, font_path)
    base_pts = samples(element)
    points = list(base_pts)
    arrow = element.get('arrow', 'none')
    if arrow in {'start', 'both'}:
        points += arrow_triangle(base_pts, element.get('stroke_width', 1.5), True)
    if arrow in {'end', 'both'}:
        points += arrow_triangle(base_pts, element.get('stroke_width', 1.5))
    half = element.get('stroke_width', 1.5) / 2
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return [min(xs) - half, min(ys) - half, max(xs) + half, max(ys) + half]


def shift(element, dx, dy):
    if 'points' in element:
        element['points'] = [[round(x + dx, 4), round(y + dy, 4)] for x, y in element['points']]
    for key in ('center', 'at'):
        if key in element:
            element[key] = [round(element[key][0] + dx, 4), round(element[key][1] + dy, 4)]


def _fit_canvas_with_shift(scene, font_path=None):
    fit = scene.pop('fit')
    if not isinstance(fit, dict) or set(fit) - {'margin'}:
        raise ValueError('fit 只支持 {"margin": 数值}')
    margin = num(fit.get('margin', 12), 'fit.margin')
    if not 2 <= margin <= 100:
        raise ValueError('fit.margin 应在 2–100 之间')
    limits = []
    for key in ('width', 'height'):
        value = scene.get(key, 'auto')
        limits.append(1200 if value == 'auto' else num(value, f'画布 {key}'))
    boxes = [element_box(e, font_path) for e in scene['elements']]
    left, top = min(b[0] for b in boxes), min(b[1] for b in boxes)
    right, bottom = max(b[2] for b in boxes), max(b[3] for b in boxes)
    width, height = math.ceil(right - left + 2 * margin), math.ceil(bottom - top + 2 * margin)
    if width > min(limits[0], 1200) or height > min(limits[1], 1200):
        raise ValueError(f'内容外框 {width}×{height} 超出画布上限 {min(limits[0], 1200):g}×{min(limits[1], 1200):g}，'
                         '请缩小 size 或拆分布局')
    final_w, final_h = max(width, 50), max(height, 50)
    dx = margin - left + (final_w - width) / 2
    dy = margin - top + (final_h - height) / 2
    for element in scene['elements']:
        shift(element, dx, dy)
    scene['width'], scene['height'] = final_w, final_h
    return scene, dx, dy


def fit_canvas(scene, font_path=None):
    scene, _, _ = _fit_canvas_with_shift(scene, font_path)
    return scene


def next_free(directory, stem, suffix):
    path, index = directory / f'{stem}{suffix}', 2
    while path.exists():
        path, index = directory / f'{stem}-{index}{suffix}', index + 1
    return path


def preview(scene_path, output_dir, *, understanding_path=None, font_path=None, image_format='svg'):
    """Expand, validate and render to a scratch directory; never part of the reviewed pipeline."""
    from figure_drawing import IMAGE_FORMATS, render
    if image_format not in IMAGE_FORMATS:
        raise ValueError(f'image_format 只能为 {IMAGE_FORMATS}')
    scene = json.loads(Path(scene_path).read_text(encoding='utf-8'))
    if isinstance(scene, dict) and 'scene' in scene and 'elements' not in scene:
        scene = scene['scene']
    understanding = (json.loads(Path(understanding_path).read_text(encoding='utf-8'))
                     if understanding_path else scene.get('structure'))
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    expanded = expand_scene(scene, understanding=understanding, font_path=font_path)
    svg = next_free(output_dir, 'preview', '.svg') if image_format in {'svg', 'both'} else None
    png = next_free(output_dir, 'preview', '.png') if image_format in {'png', 'both'} else None
    data = next_free(output_dir, 'expanded', '.json')
    render(expanded, svg_path=svg, png_path=png, understanding=understanding, font_path=font_path)
    with data.open('x', encoding='utf-8') as stream:
        json.dump(expanded, stream, ensure_ascii=False, indent=2)
    out = {'expanded': str(data), 'width': expanded['width'], 'height': expanded['height'], 'image_format': image_format}
    if svg is not None:
        out['svg'] = str(svg)
    if png is not None:
        out['png'] = str(png)
    return out


def preflight(candidates_path, output_dir, *, font_path=None, image_format='auto', print_target='standalone',
              redraw_strategy='semantic'):
    """Run actual item generation in scratch without changing the task's retry budget."""
    from tempfile import TemporaryDirectory
    import shutil
    from pipeline import inline_figure_files
    from figure_workflow import (_generate_one_item, _print_width_mm, figures, resolve_format,
                                 eligible, skipped_photo, render_fingerprint, drawing_plan)
    cand_path = Path(candidates_path).resolve()
    base = cand_path.parent
    data = json.loads(cand_path.read_text(encoding='utf-8'))
    inline_figure_files(data, base)
    # The host can run this before semantic selection; validate a separate structural copy.
    def strip_selection(block):
        block.pop('selection', None)
        for key in ('runs', 'cells'):
            for child in block.get(key, []):
                if isinstance(child, dict):
                    strip_selection(child)
    for block in data.get('blocks', []):
        strip_selection(block)
    from figure_recipes import materialize
    figs = figures(materialize(data, isolate=True))
    fmt = resolve_format(figs, image_format)
    routes = drawing_plan(figs, redraw_strategy, fmt,
                          data['figure_task'].get('host_image', 'unknown'))
    environment = render_fingerprint(font_path, False, image_format=fmt)
    out_dir = Path(output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    results = []
    with TemporaryDirectory(dir=base) as tmp:
        for fig in figs:
            if not (eligible(fig) or skipped_photo(fig)):
                continue
            fid = fig['figure_id']
            for item in fig.get('subfigures') or [fig]:
                sid = item.get('subfigure_id')
                label = f'{fid}:{sid}' if sid else fid
                row = {'id': label, 'figure_type': item['figure_type'], 'ok': True, 'errors': [], 'warnings': []}
                results.append(row)
                row['route'] = routes[label]
                if (routes[fid]['reason'] == 'fallback' or item.get('redrawable') is False
                        or item.get('critical_uncertainty') is True):
                    row['status'] = 'fallback_declared'
                    continue
                record = {'attempts': []}
                try:
                    _generate_one_item(item, record, fid, sid, base, Path(tmp) / str(len(results)),
                                       font_path, fig['source_path'],
                                       image_format=resolve_format([fig]) if image_format == 'auto' and not sid else fmt,
                                       enforce_key_facts=True, print_width_mm=_print_width_mm(fig, sid, print_target),
                                       environment=environment, preflight=True, route=routes[label])
                    if record['state'] == 'skipped_photo':
                        row['status'] = 'fallback_declared'
                        continue
                    if record['state'] != 'awaiting_validation':
                        raise ValueError(record['reason'])
                    entry = record['attempts'][-1]
                    for key, field in [('png_path', 'preview'), ('svg_path', 'svg')]:
                        if entry.get(key):
                            source = base / entry[key]
                            target = out_dir / (label.replace(':', '__') + source.suffix)
                            if target.exists():
                                import uuid
                                target = target.with_stem(target.stem + '-' + uuid.uuid4().hex[:8])
                            shutil.copyfile(source, target)
                            row[field] = str(target)
                    if entry.get('font_fallback'):
                        row['warnings'].append('font_fallback: 标注未使用衬线字体')
                    row['status'] = 'generative_ready' if entry['drawing_method'] == 'generative' else 'ready'
                except (ValueError, KeyError, TypeError, OSError) as exc:
                    row.update(ok=False, status='fix_required', errors=[str(exc)])
    return {'ok': all(row['ok'] for row in results), 'image_format': fmt,
            'count': len(results), 'results': results}


def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('preview', help='Render a scene to a scratch folder for a quick look')
    p.add_argument('scene', help='Scene JSON, or a {"scene": ...} drawing')
    p.add_argument('--understanding', help='Source understanding; defaults to scene.structure')
    p.add_argument('--output-dir', required=True)
    p.add_argument('--font')
    p.add_argument('--image-format', choices=('svg', 'png', 'both'), default='svg')
    p = sub.add_parser('preflight', help='Batch-validate all figures in candidates.json without consuming retries')
    p.add_argument('candidates', help='candidates.json containing figure_task')
    p.add_argument('--output-dir', required=True)
    p.add_argument('--font')
    p.add_argument('--image-format', choices=('auto', 'svg', 'png', 'both'), default='auto')
    p.add_argument('--redraw-strategy', choices=('faithful', 'semantic'), default='semantic')
    p.add_argument('--print-target', choices=('standalone', 'word'), default='standalone')
    p = sub.add_parser('clean-image', help='Remove paper gray background / bleed-through or normalize generated line art')
    p.add_argument('source')
    p.add_argument('output')
    p.add_argument('--mode', choices=('fallback', 'generated'), default='fallback')
    p.add_argument('--overwrite', action='store_true')
    sub.add_parser('list', help='List component types and their params')
    args = parser.parse_args()
    try:
        if args.command == 'list':
            result = {name: {'params': sorted(params), 'orientations': sorted(turns)}
                      for name, (_, params, turns) in COMPONENTS.items()}
        elif args.command == 'preflight':
            result = preflight(args.candidates, args.output_dir, font_path=args.font, image_format=args.image_format, print_target=args.print_target,
                               redraw_strategy=args.redraw_strategy)
        elif args.command == 'clean-image':
            from figure_drawing import check_black_white, clean_scan_image
            result = clean_scan_image(args.source, args.output, mode=args.mode, overwrite=args.overwrite)
            if args.mode == 'generated':
                check_black_white(args.output)
        else:
            result = preview(args.scene, args.output_dir, understanding_path=args.understanding,
                             font_path=args.font, image_format=args.image_format)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False))
        sys.exit(1)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
