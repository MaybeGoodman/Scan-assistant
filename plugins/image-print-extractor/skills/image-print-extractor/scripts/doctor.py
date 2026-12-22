"""Offline workflow diagnostics. Optional PNG verification uses the figure engine. No installs or network calls."""
import argparse
from importlib.util import find_spec
import json
import os
from pathlib import Path
import shutil
import sys


def diagnose(workflow, pdf=False, host_image='unknown', host_sample=None):
    # An offline declaration cannot prove the host actually returned an attachment.
    evidence = 'declared' if host_image != 'unknown' else 'unverified'
    if host_sample is not None:
        try:
            from figure_drawing import check_black_white
            check_black_white(Path(host_sample))
        except (ImportError, ValueError, OSError):
            host_image, evidence = 'unknown', 'invalid_attachment'
        else:
            host_image, evidence = 'available', 'readable_attachment'
    required = {
        'text': [], 'images': ['PIL', 'fontTools'], 'html': ['PIL', 'fontTools'],
        'docx': ['PIL', 'fontTools', 'pypdfium2', 'docx', 'lxml', 'latex2mathml'],
    }[workflow][:]
    if pdf:
        required += ['PIL', 'pypdfium2']
    missing = sorted({name for name in required if find_spec(name) is None})
    assets = Path(__file__).resolve().parents[1] / 'assets' / 'fonts'
    office = shutil.which('soffice') or shutil.which('libreoffice')
    if os.name == 'nt':
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r'Word.Application\CLSID'):
                office = 'Word registered (launch untested)'
        except OSError:
            pass
    return {'python': sys.executable, 'workflow': workflow, 'missing_dependencies': missing,
            'status': 'BLOCKED' if missing else 'ready', 'host_image': host_image, 'host_evidence': evidence,
            'verified_host_image': 'unknown' if host_image == 'available' and evidence == 'declared' else host_image,
            'bundled_fonts': sorted(f.name for f in assets.glob('*.ttf')),
            'office_detected': office, 'pdf_module': find_spec('pypdfium2') is not None,
            'svg_modules': all(find_spec(k) is not None for k in ('PIL', 'fontTools'))}


def guard_cli():
    """Give actionable diagnostics before importing the figure engine."""
    if len(sys.argv) < 2:
        return
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument('--format', default='images')
    parser.add_argument('--source', default='')
    args, _ = parser.parse_known_args()
    task = args.format if args.format in ('html', 'docx') else 'images'
    report = diagnose(task, args.source.lower().endswith('.pdf'))
    if report['missing_dependencies']:
        print(json.dumps(report))
        raise SystemExit(1)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workflow', choices=('text', 'images', 'html', 'docx'), default='text')
    parser.add_argument('--pdf', action='store_true')
    parser.add_argument('--host-image', choices=('available', 'unavailable', 'unknown'), default='unknown')
    parser.add_argument('--host-sample', help='Locally normalized PNG actually returned by this host')
    report = diagnose(**vars(parser.parse_args()))
    print(json.dumps(report, indent=2))
    sys.exit(int(report['status'] == 'BLOCKED'))
