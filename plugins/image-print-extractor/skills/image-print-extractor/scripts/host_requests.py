"""Durable ledger for host image requests: register before the call, bind the returned file once, never resend blindly.

Optional and independent of pipeline.py, because hosts usually draw before the pipeline starts. This module never
contacts a host or an image service; it only records what the host did and checks the files it left behind.
It cannot make an external service exactly-once: when a request may have run, it stops and asks for evidence.
"""
import argparse
if __name__ == '__main__':
    from doctor import guard_cli
    guard_cli()

from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import uuid

from _common import local_path, read_json, replace_atomic, sha256, task_lock, write_new
from exam_trace import ACTIONS
from export_page import image_source
from figure_drawing import check_black_white, clean_scan_image
import figure_workflow as flow

LEDGER = 'figure-requests.json'
FOLDER = 'figure-requests'
OUTCOMES = ('failed', 'not_sent', 'no_attachment', 'abandoned')
MAX_REQUESTS = flow.MAX_ATTEMPTS
HOLD = {
    'request_unknown': '请求可能已执行。先按请求编号向宿主查询，或等迟到结果后 receive；确认结果前不要重发',
    'attachment_missing': '请求已返回但附件不在。先从宿主取回原文件再 receive；不要重发',
}


CLOSED = ('rejected', 'superseded', 'released')  # Per-target marks: this picture no longer answers for the figure.


def ledger_path(base):
    return Path(base).resolve() / LEDGER


def load(base):
    path = ledger_path(base)
    if not path.is_file():
        return {'schema_version': 1, 'operations': []}
    data = read_json(path)
    if data.get('schema_version') != 1 or not isinstance(data.get('operations'), list):
        raise ValueError('生图请求台账格式无效')
    return data


def _locked(base):
    return task_lock(ledger_path(base).with_suffix('.lock'))


def _save(base, data):
    replace_atomic(ledger_path(base), data, durable=True)


def _document(path):
    """Structural copy for planning; the caller's selection metadata and figure files stay untouched."""
    from pipeline import inline_figure_files
    path = Path(path).resolve()
    document = read_json(path)
    inline_figure_files(document, path.parent)

    def strip(item):
        item.pop('selection', None)
        for key in ('runs', 'cells'):
            for child in item.get(key, []) or []:
                strip(child)
    planned = deepcopy(document)
    for block in planned.get('blocks', []):
        strip(block)
    return document, planned, path.parent


def _items(document):
    for figure in document['figure_task']['figures']:
        for item in figure.get('subfigures') or [figure]:
            sid = item.get('subfigure_id')
            yield f'{figure["figure_id"]}:{sid}' if sid else figure['figure_id'], figure, item


def dependencies(figure, item, base, source_sha256, strategy):
    """Everything the background picture depends on. Labels, layout and precision layers are left out on purpose."""
    facts = dict(item.get('understanding') or {})
    background_only = bool(facts.get('overlay_facts'))
    if background_only:
        overlay = facts.pop('overlay_facts')
        for key in ('labels', 'arrows'):
            facts.pop(key, None)
        facts['overlay_objects'] = overlay.get('objects') if isinstance(overlay, dict) else None
    crop = sha256(image_source(base, item.get('source_path') or figure['source_path']))
    return {'crop_sha256': crop, 'background_only': background_only,
            'depends_sha256': flow.fingerprint({
                'source': source_sha256, 'page': figure['source_page'], 'figure': figure['figure_id'],
                'subfigure': item.get('subfigure_id'), 'crop': crop, 'type': item['figure_type'], 'facts': facts,
                'schematic': item.get('simple_schematic') is True, 'strategy': strategy,
                'background_only': background_only})}


def _jobs(planned, base, source_sha256, strategy, image_format):
    """Authorized host jobs only. A picture that is already attached is planned as if it were still missing."""
    planned = deepcopy(planned)
    for _, _, item in _items(planned):
        drawing = item.get('drawing') or {}
        if 'generated_png' in drawing:
            item['drawing'] = {}
    decision = flow.plan(planned, mode='redraw', redraw_strategy=strategy, image_format=image_format)
    wanted = {job['id']: job for job in decision.get('host_image_jobs', [])}
    return {target: dict(job=wanted[target],
                         **dependencies(figure, item, base, source_sha256, decision['redraw_strategy']))
            for target, figure, item in _items(planned) if target in wanted}


def _row_file(base, row):
    """The bound file if it is still the recorded one."""
    attachment = row.get('attachment')
    if not attachment:
        return None
    try:
        path = local_path(base, attachment['path'])
        return path if path.is_file() and sha256(path) == attachment['sha256'] else None
    except (ValueError, OSError):
        return None


def _history(data, source_sha256, target, depends):
    return [(op, op['targets'][target]) for op in data['operations']
            if op['source_sha256'] == source_sha256 and target in op['targets']
            and op['targets'][target]['depends_sha256'] == depends]


def decide(data, base, source_sha256, target, depends):
    """send / reuse / hold / exhausted for one target, judged only by recorded evidence."""
    history = _history(data, source_sha256, target, depends)
    for op, row in reversed(history):
        if any(row.get(mark) for mark in CLOSED):
            continue
        common = {'target': target, 'operation_id': op['operation_id'], 'attempt': op['attempt']}
        if row.get('attachment'):
            if _row_file(base, row):
                return {**common, 'action': 'reuse', 'generated_png': row['attachment']['path'],
                        'generated_sha256': row['attachment']['sha256']}
            return {**common, 'action': 'hold', 'reason': 'attachment_missing',
                    'next_action': HOLD['attachment_missing']}
        if op['status'] in ('sent', 'returned'):
            reason = 'request_unknown' if op['status'] == 'sent' else 'attachment_missing'
            return {**common, 'action': 'hold', 'reason': reason, 'save_as': row['save_as'],
                    'next_action': HOLD[reason]}
    version = max((op['task_version'] for op, _ in history), default=1)
    used = sum(op['task_version'] == version and op['status'] != 'not_sent' for op, _ in history)
    if used >= MAX_REQUESTS:
        return {'target': target, 'action': 'exhausted', 'attempt': used,
                'next_action': '已达请求上限；改用结构化场景，或写 tool_unavailable 按已选方式回退'}
    return {'target': target, 'action': 'send', 'attempt': used + 1, 'task_version': version}


def plan(source_json, source, *, strategy=None, image_format='auto'):
    """Read-only: which authorized jobs still need a request, and which already have usable evidence."""
    _, planned, base = _document(source_json)
    digest = sha256(source)
    data = load(base)
    rows = []
    for target, job in _jobs(planned, base, digest, strategy, image_format).items():
        rows.append({**decide(data, base, digest, target, job['depends_sha256']),
                     **{key: job['job'][key] for key in ('source', 'check_capability', 'background_only', 'verify',
                                                         'facts')}})
    return {'jobs': rows, 'to_send': [row['target'] for row in rows if row['action'] == 'send']}


def _reject(data, base, source_sha256, target, depends, state_path, repair):
    """Another picture is due only when a saved review of this very picture says so."""
    from pipeline import load_run
    run, state = load_run(state_path)
    if run.base != Path(base).resolve() or state['inputs'].get('source_sha256') != source_sha256:
        raise ValueError('复核台账属于其他任务')
    ledger = read_json(local_path(run.base, state['files']['reviewed_ledger']))
    fid, _, sid = target.partition(':')
    group = next((r for r in ledger['records'] if r['figure_id'] == fid), None)
    record = group and (next((s for s in group.get('subfigures', []) if s['subfigure_id'] == sid), None) if sid else group)
    if not record or not record.get('attempts'):
        raise ValueError(f'{target}: 复核台账中没有该图的候选')
    seen = record['attempts'][-1].get('background_sha256')
    for op, row in reversed(_history(data, source_sha256, target, depends)):
        if row.get('attachment', {}).get('sha256') == seen and not row.get('rejected'):
            if repair:
                if state['status'] != 'completed':
                    raise ValueError(f'{target}: 只有已完成的任务可以发起返修请求')
            elif state['status'] != 'needs_retry' or not {target, fid} & set(state.get('needs_retry', [])):
                raise ValueError(f'{target}: 该附件未被复核驳回，不能重新请求')
            row['rejected'] = 'repair' if repair else 'review'
            return op['task_version'] + bool(repair)
    raise ValueError(f'{target}: 复核的底图与已绑定附件不一致')


def send(source_json, source, targets, *, strategy=None, image_format='auto', rejected_by=None, repair=False):
    """Persist the intent for ONE host call immediately before making it. Registers nothing unless every target may go."""
    if not targets or len(set(targets)) != len(targets):
        raise ValueError('至少指定一个目标，且不能重复')
    _, planned, base = _document(source_json)
    digest = sha256(source)
    jobs = _jobs(planned, base, digest, strategy, image_format)
    unknown = [target for target in targets if target not in jobs]
    if unknown:
        raise ValueError(f'{unknown} 不在当前已授权的宿主生图计划中')
    with _locked(base):
        data = load(base)
        versions = []
        decisions = [decide(data, base, digest, target, jobs[target]['depends_sha256']) for target in targets]
        # After an interruption the replacement may already be registered; never open a second one beside it.
        if rejected_by and not any(row['action'] == 'hold' for row in decisions):
            versions = [_reject(data, base, digest, target, jobs[target]['depends_sha256'], rejected_by, repair)
                        for target in targets]
            decisions = [decide(data, base, digest, target, jobs[target]['depends_sha256']) for target in targets]
        if repair and versions:
            decisions = [{'target': target, 'action': 'send', 'attempt': 1, 'task_version': version}
                         for target, version in zip(targets, versions)]
        if any(row['action'] != 'send' for row in decisions):
            return {'action': 'blocked' if any(row['action'] != 'reuse' for row in decisions) else 'reuse',
                    'targets': decisions}
        operation = uuid.uuid4().hex[:12]
        (base / FOLDER).mkdir(exist_ok=True)
        entry = {'operation_id': operation, 'source_sha256': digest,
                 'task_id': planned['figure_task']['task_id'],
                 'task_version': max(row['task_version'] for row in decisions),
                 'attempt': max(row['attempt'] for row in decisions), 'status': 'sent', 'targets': {
                     target: {'depends_sha256': jobs[target]['depends_sha256'],
                              'crop_sha256': jobs[target]['crop_sha256'],
                              'background_only': jobs[target]['background_only'],
                              'save_as': f'{FOLDER}/{operation}-{target.replace(":", "__")}.png'}
                     for target in targets}}
        data['operations'].append(entry)
        _save(base, data)
    return {'action': 'send', 'operation_id': operation, 'attempt': entry['attempt'],
            'save_as': {target: row['save_as'] for target, row in entry['targets'].items()},
            'next_action': '现在只调用一次宿主生图；把返回文件存到 save_as，再运行 receive'}


def _find(data, operation):
    for op in data['operations']:
        if op['operation_id'] == operation:
            return op
    raise ValueError('没有这个请求登记，不能归并到当前任务')


def _name_request(data, op, request_id):
    if request_id is None:
        return
    if not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 200:
        raise ValueError('request_id 无效')
    if op.get('request_id') not in (None, request_id):
        raise ValueError('该登记已有另一个请求编号，回执不属于这次请求')
    if any(other is not op and other.get('request_id') == request_id for other in data['operations']):
        raise ValueError('该请求编号已属于另一条登记')
    op['request_id'] = request_id


def _raw_path(target):
    return target.with_name(target.stem + '.raw')


def _normalize(path, target):
    """Write the black/white PNG beside the untouched original, in an order that survives a kill."""
    temporary = target.with_name(f'{target.stem}.{os.getpid()}.tmp.png')
    try:
        clean_scan_image(path, temporary, mode='generated', overwrite=True)
        if path == target:
            os.replace(path, _raw_path(target))
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def _inspect(base, path, row):
    base, path = Path(base).resolve(), Path(path)
    resolved = (path if path.is_absolute() else base / path).resolve()
    if not resolved.is_relative_to(base):
        raise ValueError('附件必须位于任务目录内')
    relative = resolved.relative_to(base).as_posix()
    image_source(base, relative)
    try:
        check_black_white(resolved)  # Decodes every pixel, so truncated files fail here.
    except (OSError, SyntaxError) as exc:
        raise ValueError(f'附件损坏：{exc}') from exc
    digest = sha256(resolved)
    if digest == row['crop_sha256']:
        raise ValueError('附件是原图裁片，不是生成图')
    from PIL import Image
    with Image.open(resolved) as image:
        size = list(image.size)
    return {'path': relative, 'sha256': digest, 'size': size}


def _attach(data, base, op, target, path, normalize):
    row = op['targets'][target]
    expected = local_path(base, row['save_as'])
    path = Path(path) if path else expected
    path = (path if path.is_absolute() else Path(base) / path).resolve()
    if not path.is_relative_to(Path(base).resolve()):
        raise ValueError('附件必须位于任务目录内')
    raw = _raw_path(expected)
    if path == expected and not path.exists() and raw.is_file():
        path = _normalize(raw, expected)  # Killed between the two renames.
    if not path.is_file():
        raise ValueError(f'{target}: 附件不存在')
    before = sha256(path)
    bound = row.get('attachment')
    if bound and before in (bound['sha256'], bound.get('raw_sha256')) and _row_file(base, row):
        return 'already_recorded'
    if bound and _row_file(base, row):
        raise ValueError(f'{target}: 该请求已绑定另一个附件，不能替换')
    if normalize:
        try:
            check_black_white(path)
        except (ValueError, OSError, SyntaxError):
            path = _normalize(path, expected)
    found = _inspect(base, path, row)
    if found['sha256'] != before:
        found['raw_sha256'] = before
    if bound and bound['sha256'] != found['sha256']:
        raise ValueError(f'{target}: 该请求已绑定另一个附件，不能替换')
    for other in data['operations']:
        for name, item in other['targets'].items():
            if (other is not op or name != target) and item.get('attachment', {}).get('sha256') == found['sha256'] \
                    and (other['source_sha256'], name) != (op['source_sha256'], target):
                raise ValueError(f'{target}: 该文件已绑定到 {name}，疑似错图')
    row['attachment'] = found
    return 'recorded'


def receive(base, operation, *, files=None, request_id=None, normalize=False, seconds=None):
    """Bind returned pictures to their registration. Repeated, partial and late results are applied once."""
    base = Path(base).resolve()
    with _locked(base):
        data = load(base)
        op = _find(data, operation)
        files = dict(files or {})
        if set(files) - set(op['targets']):
            raise ValueError('附件目标不属于这次请求')
        targets = list(files) or list(op['targets'])
        _name_request(data, op, request_id)
        if seconds is not None:
            if type(seconds) not in (int, float) or not 0 <= seconds < float('inf'):
                raise ValueError('seconds 无效')
            op['seconds'] = seconds
        results = {}
        for target in targets:
            results[target] = _attach(data, base, op, target, files.get(target), normalize)
        for target in targets:
            row = op['targets'][target]
            if op['status'] in ('failed', 'not_sent', 'abandoned') or row.get('released'):
                # A result that arrives after the request was written off proves that it did run.
                op['late_result'] = True
                if any(other is not op and other['status'] in ('sent', 'returned') for other, _ in _history(
                        data, op['source_sha256'], target, row['depends_sha256'])):
                    row['superseded'] = True
                row.pop('released', None)
        op['status'] = 'returned'
        op.pop('reason', None)
        _save(base, data)
        return {'operation_id': operation, 'status': op['status'], 'results': results,
                'drawings': {t: {'generated_png': op['targets'][t]['attachment']['path'],
                                 'generated_sha256': op['targets'][t]['attachment']['sha256']} for t in targets}}


def settle(base, operation, outcome, *, by, note, request_id=None, reason=None):
    """Record what a host query or the user established about a request that produced no usable file."""
    if outcome not in OUTCOMES or by not in ('host', 'user') or not isinstance(note, str) or not note.strip():
        raise ValueError('须写明 outcome、by（host 或 user）和依据 note')
    if outcome == 'abandoned' and by != 'user':
        raise ValueError('结果未知时，只有用户明确同意承担可能的重复费用才能放弃原请求')
    if reason is not None and reason not in ACTIONS:
        raise ValueError('未知的失败原因代码')
    base = Path(base).resolve()
    with _locked(base):
        data = load(base)
        op = _find(data, operation)
        status = 'returned' if outcome == 'no_attachment' else outcome
        if op.get('settled_as') == outcome:
            return {'operation_id': operation, 'status': op['status'], 'results': 'already_recorded'}
        lost = [row for row in op['targets'].values() if not _row_file(base, row)]
        if (not lost or op['status'] not in ('sent', 'returned')
                or (len(lost) < len(op['targets']) or any(row.get('attachment') for row in lost))
                and outcome != 'abandoned'):
            raise ValueError(f'该请求状态为 {op["status"]}，不能改记为 {outcome}')
        if outcome == 'abandoned':
            for row in lost:
                row['released'] = True
            if len(lost) < len(op['targets']):
                status = op['status']  # Its other pictures stay valid.
        _name_request(data, op, request_id)
        op.update(status=status, settled_as=outcome, settled_by=by, note=note.strip()[:200])
        if reason:
            op['reason'] = reason
        _save(base, data)
    return {'operation_id': operation, 'status': status, 'results': 'recorded'}


def reconcile(base, *, normalize=False):
    """After an interruption: bind files that landed before the ledger was updated. Never sends anything."""
    base = Path(base).resolve()
    bound, rejected = [], []
    if not ledger_path(base).is_file():
        return {'bound': bound, 'rejected': rejected, **overview(base)}
    for op in load(base)['operations']:
        if op['status'] not in ('sent', 'returned'):
            continue
        for target, row in op['targets'].items():
            expected = local_path(base, row['save_as'])
            if row.get('attachment') or not (expected.is_file() or _raw_path(expected).is_file()):
                continue
            try:
                receive(base, op['operation_id'], files={target: expected}, normalize=normalize)
                bound.append(target)
            except (ValueError, OSError) as exc:
                rejected.append({'target': target, 'operation_id': op['operation_id'], 'reason': str(exc)})
    return {'bound': bound, 'rejected': rejected, **overview(base)}


def bind(source_json, source, output, *, strategy=None, image_format='auto'):
    """Write a copy of the candidates in which every verified, still-valid picture is attached."""
    document, planned, base = _document(source_json)
    output = Path(output).resolve()
    if output.parent != base:
        raise ValueError('输出须与 candidates 位于同一目录，以保持图片相对路径')
    digest, data = sha256(source), load(base)
    jobs = _jobs(planned, base, digest, strategy, image_format)
    attached, waiting = [], []
    for target, _, item in _items(document):
        if target not in jobs:
            continue
        row = decide(data, base, digest, target, jobs[target]['depends_sha256'])
        if row['action'] != 'reuse':
            waiting.append(row)
            continue
        drawing = item.setdefault('drawing', {})
        if drawing.get('generated_sha256', row['generated_sha256']) != row['generated_sha256']:
            drawing.pop('overlay', None)  # The old layer was registered on another background.
        drawing.update(generated_png=row['generated_png'], generated_sha256=row['generated_sha256'])
        attached.append(target)
    if output.exists():
        if read_json(output) != document:
            raise FileExistsError(str(output))
    else:
        write_new(output, document)
    return {'output': str(output), 'attached': attached, 'waiting': waiting}


def _figure_states(base):
    """Review state of each bound picture, looked up by digest in the newest saved figure ledgers."""
    found = {}
    for path in sorted(Path(base).glob('*-work/*.state.json'), key=lambda p: p.stat().st_mtime):
        try:
            state = read_json(path)
            files = state['files']
            name = files.get('ledger') if state['status'] == 'awaiting_review' else files.get('reviewed_ledger')
            records = read_json(local_path(base, name))['records'] if name else []
        except (OSError, ValueError, KeyError, TypeError):
            continue
        for record in records:
            for item in record.get('subfigures') or [record]:
                digest = (item.get('attempts') or [{}])[-1].get('background_sha256')
                if digest:
                    found[digest] = item['state']
    return found


def overview(base):
    """Read-only summary for `pipeline.py resume`: open questions first, no prompts, texts or image data."""
    base = Path(base).resolve()
    data = load(base)
    states = _figure_states(base) if data['operations'] else {}
    stage_of = {'awaiting_validation': 'awaiting_review', 'validated': 'completed', 'needs_retry': 'rejected',
                'failed': 'rejected'}
    rows = []
    for op in data['operations']:
        for target, row in op['targets'].items():
            next_action = None
            if row.get('attachment') and _row_file(base, row):
                stage = 'rejected' if row.get('rejected') else 'superseded' if row.get('superseded') else \
                    stage_of.get(states.get(row['attachment']['sha256']), 'attachment_verified')
            elif row.get('released'):
                stage = 'abandoned'
            elif row.get('attachment') or op['status'] == 'returned':
                stage, next_action = 'attachment_missing', HOLD['attachment_missing']
            elif op['status'] == 'sent':
                landed = local_path(base, row['save_as'])
                stage = 'request_unknown'
                next_action = ('文件已在 save_as，运行 host_requests.py reconcile 核验并登记'
                               if landed.is_file() or _raw_path(landed).is_file() else HOLD['request_unknown'])
            else:
                stage = op['status']
            rows.append({'target': target, 'operation_id': op['operation_id'], 'attempt': op['attempt'],
                         'stage': stage, **({'next_action': next_action} if next_action else {}),
                         **({'save_as': row['save_as']} if stage in ('request_unknown', 'attachment_missing') else {})})
    counted = [op for op in data['operations'] if op['status'] != 'not_sent']
    return {'requests': rows, 'request_count': len(counted),
            'unknown_requests': sum(op['status'] in ('sent', 'abandoned') for op in counted)}


def receipts(base, run_id, source_sha256=None):
    """JSONL rows for exam_report.py. Without the host's own request id the outcome stays unknown there."""
    rows = []
    for op in load(base)['operations']:
        if op['status'] == 'not_sent' or source_sha256 not in (None, op['source_sha256']):
            continue
        done = op['status'] == 'returned' and all(row.get('attachment') for row in op['targets'].values())
        status = 'failed' if op['status'] == 'failed' else 'ok' if done and op.get('request_id') else 'unknown'
        rows.append({'run_id': run_id, 'request_id': op.get('request_id') or f'local-{op["operation_id"]}',
                     'stage': 'host_image', 'attempt': op['attempt'], 'figures': sorted(op['targets']),
                     'status': status, **{key: op[key] for key in ('seconds', 'reason') if key in op}})
    return rows


def _pairs(values):
    result = {}
    for value in values or []:
        target, sep, path = value.partition('=')
        if not sep or not target or not path or target in result:
            raise ValueError('--file 格式为 <figure_id[:subfigure_id]>=<任务目录内的文件>，且不可重复')
        result[target] = path
    return result


def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('plan', 'send', 'bind'):
        p = sub.add_parser(name)
        p.add_argument('candidates', help='Figure source or candidates JSON; its folder is the task folder')
        p.add_argument('--source', required=True, help='Original attachment')
        p.add_argument('--redraw-strategy', dest='strategy', choices=flow.STRATEGIES)
        p.add_argument('--image-format', choices=('auto', *flow.IMAGE_FORMATS), default='auto')
        if name == 'send':
            p.add_argument('--target', action='append', required=True, help='Repeat when ONE call returns several figures')
            p.add_argument('--rejected-by', help='State file whose saved review rejected the bound picture')
            p.add_argument('--repair', action='store_true', help='The user asked to redraw a figure of a completed run')
        elif name == 'bind':
            p.add_argument('--output', required=True)
    for name in ('receive', 'settle', 'reconcile', 'status', 'receipts'):
        p = sub.add_parser(name)
        p.add_argument('directory', help='Task folder')
        if name in ('receive', 'settle'):
            p.add_argument('--operation', required=True)
            p.add_argument('--request-id', help="The host's own request id, if it exposes one")
        if name in ('receive', 'reconcile'):
            p.add_argument('--normalize', action='store_true', help='Convert the returned picture to a black/white PNG')
        if name == 'receive':
            p.add_argument('--file', action='append', help='<target>=<file>; defaults to every save_as path')
            p.add_argument('--seconds', type=float)
        elif name == 'settle':
            p.add_argument('--outcome', choices=OUTCOMES, required=True)
            p.add_argument('--by', choices=('host', 'user'), required=True)
            p.add_argument('--note', required=True, help='How this was established; no prompts or personal data')
            p.add_argument('--reason', choices=sorted(ACTIONS))
        elif name == 'receipts':
            p.add_argument('--run-id', required=True)
    args = parser.parse_args()
    try:
        if args.command in ('plan', 'send', 'bind'):
            options = dict(strategy=args.strategy, image_format=args.image_format)
            if args.command == 'plan':
                result = plan(args.candidates, args.source, **options)
            elif args.command == 'send':
                if args.repair and not args.rejected_by:
                    raise ValueError('--repair 须同时用 --rejected-by 指定已完成任务的状态文件')
                result = send(args.candidates, args.source, args.target, rejected_by=args.rejected_by,
                              repair=args.repair, **options)
            else:
                result = bind(args.candidates, args.source, args.output, **options)
        elif args.command == 'receive':
            result = receive(args.directory, args.operation, files=_pairs(args.file), request_id=args.request_id,
                             normalize=args.normalize, seconds=args.seconds)
        elif args.command == 'settle':
            result = settle(args.directory, args.operation, args.outcome, by=args.by, note=args.note,
                            request_id=args.request_id, reason=args.reason)
        elif args.command == 'reconcile':
            result = reconcile(args.directory, normalize=args.normalize)
        elif args.command == 'receipts':
            for row in receipts(args.directory, args.run_id):
                print(json.dumps(row, ensure_ascii=False))
            return
        else:
            result = overview(args.directory)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(json.dumps({'status': 'error', 'error': str(exc)}, ensure_ascii=False))
        sys.exit(1)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
