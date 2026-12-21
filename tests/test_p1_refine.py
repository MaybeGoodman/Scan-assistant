"""End-to-end tests for P1 layouts with independent negative controls."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from test_figures import document
from figure_components import expand_component
from figure_workflow import generate


def objects(**kw):
    return [dict(id=k, kind=v) for k, v in kw.items()]


par = ('circuit',
       dict(objects=objects(E='battery', S='switch', A='lamp', B='resistor', L='node', R='node'),
            connections=[['L', 'E'], ['E', 'S'], ['S', 'R'], ['L', 'A'], ['A', 'R'], ['L', 'B'], ['B', 'R']]),
       dict(recipe=dict(parallel=[['E', 'S'], ['A'], ['B']])))
phys = ('circuit',
        dict(objects=objects(E='phys_battery', S='phys_knife_switch', A='phys_lamp_holder'),
             connections=[['E', 'S'], ['S', 'A'], ['A', 'E']],
             terminal_connections=[['E.b', 'S.a'], ['S.b', 'A.a'], ['A.b', 'E.a']]),
        dict(recipe=dict(physical=['E', 'S', 'A'])))
graph = ('function',
         dict(objects=objects(ax='axes', f='curve'), data_space=dict(key_points=[dict(element_id='f', point=[2, 4])])),
         dict(recipe=dict(axes=dict(x_range=[0, 4], y_range=[0, 16], x_major=1, y_major=4),
                          plots=[dict(id='f', coefficients=[1, 0, 0])])))


class RefinedFigures(unittest.TestCase):
    def draw(self, fixture):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            doc = document(root)
            kind, truth, drawing = deepcopy(fixture)
            doc['figure_task']['figures'][0].update(figure_type=kind, understanding=truth, drawing=drawing)
            return generate(doc, root, root/'out', mode='redraw', image_format='png',
                            enforce_key_facts=True)['records'][0]

    def test_layouts_render_at_default_width(self):
        for fixture in (par, phys, graph):
            with self.subTest(kind=fixture[0]):
                result = self.draw(fixture)
                self.assertEqual(result['state'], 'awaiting_validation', result.get('reason'))

    def test_wrong_branch(self):
        bad = deepcopy(par)
        bad[2]['recipe']['parallel'] = [['E'], ['S', 'A'], ['B']]
        self.assertNotEqual(self.draw(bad)['state'], 'awaiting_validation')

    def test_unknown_post(self):
        bad = deepcopy(phys)
        bad[1]['terminal_connections'][0][0] = 'E.unknown'
        self.assertIn('post', self.draw(bad)['reason'])

    def test_wrong_curve(self):
        bad = deepcopy(graph)
        bad[1]['data_space']['key_points'][0]['point'] = [2, 10]
        self.assertNotEqual(self.draw(bad)['state'], 'awaiting_validation')

    def test_unverified_curve(self):
        bad = deepcopy(graph)
        bad[2]['recipe']['plots'].append(dict(id='g', points=[[0,0],[1,1]]))
        self.assertIn('every curve', self.draw(bad)['reason'])

    def test_immersion_is_source_specific(self):
        for kind, params, flag in [('wash_bottle', dict(liquid=.5, in_depth='shallow'), 'in_immersed'),
                                   ('electrolytic_cell', dict(liquid=.5, left_end=-20), 'left_immersed')]:
            el = dict(id='a', object_id='a', kind='component', type=kind, at=[80,80], params=params)
            params[flag] = False
            expand_component(el, None, None)
            params[flag] = True
            with self.assertRaisesRegex(ValueError, 'immersion'):
                expand_component(el, None, None)

    def test_preview_warns_only_for_math_comparisons(self):
        from zipfile import ZipFile
        from docx_render_review import comparison_warnings
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'sample.docx'
            for token, expected in [('=', False), ('&gt;', True), ('&lt;', True)]:
                with ZipFile(path, 'w') as package:
                    package.writestr('word/document.xml',
                                     '<doc xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
                                     f'<t>&gt;</t><m:t>a{token}0</m:t></doc>')
                self.assertEqual(bool(comparison_warnings(path)), expected)

    def test_invalid_scales(self):
        shifted = deepcopy(graph)
        shifted[2]['recipe']['axes']['x_range'] = [-1, 4]
        self.assertIn('true origin', self.draw(shifted)['reason'])

        for field, step in [('x_major', 0), ('y_minor', 0), ('y_major', 1e20)]:
            bad = deepcopy(graph)
            bad[2]['recipe']['axes'][field] = step
            self.assertEqual(self.draw(bad)['state'], 'needs_retry')

    def test_measurements(self):
        sample = deepcopy(graph)
        sample[2]['recipe']['plots'] = [dict(id='f', points=[[0,0],[2,4],[4,16]])]
        self.assertEqual(self.draw(sample)['state'], 'awaiting_validation')
        sample[2]['recipe']['plots'][0]['points'].reverse()
        self.assertIn('increase', self.draw(sample)['reason'])
