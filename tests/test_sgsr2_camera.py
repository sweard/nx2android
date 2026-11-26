"""Check the orientation and failure modes of the matrix sent to the SGSR 2 shader."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


class Reprojection(unittest.TestCase):
    def test_previous_clip_coordinates(self):
        compiler = shutil.which('cc')
        if not compiler:
            self.skipTest('a C compiler is required')
        android = Path(__file__).resolve().parents[1] / 'nxnative/dm/android'
        source = r'''
#include "gfx_vk_gsr2_camera.h"
#include <assert.h>
int main(void) {
    float previous[16] = {2,0,0,4, 0,3,0,6, 0,0,1,0, 0,0,0,1};
    float current[16]  = {2,0,0,8, 0,3,0,3, 0,0,1,0, 0,0,0,1};
    float columns[16];
    assert(gsr2_reprojection(previous, current, columns));
    assert(columns[0] == 1 && columns[5] == 1 && columns[10] == 1 && columns[15] == 1);
    assert(columns[12] == 2 && columns[13] == -1 && columns[3] == 0);
    previous[0] = 0;
    assert(!gsr2_reprojection(previous, current, columns));
    previous[0] = 2;
    current[0] = NAN;
    assert(!gsr2_reprojection(previous, current, columns));
}
'''
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / 'reproject'
            subprocess.run([compiler, '-std=c11', '-I', str(android), '-x', 'c', '-', '-o', str(exe)],
                           input=source, text=True, check=True)
            subprocess.run([str(exe)], check=True)
