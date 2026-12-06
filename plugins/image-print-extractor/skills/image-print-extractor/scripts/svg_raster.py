"""Deterministic rasterizer for the restricted, self-contained SVG subset this plugin emits.

Used where a raster must be derived from an *already validated* SVG so that both formats share one
source: group PNG composition, internal review previews of composed groups and the in-memory
OOXML fallback picture that accompanies a Word ``asvg:svgBlip``.  Only the inert subset accepted by
``figure_drawing.safe_svg_bytes`` is supported (svg/g/rect/polygon/polyline/path/circle/ellipse/line/
text/tspan with translate/scale/matrix transforms); anything else raises ``ValueError``.
"""
from io import BytesIO
import math
import re
import xml.etree.ElementTree as ET

from PIL import Image, ImageChops, ImageDraw

SVG_NS = '{http://www.w3.org/2000/svg}'
SUPERSAMPLE = 3
_NUM = r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?'


def _floats(text):
    return [float(v) for v in re.findall(_NUM, text or '')]


def _length(value, reference):
    value = (value or '').strip()
    if value.endswith('%'):
        return float(value[:-1]) / 100 * reference
    return float(_floats(value)[0]) if value else 0.0


def _mul(a, b):
    """Compose affine matrices (a, b, c, d, e, f) as a·b (b applied first)."""
    a1, b1, c1, d1, e1, f1 = a
    a2, b2, c2, d2, e2, f2 = b
    return (a1 * a2 + c1 * b2, b1 * a2 + d1 * b2, a1 * c2 + c1 * d2, b1 * c2 + d1 * d2,
            a1 * e2 + c1 * f2 + e1, b1 * e2 + d1 * f2 + f1)


def _parse_transform(text):
    matrix = (1, 0, 0, 1, 0, 0)
    for name, args in re.findall(r'(translate|scale|matrix)\s*\(([^)]*)\)', text or ''):
        vals = _floats(args)
        if name == 'translate':
            step = (1, 0, 0, 1, vals[0], vals[1] if len(vals) > 1 else 0)
        elif name == 'scale':
            sx = vals[0]
            step = (sx, 0, 0, vals[1] if len(vals) > 1 else sx, 0, 0)
        else:
            if len(vals) != 6:
                raise ValueError('SVG matrix() transform needs six values')
            step = tuple(vals)
        matrix = _mul(matrix, step)
    if (text or '').strip() and not re.fullmatch(r'\s*(?:(?:translate|scale|matrix)\s*\([^)]*\)\s*,?\s*)+', text):
        raise ValueError(f'Unsupported SVG transform: {text}')
    return matrix


def _apply(m, pt):
    x, y = pt
    return (m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5])


def _cubic(p0, p1, p2, p3, n):
    out = []
    for i in range(1, n + 1):
        t = i / n
        u = 1 - t
        out.append((u ** 3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t ** 3 * p3[0],
                    u ** 3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t ** 3 * p3[1]))
    return out


def _quad(p0, p1, p2, n):
    out = []
    for i in range(1, n + 1):
        t = i / n
        u = 1 - t
        out.append((u * u * p0[0] + 2 * u * t * p1[0] + t * t * p2[0],
                    u * u * p0[1] + 2 * u * t * p1[1] + t * t * p2[1]))
    return out


def _segments_for(points, px_per_unit):
    length = sum(math.dist(a, b) for a, b in zip(points, points[1:])) * px_per_unit
    return max(4, min(96, int(length / 3) + 1))


def parse_path(d, px_per_unit=1.0):
    """Flatten an SVG path to a list of (points, closed) subpaths (absolute + relative M/L/H/V/C/S/Q/T/Z)."""
    tokens = re.findall(r'[MmLlHhVvCcSsQqTtZz]|' + _NUM, d or '')
    subpaths, current, closed = [], [], False
    cmd = None
    pos = (0.0, 0.0)
    start = (0.0, 0.0)
    last_ctrl = None
    i = 0

    def take(count):
        nonlocal i
        vals = [float(v) for v in tokens[i:i + count]]
        if len(vals) != count or any(re.fullmatch(r'[A-Za-z]', t) for t in tokens[i:i + count]):
            raise ValueError('Malformed SVG path data')
        i += count
        return vals

    def flush():
        nonlocal current, closed
        if len(current) >= 2:
            subpaths.append((current, closed))
        current, closed = [], False

    while i < len(tokens):
        if re.fullmatch(r'[A-Za-z]', tokens[i]):
            cmd = tokens[i]
            i += 1
            if cmd in 'Zz':
                if current:
                    closed = True
                    flush()
                pos = start
                last_ctrl = None
                continue
        elif cmd is None:
            raise ValueError('SVG path must start with a command')
        rel = cmd.islower()
        ox, oy = pos if rel else (0.0, 0.0)
        c = cmd.upper()
        if c == 'M':
            x, y = take(2)
            flush()
            pos = start = (ox + x, oy + y)
            current = [pos]
            cmd = 'l' if rel else 'L'
            last_ctrl = None
        elif c == 'L':
            x, y = take(2)
            pos = (ox + x, oy + y)
            current.append(pos)
            last_ctrl = None
        elif c == 'H':
            (x,) = take(1)
            pos = ((pos[0] + x) if rel else x, pos[1])
            current.append(pos)
            last_ctrl = None
        elif c == 'V':
            (y,) = take(1)
            pos = (pos[0], (pos[1] + y) if rel else y)
            current.append(pos)
            last_ctrl = None
        elif c in 'CS':
            if c == 'C':
                x1, y1, x2, y2, x, y = take(6)
                p1 = (ox + x1, oy + y1)
            else:
                x2, y2, x, y = take(4)
                p1 = (2 * pos[0] - last_ctrl[0], 2 * pos[1] - last_ctrl[1]) if last_ctrl else pos
            p2, p3 = (ox + x2, oy + y2), (ox + x, oy + y)
            pts = [pos, p1, p2, p3]
            current.extend(_cubic(pos, p1, p2, p3, _segments_for(pts, px_per_unit)))
            last_ctrl, pos = p2, p3
        elif c in 'QT':
            if c == 'Q':
                x1, y1, x, y = take(4)
                p1 = (ox + x1, oy + y1)
            else:
                x, y = take(2)
                p1 = (2 * pos[0] - last_ctrl[0], 2 * pos[1] - last_ctrl[1]) if last_ctrl else pos
            p2 = (ox + x, oy + y)
            current.extend(_quad(pos, p1, p2, _segments_for([pos, p1, p2], px_per_unit)))
            last_ctrl, pos = p1, p2
        else:
            raise ValueError(f'Unsupported SVG path command: {cmd}')
    flush()
    return subpaths


def _dash(points, dash):
    if not dash or sum(dash) <= 0:
        return [points]
    if len(dash) % 2:
        dash = dash * 2
    result, index, remaining, visible = [], 0, dash[0], True
    current = [points[0]] if points else []
    for p, q in zip(points, points[1:]):
        length = math.dist(p, q)
        offset = 0.0
        while offset < length - 1e-9:
            step = min(remaining, length - offset)
            end = (p[0] + (q[0] - p[0]) * (offset + step) / length, p[1] + (q[1] - p[1]) * (offset + step) / length)
            if visible:
                current.append(end)
            offset += step
            remaining -= step
            if remaining <= 1e-9:
                if visible and len(current) >= 2:
                    result.append(current)
                index = (index + 1) % len(dash)
                remaining, visible = dash[index], not visible
                current = [end]
    if visible and len(current) >= 2:
        result.append(current)
    return result


def _ellipse_points(cx, cy, rx, ry, n=96):
    return [(cx + rx * math.cos(2 * math.pi * k / n), cy + ry * math.sin(2 * math.pi * k / n)) for k in range(n + 1)]


class _Rasterizer:
    def __init__(self, width_units, height_units, px_per_unit):
        self.ppu = px_per_unit * SUPERSAMPLE
        self.out = (max(1, round(width_units * px_per_unit)), max(1, round(height_units * px_per_unit)))
        self.canvas = Image.new('L', (self.out[0] * SUPERSAMPLE, self.out[1] * SUPERSAMPLE), 255)
        self.draw = ImageDraw.Draw(self.canvas)
        self.wu, self.hu = width_units, height_units

    def _px(self, m, pts):
        return [(x * self.ppu, y * self.ppu) for x, y in (_apply(m, p) for p in pts)]

    def fill(self, m, subpaths, value):
        polys = [self._px(m, pts) for pts, _ in subpaths if len(pts) >= 3]
        if not polys:
            return
        xs = [x for poly in polys for x, _ in poly]
        ys = [y for poly in polys for _, y in poly]
        x0, y0 = max(0, int(min(xs)) - 2), max(0, int(min(ys)) - 2)
        x1, y1 = min(self.canvas.width, int(max(xs)) + 3), min(self.canvas.height, int(max(ys)) + 3)
        if x1 <= x0 or y1 <= y0:
            return
        acc = Image.new('1', (x1 - x0, y1 - y0), 0)
        for poly in polys:
            layer = Image.new('1', acc.size, 0)
            ImageDraw.Draw(layer).polygon([(x - x0, y - y0) for x, y in poly], fill=1)
            acc = ImageChops.logical_xor(acc, layer)
        self.canvas.paste(value, (x0, y0, x1, y1), acc)

    def stroke(self, m, subpaths, width, dash):
        scale = math.sqrt(abs(m[0] * m[3] - m[1] * m[2])) or 1.0
        width_px = max(1, round(width * scale * self.ppu))
        for pts, closed in subpaths:
            if closed and pts[0] != pts[-1]:
                pts = pts + [pts[0]]
            for run in _dash(pts, dash):
                px = self._px(m, run)
                self.draw.line(px, fill=0, width=width_px, joint='curve')
                if width_px > 2:
                    r = width_px / 2
                    for x, y in (px[0], px[-1]):
                        self.draw.ellipse((x - r, y - r, x + r, y + r), fill=0)

    def image(self):
        return self.canvas.resize(self.out, Image.Resampling.BOX).convert('RGB')


def _paint(r, node, matrix, font_path):
    tag = node.tag.replace(SVG_NS, '')
    if tag == 'g':
        m = _mul(matrix, _parse_transform(node.get('transform')))
        for child in node:
            _paint(r, child, m, font_path)
        return
    if tag in {'title', 'desc'}:
        return
    if tag in {'text', 'tspan'}:
        _paint_text(r, node, matrix, font_path)
        return
    m = _mul(matrix, _parse_transform(node.get('transform')))
    fill = (node.get('fill') or ('black' if tag == 'path' else 'none')).lower()
    stroke = (node.get('stroke') or 'none').lower()
    width = float(node.get('stroke-width') or 1)
    dash = _floats(node.get('stroke-dasharray')) if node.get('stroke-dasharray') not in (None, 'none') else []
    if tag == 'rect':
        x, y = _length(node.get('x'), r.wu), _length(node.get('y'), r.hu)
        w, h = _length(node.get('width'), r.wu), _length(node.get('height'), r.hu)
        subpaths = [([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], True)]
    elif tag in {'polygon', 'polyline'}:
        vals = _floats(node.get('points'))
        pts = list(zip(vals[0::2], vals[1::2]))
        subpaths = [(pts, tag == 'polygon')]
    elif tag == 'line':
        subpaths = [([(float(node.get('x1', 0)), float(node.get('y1', 0))),
                      (float(node.get('x2', 0)), float(node.get('y2', 0)))], False)]
    elif tag in {'circle', 'ellipse'}:
        cx, cy = float(node.get('cx', 0)), float(node.get('cy', 0))
        rx = float(node.get('r') if tag == 'circle' else node.get('rx'))
        ry = float(node.get('r') if tag == 'circle' else node.get('ry'))
        subpaths = [(_ellipse_points(cx, cy, rx, ry), True)]
    elif tag == 'path':
        scale = math.sqrt(abs(m[0] * m[3] - m[1] * m[2])) or 1.0
        subpaths = parse_path(node.get('d'), scale * r.ppu / SUPERSAMPLE)
    else:
        raise ValueError(f'Unsupported SVG element for rasterization: {tag}')
    if fill not in {'none', 'transparent'}:
        r.fill(m, [(p, True) for p, _ in subpaths], 255 if fill in {'white', '#fff', '#ffffff'} else 0)
    if stroke not in {'none', 'transparent'}:
        r.stroke(m, subpaths, width, dash)


def _paint_text(r, node, matrix, font_path):
    """Fallback for non-outlined <text>: draw with the same font picker used by the renderer."""
    from figure_drawing import pick_font
    m = _mul(matrix, _parse_transform(node.get('transform')))
    x, y = float(node.get('x', 0)), float(node.get('y', 0))
    size = float(node.get('font-size', 16))
    text = ''.join(node.itertext())
    if not text.strip():
        return
    scale = math.sqrt(abs(m[0] * m[3] - m[1] * m[2])) or 1.0
    font, _ = pick_font(max(1, round(size * scale * r.ppu)), text, font_path,
                        'italic' if node.get('font-style') == 'italic' else 'upright')
    px, py = r._px(m, [(x, y)])[0]
    anchor = {'middle': 'ms', 'end': 'rs'}.get(node.get('text-anchor'), 'ls')
    r.draw.text((px, py), text, font=font, fill=0, anchor=anchor)


def rasterize_svg_bytes(data, *, width_px=None, px_per_unit=None, font_path=None):
    """Rasterize a plugin-produced SVG to an RGB PIL image (white ground, neutral gray AA only)."""
    root = ET.fromstring(data)
    if root.tag != SVG_NS + 'svg':
        raise ValueError('Not an SVG document')
    vb = _floats(root.get('viewBox'))
    if len(vb) == 4 and vb[2] > 0 and vb[3] > 0:
        ox, oy, w, h = vb
    else:
        ox, oy, w, h = 0.0, 0.0, _length(root.get('width'), 0), _length(root.get('height'), 0)
    if w <= 0 or h <= 0:
        raise ValueError('SVG has no usable size')
    if px_per_unit is None:
        px_per_unit = (width_px / w) if width_px else 3.0
    r = _Rasterizer(w, h, px_per_unit)
    base = (1, 0, 0, 1, -ox, -oy)
    for child in root:
        _paint(r, child, base, font_path)
    return r.image()


def rasterize_svg_to_png_bytes(data, *, width_px=None, px_per_unit=None, dpi=300, font_path=None):
    image = rasterize_svg_bytes(data, width_px=width_px, px_per_unit=px_per_unit, font_path=font_path)
    buf = BytesIO()
    image.save(buf, format='PNG', dpi=(dpi, dpi))
    return buf.getvalue(), image.size
