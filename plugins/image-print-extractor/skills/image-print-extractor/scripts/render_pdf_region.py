"""Re-render one PDF page region at a higher DPI for closer reading; no OCR, never a deliverable figure."""
import argparse
import math
from pathlib import Path
import pypdfium2 as pdfium
from prepare_pdf import MIN_DPI, check_dpi

MAX_REGION_DPI = 600


def render_region(source, page, box, base_dpi, dpi, target):
    return render_regions(source, page, [box], base_dpi, dpi, [target])[0]


def render_regions(source, page, boxes, base_dpi, dpi, targets):
    """One full render per page preserves PDFium interpolation across all crops."""
    targets = [Path(t).resolve() for t in targets]
    if not targets or len(targets) != len(boxes) or len(set(targets)) != len(targets):
        raise ValueError('Provide one distinct output per box')
    for target in targets:
        if target.suffix.lower() != '.png':
            raise ValueError('Output must be PNG')
        if target.exists():
            raise FileExistsError(target)
    check_dpi(base_dpi, MIN_DPI, MAX_REGION_DPI)
    check_dpi(dpi, MIN_DPI, MAX_REGION_DPI)
    if dpi < base_dpi:
        raise ValueError('--dpi must be greater than or equal to --base-dpi')
    ratio = dpi / base_dpi
    with pdfium.PdfDocument(Path(source).resolve()) as pdf:
        if type(page) is not int or not 1 <= page <= len(pdf):
            raise ValueError(f'页码无效：{page}（总页数 {len(pdf)}）')
        item = pdf[page - 1]
        try:
            width, height = item.get_size()
            bw, bh = math.ceil(width*(base_dpi/72)), math.ceil(height*(base_dpi/72))
            for box in boxes:
                if len(box) != 4 or any(type(v) is not int for v in box):
                    raise ValueError('Box must contain four integer pixel coordinates')
                l, t, r, b = box
                if not (0 <= l < r <= bw and 0 <= t < b <= bh):
                    raise ValueError('Box is outside the rendered page or lacks positive area')
            bitmap = item.render(scale=dpi / 72)
            created = []
            try:
                image = bitmap.to_pil()
                for box, target in zip(boxes, targets):
                    x, y, right, bottom = [round(v*ratio) for v in box]
                    # A rounded base page edge may project beyond the last pixel.
                    scaled = (x, y, min(right, image.width), min(bottom, image.height))
                    if x >= scaled[2] or y >= scaled[3]:
                        raise ValueError('Empty scaled region')
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with target.open('xb') as stream:
                        created.append(target)
                        image.crop(scaled).save(stream, format='PNG', compress_level=1)
            except Exception:
                for path in created:
                    path.unlink(missing_ok=True)
                raise
            finally:
                bitmap.close()
        finally:
            item.close()
    return targets


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source')
    parser.add_argument('--page', type=int, required=True, help='1-based page number in the original PDF')
    parser.add_argument('--box', action='append', nargs=4, type=int, required=True, metavar=('L', 'T', 'R', 'B'),
                        help='Pixel box on the page image rendered at --base-dpi')
    parser.add_argument('--base-dpi', type=int, required=True)
    parser.add_argument('--dpi', type=int, required=True)
    parser.add_argument('--output', action='append', required=True)
    args = parser.parse_args()
    for path in render_regions(args.source, args.page, args.box, args.base_dpi, args.dpi, args.output):
        print(path)


if __name__ == '__main__':
    main()
