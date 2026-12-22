"""Opt-in, run-local instrumentation. Never serialize host text, file names or review notes."""
from contextvars import ContextVar
from functools import wraps
from time import monotonic
import sys

from _common import read_json, replace_atomic

_active = ContextVar('exam_trace', default=None)
ACTIONS = {
    'source_unclear': '复核原页或补充清晰来源',
    'host_unavailable': '核对宿主能力及已选回退方案',
    'request_unknown': '先查询原请求，避免盲目重发',
    'attachment_missing': '核实返回附件与本地绑定',
    'data_conflict': '比对题设、数据与连接关系',
    'collision': '调整有冲突的局部标注或线条',
    'blank_ink': '检查保护框及答题区域',
    'review_rejected': '按复核项局部返修',
    'export_error': '检查导出环境与文档结构',
    'missing': '回到原页核对漏项',
    'association': '复核题号、页码与子图关联',
    'other': '查看本地台账定位原因',
}


def classify(reason):
    message = str(reason).lower()
    for code, words in (
        ('blank_ink', ('protected blank', 'blank region')),
        ('source_unclear', ('cannot be reliably', 'uncertain', '模糊')),
        ('host_unavailable', ('tool_unavailable', '宿主无可用')),
        ('attachment_missing', ('host attachment', 'no such file', 'not found', 'missing file', 'does not exist', '不存在文件')),
        ('collision', ('collision', 'overlap', '净空', '重叠', 'clear label', 'registration', '遮挡')),
        ('data_conflict', ('contradict', 'mismatch', 'differs', 'key point', '关键数据', '连接', '不一致')),
        ('review_rejected', ('visual review', 'review submission')),
    ):
        if any(word in message for word in words):
            return code
    return 'other'


def observe(command_fn):
    @wraps(command_fn)
    def wrapped(run, state, *args, **kwargs):
        if not state.get('options', {}).get('trace_figures'):
            return command_fn(run, state, *args, **kwargs)
        token = _active.set({'events': []})
        try:
            return command_fn(run, state, *args, **kwargs)
        finally:
            _active.reset(token)
    return wrapped


def timed(stage):
    """Capture actual work, including failed attempts, not carried-forward validated rows."""
    def decorate(fn):
        @wraps(fn)
        def wrapped(item, record, *args, **kwargs):
            trace = _active.get()
            if trace is None:
                return fn(item, record, *args, **kwargs)
            figure = item if stage == 'compose' else args[0]
            field = 'composite_attempts' if stage == 'compose' else 'attempts'
            before = len(record.get(field, []))
            start = monotonic()
            try:
                return fn(item, record, *args, **kwargs)
            finally:
                rows = record.get(field, [])
                if len(rows) > before or sys.exc_info()[0] is not None:
                    trace['events'].append(dict(stage=stage, figure_id=figure['figure_id'],
                                                subfigure_id=None if item is figure else item.get('subfigure_id'),
                                                attempt=len(rows) if len(rows) > before else before+1,
                                                seconds=round(monotonic()-start, 6)))
        return wrapped
    return decorate


def planned(document, decision):
    trace = _active.get()
    if trace is None:
        return
    for fig in document['figure_task']['figures']:
        for obj in [fig, *fig.get('subfigures', [])]:
            sid = None if obj is fig else obj.get('subfigure_id')
            fid = fig['figure_id']
            key = fid + ':' + sid if sid else fid
            method = decision['drawing_plan'].get(key, {}).get('preferred', decision['image_mode'])
            trace['events'].append(dict(stage='plan', figure_id=fid, subfigure_id=sid,
                                        page=fig['source_page'], kind=obj['figure_type'], method=method))


def _snapshot(group, obj, fallback):
    is_group = obj.get('is_group')
    rows = obj.get('composite_attempts' if is_group else 'attempts', [])
    entry = rows[-1] if rows else {}
    result = obj.get('state', 'pending')
    code = None
    if result in ('failed', 'needs_retry'):
        code = classify(entry.get('error') or obj.get('reason'))
    partial = bool(entry.get('partial_fallbacks') or entry.get('contains_original_fallback'))
    method = entry.get('drawing_method') or ('composite' if is_group else None)
    return dict(stage='outcome', figure_id=group['figure_id'], subfigure_id=None if obj is group else obj.get('subfigure_id'),
                page=group['source_page'], parent_key=block_key(group['parent_block_id']),
                kind=obj.get('figure_type', group['figure_type']),
                attempt=entry.get('attempt', 0), method=method, result=result,
                validation=entry.get('validation_status'), reason=code,
                fallback=bool(fallback or partial),
                reused=bool(entry.get('reused') or obj.get('reused')),
                preview_hit=bool(entry.get('preview_reused')))


def record(run, state, command, current, elapsed):
    """Store state changes atomically. An instrumentation failure must not trigger a redraw."""
    trace = _active.get()
    if trace is None:
        return
    try:
        path = run.work/'figure-events.json'
        data = read_json(path) if path.exists() else dict(schema_version=1, run_id=state['run_id'],
                                                         parent_run_id=state.get('parent_run_id'),
                                                         inventory=state['options'].get('exam_inventory'), commands=[])
        if data['run_id'] != state['run_id'] or data['schema_version'] != 1:
            raise ValueError('Incompatible trace')
        last = {(e['figure_id'], e['subfigure_id']): e for cmd in data['commands']
                for e in cmd['events'] if e['stage'] == 'outcome'}
        events = trace['events']
        if current:
            for fig in current['records']:
                for obj in [fig, *fig.get('subfigures', [])]:
                    row = _snapshot(fig, obj, obj is fig and fig['figure_id'] in state.get('fallback_figures', []))
                    if row != last.get((row['figure_id'], row['subfigure_id'])):
                        events.append(row)
        error = None
        if state.get('error') or state.get('status') == 'render_blocked':
            error = ('export_error' if state.get('step') in ('export','render') or command == 'render'
                     else classify(state.get('error', {}).get('message')))
        data['commands'].append(dict(command=command, status=state['status'], reason=error,
                                     seconds=round(elapsed, 6), events=events))
        replace_atomic(path, data)
    except Exception as exc:
        print('Figure trace incomplete: ' + type(exc).__name__, file=sys.stderr)


def inventory(data, source_hash, page_count=None):
    """Freeze the independently reviewed denominator before examining pipeline results."""
    import re
    if not isinstance(data, dict) or data.get('source_sha256') != source_hash or not source_hash:
        raise ValueError('Inventory does not match source')
    if data.get('scope') not in ('sample', 'full') or not isinstance(data.get('items'), list):
        raise ValueError('Inventory requires scope and items')
    ids, items = set(), []
    for raw in data['items']:
        if not isinstance(raw, dict) or any(not isinstance(raw.get(k), str)
                                            for k in ('figure_id', 'question', 'kind', 'expected')):
            raise ValueError('Invalid inventory item')
        fid, page = raw['figure_id'], raw.get('page')
        subs = raw.get('subfigures', [])
        if (not isinstance(subs, list) or any(not isinstance(v, str) or not re.fullmatch(
                r'[A-Za-z][A-Za-z0-9_-]{0,63}', v) for v in [fid, *subs])
                or len(set(subs)) != len(subs) or fid in ids):
            raise ValueError('Invalid or duplicate inventory identifier')
        ids.add(fid)
        if (type(page) is not int or page < 1 or (page_count and page > page_count)
                or not re.fullmatch(r'[A-Za-z0-9_-]{1,32}', raw['question'])
                or not re.fullmatch(r'[a-z_]{1,32}', raw['kind'])
                or raw['expected'] not in ('redraw', 'photo', 'table', 'handwriting', 'blank', 'ignore', 'review')):
            raise ValueError('Invalid inventory metadata')
        item = {k: raw[k] for k in ('figure_id','page','question','kind','expected')}
        item['subfigures'] = subs
        if 'parent_block_id' in raw:
            item['parent_key'] = block_key(raw['parent_block_id'])
        items.append(item)
    return dict(scope=data['scope'], items=items)


def block_key(value):
    from hashlib import sha256
    return sha256(str(value).encode('utf8')).hexdigest()
