"""Synthetic jobs and Android presentation feedback, no device or game data."""
from contextlib import redirect_stdout
import csv
from io import StringIO
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from devtools import fg_trace as fg


def send(seq, game, gen=0, **values):
    fields = dict(seq=seq, swap=1, game=game, gen=gen, refresh=8333333, period=16666666,
                  start=1, acquire=2, acquired=3, begin=0, end=0, lock=4, submit=5,
                  submitted=6, present=7, returned=8, want=0, timing=1, result=0, fixed=1)
    fields.update(values)
    return '[vk] fgtrace send ' + ' '.join(f'{k}={v}' for k, v in fields.items())


def show(seq, actual):
    return f'fgtrace show seq={seq} actual={actual} earliest=1 margin=2'


class Trace(unittest.TestCase):
    def test_delayed_feedback_and_async_jobs(self):
        lines = [
            show(10, 100000000), send(10, 3),
            send(11, 4, 1, begin=80000000, end=92000000, present=111000000, want=112500000),
            send(12, 4), show(12, 141666666), show(11, 125000000), show(11, 125000000),
            'fgtrace gpu seq=11 span=400000 done=112000000 deviation=100',
            'fgtrace replay job=70 game=4 queued=74000000 taken=75000000 work=8500 replaycpu=150',
            'fgtrace source job=70 game=0 entry=72000000 capped=72500000 ready=73000000 pushed=76000000 cpu=900 pq_wait=900',
            'fgtrace source job=0 game=3 entry=39000000 capped=39100000 ready=40000000 pushed=47000000 cpu=0 pq_wait=0',
            'fgtrace fill game=3 ready_host=41000000 queue=41000000 filled=42000000',
            'fgtrace fill game=4 ready_host=77000000 queue=77000000 filled=80000000',
            'fgtrace graph game=4 pair=1 idle=0 pack=7 fence=4 htp_wait=0 inference=11',
            'fgtrace host game=4 entered=76000000 perf=1000000 qlock=7 qcall=1 drain=1 submits=5',
        ]
        rows = fg.read_trace(lines)
        self.assertEqual([r['game'] for r in rows], [3, 4, 4])
        samples, counts = fg.summarize(rows)
        self.assertEqual(samples['worker_wait'], [1000000])
        self.assertEqual(samples['ready_to_fill'], [2000000, 7000000])
        self.assertEqual(samples['fg_host'], [12000000])
        self.assertEqual(samples['inference'], [11])
        self.assertEqual(samples['qlock'], [7])
        self.assertEqual(samples['display_interval'], [25000000, 16666666])
        self.assertEqual(samples['ready_interval'], [33000000])
        self.assertEqual(samples['entry_interval'], [33000000])
        self.assertEqual(samples['ready_to_replay'], [2000000])
        self.assertEqual(samples['replay_to_fill'], [5000000])
        self.assertEqual(samples['worker_wait'], [1000000])  # taken before pushed
        self.assertEqual(samples['generated_gpu_done_to_display'], [13000000])
        self.assertEqual(counts['fixed_midpoints'], 1)
        for key in ('long_midpoint', 'lead_under_refresh', 'gpu_by_request', 'handoff_grew'):
            self.assertEqual(counts[key], 1, key)
        self.assertNotIn('pending_peak', counts)
        self.assertNotIn('jobs', counts)
        self.assertEqual(counts['submits'], 5)
        self.assertEqual(counts['no_gpu'], 2)
        with tempfile.TemporaryDirectory() as d:
            log, out = Path(d)/'run.log', Path(d)/'frames.csv'
            log.write_text('\n'.join(lines))
            with patch.object(sys, 'argv', ['fg_trace.py', str(log), '--csv', str(out)]), redirect_stdout(StringIO()):
                fg.main()
            with out.open(newline='') as f:
                self.assertEqual([r['job'] for r in csv.DictReader(f)], ['0', '70', '70'])

    def test_four_refresh_diagnostics_count_the_game_once(self):
        lines = [
            send(1, 3), show(1, 100000000), send(2, 4, 1), show(2, 133333333),
            send(3, 4), show(3, 166666666),
            'fgtrace source job=0 game=3 entry=1 capped=2 ready=3 pushed=10 cpu=0 pq_wait=0',
            'fgtrace source job=9 game=0 entry=40000010 capped=40000020 ready=40000030 pushed=40000040 '
            'cpu=16000003 pq_wait=0 previous=10 pre_cpu=16000000 guest=12500000 sync=5 pending=4',
            'fgtrace replay job=9 game=4 queued=40000035 taken=50000035 work=9 replaycpu=10 jobs=2 '
            'first_q=10 first_start=15 first_end=17 last_q=16 last_start=22 last_end=29',
            'fgtrace host game=4 entered=50000038 perf=1 qlock=2 qcall=3 drain=4 submits=2 '
            'first_submit=17 last_submit=26 recorder=9000000',
            'fgtrace fill game=3 ready_host=4 queue=5 filled=6',
            'fgtrace fill game=4 ready_host=50000039 queue=50000040 filled=50000041',
        ]
        samples, counts = fg.summarize(fg.read_trace(lines))
        for key, value in dict(pre_limit_wall=40000000, pre_cpu=16000000, guest=12500000, sync=5,
                               first_job_wait=5, last_job_wait=6, job_span=14, submit_span=9, recorder=9000000).items():
            self.assertEqual(samples[key], [value], key)
        self.assertEqual(counts['jobs'], 2)
        self.assertEqual(counts['pending_peak'], 4)
        for key in ('four_or_more_midpoint', 'four_or_more_followup', 'four_or_more_traced', 'four_game_long',
                    'four_handoff_grew', 'four_pre_cpu_over_refresh', 'four_guest_over_refresh',
                    'four_worker_over_refresh', 'four_recorder_over_refresh'):
            self.assertEqual(counts[key], 1, key)
        self.assertEqual(counts['four_sync_over_refresh'], 0)
        lines[7] = lines[7].replace('previous=10', 'previous=9')
        self.assertNotIn('pre_cpu', fg.summarize(fg.read_trace(lines))[0])
        with self.assertRaises(ValueError):
            fg.read_trace([*lines[:8], lines[8].split(' last_end')[0]])

    def test_actual_pair_budget_and_fractional_grid(self):
        for refresh, period, slots in [(8333333, 33333333, 4), (8333333, 25000000, 3), (11111111, 16666667, 2),
                                        (8293953, 16666667, 2), (16666667, 16666667, 1)]:
            def run(extra):
                lines = [send(1, 1, refresh=refresh), show(1, 100000000),
                         send(2, 2, 1, period=period, refresh=refresh, want=150000000),
                         show(2, 100000000 + refresh*(slots+extra))]
                return fg.summarize(fg.read_trace(lines))[1]
            self.assertEqual(run(0)['long_midpoint'], 0)
            self.assertEqual(run(0)['four_or_more_midpoint'], 0)
            self.assertEqual(run(1)['request_after_slot'], 1)

    def test_late_original_is_separate_from_late_midpoint(self):
        rows = fg.read_trace([send(1, 1), show(1, 100000000),
                              send(2, 2, 1), show(2, 116666666),
                              send(3, 2), show(3, 141666665),
                              send(5, 4, 1), show(5, 200000000)])
        samples, counts = fg.summarize(rows)
        self.assertEqual(counts['long_followup'], 1)
        self.assertEqual(counts['long_midpoint'], 0)
        self.assertEqual(counts['discontinuities'], 1)
        self.assertEqual(samples['generated_to_original'], [24999999])

    def test_missing_data_and_resets(self):
        lines = [send(1, 5), show(1, 1), send(2, 6), send(3, 7), show(3, 3),
                 send(4, 8, swap=2), show(4, 4), send(5, 9, swap=2, refresh=16666667),
                 show(5, 5), send(6, 10, result=-1), send(7, 11, timing=0),
                 'fgtrace gpu seq=7 span=7 done=0 deviation=0']
        samples, counts = fg.summarize(fg.read_trace(lines))
        self.assertNotIn('display_interval', samples)
        for key in ('no_feedback', 'failed', 'unsupported', 'no_calibration'):
            self.assertEqual(counts[key], 1, key)
        for bad in ([send(1, 1), show(1, 2), show(1, 3)], ['fgtrace send seq=2'], ['no trace']):
            with self.assertRaises(ValueError):
                fg.read_trace(bad)
        rates = fg.distribution([10000000]*99 + [50000000], rates=True)
        self.assertEqual(rates['low1_fps'], 20)
