"""Summarize local pipeline counts and host usage from an explicitly provided JSONL log."""
import argparse
import json
import math
from pathlib import Path
import sys

from _common import read_json

UNAVAILABLE = 'UNAVAILABLE'
TOKEN_FIELDS = ('input_tokens', 'cached_input_tokens', 'uncached_input_tokens', 'output_tokens')


def _logs(path):
    with Path(path).open(encoding='utf-8-sig') as stream:
        for number, line in enumerate(stream, 1):
            if line.strip():
                try:
                    row = json.loads(line)
                except ValueError as exc:
                    raise ValueError(f'{path}:{number}: malformed JSONL') from exc
                if isinstance(row, dict):
                    yield row


def summarize_host(path, host, *, rows=None):
    if not path and rows is None:
        return dict.fromkeys((*TOKEN_FIELDS, 'model_calls', 'wall_seconds'), UNAVAILABLE)
    records, totals, durations = {}, {}, {}
    for row in (_logs(path) if rows is None else rows):
        if host == 'codex':
            payload = row.get('payload', {})
            if row.get('type') == 'event_msg' and payload.get('type') == 'token_count':
                cumulative = (payload.get('info') or {}).get('total_token_usage')
                if isinstance(cumulative, dict):
                    totals = cumulative
            continue
        message = row.get('message', {}) if host == 'claude' else row
        identifier = message.get('id' if host == 'claude' else 'request_id')
        usage = message.get('usage')
        if host == 'normalized' and identifier and 'seconds' in row:
            seconds = row['seconds']
            if type(seconds) not in (float, int) or not math.isfinite(seconds) or seconds < 0:
                raise ValueError('Invalid host duration')
            label = row.get('stage') or durations.get(identifier, ('model',))[0]
            durations[identifier] = (label, seconds)
            # Image calls may not return token counts. Include them without assuming zero.
            records.setdefault(identifier, {})
        if identifier and isinstance(usage, dict):
            records.setdefault(identifier, {}).update(usage)

    def normalized(usage):
        if host == 'claude':
            base = usage.get('input_tokens')
            read = usage.get('cache_read_input_tokens')
            created = usage.get('cache_creation_input_tokens')
            all_present = all(type(value) is int for value in (base, read, created))
            return {'input_tokens': base + read + created if all_present else UNAVAILABLE,
                    'cached_input_tokens': read,
                    'uncached_input_tokens': base + created if all_present else UNAVAILABLE,
                    'output_tokens': usage.get('output_tokens')}
        total, cached = usage.get('input_tokens'), usage.get('cached_input_tokens')
        return {'input_tokens': total, 'cached_input_tokens': cached,
                'uncached_input_tokens': total - cached
                if type(total) is int and type(cached) is int and total >= cached else UNAVAILABLE,
                'output_tokens': usage.get('output_tokens')}

    rows = [normalized(totals)] if host == 'codex' and totals else [normalized(usage) for usage in records.values()]
    result = {}
    for field in TOKEN_FIELDS:
        values = [row.get(field) for row in rows]
        result[field] = sum(values) if values and all(type(value) is int and value >= 0 for value in values) else UNAVAILABLE
    result['model_calls'] = len(records) if host != 'codex' and records else UNAVAILABLE
    if durations:
        stages = {}
        for label, seconds in durations.values():
            group = stages.setdefault(str(label), {'calls': 0, 'seconds': 0})
            group['calls'] += 1
            group['seconds'] += seconds
        result['host_stages'] = stages
    result['wall_seconds'] = UNAVAILABLE
    return result


def summarize_local(path):
    if not path:
        return UNAVAILABLE
    data = read_json(path)
    return {'commands': data['commands'], 'stages': data.get('stages', {}),
            'preview_hits': len(data.get('preview_hits', [])),
            'figure_render_attempts': len(data['render_attempts']),
            'figure_reuse_hits': len(data['reused_figures']),
            'unique_figure_images_sent_for_review': len(data['figure_view_files']),
            'unique_figure_svgs_exposed': len(data['figure_svgs']),
            'word_pages_decoded': sum(item['rendered_pages'] for item in data['word_renders']),
            'word_pages_pending_visual_review': sum(item['pending_pages'] for item in data['word_renders']),
            'counting': data['counting']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--local')
    parser.add_argument('--host-log')
    parser.add_argument('--host', choices=('normalized', 'codex', 'claude'), default='normalized')
    parser.add_argument('--cache', choices=('cold', 'warm', 'mixed', 'unknown'), required=True)
    parser.add_argument('--conditions', required=True, help='Input, model/configuration, hardware and scope')
    parser.add_argument('--wall-seconds', type=float, help='Externally measured end-to-end elapsed time')
    args = parser.parse_args()
    host_data = summarize_host(args.host_log, args.host)
    if args.wall_seconds is not None:
        if args.wall_seconds < 0:
            parser.error('--wall-seconds must be nonnegative')
        host_data['wall_seconds'] = args.wall_seconds
    counts = {
        'normalized': 'Distinct explicit request IDs. Use a log isolated to this evaluation.',
        'claude': 'Distinct assistant message IDs with usage. Cache creation is uncached input.',
        'codex': 'Latest cumulative session token snapshot. API call count requires explicit request-level evidence.',
    }
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    print(json.dumps({'conditions': args.conditions, 'cache': args.cache, 'host_counting': counts[args.host],
                      'host': host_data, 'local': summarize_local(args.local)}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
