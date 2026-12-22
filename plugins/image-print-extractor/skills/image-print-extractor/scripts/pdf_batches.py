"""Batch progress ledger for long PDFs: split pages, register host results, merge in page order.

This only organizes host-reviewed JSON; it performs no OCR, classification or text repair.
"""
import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import sys
from _common import read_json, replace_atomic, sha256, task_lock, write_new

MAX_BATCH_SIZE = 20
TASK_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}')


def inside(base, path):
    base, path = Path(base).resolve(), Path(path).resolve()
    if not path.is_relative_to(base):
        raise ValueError(f'文件必须位于进度文件目录内：{path}')
    return path.relative_to(base).as_posix()


def init(manifest, progress, *, batch_size=5, task_id='current-file'):
    manifest, progress = Path(manifest).resolve(), Path(progress).resolve()
    if progress.exists():
        raise FileExistsError(f'进度文件已存在：{progress}')
    if type(batch_size) is not int or not 1 <= batch_size <= MAX_BATCH_SIZE:
        raise ValueError(f'批次大小无效：{batch_size}，应为 1–{MAX_BATCH_SIZE}')
    if not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id):
        raise ValueError(f'任务标识无效：{task_id}')
    pages = read_json(manifest)
    selected = pages.get('selected_pages') or [entry['page'] for entry in pages.get('pages', [])]
    for key in ('source_page_count', 'source_sha256'):
        if key not in pages:
            raise ValueError(f'pages.json 缺少 {key}，请用 0.6.0 及以上的 prepare_pdf.py 重新生成')
    if not selected or selected != sorted(set(selected)):
        raise ValueError('pages.json 的 selected_pages 必须为非空升序页码')
    rendered = [entry['page'] for entry in pages.get('pages', [])]
    if rendered != selected:
        raise ValueError('pages.json 的 selected_pages 与已渲染页面不一致')
    state = {'schema_version': 1, 'task_id': task_id,
             'pages_manifest': os.path.relpath(manifest, progress.parent).replace(os.sep, '/'),
             'source_sha256': pages['source_sha256'], 'source_page_count': pages['source_page_count'],
             'selected_pages': selected, 'batch_size': batch_size,
             'batches': [{'batch': index + 1, 'pages': selected[start:start + batch_size], 'status': 'pending'}
                         for index, start in enumerate(range(0, len(selected), batch_size))]}
    write_new(progress, state)
    return state


def load(progress):
    state = read_json(progress)
    if state.get('schema_version') != 1 or not isinstance(state.get('batches'), list):
        raise ValueError('进度文件格式无效')
    return state


HANDOFF_KINDS = {'question', 'material', 'figure_group'}


def _handoff(state):
    return deepcopy(state.get('handoff_summary', {'open': [], 'committed_questions': [], 'pending_reviews': []}))


def _handoff_key(row):
    return row['kind'], row['id']


def _block_refs(item):
    return set(item.get('blocks', [])) | {ref for sub in item.get('subquestions', []) for ref in sub.get('blocks', [])}


def _update_handoff(state, entry, data):
    """Carry partial identifiers outside the immutable question/material index."""
    handoff = _handoff(state)
    payload = data.get('handoff', {})
    if not isinstance(payload, dict) or set(payload) - {'open', 'closed_figure_groups', 'pending_reviews'}:
        raise ValueError('handoff must contain only open, closed_figure_groups or pending_reviews')
    recent = handoff['open']
    if (payload or recent) and next(b for b in state['batches'] if b['status'] == 'pending') is not entry:
        raise ValueError('Batches with an open handoff must be submitted in page order')

    active = {_handoff_key(item): item for item in recent}
    current_blocks = {item['id'] for item in data['blocks'] if 'id' in item}
    closed = {}
    for field, kind in (('questions', 'question'), ('materials', 'material')):
        for item in data.get(field, []):
            key = kind, item[f'{kind}_id']
            if key in active and not set(active[key]['block_ids']) <= _block_refs(item):
                raise ValueError(f'{key[1]} closure must reference all blocks of its earlier batches')
            active.pop(key, None)
            closed[key] = item
    group_ids = payload.get('closed_figure_groups', [])
    if not isinstance(group_ids, list) or any(not isinstance(group, str) for group in group_ids):
        raise ValueError('closed_figure_groups must be a list of figure group IDs')
    if group_ids:
        groups = {item.get('figure_group_id') for item in data.get('figures', [])}
        for group in group_ids:
            key = ('figure_group', group)
            if key not in active or group not in groups:
                raise ValueError(f'{group}: closing batch must own the combined figure group')
            closed[key] = active.pop(key)
    updates = payload.get('open', [])
    if not isinstance(updates, list):
        raise ValueError('handoff.open must be a list')
    seen = set()
    for row in updates:
        if (not isinstance(row, dict) or row.get('kind') not in HANDOFF_KINDS
                or not isinstance(row.get('id'), str) or not row['id']
                or not isinstance(row.get('block_ids'), list) or not row['block_ids']
                or any(not isinstance(ref, str) for ref in row['block_ids'])
                or not isinstance(row.get('tail_context'), str) or len(row['tail_context']) > 500):
            raise ValueError('Open handoff rows need kind, id, block_ids and tail_context (up to 500 characters)')
        key = _handoff_key(row)
        previous = active.get(key, {})
        refs = previous.get('block_ids', [])
        if key in seen or key in closed or not set(row['block_ids']) <= current_blocks | set(refs):
            raise ValueError(f'{key[1]}: duplicate, closed, or refers to unregistered continuation blocks')
        if row['kind'] == 'question' and row['id'] in handoff['committed_questions']:
            raise ValueError(f'{key[1]}: a committed question cannot be reopened')
        seen.add(key)
        active[key] = {'kind': row['kind'], 'id': row['id'],
                       'block_ids': list(dict.fromkeys([*refs, *row['block_ids']])),
                       'tail_context': row['tail_context']}
    if entry is state['batches'][-1] and active:
        raise ValueError('Close all cross-batch questions, materials and figure groups before committing the last batch')
    reviews = payload.get('pending_reviews', handoff['pending_reviews'])
    if not isinstance(reviews, list) or any(not isinstance(item, str) for item in reviews):
        raise ValueError('handoff.pending_reviews must be a list of IDs')
    return {'open': list(active.values()), 'pending_reviews': list(dict.fromkeys(reviews)),
            'committed_questions': list(dict.fromkeys([*handoff['committed_questions'],
                                                       *(name for kind, name in closed if kind == 'question')]))}


def status(progress):
    state = load(progress)
    done = [b for b in state['batches'] if b['status'] == 'done']
    pending = [b for b in state['batches'] if b['status'] != 'done']
    next_batch = {'batch': pending[0]['batch'], 'pages': pending[0]['pages']} if pending else None
    return {'task_id': state['task_id'],
            'handoff_summary': {**_handoff(state), 'next_pages': next_batch['pages'] if next_batch else []},
            'done_pages': sum(len(b['pages']) for b in done),
            'total_pages': len(state['selected_pages']),
            'done_batches': [b['batch'] for b in done],
            'next_batch': next_batch,
            'complete': not pending}


def image_ids(blocks):
    return [b['figure_id'] for b in blocks if isinstance(b, dict) and b.get('type') == 'image' and 'figure_id' in b]


def commit(progress, batch, blocks_file):
    progress = Path(progress).resolve()
    if not progress.is_file():
        raise FileNotFoundError(progress)
    with task_lock(progress.with_suffix('.lock')):
        return _commit(progress, batch, Path(blocks_file).resolve())


def _commit(progress, batch, blocks_file):
    state = load(progress)
    relative = inside(progress.parent, blocks_file)
    entry = next((b for b in state['batches'] if b['batch'] == batch), None)
    if entry is None:
        raise ValueError(f'第 {batch} 批不存在')
    if entry['status'] != 'pending':
        raise ValueError(f'第 {batch} 批已提交；如需更正，请人工确认后处理，不要重复提交')
    data = read_json(blocks_file)
    if data.get('batch') != batch or data.get('pages') != entry['pages']:
        raise ValueError(f'第 {batch} 批的 batch/pages 与进度记录 {entry["pages"]} 不一致')
    blocks, figures = data.get('blocks'), data.get('figures', [])
    if not isinstance(blocks, list) or not blocks:
        raise ValueError(f'第 {batch} 批 blocks 必须为非空列表')
    if not all(isinstance(b, dict) for b in blocks):
        raise ValueError(f'第 {batch} 批 blocks 中每项必须是对象')
    if not isinstance(figures, list) or not all(isinstance(f, dict) for f in figures):
        raise ValueError(f'第 {batch} 批 figures 必须为对象列表')
    for figure in figures:
        if figure.get('source_page') not in entry['pages']:
            raise ValueError(f'第 {batch} 批图片 {figure.get("figure_id")} 的 source_page 不属于本批页码')
    for index, block in enumerate(blocks):
        if index and block.get('join_previous'):
            raise ValueError(f'第 {batch} 批 blocks[{index}]：join_previous 只能用于批次首个 block')
    if batch == state['batches'][0]['batch'] and blocks[0].get('join_previous'):
        raise ValueError('第 1 批不能使用 join_previous')
    for key, id_key in (('questions', 'question_id'), ('materials', 'material_id')):
        values = data.get(key, [])
        if not isinstance(values, list) or not all(isinstance(v, dict) and isinstance(v.get(id_key), str)
                                                   and v[id_key] for v in values):
            raise ValueError(f'第 {batch} 批 {key} 必须是带非空 {id_key} 的对象列表')
        ids = [v[id_key] for v in values]
        if len(set(ids)) != len(ids):
            raise ValueError(f'第 {batch} 批 {key} 中 {id_key} 重复')
    block_figures = image_ids(blocks)
    listed = [f.get('figure_id') for f in figures]
    if sorted(block_figures) != sorted(listed) or len(set(listed)) != len(listed):
        raise ValueError(f'第 {batch} 批：带 figure_id 的 image 块与 figures 必须一一对应')
    state['handoff_summary'] = _update_handoff(state, entry, data)
    entry.update(status='done', blocks_file=relative, blocks_sha256=sha256(blocks_file))
    replace_atomic(progress, state)
    return entry


def as_runs(block):
    if 'runs' in block:
        return deepcopy(block['runs'])
    return [{'type': 'text', 'text': block.get('text', '')}]


def merge(progress, output):
    progress, output = Path(progress).resolve(), Path(output).resolve()
    state = load(progress)
    if output.parent != progress.parent:
        raise ValueError('合并输出必须与进度文件位于同一目录，以保持图片相对路径')
    unfinished = [b['batch'] for b in state['batches'] if b['status'] != 'done']
    if unfinished:
        raise ValueError(f'仍有未完成批次：{unfinished}')
    blocks, figures, owners, joined_ids = [], [], {}, {}
    index_layers = {'questions': ({}, 'question_id'), 'materials': ({}, 'material_id')}
    for entry in state['batches']:
        path = progress.parent / entry['blocks_file']
        if sha256(path) != entry['blocks_sha256']:
            raise ValueError(f'第 {entry["batch"]} 批文件在提交后被修改：{entry["blocks_file"]}')
        data = read_json(path)
        # F07: the V1 question/material index travels with the blocks. A question spanning
        # batches may be declared in any of them, but every declaration must be identical.
        for key, (merged, id_key) in index_layers.items():
            for item in data.get(key, []) or []:
                known = merged.get(item[id_key])
                if known is None:
                    merged[item[id_key]] = {'value': deepcopy(item), 'batches': [entry['batch']]}
                elif known['value'] != item:
                    raise ValueError(f'{key} 中 {item[id_key]} 在第 {known["batches"][0]} 批与第 {entry["batch"]} 批'
                                     '的声明不一致，请人工确认题目边界后统一')
                else:
                    known['batches'].append(entry['batch'])
        for index, block in enumerate(deepcopy(data['blocks'])):
            if block.pop('join_previous', False):
                previous = blocks[-1] if blocks else None
                if not previous or previous.get('type') != 'text' or block.get('type') != 'text':
                    raise ValueError(f'第 {entry["batch"]} 批 join_previous：前后两块都必须是 text')
                if 'selection' in previous and 'selection' in block and previous['selection'] != block['selection']:
                    raise ValueError(f'第 {entry["batch"]} 批 join_previous：两块的 selection 不一致')
                selection = previous.get('selection', block.get('selection'))
                runs = as_runs(previous) + as_runs(block)
                previous.pop('text', None)
                previous['runs'] = runs
                if selection is not None:
                    previous['selection'] = selection
                if 'id' in block and 'id' in previous:
                    if block['id'] in owners or block['id'] in joined_ids:
                        raise ValueError(f'block id 冲突：{block["id"]}')
                    joined_ids[block['id']] = previous['id']
                    owners[block['id']] = entry['batch']
                continue
            if 'id' in block:
                if block['id'] in joined_ids:
                    raise ValueError(f'block id 冲突：{block["id"]}')
                if block['id'] in owners:
                    raise ValueError(f'block id 冲突：{block["id"]}（第 {owners[block["id"]]} 批与第 {entry["batch"]} 批）')
                owners[block['id']] = entry['batch']
            blocks.append(block)
        figures.extend(deepcopy(data.get('figures', [])))
    result = {'blocks': blocks,
              # Lets pipeline.py prove the candidates came from a complete batch run of this PDF.
              'provenance': {'tool': 'pdf_batches', 'schema_version': 1, 'progress': progress.name,
                             'progress_sha256': sha256(progress), 'source_sha256': state['source_sha256'],
                             'source_page_count': state['source_page_count'],
                             'selected_pages': list(state['selected_pages'])}}
    if figures:
        result['figure_task'] = {'schema_version': 1, 'task_id': state['task_id'],
                                 'page_count': state['source_page_count'], 'scan_complete': True,
                                 'figures': figures}
    pages = {b['batch']: b['pages'] for b in state['batches']}
    for key, (merged, _) in index_layers.items():
        if not merged:
            continue
        values = []
        for record in merged.values():
            value = record['value']
            if key == 'questions' and 'source_spans' not in value:
                # Which batches (and their original pages) hold each of the question's blocks.
                refs = list(value.get('blocks', []) or [])
                for sub in value.get('subquestions', []) or []:
                    refs += sub.get('blocks', []) or []
                spans = {}
                for block_id in refs:
                    if block_id in owners:
                        spans.setdefault(owners[block_id], []).append(block_id)
                value['source_spans'] = [
                    {'batch': n, 'pages': pages[n], 'blocks': list(dict.fromkeys(joined_ids.get(ref, ref) for ref in ids))}
                    for n, ids in sorted(spans.items())
                ]
            for item in (value, *value.get('subquestions', [])):
                if 'blocks' in item:
                    item['blocks'] = list(dict.fromkeys(joined_ids.get(ref, ref) for ref in item['blocks']))
            values.append(value)
        result[key] = values
    if 'questions' in result or 'materials' in result:
        # Structural check only (references, order, ownership). Missing references stay in the
        # document as review items so delivery is a draft and generation is blocked until fixed.
        from questions import validate_questions
        missing = validate_questions(result)
        if missing:
            result['index_check'] = {'missing_blocks': missing,
                                     'note': '题目或材料引用的块不在已合并批次中（可能缺页或题目被页范围切断）'}
    if output.exists():
        # Repeating a finished merge after an interruption is harmless; anything else is not ours to replace.
        try:
            same = read_json(output) == result
        except ValueError:
            same = False
        if not same:
            raise FileExistsError(f'输出已存在：{output}')
        return result
    write_new(output, result)
    return result


def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('init')
    p.add_argument('manifest', help='pages.json from prepare_pdf.py')
    p.add_argument('--progress', required=True)
    p.add_argument('--batch-size', type=int, default=5)
    p.add_argument('--task-id', default='current-file')
    p = sub.add_parser('status')
    p.add_argument('progress')
    p = sub.add_parser('commit')
    p.add_argument('progress')
    p.add_argument('--batch', type=int, required=True)
    p.add_argument('--blocks', required=True)
    p = sub.add_parser('merge')
    p.add_argument('progress')
    p.add_argument('--output', required=True)
    args = parser.parse_args()
    try:
        if args.command == 'init':
            result = init(args.manifest, args.progress, batch_size=args.batch_size, task_id=args.task_id)
            result = status(args.progress)
        elif args.command == 'status':
            result = status(args.progress)
        elif args.command == 'commit':
            commit(args.progress, args.batch, args.blocks)
            result = status(args.progress)
        else:
            merge(args.progress, args.output)
            result = {'output': args.output, 'complete': True}
    except (ValueError, FileExistsError, OSError, KeyError) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False))
        sys.exit(1)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
