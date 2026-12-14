"""Slow-key reports are local to one game and driver. A trial changes only order."""
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest

import csrc
from devtools import pipeline_history as ph


class PipelineHistory(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.keys = [bytes([i]) + bytes(1007) for i in range(1, 5)]
        self.header = struct.pack('<4sI', b'PPE4', 1008)
        self.seed = self.header + b''.join(self.keys)

    def log(self, name, driver):
        path = self.d / name
        events = [(1, 'queued', 300), (2, 'wait', 50), (2, 'async', 70), (3, 'sync', 80)]
        path.write_text('debug host, game 010062E01FE0C000\n[vk] GPU example (vendor 1, device 2), Vulkan 1, driver 2\n'
                        f'[vk] driver {driver}; quirks: test\n'
                        '[vk] compute pipeline built here in 73.4 ms: shader 0123456789abcdef, integer-texel views 0x3/0\n' + ''.join(
                            f'[vk] pipeline time key={ph.key_hash(self.keys[i])} event={event} start_ns=1 elapsed_ns={ns}\n'
                            for i, event, ns in events), encoding='utf-8')
        return path

    def test_order_and_identity(self):
        a = self.log('a', 'test')
        b = self.log('b', 'other')
        with self.assertRaises(ValueError):
            ph.history([a, b])
        report = ph.history([a])
        self.assertEqual(report['compute']['0123456789abcdef:0x3/0']['max_ms'], 73.4)
        self.assertEqual(ph.reorder(self.seed, report), self.header + b''.join(self.keys[i] for i in (3, 2, 0, 1)))
        self.assertEqual(report['matched_critical'], 2)
        for bad in [self.seed[:-1], b'PPE3' + self.seed[4:], self.header + bytes(1008), self.header + self.keys[0]]:
            with self.assertRaises(ValueError):
                ph.reorder(bad, report)

    @unittest.skipUnless(shutil.which('cc') and os.name != 'nt', 'POSIX C compiler required')
    def test_key_matches_native_hash(self):
        code = r"""
#include <stdio.h>
#include "nvn_hmap.h"
int main(void) {
    unsigned char b[1008];
    while (fread(b, 1, sizeof b, stdin) == sizeof b)
        printf("%016llx\n", (unsigned long long)nvn_hm_hash(b, sizeof b));
}
"""
        exe = self.d / 'hash'
        subprocess.run(['cc', '-I', csrc.REPO / 'nxnative/dm/gfx/nvn', '-x', 'c', '-', '-o', exe],
                       input=code, text=True, check=True)
        keys = self.keys + [bytes(i % 256 for i in range(1008))]
        hashes = subprocess.check_output([exe], input=b''.join(keys)).decode().splitlines()
        self.assertEqual(hashes, list(map(ph.key_hash, keys)))
