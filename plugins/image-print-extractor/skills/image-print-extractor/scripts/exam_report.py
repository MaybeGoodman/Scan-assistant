"""Read-only P2.1 reporting over a local pipeline trace and optional isolated host receipts."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
import math
from pathlib import Path

from _common import read_json
from exam_trace import ACTIONS
from usage_metrics import _logs, summarize_host, summarize_local, UNAVAILABLE


HOST_METHODS = {'generative', 'hybrid', 'host_image_generation'}
SUCCESS_STATUSES = {'ok', 'completed', 'success'}


def verified_first_pass(local_first, images, needs_host, unassigned_images):
    """True / False / UNAVAILABLE; missing evidence is not zero retries."""
    if not local_first:
        return False
    # Separate request IDs represent separate calls, even if misnumbered.
    if (len(images) > 1 or any((r['attempt'] or 0) > 1 or r['status'] == 'failed'
                              for r in images)):
        return False
    if not images:
        return UNAVAILABLE if needs_host or unassigned_images else True
    receipt = images[0]
    if (unassigned_images or receipt['attempt'] != 1 or
            receipt['status'] not in SUCCESS_STATUSES or receipt['failed']):
        return UNAVAILABLE
    return True


def all_verified(values):
    """A known failure wins; otherwise an unknown child makes the group unknown."""
    if any(v is False for v in values):
        return False
    return UNAVAILABLE if any(v == UNAVAILABLE for v in values) else True


def key(row):
    fid, sid = row['figure_id'], row.get('subfigure_id')
    return f'{fid}:{sid}' if sid else fid


def host_receipts(path, run_id, known):
    """Join explicit request IDs once. Never split shared token counts between figures."""
    requests = {}
    if path:
        for row in _logs(path):
            if row.get('run_id') != run_id:
                raise ValueError('Use an isolated normalized host log with matching run_id')
            rid = row.get('request_id')
            if not isinstance(rid, str) or not rid:
                raise ValueError('Missing request_id')
            current = requests.setdefault(rid, dict(request_id=rid, usage={}, figures=set()))
            figures = row.get('figures', [])
            if not isinstance(figures, list) or any(fid not in known for fid in figures):
                raise ValueError('Unknown figure association')
            current['figures'].update(figures)
            if 'usage' in row and not isinstance(row['usage'], dict):
                raise ValueError('Invalid usage')
            if row.get('status') in ('ok', 'completed', 'success'):
                current.pop('reason', None)
            current['usage'].update(row.get('usage', {}))
            for field in ('stage', 'attempt', 'status', 'seconds', 'reason', 'cost', 'currency'):
                if field in row:
                    if field in ('attempt','stage','currency') and field in current and current[field] != row[field]:
                        raise ValueError('Conflicting request identity')
                    current[field] = row[field]
            if current.get('stage','model') not in ('model','read','host_image','review','human_wait','image_wait'):
                raise ValueError('Unknown host stage')
            if 'attempt' in current and (type(current['attempt']) is not int or current['attempt'] < 1):
                raise ValueError('Invalid attempt')
            for field in ('cost','seconds'):
                if field in current and (type(current[field]) not in (float,int)
                                         or not math.isfinite(current[field]) or current[field] < 0):
                    raise ValueError('Invalid request measurement')
    calls, waits, links, problems = [], Counter(), defaultdict(list), []
    for rid, row in requests.items():
        stage = row.get('stage','model')
        if stage in ('human_wait', 'image_wait'):
            if 'seconds' not in row:
                raise ValueError('Wait duration required')
            waits[stage] += row['seconds']
            continue
        calls.append(row)
        link = dict(request=sha256(rid.encode()).hexdigest(), stage=stage, attempt=row.get('attempt'),
                    shared=len(row['figures']) > 1, seconds=row.get('seconds', UNAVAILABLE))
        code = row.get('reason')
        if row.get('status') in ('unknown','timeout'):
            code = 'request_unknown'
        elif row.get('status') == 'failed' and not code:
            code = 'other'
        link['failed'] = bool(code)
        link['status'] = row.get('status') if row.get('status') in (
            'ok', 'completed', 'success', 'failed', 'timeout', 'unknown') else UNAVAILABLE
        if code:
            code = code if code in ACTIONS else 'other'
            problems.append(dict(**link, figures=sorted(row['figures']), reason=code, action=ACTIONS[code]))
        for label in row['figures']:
            links[label].append(link)
    totals = summarize_host(None, 'normalized', rows=calls)
    totals['wait_seconds'] = {k: waits.get(k, UNAVAILABLE) for k in ('human_wait','image_wait')}
    totals['image_calls'] = (sum(c.get('stage') == 'host_image' for c in calls)
                             if calls and all('stage' in c for c in calls) else UNAVAILABLE)
    totals['cost'] = UNAVAILABLE
    if calls and all('cost' in c and c.get('currency') in ('USD','CNY','JPY','EUR') for c in calls):
        costs = Counter()
        for c in calls:
            costs[c['currency']] += c['cost']
        totals['cost'] = {k: round(v, 8) for k, v in costs.items()}
    for group in totals.get('host_stages', {}).values():
        group['timed_calls'] = group['calls']
    for row in calls:
        if 'seconds' not in row:
            group = totals.setdefault('host_stages', {}).setdefault(
                row.get('stage', 'model'), dict(calls=0, timed_calls=0))
            group['calls'] += 1
            group['seconds'] = UNAVAILABLE
    totals['issues'] = problems
    totals['unassigned'] = sum(not c['figures'] for c in calls) if calls else UNAVAILABLE
    unassigned_images = sum(c.get('stage') == 'host_image' and not c['figures'] for c in calls)
    totals['unassigned_image_calls'] = (unassigned_images if unassigned_images or
                                        (calls and all('stage' in c for c in calls)) else UNAVAILABLE)
    totals['slowest_requests'] = [
        dict(request=sha256(c['request_id'].encode()).hexdigest(), figures=sorted(c['figures']),
             stage=c.get('stage', 'model'), seconds=c['seconds'])
        for c in sorted((c for c in calls if 'seconds' in c), key=lambda c: -c['seconds'])[:5]]
    return totals, links


def summarize(trace, host_log=None, wall_seconds=None):
    if trace.get('schema_version') != 1 or not trace['commands']:
        raise ValueError('Unsupported or empty trace')
    if wall_seconds is not None and (not math.isfinite(wall_seconds) or wall_seconds < 0):
        raise ValueError('Invalid wall duration')
    manifest = trace.get('inventory') or {}
    expected = {r['figure_id']: r for r in manifest.get('items', [])}
    history, timing, plans = defaultdict(list), Counter(), {}
    failures, command_errors, retries = [], [], Counter()
    for command in trace['commands']:
        if command.get('reason'):
            command_errors.append(dict(command=command['command'], reason=command['reason'],
                                       action=ACTIONS[command['reason']]))
        for event in command['events']:
            label = key(event)
            if event['stage'] == 'plan':
                plans[label] = event
            elif event['stage'] in ('candidate','compose'):
                timing[label] += event['seconds']
                if event['attempt'] > 1:
                    retries[label] += 1
            elif event['stage'] == 'outcome':
                history[label].append(event)
                if event.get('reason'):
                    failures.append(dict(id=label, attempt=event['attempt'], reason=event['reason'],
                                         action=ACTIONS[event['reason']]))
    required = {fid: [f'{fid}:{sid}' for sid in item['subfigures']]
                for fid,item in expected.items() if item['expected'] == 'redraw'}
    children = {label for group in required.values() for label in group}
    labels = set(history) | set(timing) | set(plans) | set(expected) | children
    host, links = host_receipts(host_log, trace['run_id'], labels)
    actual_children = defaultdict(set)
    for label in history:
        if ':' in label:
            actual_children[label.split(':')[0]].add(label)
    unassigned_images = host['unassigned_image_calls'] not in (0, UNAVAILABLE)
    rows = {}
    for label in sorted(labels):
        fid = label.split(':')[0]
        item = expected.get(fid, {})
        seen = history.get(label, [])
        last = seen[-1] if seen else {}
        plan = plans.get(label, {})
        problem = None
        if label in required or label in children:
            if not seen or last.get('result') == 'ignored':
                problem = 'missing'
            elif (item['page'] != last['page'] or
                  ('parent_key' in item and item['parent_key'] != last.get('parent_key'))):
                problem = 'association'
        if problem:
            failures.append(dict(id=label, attempt=last.get('attempt',0), reason=problem, action=ACTIONS[problem]))
        passed = (not problem and last.get('result') == 'validated' and not last.get('fallback')
                  and last.get('validation') in ('pass', 'minor_issue'))
        images = [r for r in links.get(label, []) if r['stage'] == 'host_image']
        host_retries = (sum(r['attempt'] > 1 for r in images)
                        if images and not unassigned_images and all(r['attempt'] is not None for r in images)
                        else UNAVAILABLE)
        local_first = bool(passed and last.get('attempt') == 1 and not last.get('reused')
                           and not retries[label] and not any(e.get('reason') for e in seen))
        # A composite's method describes its children, not another host call.
        # Verify each required child individually; a parent receipt is not proof
        # of an unlinked child's generation.
        composite = bool(required.get(label) or actual_children.get(label))
        needs_host = not composite and (plan.get('method') in HOST_METHODS or
                                       any(e.get('method') in HOST_METHODS for e in seen))
        # Receipts explicitly attributed to both parent and children must not
        # make one legitimate request per child look like a parent retry.
        child_requests = {r['request'] for child in actual_children.get(label, ())
                          for r in links.get(child, ()) if r['stage'] == 'host_image'}
        first_images = [r for r in images if r['request'] not in child_requests]
        first = verified_first_pass(local_first, first_images, needs_host, unassigned_images)
        rows[label] = dict(id=label, question=item.get('question'), page=last.get('page',item.get('page')),
                           kind=last.get('kind',item.get('kind')), expected=item.get('expected'),
                           preview_hit=bool(last.get('preview_hit')),
                           planned=plan.get('method'), actual=last.get('method'), result=problem or last.get('result'),
                           local_seconds=round(timing[label],6) if label in timing else UNAVAILABLE,
                           host_retries=host_retries,
                           retries=retries[label], fallback=bool(last.get('fallback')), reused=bool(last.get('reused')),
                           passed=bool(passed), local_first_pass=local_first, first_pass=first,
                           requests=links.get(label, []))
    for fid, group in required.items():
        same = actual_children[fid] == set(group)
        if actual_children[fid] - set(group):
            failures.append(dict(id=fid, reason='association', action=ACTIONS['association']))
        for metric in ('passed', 'local_first_pass'):
            rows[fid][metric] &= same and all(rows[label][metric] for label in group)
        rows[fid]['first_pass'] = (all_verified([rows[fid]['first_pass'],
                                               *(rows[label]['first_pass'] for label in group)])
                                   if same else False)
        rows[fid]['fallback'] |= any(rows[label]['fallback'] for label in group)
    # Observations-only reports lack a frozen denominator, but any observed
    # children's unknown/failed status must still propagate to the parent.
    for fid, group in actual_children.items():
        if fid in required or fid not in rows or not group:
            continue
        for metric in ('passed', 'local_first_pass'):
            rows[fid][metric] &= all(rows[label][metric] for label in group)
        rows[fid]['first_pass'] = all_verified([rows[fid]['first_pass'],
                                               *(rows[label]['first_pass'] for label in group)])
        rows[fid]['fallback'] |= any(rows[label]['fallback'] for label in group)
    for issue in failures:
        issue.update(page=rows[issue['id']]['page'], question=rows[issue['id']]['question'])

    def stats(keys):
        keys = list(keys)
        local_first = sum(rows[k]['local_first_pass'] for k in keys)
        first = sum(rows[k]['first_pass'] is True for k in keys)
        unknown = sum(rows[k]['first_pass'] == UNAVAILABLE for k in keys)
        return dict(expected=len(keys), local_first_pass=local_first,
                    local_first_pass_rate=round(local_first/len(keys), 4) if keys else UNAVAILABLE,
                    first_pass=first, first_pass_unknown=unknown,
                    first_pass_rate=round(first/len(keys), 4) if keys and not unknown else UNAVAILABLE,
                    first_pass_lower_bound=round(first/len(keys), 4) if keys else UNAVAILABLE,
                    local_seconds=round(sum(timing[k] for k in keys), 6) if any(k in timing for k in keys) else UNAVAILABLE,
                    retries=sum(retries[k] for k in keys),
                    passed=sum(rows[k]['passed'] for k in keys),
                    fallback=sum(rows[k]['fallback'] for k in keys),
                    missing=sum(rows[k]['result']=='missing' for k in keys))

    kinds = defaultdict(list)
    for fid in required:
        kinds[expected[fid]['kind']].append(fid)
    return dict(outcomes=dict(Counter(r['result'] for r in rows.values() if ':' not in r['id'] and r['result'])),
                run_id=trace['run_id'], parent_run_id=trace.get('parent_run_id'),
                scope=manifest.get('scope','observations_only'), status=trace['commands'][-1]['status'],
                wall_seconds=wall_seconds if wall_seconds is not None else UNAVAILABLE,
                command_seconds=round(sum(c['seconds'] for c in trace['commands']),6),
                host=host, groups=stats(required) if manifest else UNAVAILABLE,
                subfigures=stats(children) if manifest else UNAVAILABLE,
                by_kind={kind:stats(ids) for kind,ids in kinds.items()},
                slowest_local=[k for k,_ in timing.most_common(5)], most_retried=[k for k,_ in retries.most_common(5)],
                outside_inventory=sorted(set(history) - set(expected) - children) if manifest else UNAVAILABLE,
                command_errors=command_errors, failures=failures, figures=list(rows.values()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work', type=Path, help='One pipeline run work directory')
    parser.add_argument('--host-log', help='Normalized JSONL for this run only')
    parser.add_argument('--wall-seconds', type=float)
    args = parser.parse_args()
    path = args.work/'figure-events.json'
    local = summarize_local(args.work/'metrics.json')
    if path.exists():
        result = summarize(read_json(path), args.host_log, args.wall_seconds)
    else:
        if args.host_log:
            parser.error('Missing trace. Use usage_metrics.py for legacy host logs')
        result = dict(scope='legacy', groups=UNAVAILABLE, figures=UNAVAILABLE)
    print(json.dumps(dict(result, local=local), ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
