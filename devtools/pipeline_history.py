#!/usr/bin/env python3
"""Rank a copy of a PPE4 prewarm list using DM_VK_PIPE_TIMES logs for one game and driver.

python devtools/pipeline_history.py history.json log.txt [more.txt ...] --record vk_pipelines.bin --out trial.bin
Outputs must be new files. Keep the original for the control run. No on-device files are modified.
"""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import struct

if __package__:
    from .pipeline_seed import KEY4, sane
else:
    from pipeline_seed import KEY4, sane

MASK = (1 << 64) - 1
EVENT = re.compile(r'pipeline time key=([a-f0-9]{16}) event=(\w+) start_ns=\d+ elapsed_ns=(\d+)')


COMPUTE = re.compile(r'compute pipeline built here in ([\d.]+) ms: shader ([a-f0-9]{16}), integer-texel views ([a-f0-9x]+/[a-f0-9x]+)')


def key_hash(key):
    """nvn_hm_hash for a 1008-byte little-endian pkey. Never used to deduplicate keys."""
    if len(key) != 1008:
        raise ValueError('expected a PPE4 key')

    def mix(h, w):
        h = ((h ^ w) * 0xff51afd7ed558ccd) & MASK
        return h ^ (h >> 32)

    h = 0x9e3779b97f4a7c15 ^ len(key)
    lanes = [h, h ^ 0xc2b2ae3d27d4eb4f, h ^ 0x165667b19e3779f9, h ^ 0x85ebca77c2b2ae63]
    for words in struct.iter_unpack('<4Q', key[:-16]):
        lanes = [mix(a, b) for a, b in zip(lanes, words)]
    h = lanes[0]
    for lane, shift in zip(lanes[1:], (13, 29, 47)):
        h ^= ((lane << shift) & MASK) | (lane >> (64 - shift))
    for w in struct.unpack_from('<QQ', key, len(key) - 16):
        h = mix(h, w)
    h = ((h ^ (h >> 33)) * 0xc4ceb9fe1a85ec53) & MASK
    return f'{h ^ (h >> 33):016x}'


def history(paths):
    identity = None
    times = defaultdict(Counter)
    compute = defaultdict(Counter)
    for path in paths:
        text = path.read_text(encoding='utf-8', errors='replace')
        current = {}
        for name, pattern in [('game', r'host, game ([0-9A-Fa-f]{16})'),
                              ('gpu', r'\[vk\] GPU (.+?\(vendor .+?\), Vulkan .+)'),
                              ('driver', r'\[vk\] driver (.+?); quirks:')]:
            found = set(re.findall(pattern, text))
            if len(found) != 1:
                raise ValueError(f'{path}: missing or mixed {name}')
            current[name] = found.pop()
        if identity and current != identity:
            raise ValueError(f'{path}: game, GPU or driver changed')
        identity = current
        events = EVENT.findall(text)
        if not events:
            raise ValueError(f'{path}: no DM_VK_PIPE_TIMES events')
        for key, event, ns in events:
            times[key][event + '_ns'] += int(ns)
            times[key][event + '_count'] += 1
        # DM_VK_PROF_SLOW logs replay-thread compute builds separately.
        # A graphics PPE4 key cannot warm a compute pipeline.
        for duration, shader, views in COMPUTE.findall(text):
            sample = compute[shader + ':' + views]
            sample['count'] += 1
            sample['max_ms'] = max(sample['max_ms'], float(duration))
            sample['total_ms'] = round(sample['total_ms'] + float(duration), 1)
    return dict(**identity, runs=len(paths), keys=times, compute=compute)


def reorder(data, report):
    if data[:8] != struct.pack('<4sI', b'PPE4', KEY4) or (len(data) - 8) % KEY4:
        raise ValueError('expected a complete PPE4 recording')
    keys = [data[i:i+KEY4] for i in range(8, len(data), KEY4)]
    if not all(map(sane, keys)):
        raise ValueError('bad pipeline key')
    hashes = list(map(key_hash, keys))
    if len(set(hashes)) != len(set(keys)):
        raise ValueError('key hash collision')

    def cost(h):
        t = report['keys'].get(h, {})
        # The critical wait can overlap a worker compile. Queue residence,
        # takeovers and prewarm duration are not additional critical time.
        return t.get('wait_ns', 0) + t.get('sync_ns', 0)

    if not any(map(cost, hashes)):
        raise ValueError('no measured critical keys matched the recording')
    order = sorted(range(len(keys)), key=lambda i: -cost(hashes[i]))
    report['record_keys'] = len(keys)
    report['matched_critical'] = sum(cost(h) > 0 for h in hashes)
    report['moved'] = sum(i != j for i, j in enumerate(order))
    return data[:8] + b''.join(keys[i] for i in order)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('history', type=Path)
    p.add_argument('logs', nargs='+', type=Path)
    p.add_argument('--record', type=Path)
    p.add_argument('--out', type=Path)
    args = p.parse_args()
    if bool(args.record) != bool(args.out):
        p.error('pass both --record and --out for a sorted copy')
    try:
        report = history(args.logs)
        if args.record:
            data = reorder(args.record.read_bytes(), report)
            if args.out.exists() or args.out.resolve() == args.history.resolve():
                p.error('a separate new trial file is required')
        with args.history.open('x', encoding='utf-8') as f:
            json.dump(report, f, indent=2)
            f.write('\n')
        if args.out:
            with args.out.open('xb') as f:
                f.write(data)
    except (OSError, ValueError) as e:
        p.error(str(e))


if __name__ == '__main__':
    main()
