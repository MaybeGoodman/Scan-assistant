"""Replay the private 1.3.0 acceptance fixture without changing the input directory."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys
from zipfile import ZipFile

from lxml import etree

SCRIPTS = Path(__file__).resolve().parents[1] / 'plugins/image-print-extractor/skills/image-print-extractor/scripts'
sys.path.insert(0, str(SCRIPTS))

from _common import replace_atomic, sha256
from docx_audit import compare_signatures, consistency, document_signature
from docx_render_review import render_review
from export_docx import export_docx

HASHES = {
    'r3.figures-reviewed.json': '7273dd83e0dee4afc603f5309d797069308f6632a74fdc63e166f9c1474ea8f9',
    'paper-verified.docx': '24bab20b000baeda3de83a81473dfd3b1e38054ff76c36a2550035819e9bf6ac',
    'print-extract-final.docx': '7c527b2c9022524e7b05e2bc992d6264423582e236f69aa960881ec3d198c641',
    'print-extract-final.pdf': 'b52cc36e2bd98337609f33d3550c55cdb02af76add19c69466f91f5b232cc1d5',
}
PDF_HASH = '86facb512be730b2f3dee56d52d372fae4f945d57511eeba7a96ce19e0f576c3'
W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'


def remove_title_border(source, output):
    with ZipFile(source) as original, ZipFile(output, 'x') as edited:
        for member in original.infolist():
            content = original.read(member)
            if member.filename == 'word/styles.xml':
                root = etree.fromstring(content)
                borders = root.xpath('./w:style[@w:styleId="Title"]/w:pPr/w:pBdr', namespaces={'w': W})
                if len(borders) != 1:
                    raise ValueError('The reference formatting step expects exactly one Title border')
                border = borders[0]
                border.getparent().remove(border)
                content = etree.tostring(root, xml_declaration=True, encoding='UTF-8', standalone=True)
            edited.writestr(member, content)


def pixel_rows(record):
    return [(row['width'], row['height'], row['rgb_pixel_sha256']) for row in record['pages']]


def main():
    from _common import read_json
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('fixture', type=Path)
    parser.add_argument('--source-pdf', type=Path,
                        help='Optional path to 测试-1.pdf; verified against PDF_HASH when provided')
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--skip-render', action='store_true', help='Run the independent OOXML check only')
    args = parser.parse_args()
    fixture, output = args.fixture.resolve(), args.output.resolve()
    if output.is_relative_to(fixture):
        raise ValueError('Keep replay outputs outside the fixed evidence directory')
    if args.source_pdf is not None and sha256(args.source_pdf) != PDF_HASH:
        raise ValueError('Source PDF hash mismatch')
    for name, expected in HASHES.items():
        if sha256(fixture / name) != expected:
            raise ValueError(f'Fixture hash mismatch: {name}')
    output.mkdir(parents=True, exist_ok=False)
    text = fixture / 'r3.figures-reviewed.json'
    native = output / 'paper-verified.docx'
    export_docx(text, native, output_mode='original', word_confirmed=True)
    report = {'native_json': consistency(native, read_json(text), source=text),
              'native_baseline': compare_signatures(document_signature(native),
                                                    document_signature(fixture / native.name))}
    shutil.copyfile(fixture / 'format_paper.py', output / 'format_paper.py')
    subprocess.run([sys.executable, str(output / 'format_paper.py')], cwd=output, check=True)
    final = output / 'print-extract-final.docx'
    remove_title_border(output / 'print-extract.docx', final)
    report['formatted_baseline'] = compare_signatures(document_signature(final), document_signature(fixture / final.name))
    with ZipFile(final) as candidate, ZipFile(fixture / final.name) as baseline:
        report['formatted_layout_xml_equal'] = {
            part: etree.tostring(etree.fromstring(candidate.read(part)), method='c14n')
            == etree.tostring(etree.fromstring(baseline.read(part)), method='c14n')
            for part in ('word/document.xml', 'word/styles.xml')
        }
    report['pixels'] = {'status': 'NOT_RUN'}
    if not args.skip_render:
        candidate = render_review(final, output / 'candidate.render-review.json', renderer='word')
        reference = render_review(fixture / final.name, output / 'baseline.render-review.json', renderer='word')
        if candidate['status'] == 'BLOCKED' or reference['status'] == 'BLOCKED':
            report['pixels'] = {'status': 'BLOCKED', 'reason': candidate.get('reason') or reference.get('reason')}
        else:
            archive = render_review(fixture / 'print-extract-final.pdf', output / 'archive.render-review.json', renderer='pdf')
            ok = (candidate['environment'] == reference['environment']
                  and pixel_rows(candidate) == pixel_rows(reference) == pixel_rows(archive)
                  and len(candidate['pages']) == 10)
            report['pixels'] = {'status': 'PASS' if ok else 'FAIL', 'candidate_pages': len(candidate['pages']),
                                'baseline_pages': len(reference['pages']), 'archived_pages': len(archive['pages']),
                                'environment': candidate['environment']}
    replace_atomic(output / 'acceptance.json', report)
    print(json.dumps({key: value.get('ok', value) for key, value in report.items()}, ensure_ascii=False, default=str))
    return 0 if all(report[key]['ok'] for key in ('native_json', 'native_baseline', 'formatted_baseline')) and report['pixels']['status'] in {'PASS', 'NOT_RUN'} else 1


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    sys.exit(main())
