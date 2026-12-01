"""Combine the frame-step decisions, FSR4 outputs and driver presentation timestamps."""
from collections import Counter
import csv
import json
from pathlib import Path
import re
import sys

INPUT = re.compile(r'FSR4 input: present (\d+) (\d+x\d+) eligible (\d) enabled (\d)')
RESULT = re.compile(
    r'FSR4 result: present (\d+), (\d+x\d+), mode (\d), output (\d+), delayed (\d), head (\d), '
    r'HTP ([\d.]+) ms, fence ([\d.]+) ms, tail wait ([\d.]+) ms, record ([\d.]+) ms, reset (\d)')

TRACE = re.compile(
    r'pacing trace: present (\d+) target (\d+) recover (\d+) hold (\d+) -> (\d+) step (\d+) '
    r'shown ([-\d.]+) pace ([-\d.]+) queue ([-\d.]+) cpu ([-\d.]+) replay ([-\d.]+) gpu ([-\d.]+) '
    r'age (\d+) cost ([-\d.]+) fit (\d+) -> (\d+) late (\d+) trial (\d+) -> (\d+) '
    r'window (\d+)/(\d+)/(\d+) ready (\d+) debt ([-\d.]+)(?: raw (?P<raw>[-\d.]+))?'
    r'(?: screen (?P<screen>[-\d.]+))?(?: samples (?P<samples>\d+) report_age (?P<report_age>\d+))?')
KEYS = 'frame target recover from_hold hold step shown pace queue cpu replay gpu age cost fit_start fit late trial_start trial fits on_time count ready debt raw'.split()
LOG_TIME = re.compile(r'^\[dm\]\s+([\d.]+)s')
HOLD = re.compile(r'DM_CTL: press 0 \(hold ([\d.]+) s\)')


def percentile(values, pct):
    return round(sorted(values)[min(len(values) * pct // 100, len(values) - 1)], 3)


def timing(values):
    return {f'p{n}': percentile(values, n) for n in (50, 95, 99)} if values else {}


def counter(values):
    return dict(sorted(Counter(values).items()))


def summarize(rows, fields, frames, results, mode):
    ids = [int(r['frame']) for r in rows]
    # NVN numbers the first presentation one ahead of the frame TSV. Read the
    # driver timestamps separately from the host call times.
    first, last = ids[0] - 1, ids[-1] - 1
    shown = [fields[i]['@presented_ms'] for i in range(first, last + 1)
             if i in fields and fields[i].get('@presented_ms', 0) > 0]
    discarded = sum(fields.get(i, {}).get('@presented_ms') == -1 for i in range(first, last + 1))
    calls = [fields[i]['@frame_ms'] for i in range(first, last + 1) if i in fields and '@frame_ms' in fields[i]]
    actual = [results[i] for i in ids if i in results and int(results[i][3]) == mode and int(results[i][4])]
    changes = [{k: int(r[k]) for k in ('frame', 'from_hold', 'hold', 'trial', 'ready', 'samples', 'report_age')}
               for r in rows if r['from_hold'] != r['hold']]
    return dict(count=len(rows), first=ids[0], last=ids[-1], target=counter(int(r['target']) for r in rows),
                hold=counter(int(r['hold']) for r in rows), changes=changes, game_step_ratio=round(sum(r['step'] for r in rows) / 60 / (sum(calls) / 1000), 4),
                longest_legacy_fit=int(max(r['fit'] for r in rows)),
                cost_above_legacy_28ms=sum(r['raw'] > 28.333333 for r in rows),
                cost_above_two_budget_35ms=sum(r['raw'] > 35 for r in rows),
                jitter_qualified=sum(r['raw'] > r['cost'] for r in rows),
                qualified_with_screen=sum(r['raw'] > r['cost'] and 0 < r['screen'] <= (36.5 if r['recover'] >= 4 else 34.5) for r in rows),
                on_screen_fps=round(1000 * len(shown) / sum(shown), 3) if shown else None,
                on_screen_intervals=timing(shown), on_screen_count=len(shown),
                on_screen_near_33ms=sum(31.5 <= ms < 35.2 for ms in shown), discarded=discarded,
                app_fps=round(1000 * len(calls) / sum(calls), 3), app_intervals=timing(calls),
                size=counter(frames[i][2] for i in ids if i in frames and int(frames[i][4]) == mode),
                fsr4_outputs=len(actual), fsr4_late=sum(int(m[5]) and int(m[4]) == int(m[1])-1 for m in actual),
                npu_tail_wait=timing([float(m[9]) for m in actual]),
                metrics={key: timing([r[key] for r in rows]) for key in ('shown', 'pace', 'queue', 'cpu', 'replay', 'gpu', 'raw', 'cost')})


def during_actions(rows, fields, inputs, results, pulses):
    active = [r for r in rows if any(t <= r['time'] < t + hold for t, hold in pulses)]
    ids = [int(r['frame']) for r in active]
    intervals = [fields.get(i - 1, {}).get('@presented_ms', 0) for i in ids]
    screen = [ms for ms in intervals if ms > 0]
    reconstructed = [results[i] for i in ids if i in results and int(results[i][4])]
    return dict(pulses=len(pulses), count=len(ids), hold=counter(int(r['hold']) for r in active),
                screen_count=len(screen), screen_fps=round(1000 * len(screen) / sum(screen), 3) if screen else None,
                screen_ms=timing(screen), discarded=intervals.count(-1),
                near_33ms=sum(31.5 <= ms < 35.2 for ms in screen),
                size=counter(inputs[i][2] for i in ids if i in inputs and inputs[i][3] == '1'),
                npu_outputs=len(reconstructed), npu_wait=timing([float(m[9]) for m in reconstructed]))


def main():
    for argument in sys.argv[1:]:
        path = Path(argument)
        run = path.name
        log = (path/'complete.log').read_text()
        phases = json.loads((path/'phase-boundaries.json').read_text())
        trace, actions = [], []
        for line in log.splitlines():
            clock = LOG_TIME.match(line)
            if not clock:
                continue
            t = float(clock[1])
            if m := TRACE.search(line):
                values = m.groups()[:len(KEYS) - 1] + (m['raw'] or m[14],)
                trace.append(dict(zip(KEYS, map(float, values)), time=t, screen=float(m['screen'] or 0),
                                  samples=int(m['samples'] or 0), report_age=int(m['report_age'] or 0)))
            if m := HOLD.search(line):
                actions.append((t, float(m[1])))
        inputs = {int(m[1]): m for m in INPUT.finditer(log)}
        results = {int(m[1]): m for m in RESULT.finditer(log)}
        fields = {}
        with (path/'frame-times.tsv').open() as f:
            for row in csv.reader(f, delimiter='\t'):
                if len(row) == 3 and row[0].isdigit():
                    fields.setdefault(int(row[0]), {})[row[1]] = float(row[2])
        output = []
        for phase in phases:
            trim = 0 if phase.get('exact') else 15
            rows = [r for r in trace if phase['first'] + trim <= r['frame'] <= phase['last'] - trim]
            stats = summarize(rows, fields, inputs, results, phase['mode'])
            stable = summarize(rows[300:] if len(rows) >= 650 else rows[-300:], fields, inputs, results, phase['mode'])
            result = dict(label=phase['label'], all=stats, settled=stable)
            if phase.get('commands'):
                all_phase = [r for r in trace if phase['first'] <= r['frame'] <= phase['last']]
                pulses = [(t, hold) for t, hold in actions if all_phase[0]['time'] <= t <= all_phase[-1]['time']]
                result['during_actions'] = during_actions(all_phase, fields, inputs, results, pulses)
            output.append(result)
            print(run, phase['label'], 'hold', stable['hold'], 'app FPS', stable['app_fps'], 'screen FPS', stable['on_screen_fps'],
                  'cost', stable['metrics']['cost'], 'fit longest', stable['longest_legacy_fit'],
                  'FSR outputs', stable['fsr4_outputs'], '/', stable['count'], 'transitions', stats['changes'][:12])
        (path/'metrics.json').write_text(json.dumps(output, indent=2) + '\n')


if __name__ == '__main__':
    main()
