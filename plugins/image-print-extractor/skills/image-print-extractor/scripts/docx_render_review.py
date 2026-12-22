"""Render Word locally, compare page RGB pixels and save host visual review receipts."""
import argparse
import base64
from collections import Counter
from contextlib import closing
from hashlib import sha256 as digest
from importlib.metadata import version
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from zipfile import BadZipFile, ZipFile

from _common import read_json, replace_atomic, sha256

ACCEPTED = {'pass', 'minor_issue'}
PAGE_FIELDS = ('page_no', 'width', 'height', 'rgb_pixel_sha256')
WORD_AUTOMATION = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$existing = @(Get-Process WINWORD -ErrorAction SilentlyContinue | ForEach-Object Id)
$word = $null
$doc = $null
$owned = $null
$discard = 0
$updateLinks = $null
$ProgressPreference = "SilentlyContinue"
try {
    $word = New-Object -ComObject Word.Application
    $created = @(Get-Process WINWORD -ErrorAction SilentlyContinue | Where-Object { $_.Id -notin $existing })
    if ($created.Count -ne 1) { throw 'Could not identify an isolated Word automation process' }
    $owned = $created[0]
    [IO.File]::WriteAllText($env:SCAN_WORD_PID, $owned.Id.ToString())
    $word.Visible = $false
    $word.DisplayAlerts = 0
    $word.AutomationSecurity = 3
    $updateLinks = $word.Options.UpdateLinksAtOpen
    $word.Options.UpdateLinksAtOpen = $false
    $doc = $word.Documents.Open($env:SCAN_WORD_SOURCE, $false, $true, $false)
    $doc.ExportAsFixedFormat($env:SCAN_WORD_PDF, 17)
    $version = (Get-Item -LiteralPath $owned.Path).VersionInfo
    @{ version = $version.FileVersion; product_version = $version.ProductVersion } | ConvertTo-Json -Compress
} finally {
    try {
        if ($doc) {
            try { $doc.Close([ref]$discard) } finally {
                [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($doc)
            }
        }
    } finally {
        if ($word) {
            try {
                if ($owned -and $null -ne $updateLinks) { $word.Options.UpdateLinksAtOpen = $updateLinks }
            } finally {
                try { if ($owned) { $word.Quit([ref]$discard) } } finally {
                    [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($word)
                }
            }
        }
    }
}
"""


class RenderBlocked(ValueError):
    """A renderer or its local dependencies could not be used."""


def _word_pdf(source, pdf, timeout):
    if os.name != 'nt' or not shutil.which('powershell.exe'):
        raise RenderBlocked('Microsoft Word rendering requires Windows PowerShell and installed Word')
    pidfile = pdf.with_suffix('.pid')
    env = {**os.environ, 'SCAN_WORD_SOURCE': str(source), 'SCAN_WORD_PDF': str(pdf),
           'SCAN_WORD_PID': str(pidfile)}
    command = base64.b64encode(WORD_AUTOMATION.encode('utf-16-le')).decode('ascii')
    try:
        result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-EncodedCommand', command],
                                env=env, capture_output=True, timeout=timeout, check=True)
        return json.loads(result.stdout.decode('utf-8-sig'))
    except subprocess.TimeoutExpired as exc:
        if pidfile.is_file():
            pid = pidfile.read_text(encoding='utf-8').strip()
            if pid.isdecimal():
                # Only the Word process identified by this worker is eligible for cleanup.
                subprocess.run(['taskkill', '/PID', pid, '/FI', 'IMAGENAME eq WINWORD.EXE', '/F'],
                               capture_output=True, timeout=10, check=False)
        raise RenderBlocked(f'Microsoft Word COM export timed out after {timeout}s') from exc
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        detail = (getattr(exc, 'stderr', None) or b'').decode('utf-8', errors='replace')
        errors = re.findall(r'<S S="Error">(.*?)</S>', detail, flags=re.S)
        if errors:
            detail = errors[0]
        raise RenderBlocked(f'Microsoft Word COM export failed ({detail.strip()[:300] or type(exc).__name__})') from exc


def _lacks_math(soffice):
    """True only when Writer is installed beside this binary and the formula module is not; unknown layouts pass."""
    folder = Path(soffice).resolve().parent
    names = {path.name.lower() for path in folder.iterdir()} if folder.is_dir() else set()
    return bool(names & {'libswlo.so', 'swlo.dll'}) and not names & {'libsmlo.so', 'smlo.dll'}


def _libreoffice_pdf(source, pdf, timeout):
    soffice = shutil.which('soffice') or shutil.which('libreoffice')
    if not soffice and os.name == 'nt':
        installed = Path(os.environ.get('ProgramFiles', 'C:/Program Files')) / 'LibreOffice/program/soffice.com'
        if installed.is_file():
            soffice = str(installed)
    if not soffice:
        raise RenderBlocked('LibreOffice is unavailable')
    profile = (pdf.parent / 'lo-profile').as_uri()
    identity = subprocess.run([soffice, '--version'], capture_output=True, text=True,
                              errors='replace', timeout=timeout, check=True).stdout.strip()
    if not identity:
        raise RenderBlocked('LibreOffice did not report its exact version')
    subprocess.run([soffice, '-env:UserInstallation=' + profile, '--headless',
                    '--convert-to', 'pdf', '--outdir', str(pdf.parent), str(source)],
                   capture_output=True, timeout=timeout, check=True)
    # Recorded only when missing, so page evidence from complete installations stays comparable.
    return {'version': identity, **({'math': False} if _lacks_math(soffice) else {})}


def _font_paths():
    suffixes = {'.ttf', '.ttc', '.otf', '.otc', '.fon', '.pfb', '.pfa', '.woff', '.woff2'}
    home = Path.home()
    if os.name != 'nt' and shutil.which('fc-list'):
        result = subprocess.run(['fc-list', '--format', '%{file}\\n'], capture_output=True, text=True,
                                timeout=30, check=True)
        return {Path(name) for name in result.stdout.splitlines() if name}
    paths = set()
    if os.name == 'nt':
        import winreg

        windows = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts'
        roots = [windows, Path(os.environ.get('LOCALAPPDATA', home / 'AppData/Local')) / 'Microsoft/Windows/Fonts']
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(hive, r'SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts') as registry:
                    for index in range(winreg.QueryInfoKey(registry)[1]):
                        value = winreg.EnumValue(registry, index)[1]
                        if isinstance(value, str):
                            paths.add(windows / value)
            except FileNotFoundError:
                continue
    else:
        roots = [Path('/usr/share/fonts'), Path('/usr/local/share/fonts'), home / '.fonts',
                 home / '.local/share/fonts', Path('/System/Library/Fonts'), Path('/Library/Fonts'),
                 home / 'Library/Fonts']
    return paths | {p for root in roots for p in root.rglob('*') if p.suffix.lower() in suffixes}


def _font_fingerprint():
    fonts = digest()
    for path in sorted(_font_paths()):
        identity = sha256(path) if path.is_file() else '<missing>'
        fonts.update(f'{path.resolve()}\0{identity}\n'.encode('utf-8'))
    return fonts.hexdigest()


def _page_signature(pdf, index, page):
    """Hash a self-contained PDFium page and its resources, without the export time and random trailer IDs."""
    from io import BytesIO
    import pypdfium2 as pdfium
    try:
        with pdfium.PdfDocument.new() as one:
            one.import_pages(pdf, [index])
            stream = BytesIO()
            one.save(stream)
        body, sep, trailer = stream.getvalue().rpartition(b'trailer')
        if not sep:
            return None
        trailer = re.sub(rb'/ID\s*\[\s*<[A-Fa-f0-9]+>\s*<[A-Fa-f0-9]+>\s*\]', b'', trailer)
        # PDFium stamps the temporary document with the current second; that is not page content.
        body = re.sub(rb'/CreationDate\s*\(D:[^)]*\)', b'', body)
        geometry = repr((page.get_size(), page.get_bbox(), page.get_rotation())).encode()
        return digest(body + sep + trailer + geometry).hexdigest()
    except (AttributeError, ValueError, RuntimeError, OSError, TypeError):
        return None


def _pdf_pages(source, output, dpi, history=None, environment=None):
    import pypdfium2 as pdfium

    rows = []
    # Global optional content, forms and tagged render settings are not page-local.
    global_state = bool(re.search(rb'/(OCProperties|AcroForm|OutputIntents|Encrypt|ObjStm)\b', source.read_bytes()))
    with pdfium.PdfDocument(str(source)) as pdf:
        old = (history or {}).get('pages', [])
        compatible = (not global_state and history and history.get('environment') == environment
                      and history.get('schema_version') == 1 and history.get('status') == 'completed'
                      and history.get('page_count') == len(old) == len(pdf)
                      and all(isinstance(row, dict) and row.get('page_no') == n
                              for n, row in enumerate(old, 1)))
        for index in range(len(pdf)):
            with closing(pdf[index]) as page:
                with closing(page.get_textpage()) as textpage:
                    full_text = textpage.get_text_bounded()
                lines = [' '.join(line.split()) for line in full_text.splitlines() if line.strip()]
                rows.append({'page_no': index + 1,
                             'page_signature': None if global_state else _page_signature(pdf, index, page),
                             'start': digest('\n'.join(lines[:3]).encode('utf-8')).hexdigest(),
                             'end': digest('\n'.join(lines[-3:]).encode('utf-8')).hexdigest()})
        for index, row in enumerate(rows):
            if compatible:
                prior = old[index]
                if (row['page_signature'] and _approved(prior)
                        and all(value == prior.get(key) for key, value in row.items())
                        and all(key in prior for key in PAGE_FIELDS)
                        and (not index or rows[index-1]['end'] == old[index-1].get('end'))
                        and (index+1 == len(rows) or rows[index+1]['start'] == old[index+1].get('start'))):
                    row.update({k: prior[k] for k in PAGE_FIELDS})
                    row['skipped_raster'] = True
                    continue
            with closing(pdf[index]) as page:
                bitmap = page.render(scale=dpi / 72, rev_byteorder=True)
                try:
                    with bitmap.to_pil().convert('RGB') as rgb:
                        row.update(width=rgb.width, height=rgb.height, rgb_pixel_sha256=digest(rgb.tobytes()).hexdigest())
                        rgb.save(output / f'{index + 1:04d}.png', dpi=(dpi, dpi))
                finally:
                    bitmap.close()
    if not rows:
        raise RenderBlocked('The renderer produced no pages')
    return rows


def _page_key(row):
    return tuple(row.get(key) for key in PAGE_FIELDS[1:])


def _approved(row):
    return row.get('reviewed_by') == 'host_vision' and row.get('review_status') in ACCEPTED


def _reusable_pages(pages, history, environment):
    if (not history or history.get('schema_version') != 1 or history.get('environment') != environment
            or history.get('status') not in {'completed', 'awaiting_visual_review'}):
        return {}
    old = history.get('pages', [])
    if history.get('page_count') != len(old) or any(
            not isinstance(row, dict) or row.get('page_no') != number for number, row in enumerate(old, 1)):
        return {}
    same_count = len(old) == len(pages)
    old_keys = Counter(_page_key(row) for row in old)
    new_keys = Counter(_page_key(row) for row in pages)
    candidates = {}
    for index, (current, previous) in enumerate(zip(pages, old)):
        key = _page_key(current)
        if key != _page_key(previous):
            if not same_count:
                break
            continue
        # A pagination change only preserves a demonstrably unchanged prefix.
        if not same_count and (old_keys[key] != 1 or new_keys[key] != 1):
            break
        if not _approved(previous):
            continue
        before_ok = index == 0 or pages[index - 1]['end'] == old[index - 1].get('end')
        after_ok = (index == len(pages) - 1 and index == len(old) - 1
                    or (index + 1 < min(len(pages), len(old))
                        and pages[index + 1]['start'] == old[index + 1].get('start')))
        if before_ok and after_ok and current['start'] == previous.get('start') and current['end'] == previous.get('end'):
            candidates[current['page_no']] = previous
    return candidates


def structure_report(source):
    from lxml.etree import XMLSyntaxError
    from docx_audit import document_signature

    try:
        problems = document_signature(source)['problems']
    except (BadZipFile, KeyError, OSError, ValueError, XMLSyntaxError) as exc:
        problems = [str(exc)]
    return {'status': 'FAIL' if problems else 'PASS', 'problems': problems}


MISSING_MATH = ('本机 LibreOffice 未安装公式组件（libreoffice-math），页面中的公式会显示为空白。'
                '安装后重新渲染，或改用 Microsoft Word；不得把公式空白的页面判为通过。')


def _has_formulas(source):
    try:
        with ZipFile(source) as package:
            return b'<m:oMath' in package.read('word/document.xml')
    except (BadZipFile, KeyError, OSError):
        return True


def comparison_warnings(source):
    """Flag possible symbol-font substitution without changing the OMML or preview."""
    from lxml import etree
    try:
        with ZipFile(source) as package:
            root = etree.fromstring(package.read('word/document.xml'),
                                    parser=etree.XMLParser(resolve_entities=False, no_network=True))
    except (BadZipFile, KeyError, OSError, etree.XMLSyntaxError):
        return ['无法读取正文公式，请核对预览中的比较符号。']
    count = sum((el.text or '').count('>') + (el.text or '').count('<')
                for el in root.iter('{http://schemas.openxmlformats.org/officeDocument/2006/math}t'))
    return ([f'正文公式含 {count} 个大于号或小于号。LibreOffice 预览可能替换字形，请对照原式逐项检查。']
            if count else [])


def render_review(source, ledger, *, renderer=None, dpi=200, previous=None, timeout=180,
                  structure=None):
    """Fingerprint pages and render changed pages, persist a ledger, and expose full PNGs for pending pages."""
    started = time.monotonic()
    source, ledger = Path(source).resolve(), Path(ledger).resolve()
    if source == ledger:
        raise ValueError('Render ledger must be a separate JSON file')
    renderer = renderer or ('word' if os.name == 'nt' else 'libreoffice')
    if renderer not in {'word', 'libreoffice', 'pdf'} or type(dpi) is not int or not 72 <= dpi <= 600:
        raise ValueError('Choose word, libreoffice or pdf, and a DPI between 72 and 600')
    suffix = '.pdf' if renderer == 'pdf' else '.docx'
    if source.suffix.lower() != suffix:
        raise ValueError(f'{renderer} expects a {suffix} source')
    digest_before = sha256(source)
    history_path = Path(previous).resolve() if previous else ledger
    history = read_json(history_path) if history_path.is_file() else None
    structure = structure or ({'status': 'NOT_RUN', 'problems': []} if renderer == 'pdf' else structure_report(source))
    record = {'schema_version': 1, 'docx_sha256': digest_before if suffix == '.docx' else None,
              'input_sha256': digest_before, 'source': str(source), 'structure': structure,
              'status': 'BLOCKED', 'page_count': 0, 'pages': []}
    ledger.parent.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix='scan-render-', dir=ledger.parent) as temp_name:
            temporary = Path(temp_name)
            pdf = temporary / f'{source.stem}.pdf'
            if renderer == 'pdf':
                pdf, engine = source, {'version': 'PDF input'}
            else:
                export = _word_pdf if renderer == 'word' else _libreoffice_pdf
                engine = export(source, pdf, timeout)
                if not pdf.is_file():
                    raise RenderBlocked(f'{renderer} did not produce a PDF')
            import pypdfium2 as pdfium
            environment = {'renderer': renderer, **engine, 'fonts_sha256': _font_fingerprint(),
                           'pypdfium2': version('pypdfium2'), 'pdfium': str(pdfium.PDFIUM_INFO), 'dpi': dpi}
            if renderer == 'libreoffice':
                warnings = comparison_warnings(source)
                if engine.get('math') is False and _has_formulas(source):
                    warnings = [MISSING_MATH, *warnings]
                if warnings:
                    record['warnings'] = warnings
                    environment['comparison_review'] = 1
            pages = _pdf_pages(pdf, temporary, dpi, history, environment)
            record['rasterized_pages'] = sum(not row.get('skipped_raster') for row in pages)
            if sha256(source) != digest_before:
                raise RenderBlocked('Input changed while rendering')
            reused = _reusable_pages(pages, history, environment)
            pending_dir = ledger.with_name(f'{ledger.stem}-pages') / digest_before[:16]
            for page in pages:
                number = page['page_no']
                prior = reused.get(number)
                page.update(review_status='pending', reviewed_by=None)
                if prior:
                    page.update(review_status=prior['review_status'], reviewed_by=prior['reviewed_by'],
                                reused=True, notes=prior.get('notes', []))
                else:
                    pending_dir.mkdir(parents=True, exist_ok=True)
                    target = pending_dir / f'{number:04d}-{page["rgb_pixel_sha256"][:16]}.png'
                    # Copy into the review directory so Windows uses its inherited ACL.
                    with target.open('wb') as stream, (temporary / f'{number:04d}.png').open('rb') as original:
                        shutil.copyfileobj(original, stream)
                    page['path'] = str(target)
            record.update(environment=environment, page_count=len(pages), pages=pages,
                          status='awaiting_visual_review' if len(reused) != len(pages) else 'completed')
    except (ImportError, RenderBlocked, OSError, subprocess.SubprocessError, RuntimeError) as exc:
        record['reason'] = str(exc)
    if structure['status'] == 'FAIL' and record['status'] != 'BLOCKED':
        record['status'] = 'FAIL'
    record['elapsed_seconds'] = round(time.monotonic() - started, 4)
    replace_atomic(ledger, record)
    return record


def submit_reviews(ledger, reviews):
    from PIL import Image

    ledger = Path(ledger).resolve()
    record = read_json(ledger)
    if record['status'] not in {'awaiting_visual_review', 'completed'}:
        raise ValueError(f'Page review is not available in state {record["status"]}')
    if (sha256(record['source']) != record['input_sha256']
            or reviews.get('input_sha256') != record['input_sha256']
            or reviews.get('environment') != record['environment']):
        raise ValueError('Review source or environment does not match the current rendering')
    pages = {row['page_no']: row for row in record['pages']}
    rows = reviews.get('reviews')
    if not isinstance(rows, list) or not rows:
        raise ValueError('Page reviews must be a non-empty list')
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('Each review must be a page object')
        number = row.get('page_no')
        page = pages.get(number) if type(number) is int else None
        if not page or number in seen or _approved(page):
            raise ValueError(f'Page {number}: unknown, duplicated or already approved')
        if (row.get('reviewed_by') != 'host_vision'
                or row.get('review_status') not in ('pass', 'minor_issue', 'major_issue', 'unreliable')
                or not isinstance(row.get('notes'), list) or any(row.get(key) != page[key] for key in PAGE_FIELDS)):
            raise ValueError(f'Page {number}: review must match the rendered page and contain host_vision judgement and notes')
        with Image.open(page['path']) as png, png.convert('RGB') as rgb:
            if list(rgb.size) != [page['width'], page['height']] or digest(rgb.tobytes()).hexdigest() != page['rgb_pixel_sha256']:
                raise ValueError(f'Page {number}: review PNG changed on disk')
        seen.add(number)
        page.update({key: row[key] for key in ('review_status', 'reviewed_by', 'notes')})
    record['status'] = 'completed' if all(map(_approved, record['pages'])) else 'awaiting_visual_review'
    replace_atomic(ledger, record)
    return record


def review_template(record):
    return {**({'warnings': record['warnings']} if record.get('warnings') else {}),
            'input_sha256': record['input_sha256'], 'environment': record.get('environment'),
            'reviews': [dict({key: row[key] for key in PAGE_FIELDS}, review_status=None,
                             reviewed_by='host_vision', notes=[], path=row['path'])
                        for row in record['pages'] if not _approved(row)]}


def summary(record):
    return {'status': record['status'], 'page_count': record['page_count'],
            'reused_pages': [row['page_no'] for row in record['pages'] if row.get('reused')],
            'pending_page_files': [row['path'] for row in record['pages'] if not _approved(row)],
            'structure': record['structure']['status'],
            **({'warnings': record['warnings']} if record.get('warnings') else {}),
            **({'reason': record['reason']} if 'reason' in record else {})}


def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', nargs='?')
    parser.add_argument('--ledger', required=True)
    parser.add_argument('--renderer', choices=('word', 'libreoffice', 'pdf'))
    parser.add_argument('--dpi', type=int, default=200)
    parser.add_argument('--previous')
    parser.add_argument('--timeout', type=int, default=180)
    parser.add_argument('--reviews', help='JSON filled by the host after inspecting the pending PNGs')
    parser.add_argument('--template', help='Write the pending host review template')
    args = parser.parse_args()
    try:
        if args.reviews:
            record = submit_reviews(args.ledger, read_json(args.reviews))
        elif args.source:
            record = render_review(args.source, args.ledger, renderer=args.renderer, dpi=args.dpi,
                                   previous=args.previous, timeout=args.timeout)
        else:
            record = read_json(args.ledger)
        if args.template and record['pages']:
            replace_atomic(args.template, review_template(record))
        print(json.dumps(summary(record), ensure_ascii=False))
        return {'BLOCKED': 2, 'FAIL': 1}.get(record['status'], 0)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({'status': 'FAIL', 'reason': str(exc)}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    sys.exit(main())
