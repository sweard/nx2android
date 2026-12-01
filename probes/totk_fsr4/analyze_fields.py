"""Check the FSR input's actual GPU motion field against independently matched scene points."""

import json
from pathlib import Path
import struct
import sys

import cv2 as cv
import numpy as np

def lk(current, previous, mask):
    points = cv.goodFeaturesToTrack(current.gray, 1600, .01, 6, mask=mask)
    if points is None:
        return np.empty((0,2)), np.empty((0,2))
    opts = dict(winSize=(19,19), maxLevel=3)
    to, status, _ = cv.calcOpticalFlowPyrLK(current.gray, previous.gray, points, None, **opts)
    back, back_status, _ = cv.calcOpticalFlowPyrLK(previous.gray, current.gray, to, None, **opts)
    good = ((status[:,0] != 0) & (back_status[:,0] != 0) &
            (np.linalg.norm(back[:,0] - points[:,0], axis=1) < .45))
    return points[:,0][good].astype('f8'), to[:,0][good].astype('f8')


class Field:
    def __init__(self, path):
        data = path.read_bytes()
        self.w, self.h, planes, self.flags, self.frame, *fields = struct.unpack_from('<4IQ22f', data)
        assert len(data) == 112 + planes * self.w * self.h * 4
        self.viewport = fields[:6]
        self.camera_transform = np.array(fields[6:]).reshape(4, 4).T
        raw = np.frombuffer(data, '<u4', offset=112).reshape(planes, self.h, self.w)
        color = raw[0]
        half = np.stack(((color & 0x7ff) << 4, ((color >> 11) & 0x7ff) << 4,
                         (color >> 22) << 5), axis=-1).astype('<u2')
        linear = np.nan_to_num(half.view('<f2').astype('f4'), posinf=16)
        rgb = np.round(255 * np.sqrt(np.clip(linear, 0, 1))).astype('u1')
        self.gray = cv.cvtColor(rgb, cv.COLOR_RGB2GRAY)
        self.depth = raw[1].view('<f4')
        self.mv = raw[2].view('<f2').reshape(self.h, self.w, 2).astype('f4')
        self.ids = (raw[3] >> 8) & 255 if planes == 4 else np.zeros((self.h, self.w), 'u1')

    def camera_only(self, xy):
        x, y, w, h, near, far = self.viewport
        ij = np.rint(xy).astype(int)
        depth = self.depth[ij[:, 1], ij[:, 0]]
        clip = np.column_stack((2 * ((xy[:, 0] + .5 - x) / w) - 1,
                                2 * ((xy[:, 1] + .5 - y) / h) - 1,
                                2 * ((depth - near) / (far - near)) - 1, np.ones(len(xy))))
        p = clip @ self.camera_transform.T
        previous = np.column_stack((x + (0.5 * p[:, 0] / p[:, 3] + .5) * w - .5,
                                    y + (0.5 * p[:, 1] / p[:, 3] + .5) * h - .5))
        return previous - xy


def measure(cur, prev, mask):
    xy, previous = lk(cur, prev, mask.astype('u1') * 255)
    if len(xy) < 8:
        return {'points': len(xy)}
    indexes = np.rint(xy).astype('i4')
    target = previous - xy
    mv = cur.mv[indexes[:, 1], indexes[:, 0]]
    camera = cur.camera_only(xy)
    return {'points': len(xy), 'observed': float(np.median(np.linalg.norm(target, axis=-1))),
            'camera_error': float(np.median(np.linalg.norm(camera - target, axis=-1))),
            'gpu_field_error': float(np.median(np.linalg.norm(mv - target, axis=-1)))}


def evaluate(folder):
    fields = [Field(path) for path in sorted(folder.glob('field-*.bin'), key=lambda p: int(p.stem.rsplit('-', 1)[1]))]
    assert len(fields) == 8
    output = []
    for prev, cur in zip(fields, fields[1:]):
        if cur.frame != prev.frame + 1 or cur.flags & 1 or cur.gray.shape != prev.gray.shape:
            continue
        valid = np.isfinite(cur.depth) & (cur.depth > .18) & (cur.depth < .99999)
        valid[:22] = valid[-22:] = False
        valid[:, :22] = valid[:, -22:] = False
        link = valid & (cur.ids > 246)
        terrain = valid & (cur.ids <= 64)
        terrain[int(cur.h * .35):int(cur.h * .9), int(cur.w * .35):int(cur.w * .65)] = False
        output.append({'frame': cur.frame, 'extent': [cur.w, cur.h], 'link_motion': bool(cur.flags & 2),
                       'link_pixels': int(link.sum()),
                       'finite_vectors': float(np.isfinite(cur.mv).all(axis=-1).mean()),
                       'background': measure(cur, prev, terrain), 'link': measure(cur, prev, link)})
    (folder / 'metrics.json').write_text(json.dumps(output, indent=2) + '\n')
    print(folder.name, json.dumps(output))


if __name__ == '__main__':
    for arg in sys.argv[1:]:
        evaluate(Path(arg))
