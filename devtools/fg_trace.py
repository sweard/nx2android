"""Summarize a single DM_VK_FG_TRACE run. Input and CSV times are nanoseconds."""
import argparse
import csv
import math
import re
from collections import Counter, defaultdict
from itertools import groupby
from pathlib import Path


FIELDS = {
    'source': 'job game entry capped ready pushed cpu pq_wait',
    'replay': 'job game queued taken work replaycpu',
    'host': 'game entered perf qlock qcall drain submits',
    'fill': 'game ready_host queue filled',
    'graph': 'game pair idle pack fence htp_wait inference',
    'send': 'seq swap game gen refresh period start acquire acquired begin end lock submit submitted present returned want timing result fixed',
    'gpu': 'seq span done deviation',
    'show': 'seq actual earliest margin',
}

# Accept complete records from both generations. Partial extensions indicate a
# truncated log line and would otherwise look like zero wait time.
EXTRA = {
    'source': 'previous pre_cpu guest sync pending',
    'replay': 'jobs first_q first_start first_end last_q last_start last_end',
    'host': 'first_submit last_submit recorder',
}


def read_trace(lines):
    """Async NVN jobs acquire a game ticket on replay. Each image then has its own Vulkan ID."""
    groups = defaultdict(dict)
    for number, line in enumerate(lines, 1):
        match = re.search(r'\bfgtrace (\w+) (.*)', line)
        if not match or match[1] not in FIELDS:
            continue
        kind, text = match.groups()
        data = {k: int(v) for k, v in re.findall(r'(\w+)=(-?\d+)', text)}
        extra = set(EXTRA.get(kind, '').split())
        if not all(k in data for k in FIELDS[kind].split()) or (extra & data.keys() and not extra <= data.keys()):
            raise ValueError(f'incomplete {kind} on line {number}')
        key = data.get('seq', data.get('game'))
        if kind == 'source' and data['job']:
            kind, key = 'async', data['job']
        if groups[kind].setdefault(key, data) != data:
            raise ValueError(f'conflicting {kind} on line {number}, use one process per log')
    if not groups['send']:
        raise ValueError('no fgtrace send lines')
    # Submissions are serialized. Feedback and fence retirements may be out of order.
    rows = []
    for seq, row in groups['send'].items():
        game = row['game']
        replay = groups['replay'].get(game)
        if replay:
            source = groups['async'].get(replay['job'])
            if source:
                row.update(source)
            row.update(replay)  # replace the pending game=0 with the replay ticket
        else:
            row.update(groups['source'].get(game, {}))
        for kind in ('host', 'fill', 'graph'):
            row.update(groups[kind].get(game, {}))
        for kind in ('show', 'gpu'):
            row.update(groups[kind].get(seq, {}))
        rows.append(row)
    return rows


def panel(row):
    hz = 1e9 / row['refresh'] if row['refresh'] else 0
    return next((rate for rate in (60, 90, 120) if abs(hz - rate) <= 1), round(hz, 1))


def adjacent(a, b):
    return (b['seq'] == (a['seq'] + 1) % (1 << 32) and a['swap'] == b['swap']
            and panel(a) == panel(b) and b['game'] == a['game'] + (not a['gen'])
            and not (a['gen'] and b['gen']))


def summarize(rows):
    samples, counts = defaultdict(list), Counter()
    previous = None
    for r in rows:
        kind = 'generated' if r['gen'] else 'original'
        counts[kind] += 1
        if r['result'] not in (0, 1000001003):  # VK_SUCCESS or VK_SUBOPTIMAL_KHR
            counts['failed'] += 1
            previous = None
            continue
        if r['gen'] and r['fixed']:
            counts['fixed_midpoints'] += 1
        shown = r.get('actual', 0)
        if not r['timing']:
            counts['unsupported'] += 1
        elif not shown:
            counts['no_feedback'] += 1
        if 'span' not in r:
            counts['no_gpu'] += 1
        else:
            samples['present_gpu'].append(r['span'])
            if not r['done']:
                counts['no_calibration'] += 1
        for name, start, end in (
                ('acquire', 'acquire', 'acquired'), ('fg_host', 'begin', 'end'),
                ('queue_lock', 'lock', 'submit'), ('submit', 'submit', 'submitted'),
                ('present', 'present', 'returned'), ('submit_to_gpu_done', 'submit', 'done'),
                ('fill_to_fg', 'filled', 'begin'), (kind + '_entry_to_display', 'entry', 'actual'),
                (kind + '_ready_to_display', 'ready', 'actual'), (kind + '_fill_to_display', 'filled', 'actual'),
                (kind + '_present_to_display', 'present', 'actual'), (kind + '_gpu_done_to_display', 'done', 'actual')):
            if 0 < r.get(start, 0) <= r.get(end, 0):
                samples[name].append(r[end] - r[start])
        if not r['gen']:  # once per game ticket, including an idle pair
            for name, start, end in (
                    ('first_job_wait', 'first_q', 'first_start'), ('last_job_wait', 'last_q', 'last_start'),
                    ('first_job_work', 'first_start', 'first_end'), ('last_job_work', 'last_start', 'last_end'),
                    ('job_span', 'first_start', 'last_end'), ('submit_span', 'first_submit', 'last_submit'),
                    ('fps_tick', 'entry', 'capped'), ('after_tick', 'capped', 'ready'),
                    ('enqueue', 'ready', 'pushed'), ('worker_wait', 'queued', 'taken'),
                    ('ready_to_replay', 'ready', 'taken'), ('replay_to_fill', 'taken', 'filled'),
                    ('ready_to_fill', 'ready', 'filled'), ('present_queue_wait', 'queue', 'filled')):
                if 0 < r.get(start, 0) <= r.get(end, 0):
                    samples[name].append(r[end] - r[start])
            for name in ('cpu', 'pq_wait', 'work', 'replaycpu', 'perf', 'qlock', 'qcall', 'drain', 'recorder', 'pack', 'fence', 'htp_wait', 'inference'):
                if name in r and (r[name] or name not in ('cpu', 'replaycpu', 'inference')):
                    samples[name].append(r[name])
            counts['submits'] += r.get('submits', 0)
            if 'jobs' in r:
                counts['jobs'] += r['jobs']
            if 'pending' in r:
                counts['pending_peak'] = max(counts['pending_peak'], r['pending'])
            counts['idle'] += r.get('idle', 0)
        if shown and r['want']:
            samples['display_minus_request'].append(shown - r['want'])
            if r['refresh'] and shown > r['want'] + r['refresh']:
                counts['late'] += 1
        p, previous = previous, r
        if not p:
            continue
        if not adjacent(p, r):
            counts['discontinuities'] += 1
            continue
        if not p['gen']:
            if same_producer(p, r):
                samples['pre_limit_wall'].append(r['entry'] - r['previous'])
                for name in ('pre_cpu', 'guest', 'sync'):
                    samples[name].append(r[name])
            for name in ('entry', 'ready', 'filled'):
                if 0 < p.get(name, 0) < r.get(name, 0):
                    samples[name + '_interval'].append(r[name] - p[name])
            if 0 < r.get('filled', 0) <= r['start']:
                samples['fill_to_present_thread'].append(r['start'] - r['filled'])
        if shown and p.get('actual'):
            delta = shown - p['actual']
            if delta <= 0:
                counts['nonincreasing'] += 1
                continue
            samples['display_interval'].append(delta)
            before = 'generated' if p['gen'] else 'original'
            samples[f'{before}_to_{kind}'].append(delta)
            if (r['gen'] or p['gen']) and r['period'] and r['refresh']:
                classify(p, r, delta, counts)
    return samples, counts


def same_producer(a, b):
    previous = b.get('previous', 0)
    return previous == a.get('pushed') and 0 < previous <= b['entry']


def classify(a, b, gap, counts):
    # Allow the longer half of a fractional pattern (e.g. 1/2 slots on 90 Hz).
    # At 120.57 Hz a nominal 60 FPS pair still has a two-refresh budget.
    refresh = b['refresh']
    slots = max(1, math.ceil(b['period'] / refresh - .02))
    if gap <= (slots + .5) * refresh:
        return
    # Round to the nearest refresh only after checking the actual pair budget.
    four = gap >= 3.5 * refresh
    if four:
        counts['four_or_more_followup' if a['gen'] else 'four_or_more_midpoint'] += 1
    if a['gen']:
        counts['long_followup'] += 1
        return
    counts['long_midpoint'] += 1
    want = b['want']
    if not want:
        counts['no_request'] += 1
    elif want > a['actual'] + slots * refresh:
        counts['request_after_slot'] += 1
    elif want - b['present'] < refresh:
        counts['lead_under_refresh'] += 1
    else:
        counts['lead_at_least_refresh'] += 1
    if want and b['submit'] <= b.get('done', 0) <= b['actual']:
        if b['done'] + b['deviation'] <= want:
            counts['gpu_by_request'] += 1
        elif b['done'] - b['deviation'] > want:
            counts['gpu_after_request'] += 1
    if 0 < a.get('ready', 0) < b.get('ready', 0):
        ready = b['ready'] - a['ready']
        long_game = ready > 2*b['period'] + refresh/2
        counts['game_long'] += long_game
        if four:
            counts['four_or_more_traced'] += 1
            counts['four_game_long'] += long_game
            if same_producer(a, b):
                for key in ('pre_cpu', 'guest', 'sync'):
                    counts[f'four_{key}_over_refresh'] += b[key] > refresh
            for key in ('recorder', 'qlock', 'qcall'):
                if key in b:
                    counts[f'four_{key}_over_refresh'] += b[key] > refresh
            if 'taken' in b:
                counts['four_worker_over_refresh'] += b['taken'] - b['queued'] > refresh
        if 0 < a.get('filled', 0) < b.get('filled', 0):
            grew = b['filled'] - a['filled'] - ready > refresh/2
            counts['handoff_grew'] += grew
            if four:
                counts['four_handoff_traced'] += 1
                counts['four_handoff_grew'] += grew


def distribution(values, rates=False):
    ordered = sorted(values)
    n = len(ordered)
    stats = {f'p{q}_ms': ordered[math.ceil(n*q/100)-1] / 1e6 for q in (50, 95, 99)}
    if rates:
        tail = ordered[-math.ceil(n/100):]
        stats.update(fps=n*1e9/sum(ordered), low1_fps=len(tail)*1e9/sum(tail))
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('log', type=Path)
    parser.add_argument('--csv', type=Path, help='export one row per image')
    args = parser.parse_args()
    try:
        with args.log.open(encoding='utf-8', errors='replace') as f:
            rows = read_trace(f)
        if args.csv:
            if args.csv.exists() and args.csv.samefile(args.log):
                parser.error('select a separate CSV output')
            with args.csv.open('w', newline='', encoding='utf-8') as f:
                columns = ' '.join([*FIELDS.values(), *EXTRA.values()]).split()
                writer = csv.DictWriter(f, list(dict.fromkeys(columns)))
                writer.writeheader()
                writer.writerows(rows)
        for (swap, hz), batch in groupby(rows, lambda r: (r['swap'], panel(r))):
            samples, counts = summarize(batch)
            print(f'swap={swap} panel={hz}', ' '.join(f'{k}={v}' for k, v in sorted(counts.items())))
            for name, values in sorted(samples.items()):
                stats = distribution(values, name.endswith('_interval'))
                print(f'  {name} n={len(values)}', ' '.join(f'{k}={v:.3f}' for k, v in stats.items()))
    except (ValueError, OSError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
