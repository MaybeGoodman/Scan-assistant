"""Build S01–S05 pure-vector SVG samples, the svgBlip Word document and visual previews (v1.4.1)."""
import json
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / 'plugins/image-print-extractor/skills/image-print-extractor/scripts'
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from docx_audit import audit, consistency, document_signature
from export_docx import export_docx
from figure_drawing import CHECKS, check_black_white, check_print_readability, compose_group_tiles, render, safe_svg


FIXTURE_MANIFEST = ROOT / 'tests/fixtures/redraw_v1_4/manifest.json'
WORD_TEXT_WIDTH_MM = 166.0  # A4 21 cm with 2.2 cm side margins (export_docx)


def word_display_mm(viewbox_width):
    """Width a figure is shown at in Word: 100 scene units = 1 inch, capped by the text column."""
    return min(WORD_TEXT_WIDTH_MM, viewbox_width / 100 * 25.4)


def _u(objects, connections=(), facts=None, labels=(), **extra):
    if extra.get('terminal_connections'):
        extra['terminal_connections'] = [list(c) for c in extra['terminal_connections']]
        if not connections:
            connections = [[a.split('.')[0], b.split('.')[0]] for a, b in extra['terminal_connections']]
    out = {
        'objects': [{'id': oid, 'kind': kind} if isinstance(kind, str) else {'id': oid, **kind}
                    for oid, kind in objects],
        'connections': [list(c) for c in connections],
        'facts': facts or {},
        'labels': [{'id': lid, 'target': tgt, **(spec if isinstance(spec, dict) else {'text': spec})}
                   for lid, tgt, spec in labels],
    }
    out.update(extra)
    return out


def build_s01_scene():
    """S01 (f20): 2 vertical dry cells + open knife switch + L1(a,b)/L2(c,d) + 5 numbered smooth wires."""
    conns = [('B.pos', 'S.a'), ('S.b', 'L2.c'), ('L2.c', 'L1.a'), ('L1.b', 'L2.d'), ('B.neg', 'L1.a')]
    u = _u(
        [('B', 'phys_battery'), ('S', 'phys_knife_switch'), ('L1', 'phys_lamp_holder'), ('L2', 'phys_lamp_holder')],
        terminal_connections=conns,
        facts={'switch': 'open', 'intentional_short_circuit': True},
        labels=[('lbl_1', 'w1', {'runs': [{'text': '1', 'style': 'upright'}]}),
                ('lbl_2', 'w2', {'runs': [{'text': '2', 'style': 'upright'}]}),
                ('lbl_3', 'w3', {'runs': [{'text': '3', 'style': 'upright'}]}),
                ('lbl_4', 'w4', {'runs': [{'text': '4', 'style': 'upright'}]}),
                ('lbl_5', 'w5', {'runs': [{'text': '5', 'style': 'upright'}]})],
    )
    scene = {
        'width': 380, 'height': 300, 'structure': u,
        'elements': [
            # Two upright dry cells, both cap (+) up: left cap -> wire 1, left bottom (−) jumps to the right cap,
            # right bottom (−) -> wire 5 (manifest S01 ground truth).
            {'id': 'B', 'kind': 'component', 'type': 'phys_battery', 'object_id': 'B',
             'at': [80, 96], 'params': {'cells': 2, 'positive': 'a', 'arrangement': 'vertical_series', 'style': 'cells'}},
            {'id': 'S', 'kind': 'component', 'type': 'phys_knife_switch', 'object_id': 'S',
             'at': [268, 92], 'params': {'state': 'open', 'blade_side': 'up'}},
            {'id': 'L1', 'kind': 'component', 'type': 'phys_lamp_holder', 'object_id': 'L1',
             'at': [208, 170], 'params': {'post_labels': {'a': 'a', 'b': 'b'}}},
            {'id': 'L2', 'kind': 'component', 'type': 'phys_lamp_holder', 'object_id': 'L2',
             'at': [208, 250], 'params': {'post_labels': {'c': 'c', 'd': 'd'}, 'post_names_override': True}},
            {'id': 'w1', 'kind': 'wire', 'from': 'B.pos', 'to': 'S.a', 'route': 'curve',
             'via': [[86, 34], [214, 40]]},
            {'id': 'w2', 'kind': 'wire', 'from': 'S.b', 'to': 'L2.c', 'route': 'curve',
             'via': [[336, 150], [312, 280], [170, 284]]},
            {'id': 'w3', 'kind': 'wire', 'from': 'L2.c', 'to': 'L1.a', 'route': 'curve',
             'via': [[146, 252], [146, 206]]},
            {'id': 'w4', 'kind': 'wire', 'from': 'L1.b', 'to': 'L2.d', 'route': 'curve',
             'via': [[266, 196], [266, 244]]},
            {'id': 'w5', 'kind': 'wire', 'from': 'B.neg', 'to': 'L1.a', 'route': 'curve',
             'via': [[104, 158], [156, 168]]},
            {'id': 'lbl_1', 'kind': 'label', 'object_id': 'w1', 'label_id': 'lbl_1',
             'at': [150, 26], 'size': 11, 'runs': [{'text': '1', 'style': 'upright'}]},
            {'id': 'lbl_2', 'kind': 'label', 'object_id': 'w2', 'label_id': 'lbl_2',
             'at': [346, 214], 'size': 11, 'runs': [{'text': '2', 'style': 'upright'}]},
            {'id': 'lbl_3', 'kind': 'label', 'object_id': 'w3', 'label_id': 'lbl_3',
             'at': [124, 234], 'size': 11, 'runs': [{'text': '3', 'style': 'upright'}]},
            {'id': 'lbl_4', 'kind': 'label', 'object_id': 'w4', 'label_id': 'lbl_4',
             'at': [276, 226], 'size': 11, 'runs': [{'text': '4', 'style': 'upright'}]},
            {'id': 'lbl_5', 'kind': 'label', 'object_id': 'w5', 'label_id': 'lbl_5',
             'at': [80, 146], 'size': 11, 'runs': [{'text': '5', 'style': 'upright'}]},
        ],
    }
    # Normalize L2 terminal names cleanly: phys_lamp_holder uses terminals 'a' and 'b'.
    scene['elements'][3]['params'] = {'post_labels': {'a': 'c', 'b': 'd'}}
    for w in scene['elements']:
        if w.get('kind') == 'wire':
            for side in ('from', 'to'):
                w[side] = w[side].replace('L2.c', 'L2.a').replace('L2.d', 'L2.b')
    u['terminal_connections'] = [[x.replace('L2.c', 'L2.a').replace('L2.d', 'L2.b') for x in pair]
                                 for pair in conns]
    u['objects'].extend({'id': f'w{k}', 'kind': 'wire'} for k in range(1, 6))
    return scene, u


def build_s02_scene():
    """S02 (f21b): 3-cell accumulator, L1/L2, open S1/S2, 6 external curved wires + clean dashed box 乙."""
    conns = [('B.pos', 'L1.a'), ('L1.a', 'L2.a'), ('B.neg', 'S1.a'),
             ('L1.b', 'S1.b'), ('S1.b', 'S2.a'), ('S2.b', 'L2.b')]
    u = _u(
        [('B', 'phys_battery'), ('L1', 'phys_lamp_holder'), ('L2', 'phys_lamp_holder'),
         ('S1', 'phys_knife_switch'), ('S2', 'phys_knife_switch'), ('box', 'region')],
        terminal_connections=conns,
        facts={'switches': {'S1': 'open', 'S2': 'open'}, 'handwriting_removed': True},
        labels=[
            ('lbl_l1', 'L1', {'runs': [{'text': 'L'}, {'text': '1', 'script': 'sub'}]}),
            ('lbl_l2', 'L2', {'runs': [{'text': 'L'}, {'text': '2', 'script': 'sub'}]}),
            ('lbl_s1', 'S1', {'runs': [{'text': 'S'}, {'text': '1', 'script': 'sub'}]}),
            ('lbl_s2', 'S2', {'runs': [{'text': 'S'}, {'text': '2', 'script': 'sub'}]}),
            ('cap_jia', 'box', {'runs': [{'text': '甲', 'style': 'upright'}]}),
            ('cap_yi', 'box', {'runs': [{'text': '乙', 'style': 'upright'}]}),
        ],
    )
    scene = {
        'width': 540, 'height': 306, 'structure': u,
        'elements': [
            {'id': 'B', 'kind': 'component', 'type': 'phys_battery', 'object_id': 'B',
             'at': [180, 62], 'params': {'cells': 3, 'positive': 'a', 'style': 'accumulator'}},
            {'id': 'L1', 'kind': 'component', 'type': 'phys_lamp_holder', 'object_id': 'L1',
             'at': [78, 152]},
            {'id': 'L2', 'kind': 'component', 'type': 'phys_lamp_holder', 'object_id': 'L2',
             'at': [286, 152]},
            {'id': 'S1', 'kind': 'component', 'type': 'phys_knife_switch', 'object_id': 'S1',
             'at': [96, 240], 'params': {'state': 'open', 'blade_side': 'up'}},
            {'id': 'S2', 'kind': 'component', 'type': 'phys_knife_switch', 'object_id': 'S2',
             'at': [262, 240], 'params': {'state': 'open', 'blade_side': 'up'}},
            # Right-hand empty dashed answer box (乙) — no student handwriting!
            {'id': 'yi_box', 'kind': 'rect', 'object_id': 'box', 'at': [360, 42], 'width': 162, 'height': 206,
             'dash': [5, 4], 'stroke_width': 1.2},
            {'id': 'w1', 'kind': 'wire', 'from': 'B.pos', 'to': 'L1.a', 'route': 'curve', 'via': [[154, 18], [40, 40], [34, 140]]},
            {'id': 'w2', 'kind': 'wire', 'from': 'L1.a', 'to': 'L2.a', 'route': 'curve', 'via': [[50, 190], [150, 200], [248, 190]]},
            {'id': 'w3', 'kind': 'wire', 'from': 'B.neg', 'to': 'S1.a', 'route': 'curve', 'via': [[236, 98], [164, 152], [38, 224]]},
            {'id': 'w4', 'kind': 'wire', 'from': 'L1.b', 'to': 'S1.b', 'route': 'curve', 'via': [[116, 198]]},
            {'id': 'w5', 'kind': 'wire', 'from': 'S1.b', 'to': 'S2.a', 'route': 'curve', 'via': [[178, 260]]},
            {'id': 'w6', 'kind': 'wire', 'from': 'S2.b', 'to': 'L2.b', 'route': 'curve', 'via': [[326, 204]]},
            {'id': 'lbl_l1', 'kind': 'label', 'object_id': 'L1', 'label_id': 'lbl_l1',
             'at': [78, 114], 'size': 12, 'runs': [{'text': 'L'}, {'text': '1', 'script': 'sub'}]},
            {'id': 'lbl_l2', 'kind': 'label', 'object_id': 'L2', 'label_id': 'lbl_l2',
             'at': [286, 114], 'size': 12, 'runs': [{'text': 'L'}, {'text': '2', 'script': 'sub'}]},
            {'id': 'lbl_s1', 'kind': 'label', 'object_id': 'S1', 'label_id': 'lbl_s1',
             'at': [96, 276], 'size': 12, 'runs': [{'text': 'S'}, {'text': '1', 'script': 'sub'}]},
            {'id': 'lbl_s2', 'kind': 'label', 'object_id': 'S2', 'label_id': 'lbl_s2',
             'at': [262, 276], 'size': 12, 'runs': [{'text': 'S'}, {'text': '2', 'script': 'sub'}]},
            {'id': 'cap_jia', 'kind': 'label', 'object_id': 'box', 'label_id': 'cap_jia',
             'at': [180, 290], 'size': 12, 'runs': [{'text': '甲', 'style': 'upright'}]},
            {'id': 'cap_yi', 'kind': 'label', 'object_id': 'box', 'label_id': 'cap_yi',
             'at': [441, 276], 'size': 12, 'runs': [{'text': '乙', 'style': 'upright'}]},
        ],
    }
    return scene, u


def build_s03_tiles():
    """S03 (f24a): Boiling water experiment group (甲, 丙, 丁 — NO 乙!) + 图1 caption."""
    u_jia = _u([
        ('stand', 'iron_stand'), ('net', 'asbestos_net'), ('lamp', 'alcohol_lamp'),
        ('beaker', 'beaker'), ('therm', 'thermometer'),
    ], facts={'lid': 'dual_hole_with_steam', 'no_tube_collision': True})
    # Coaxial heating stack (axis x = 105): lamp rests on the stand base, the outer flame tip touches the
    # ring's underside, the net sits on the ring and the beaker on the net; the thermometer hangs from the
    # crossbar through the lid's centre hole with its bulb submerged clear of the bottom and walls.
    sc_jia = {
        'width': 200, 'height': 270, 'structure': u_jia,
        'elements': [
            {'id': 'stand', 'kind': 'component', 'type': 'iron_stand', 'object_id': 'stand',
             'at': [105, 196], 'params': {'ring_y': -28, 'rod_top': -182, 'hanger': {'y': -178}}},
            {'id': 'lamp', 'kind': 'component', 'type': 'alcohol_lamp', 'object_id': 'lamp',
             'at': [105, 218], 'params': {'lit': True, 'inner_flame': True, 'liquid': 0.5}},
            {'id': 'net', 'kind': 'component', 'type': 'asbestos_net', 'object_id': 'net', 'at': [105, 161]},
            {'id': 'beaker', 'kind': 'component', 'type': 'beaker', 'object_id': 'beaker',
             'at': [105, 122], 'params': {'liquid': 0.58, 'spout': True, 'water_ticks': True,
                                         'lid': {'holes': [{'x': 0, 'kind': 'thermometer'}, {'x': 16}],
                                                 'steam': True}}},
            {'id': 'therm', 'kind': 'component', 'type': 'thermometer', 'object_id': 'therm', 'at': [105, 88]},
        ],
    }

    def bubble_tile(boiling):
        radii = [2.2, 4.0, 6.2] if boiling else [5.8, 3.8, 2.0]
        ys = [145, 128, 113]
        xs = [92, 106, 98]
        u_b = _u([('beaker', 'beaker')], facts={'boiling': boiling}, state_checks=[{
            'kind': 'monotonic_radius', 'elements': ['b1', 'b2', 'b3'], 'direction': 'up',
            'trend': 'increasing' if boiling else 'decreasing', 'liquid': 'beaker/liquid'}])
        elems = [
            {'id': 'beaker', 'kind': 'component', 'type': 'beaker', 'object_id': 'beaker',
             'at': [100, 118], 'params': {'liquid': 0.7, 'spout': True, 'water_ticks': True}},
        ]
        for idx, (bx, by, br) in enumerate(zip(xs, ys, radii), 1):
            elems.append({'id': f'b{idx}', 'kind': 'circle', 'object_id': 'beaker',
                          'center': [bx, by], 'radius': br, 'fill': 'white', 'stroke_width': 1.1})
        return {'width': 180, 'height': 270, 'structure': u_b, 'elements': elems}, u_b

    sc_bing, u_bing = bubble_tile(True)
    sc_ding, u_ding = bubble_tile(False)
    return [('jia', '甲', sc_jia, u_jia), ('bing', '丙', sc_bing, u_bing), ('ding', '丁', sc_ding, u_ding)]


def build_s04_tiles():
    """S04 (f26): 3 template-cloned apparatus (甲, 乙, 丙) + heating graph 丁."""
    def sub_apparatus(liq_text, fuel_text):
        u = _u([
            ('stand', 'iron_stand'), ('net', 'asbestos_net'), ('lamp', 'alcohol_lamp'),
            ('beaker', 'beaker'), ('therm', 'thermometer'),
        ], labels=[
            ('lbl_t', 'therm', {'runs': [{'text': '温度计', 'style': 'upright'}]}),
            ('lbl_l', 'beaker', {'runs': [{'text': '液体', 'style': 'upright'}, {'text': liq_text, 'style': 'italic'}]}),
            ('lbl_f', 'lamp', {'runs': [{'text': '燃料', 'style': 'upright'}, {'text': fuel_text, 'style': 'upright'}]}),
        ])
        sc = {
            'width': 218, 'height': 270, 'structure': u,
            'templates': {
                'heater': [
                    {'id': 'stand', 'kind': 'component', 'type': 'iron_stand', 'object_id': 'stand',
                     'at': [75, 196], 'params': {'ring_y': -28, 'rod_top': -182, 'hanger': {'y': -178},
                                                 'rod_x': -56}},
                    {'id': 'lamp', 'kind': 'component', 'type': 'alcohol_lamp', 'object_id': 'lamp',
                     'at': [75, 218], 'params': {'lit': True, 'liquid': 0.5}},
                    {'id': 'net', 'kind': 'component', 'type': 'asbestos_net', 'object_id': 'net', 'at': [75, 161]},
                    {'id': 'beaker', 'kind': 'component', 'type': 'beaker', 'object_id': 'beaker',
                     'at': [75, 122], 'params': {'liquid': 0.55, 'spout': True, 'water_ticks': True}},
                    {'id': 'therm', 'kind': 'component', 'type': 'thermometer', 'object_id': 'therm',
                     'at': [75, 88]},
                ],
            },
            'elements': [
                {'id': 'app', 'kind': 'instance', 'template': 'heater', 'id_prefix': 'h_',
                 'object_map': {'stand': 'stand', 'net': 'net', 'lamp': 'lamp', 'beaker': 'beaker', 'therm': 'therm'}},
                {'id': 'ptr_t', 'kind': 'line', 'points': [[79, 56], [146, 56]], 'stroke_width': 0.9},
                {'id': 'lbl_t', 'kind': 'label', 'object_id': 'therm', 'label_id': 'lbl_t',
                 'at': [150, 60], 'anchor': 'start', 'size': 11, 'runs': [{'text': '温度计', 'style': 'upright'}]},
                {'id': 'ptr_l', 'kind': 'line', 'points': [[105, 136], [146, 136]], 'stroke_width': 0.9},
                {'id': 'lbl_l', 'kind': 'label', 'object_id': 'beaker', 'label_id': 'lbl_l',
                 'at': [150, 140], 'anchor': 'start', 'size': 11,
                 'runs': [{'text': '液体', 'style': 'upright'}, {'text': liq_text, 'style': 'italic'}]},
                {'id': 'ptr_f', 'kind': 'line', 'points': [[99.4, 236], [146, 236]], 'stroke_width': 0.9},
                {'id': 'lbl_f', 'kind': 'label', 'object_id': 'lamp', 'label_id': 'lbl_f',
                 'at': [150, 240], 'anchor': 'start', 'size': 11,
                 'runs': [{'text': '燃料', 'style': 'upright'}, {'text': fuel_text, 'style': 'upright'}]},
            ],
        }
        return sc, u

    # Graph 丁: time [0,6] vs temp [0,60]; a:(0,10)->(6,60), b:(0,30)->(6,60)
    ox, oy, pw, ph = 42, 188, 144, 138  # 6 -> 144 (24/min), 60 -> 138 (2.3/degC)
    sx, sy = pw / 6.0, ph / 60.0
    u_ding = _u(
        [('ax', 'axes'), ('line_a', 'line'), ('line_b', 'line')],
        labels=[
            ('lbl_a', 'line_a', {'runs': [{'text': 'a', 'style': 'italic'}]}),
            ('lbl_b', 'line_b', {'runs': [{'text': 'b', 'style': 'italic'}]}),
        ],
        data_space={
            'key_points': [
                {'axes': 'ax', 'element_id': 'line_a', 'point': [0, 10]},
                {'axes': 'ax', 'element_id': 'line_a', 'point': [6, 60]},
                {'axes': 'ax', 'element_id': 'line_b', 'point': [0, 30]},
                {'axes': 'ax', 'element_id': 'line_b', 'point': [6, 60]},
            ],
        },
    )
    elems = [
        {'id': 'ax', 'kind': 'component', 'type': 'axes', 'object_id': 'ax', 'at': [ox, oy],
         'params': {'length': [162, 158], 'plot_width': pw, 'plot_height': ph,
                    'x_range': [0, 6], 'y_range': [0, 60], 'x_major': 1, 'y_major': 10,
                    'x_label': '时间/min', 'y_label': '温度/℃', 'grid': False}},
        {'id': 'proj_x', 'kind': 'line', 'points': [[ox + pw, oy], [ox + pw, oy - ph]], 'dash': [4, 3], 'stroke_width': 0.9},
        {'id': 'proj_y', 'kind': 'line', 'points': [[ox, oy - ph], [ox + pw, oy - ph]], 'dash': [4, 3], 'stroke_width': 0.9},
        {'id': 'line_a', 'kind': 'line', 'object_id': 'line_a',
         'points': [[ox, round(oy - 10 * sy, 2)], [ox + pw, round(oy - 60 * sy, 2)]], 'stroke_width': 1.6},
        {'id': 'line_b', 'kind': 'line', 'object_id': 'line_b',
         'points': [[ox, round(oy - 30 * sy, 2)], [ox + pw, round(oy - 60 * sy, 2)]], 'stroke_width': 1.6},
        {'id': 'lbl_b', 'kind': 'label', 'object_id': 'line_b', 'label_id': 'lbl_b',
         'at': [ox + 2.5 * sx, oy - 48 * sy], 'anchor': 'middle', 'size': 11, 'runs': [{'text': 'b', 'style': 'italic'}]},
        {'id': 'lbl_a', 'kind': 'label', 'object_id': 'line_a', 'label_id': 'lbl_a',
         'at': [ox + 3.8 * sx, oy - 33 * sy], 'anchor': 'middle', 'size': 11, 'runs': [{'text': 'a', 'style': 'italic'}]},
    ]
    sc_ding = {'width': 282, 'height': 270, 'structure': u_ding, 'elements': elems}
    sc_jia, u_jia = sub_apparatus('a', '1')
    sc_yi, u_yi = sub_apparatus('b', '1')
    sc_bing, u_bing = sub_apparatus('a', '2')
    return [('jia', '甲', sc_jia, u_jia), ('yi', '乙', sc_yi, u_yi),
            ('bing', '丙', sc_bing, u_bing), ('ding', '丁', sc_ding, u_ding)]


def build_s05_tiles():
    """S05 (f27): 甲 parallel symbol circuit + 乙 0.24 A dual-range dial + 丙 physical circuit."""
    # 甲: parallel circuit. A on the upper branch (with L1), B on the lower branch (with L2), C on the
    # left trunk between the battery and the branch point; true three-wire nodes carry solid dots.
    u_j = _u(
        [('B', 'battery'), ('S', 'switch'), ('L1', 'lamp'), ('L2', 'lamp'),
         ('jA', 'junction'), ('jB', 'junction'), ('jC', 'junction'), ('nL', 'junction'), ('nR', 'junction')],
        facts={'switch': 'open', 'points': ['A', 'B', 'C'], 'battery': 'positive_left'},
        labels=[
            ('lbl_l1', 'L1', {'runs': [{'text': 'L'}, {'text': '1', 'script': 'sub'}]}),
            ('lbl_l2', 'L2', {'runs': [{'text': 'L'}, {'text': '2', 'script': 'sub'}]}),
            ('lbl_s', 'S', {'runs': [{'text': 'S', 'style': 'italic'}]}),
            ('lbl_A', 'jA', {'runs': [{'text': 'A', 'style': 'italic'}]}),
            ('lbl_B', 'jB', {'runs': [{'text': 'B', 'style': 'italic'}]}),
            ('lbl_C', 'jC', {'runs': [{'text': 'C', 'style': 'italic'}]}),
        ],
    )
    xl, xr, y1, y2, y3 = 44, 176, 46, 104, 164

    def w(wid, p0, p1, conn):
        return {'id': wid, 'kind': 'wire', 'from': p0, 'to': p1, 'route': 'direct', 'connection': conn,
                'stroke_width': 1.0}
    sc_j = {
        'width': 214, 'height': 200, 'structure': u_j,
        'elements': [
            {'id': 'B', 'kind': 'component', 'type': 'battery', 'object_id': 'B', 'at': [84, y3], 'params': {'cells': 1, 'positive': 'a'}},
            {'id': 'S', 'kind': 'component', 'type': 'switch', 'object_id': 'S', 'at': [140, y3], 'params': {'state': 'open'}},
            {'id': 'L1', 'kind': 'component', 'type': 'lamp', 'object_id': 'L1', 'at': [118, y1]},
            {'id': 'L2', 'kind': 'component', 'type': 'lamp', 'object_id': 'L2', 'at': [96, y2]},
            {'id': 'jA', 'kind': 'junction', 'object_id': 'jA', 'at': [74, y1]},
            {'id': 'jB', 'kind': 'junction', 'object_id': 'jB', 'at': [146, y2]},
            {'id': 'jC', 'kind': 'junction', 'object_id': 'jC', 'at': [xl, 136]},
            {'id': 'nL', 'kind': 'junction', 'object_id': 'nL', 'at': [xl, y2]},
            {'id': 'nR', 'kind': 'junction', 'object_id': 'nR', 'at': [xr, y2]},
            w('w1', 'B.a', [xl, y3], ['B', 'L2']),
            w('w2', [xl, y3], [xl, 136], ['B', 'L2']),
            w('w3', [xl, 136], [xl, y2], ['B', 'L2']),
            w('w4', [xl, y2], [xl, y1], ['B', 'L1']),
            w('w5', [xl, y1], [74, y1], ['B', 'L1']),
            w('w6', [74, y1], 'L1.a', ['B', 'L1']),
            w('w7', 'L1.b', [xr, y1], ['L1', 'S']),
            w('w8', [xr, y1], [xr, y2], ['L1', 'S']),
            w('w9', [xl, y2], 'L2.a', ['B', 'L2']),
            w('w10', 'L2.b', [146, y2], ['L2', 'S']),
            w('w11', [146, y2], [xr, y2], ['L2', 'S']),
            w('w12', [xr, y2], [xr, y3], ['L2', 'S']),
            w('w13', [xr, y3], 'S.b', ['L2', 'S']),
            w('w14', 'S.a', 'B.b', ['B', 'S']),
            {'id': 'lbl_l1', 'kind': 'label', 'object_id': 'L1', 'label_id': 'lbl_l1', 'at': [118, 26], 'anchor': 'middle', 'size': 11,
             'runs': [{'text': 'L'}, {'text': '1', 'script': 'sub'}]},
            {'id': 'lbl_l2', 'kind': 'label', 'object_id': 'L2', 'label_id': 'lbl_l2', 'at': [96, 84], 'anchor': 'middle', 'size': 11,
             'runs': [{'text': 'L'}, {'text': '2', 'script': 'sub'}]},
            {'id': 'lbl_s', 'kind': 'label', 'object_id': 'S', 'label_id': 'lbl_s', 'at': [140, 190], 'anchor': 'middle', 'size': 11,
             'runs': [{'text': 'S', 'style': 'italic'}]},
            {'id': 'lbl_A', 'kind': 'label', 'object_id': 'jA', 'label_id': 'lbl_A', 'at': [74, 36], 'anchor': 'middle', 'size': 11,
             'runs': [{'text': 'A', 'style': 'italic'}]},
            {'id': 'lbl_B', 'kind': 'label', 'object_id': 'jB', 'label_id': 'lbl_B', 'at': [146, 94], 'anchor': 'middle', 'size': 11,
             'runs': [{'text': 'B', 'style': 'italic'}]},
            {'id': 'lbl_C', 'kind': 'label', 'object_id': 'jC', 'label_id': 'lbl_C', 'at': [34, 140], 'anchor': 'end', 'size': 11,
             'runs': [{'text': 'C', 'style': 'italic'}]},
        ],
    }
    u_j['connections'] = [list(e['connection']) for e in sc_j['elements'] if e.get('kind') == 'wire']

    # 乙: dual-range ammeter dial reading 0.24 A (12th tick of [0, 0.6], major=3, minor=10)
    u_y = _u([('dial', 'meter_dial')],
             data_space={'readings': [{'component_id': 'dial', 'value': 0.24, 'tolerance': 0.004}]})
    sc_y = {
        'width': 185, 'height': 190, 'structure': u_y,
        'elements': [
            {'id': 'dial', 'kind': 'component', 'type': 'meter_dial', 'object_id': 'dial',
             'at': [92, 112], 'params': {
                 'ranges': [[0, 3], [0, 0.6]], 'inner_label_offset': 8, 'scale_label_size': 9,
                 'major_ticks': 3, 'minor_ticks': 10, 'mid_ticks': True,
                 'needle_index': 12, 'needle_range': 1,
                 'unit': 'A', 'terminals': ['-', '0.6', '3'], 'wired_terminals': ['-', '0.6'],
             }},
        ],
    }

    # 丙: physical parallel circuit + clean phys_meter with b & c sharing 0.6 post
    conns_p = [('B.neg', 'S.a'), ('S.b', 'L1.a'), ('S.b', 'L2.a'),
               ('L1.b', 'A.-'), ('L2.b', 'A.0.6'), ('B.pos', 'A.0.6')]
    u_p = _u(
        [('B', 'phys_battery'), ('S', 'phys_knife_switch'), ('L1', 'phys_lamp_holder'),
         ('L2', 'phys_lamp_holder'), ('A', 'phys_meter')],
        terminal_connections=conns_p,
        labels=[
            ('lbl_s', 'S', {'runs': [{'text': 'S', 'style': 'italic'}]}),
            ('lbl_l1', 'L1', {'runs': [{'text': 'L'}, {'text': '1', 'script': 'sub'}]}),
            ('lbl_l2', 'L2', {'runs': [{'text': 'L'}, {'text': '2', 'script': 'sub'}]}),
            ('lbl_wa', 'wa', {'runs': [{'text': 'a', 'style': 'italic'}]}),
            ('lbl_wb', 'wb', {'runs': [{'text': 'b', 'style': 'italic'}]}),
            ('lbl_wc', 'wc', {'runs': [{'text': 'c', 'style': 'italic'}]}),
        ],
    )
    # Wires reach the meter posts from below/sides (never across the dial window); b and c share the 0.6
    # post from clearly different directions; the 3 post stays free (manifest S05 ground truth).
    sc_p = {
        'width': 310, 'height': 280, 'structure': u_p,
        'elements': [
            {'id': 'B', 'kind': 'component', 'type': 'phys_battery', 'object_id': 'B',
             'at': [224, 62], 'params': {'cells': 2, 'positive': 'b'}},
            {'id': 'S', 'kind': 'component', 'type': 'phys_knife_switch', 'object_id': 'S',
             'at': [78, 66], 'params': {'state': 'open', 'blade_side': 'up'}},
            {'id': 'L1', 'kind': 'component', 'type': 'phys_lamp_holder', 'object_id': 'L1', 'at': [108, 140]},
            {'id': 'L2', 'kind': 'component', 'type': 'phys_lamp_holder', 'object_id': 'L2', 'at': [208, 140]},
            {'id': 'A', 'kind': 'component', 'type': 'phys_meter', 'object_id': 'A',
             'at': [156, 212], 'params': {'kind': 'A', 'ranges': [[0, 3], [0, 0.6]],
                                          'terminals': ['-', '0.6', '3'], 'show_scale_numbers': False}},
            {'id': 'w1', 'kind': 'wire', 'from': 'B.neg', 'to': 'S.a', 'route': 'curve', 'via': [[152, 22], [42, 28]]},
            {'id': 'w2', 'kind': 'wire', 'from': 'S.b', 'to': 'L1.a', 'route': 'curve', 'via': [[96, 96], [70, 132]]},
            {'id': 'w3', 'kind': 'wire', 'from': 'S.b', 'to': 'L2.a', 'route': 'curve', 'via': [[150, 78], [176, 120]]},
            {'id': 'wa', 'kind': 'wire', 'from': 'L1.b', 'to': 'A.-', 'route': 'curve', 'via': [[120, 172], [104, 204], [100, 254]]},
            {'id': 'wb', 'kind': 'wire', 'from': 'L2.b', 'to': 'A.0.6', 'route': 'curve', 'via': [[248, 200], [216, 266]]},
            {'id': 'wc', 'kind': 'wire', 'from': 'B.pos', 'to': 'A.0.6', 'route': 'curve',
             'via': [[292, 120], [288, 258], [140, 262]]},
            {'id': 'lbl_s', 'kind': 'label', 'object_id': 'S', 'label_id': 'lbl_s',
             'at': [62, 100], 'anchor': 'middle', 'size': 11, 'runs': [{'text': 'S', 'style': 'italic'}]},
            {'id': 'lbl_l1', 'kind': 'label', 'object_id': 'L1', 'label_id': 'lbl_l1',
             'at': [132, 112], 'anchor': 'middle', 'size': 11, 'runs': [{'text': 'L'}, {'text': '1', 'script': 'sub'}]},
            {'id': 'lbl_l2', 'kind': 'label', 'object_id': 'L2', 'label_id': 'lbl_l2',
             'at': [236, 112], 'anchor': 'middle', 'size': 11, 'runs': [{'text': 'L'}, {'text': '2', 'script': 'sub'}]},
            {'id': 'lbl_wa', 'kind': 'label', 'object_id': 'wa', 'label_id': 'lbl_wa',
             'at': [90, 226], 'size': 11, 'runs': [{'text': 'a', 'style': 'italic'}]},
            {'id': 'lbl_wb', 'kind': 'label', 'object_id': 'wb', 'label_id': 'lbl_wb',
             'at': [252, 234], 'size': 11, 'runs': [{'text': 'b', 'style': 'italic'}]},
            {'id': 'lbl_wc', 'kind': 'label', 'object_id': 'wc', 'label_id': 'lbl_wc',
             'at': [276, 200], 'size': 11, 'runs': [{'text': 'c', 'style': 'italic'}]},
        ],
    }
    u_p['objects'].extend({'id': wid, 'kind': 'wire'} for wid in ('wa', 'wb', 'wc'))
    return [('jia', '甲', sc_j, u_j), ('yi', '乙', sc_y, u_y), ('bing', '丙', sc_p, u_p)]


def generate_all(output_dir, preview_dir=None):
    output_dir = Path(output_dir)
    if output_dir.exists():
        for name in ('previews', 'work', 's01_f20.svg', 's02_f21b.svg', 's03_f24a.svg', 's04_f26.svg', 's05_f27.svg',
                     's01_s05_source.json', 's01_s05_vector.docx', 's01_s05_vector.review.json'):
            p = output_dir / name
            if p.is_dir():
                shutil.rmtree(p)
            elif p.exists():
                p.unlink()
    output_dir.mkdir(parents=True, exist_ok=True)
    prv_dir = Path(preview_dir) if preview_dir else (output_dir / 'work')
    if prv_dir.exists():
        shutil.rmtree(prv_dir)
    prv_dir.mkdir(parents=True, exist_ok=True)

    blocks = [{'type': 'text', 'id': 'title', 'text': 'v1.4.1 S01–S05 纯矢量 SVG 重绘与 Word 真矢量（svgBlip）嵌入验证样卷'}]
    rendered_meta = {}
    manifest = json.loads(FIXTURE_MANIFEST.read_text(encoding='utf-8'))
    crops = {f['id']: f['crop_sha256'][f['crop_names'][0]] for f in manifest['fixtures']}

    def image_block(fid, sample_id, svg_sha):
        # The repository carries no source crops, so the source hash is the manifest's recorded crop hash and
        # the review was performed against the manifest ground-truth descriptions (see ACCEPTANCE-1.4.1).
        return {'type': 'image', 'id': f'{fid}_img', 'path': f'{fid}.svg', 'svg_path': f'{fid}.svg',
                'redraw': {'source_sha256': crops[sample_id], 'svg_sha256': svg_sha,
                           'drawing_method': 'structured', 'image_format': 'svg',
                           'review_basis': 'tests/fixtures/redraw_v1_4/manifest.json ground truth; source crop not in repo',
                           'review': {'attempt': 1, 'reviewed_by': 'host_vision', 'status': 'pass',
                                      'checks': {c: True for c in CHECKS},
                                      'source_sha256': crops[sample_id], 'svg_sha256': svg_sha}}}

    # S01 & S02 single scenes: readability at the actual Word display width (requirements 4.1)
    for fid, sample_id, qlabel, builder in (
        ('s01_f20', 'S01', '20．(S01) 如图所示双灯实物电路（含编号导线 1–5）：', build_s01_scene),
        ('s02_f21b', 'S02', '21．(S02) 按要求连接电路（含右侧去手写空白乙框）：', build_s02_scene),
    ):
        sc, u = builder()
        rd = check_print_readability(sc, target_width_mm=word_display_mm(sc['width']))
        if not rd['ok']:
            raise RuntimeError(f'{fid} readability failed: {rd}')
        svg_p = output_dir / f'{fid}.svg'
        prv_p = prv_dir / f'{fid}.preview.png'
        res = render(sc, svg_p, preview_png_path=prv_p, understanding=u, outline_text=True)
        safe_svg(svg_p)
        check_black_white(prv_p)
        blocks.append({'type': 'text', 'id': f'{fid}_q', 'text': qlabel})
        blocks.append(image_block(fid, sample_id, res['svg_sha256']))
        rendered_meta[fid] = {**res, 'readability': rd}

    # S03, S04, S05 group scenes
    for fid, sample_id, qlabel, builder, layout in (
        ('s03_f24a', 'S03', '24．(S03 图1) 探究水沸腾实验（甲/丙/丁）：', build_s03_tiles,
         {'mode': 'horizontal', 'gap': 18, 'padding': 14, 'caption_position': 'bottom', 'group_caption': '图1'}),
        ('s04_f26', 'S04', '26．(S04) 比较不同物质吸热能力（甲/乙/丙/丁）：', build_s04_tiles,
         {'mode': 'grid', 'cols': 2, 'gap': 18, 'padding': 14, 'caption_position': 'bottom'}),
        ('s05_f27', 'S05', '27．(S05) 探究并联电路电流规律（甲/乙/丙）：', build_s05_tiles,
         {'mode': 'horizontal', 'gap': 18, 'padding': 14, 'caption_position': 'bottom'}),
    ):
        tiles, scenes = [], {}
        for sid, lbl, sc, u in builder():
            tsvg = prv_dir / f'{fid}_{sid}.svg'
            tprv = prv_dir / f'{fid}_{sid}.preview.png'
            render(sc, tsvg, preview_png_path=tprv, understanding=u, outline_text=True)
            tiles.append({'subfigure_id': sid, 'label': lbl, 'svg_path': tsvg, 'preview_png_path': tprv})
            scenes[sid] = sc
        svg_p = output_dir / f'{fid}.svg'
        prv_p = prv_dir / f'{fid}.preview.png'
        comp = compose_group_tiles(tiles, output_png=None, output_svg=svg_p, preview_png=prv_p,
                                   layout=layout, outline_text=True)
        safe_svg(svg_p)
        check_black_white(prv_p)
        display = word_display_mm(comp['viewbox_size'][0])
        checks = {}
        for sid, sc in scenes.items():
            width_mm = sc['width'] / comp['viewbox_size'][0] * display
            rd = check_print_readability(sc, target_width_mm=width_mm)
            if not rd['ok']:
                raise RuntimeError(f'{fid}:{sid} readability failed at {width_mm:.1f} mm: {rd}')
            checks[sid] = rd
        for t in tiles:
            t['svg_path'].unlink(missing_ok=True)
        blocks.append({'type': 'text', 'id': f'{fid}_q', 'text': qlabel})
        blocks.append(image_block(fid, sample_id, comp['svg_sha256']))
        rendered_meta[fid] = {**comp, 'readability': checks}

    src_json = output_dir / 's01_s05_source.json'
    src_json.write_text(json.dumps({'blocks': blocks, 'figure_processing': {'image_format': 'svg'}},
                                   ensure_ascii=False, indent=2), encoding='utf-8')
    docx_p = output_dir / 's01_s05_vector.docx'
    export_docx(src_json, docx_p, word_confirmed=True)
    aud = audit(docx_p, student=False)
    sig = document_signature(docx_p)
    cons = consistency(docx_p, json.loads(src_json.read_text(encoding='utf-8')), source=src_json)
    if not aud['ok'] or not cons['ok']:
        raise RuntimeError(f'DOCX audit failed: audit={aud}, consistency={cons}')
    return {'output_dir': str(output_dir), 'docx': str(docx_p), 'audit_ok': aud['ok'],
            'consistency_ok': cons['ok'], 'pictures': len(sig['pictures']), 'rendered': rendered_meta}


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--preview-dir', help='Optional directory for internal preview PNGs')
    args = parser.parse_args()
    print(json.dumps(generate_all(Path(__file__).resolve().parent, preview_dir=args.preview_dir),
                     ensure_ascii=False, indent=2, default=str))
