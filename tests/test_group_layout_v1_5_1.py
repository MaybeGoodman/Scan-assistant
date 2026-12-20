"""1.5.1 regression tests for compose_group_tiles caption baseline alignment and mixed-row scaling."""
from pathlib import Path
import re
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

from PIL import Image, ImageChops

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
SCRIPTS = ROOT / 'plugins/image-print-extractor/skills/image-print-extractor/scripts'
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from figure_drawing import SVG, compose_group_tiles, render, safe_svg  # noqa: E402
from svg_raster import rasterize_svg_bytes  # noqa: E402

NUM_PAIR_RE = re.compile(r'[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?')


def _caption_y_bounds(svg_path, elem_id):
    root = ET.fromstring(Path(svg_path).read_bytes())
    target = None
    for el in root.iter():
        if el.get('id') == elem_id:
            target = el
            break
    if target is None:
        raise AssertionError(f'Missing caption element {elem_id}')
    ys = []
    for node in target.iter():
        if node.tag == '{' + SVG + '}text' and 'y' in node.attrib:
            ys.append(float(node.attrib['y']))
        elif node.tag == '{' + SVG + '}path' and 'd' in node.attrib:
            tokens = re.findall(r'[MLQCZmlqcz]|[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?', node.attrib['d'])
            cmd = None
            coords = []
            for tok in tokens:
                if tok.isalpha():
                    if cmd in ('M', 'L', 'Q', 'C') and coords:
                        ys.extend(coords[1::2])
                    cmd = tok
                    coords = []
                else:
                    coords.append(float(tok))
            if cmd in ('M', 'L', 'Q', 'C') and coords:
                ys.extend(coords[1::2])
    if not ys:
        raise AssertionError(f'No coordinates found in caption {elem_id}')
    return min(ys), max(ys)


class GroupLayoutV151Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def _vector_tile(self, sid, label, w, h):
        scene = {
            'width': w, 'height': h,
            'elements': [{'id': 'box', 'kind': 'rect', 'at': [10, 10], 'width': w - 20, 'height': h - 20}],
        }
        svg = self.root / f'{sid}.svg'
        render(scene, svg)
        return {'subfigure_id': sid, 'label': label, 'svg_path': svg}

    def test_different_height_vector_subfigures_share_bottom_caption_baseline(self):
        tiles = [
            self._vector_tile('a', 'A', 245, 270),
            self._vector_tile('b', 'B', 350, 238),
        ]
        out_png = self.root / 'group_bot.png'
        out_svg = self.root / 'group_bot.svg'
        res = compose_group_tiles(
            tiles, out_png, output_svg=out_svg,
            layout={'mode': 'horizontal', 'caption_position': 'bottom', 'gap': 36, 'padding': 24},
        )
        safe_svg(out_svg)
        min_a, max_a = _caption_y_bounds(out_svg, 'caption__a')
        min_b, max_b = _caption_y_bounds(out_svg, 'caption__b')
        self.assertLessEqual(abs(min_a - min_b), 1.0)
        self.assertLessEqual(abs(max_a - max_b), 1.0)
        with Image.open(out_png) as im:
            png = im.convert('L')
        again = rasterize_svg_bytes(out_svg.read_bytes(), width_px=png.width).convert('L')
        self.assertIsNone(ImageChops.difference(png, again).getbbox())
        self.assertEqual(res['subfigure_regions_svg']['a'][3], 270.0)
        self.assertEqual(res['subfigure_regions_svg']['b'][3], 238.0)

    def test_top_caption_baseline_aligned_for_different_heights(self):
        tiles = [
            self._vector_tile('a', 'A', 245, 270),
            self._vector_tile('b', 'B', 350, 238),
        ]
        out_svg = self.root / 'group_top.svg'
        compose_group_tiles(
            tiles, output_svg=out_svg,
            layout={'mode': 'horizontal', 'caption_position': 'top', 'gap': 36, 'padding': 24},
        )
        safe_svg(out_svg)
        min_a, max_a = _caption_y_bounds(out_svg, 'caption__a')
        min_b, max_b = _caption_y_bounds(out_svg, 'caption__b')
        self.assertLessEqual(abs(min_a - min_b), 1.0)
        self.assertLessEqual(abs(max_a - max_b), 1.0)

    def test_mixed_raster_tile_scales_to_vector_row_height_and_aligns_captions(self):
        raster_path = self.root / 'fig1.png'
        Image.new('RGB', (115, 220), (200, 200, 200)).save(raster_path)
        vec_tile = self._vector_tile('fig2', 'B', 300, 250)
        tiles = [
            {'subfigure_id': 'fig1', 'label': 'A', 'png_path': raster_path, 'is_original_fallback': True},
            vec_tile,
        ]
        out_png = self.root / 'mixed.png'
        int_svg = self.root / 'mixed.internal.svg'
        res = compose_group_tiles(
            tiles, out_png, internal_svg=int_svg,
            layout={'mode': 'horizontal', 'caption_position': 'bottom', 'gap': 36, 'padding': 24},
        )
        self.assertTrue(res['contains_original_fallback'])
        rw, rh = res['subfigure_regions_svg']['fig1'][2], res['subfigure_regions_svg']['fig1'][3]
        self.assertAlmostEqual(rh, 250.0, delta=0.5)
        self.assertAlmostEqual(rw / rh, 115 / 220, delta=0.02)
        min_a, max_a = _caption_y_bounds(int_svg, 'caption__fig1')
        min_b, max_b = _caption_y_bounds(int_svg, 'caption__fig2')
        self.assertLessEqual(abs(min_a - min_b), 1.0)
        self.assertLessEqual(abs(max_a - max_b), 1.0)

    def test_mixed_wide_panorama_raster_width_clamped(self):
        raster_path = self.root / 'wide.png'
        Image.new('RGB', (400, 60), (220, 220, 220)).save(raster_path)
        vec_tile = self._vector_tile('v', 'B', 200, 200)
        tiles = [
            {'subfigure_id': 'w', 'label': 'A', 'png_path': raster_path, 'is_original_fallback': True},
            vec_tile,
        ]
        res = compose_group_tiles(
            tiles, self.root / 'wide_group.png',
            layout={'mode': 'horizontal', 'caption_position': 'bottom', 'gap': 36, 'padding': 24},
        )
        rw, rh = res['subfigure_regions_svg']['w'][2], res['subfigure_regions_svg']['w'][3]
        self.assertLessEqual(rw, 2.5 * 200 + 1e-6)
        self.assertAlmostEqual(rw / rh, 400 / 60, delta=0.05)


if __name__ == '__main__':
    unittest.main()
