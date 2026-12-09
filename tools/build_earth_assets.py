#!/usr/bin/env python3
"""
Event Ministry - NASA Earth GLB optimiser.

Input : Earth_1_12756.glb  (single mesh, cube-sphere, 4096x3072 diffuse + normal atlas, PNG-in-GLB)
Output: optimised GLBs for desktop and mobile. The original file is NOT modified.

What it changes (and nothing else):
  1. Orientation  - mesh is rotated so geographic north = +Y and longitude 0 = +X.
                    (so the web page can spin it with a plain rotation.y)
  2. Silhouette   - vertices are re-projected onto a perfect sphere (original has +-0.4% radius noise)
                    and each triangle is subdivided (UVs interpolated) so the horizon is round at hero scale.
  3. Atlas seams  - the white background around the six cube faces is replaced by edge-extended colour,
                    otherwise mipmapping bleeds white lines along cube edges.
  4. Compression  - PNG (10 MB + 2.6 MB) -> JPEG, in desktop and mobile resolutions.
Geography, UV layout and texture content are untouched.
"""
import json, struct, io, sys, math
import numpy as np
from PIL import Image
from scipy import ndimage

SRC = sys.argv[2] if len(sys.argv) > 2 else 'assets/models/original/Earth_1_12756.glb'
OUT = sys.argv[1] if len(sys.argv) > 1 else 'assets/models'

# ---------------------------------------------------------------- read GLB
raw = open(SRC, 'rb').read()
jl, _ = struct.unpack('<II', raw[12:20])
gltf = json.loads(raw[20:20 + jl])
bo = 20 + jl + 8
BIN = raw[bo:]
def bv(i):
    v = gltf['bufferViews'][i]; o = v.get('byteOffset', 0)
    return BIN[o:o + v['byteLength']]
pos = np.frombuffer(bv(0), '<f4').reshape(-1, 3).astype(np.float64)
uv  = np.frombuffer(bv(2), '<f4').reshape(-1, 2).astype(np.float64)
idx = np.frombuffer(bv(3), '<u2').reshape(-1, 3).astype(np.int64)
diff = Image.open(io.BytesIO(bv(gltf['images'][1]['bufferView']))).convert('RGB')
norm = Image.open(io.BytesIO(bv(gltf['images'][0]['bufferView']))).convert('RGB')
print('source: %d verts, %d tris, atlas %s' % (len(pos), len(idx), diff.size))

# ---------------------------------------------------------------- 1. orientation
unit = pos / np.linalg.norm(pos, axis=1, keepdims=True)
def face_mean(x0, x1, y0, y1):
    m = (uv[:, 0] >= x0) & (uv[:, 0] <= x1) & (uv[:, 1] >= y0) & (uv[:, 1] <= y1)
    v = unit[m].mean(0); return v / np.linalg.norm(v), m.sum()
south, n1 = face_mean(0.00, 0.26, 0.67, 1.00)     # Antarctica face (bottom-left of atlas)
lon0,  n2 = face_mean(0.75, 1.00, 0.34, 0.66)     # Africa / Atlantic face (lon 0)
north = -south
lon0 = lon0 - north * np.dot(lon0, north); lon0 /= np.linalg.norm(lon0)
print('north axis', north.round(3), 'lon0 axis', lon0.round(3), '(verts', n1, n2, ')')
# The cube-sphere is axis-aligned: face-centre vertices sit exactly on +-X/+-Y/+-Z.
# Snap the detected axes to the nearest exact axis (detection is only used to pick which one).
def snap(v):
    k = np.abs(v).argmax(); e = np.zeros(3); e[k] = np.sign(v[k])
    ang = math.degrees(math.acos(min(1, abs(v[k]))))
    assert ang < 8, 'axis detection off by %.1f deg' % ang
    return e
north = snap(north); lon0 = snap(lon0)
print('snapped north', north, 'lon0', lon0)
X = lon0
Y = north
Z = np.cross(X, Y)          # right-handed: X x Y = Z
Rm = np.stack([X, Y, Z])    # rows -> new axes; new = Rm @ old
assert abs(np.linalg.det(Rm) - 1) < 1e-9, 'basis is left-handed - check face detection'

# ---------------------------------------------------------------- 2. subdivide + sphere
def subdivide(P, T, UV, levels):
    P = [tuple(p) for p in P]; UVl = [tuple(u) for u in UV]
    for _ in range(levels):
        cache = {}; newT = []
        def mid(a, b):
            k = (a, b) if a < b else (b, a)
            if k in cache: return cache[k]
            pa, pb = np.array(P[a]), np.array(P[b])
            m = (pa + pb) / 2; m /= np.linalg.norm(m)
            P.append(tuple(m))
            UVl.append(tuple((np.array(UVl[a]) + np.array(UVl[b])) / 2))
            cache[k] = len(P) - 1; return cache[k]
        for a, b, c in T:
            ab, bc, ca = mid(a, b), mid(b, c), mid(c, a)
            newT += [(a, ab, ca), (ab, b, bc), (ca, bc, c), (ab, bc, ca)]
        T = newT
    return np.array(P), np.array(T, dtype=np.int64), np.array(UVl)

# ---------------------------------------------------------------- 3. atlas padding (seams)
def pad_atlas(img, thresh=250):
    a = np.array(img)
    white = (a[..., 0] >= thresh) & (a[..., 1] >= thresh) & (a[..., 2] >= thresh)
    lab, n = ndimage.label(white)
    # background = white regions touching the image border (ice caps inside faces are not border-connected)
    border = set(np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))) - {0}
    bg = np.isin(lab, list(border))
    # also treat the cube-edge gutter: erode valid region by 1px so the anti-aliased rim is replaced too
    valid = ndimage.binary_erosion(~bg, iterations=2)
    _, (iy, ix) = ndimage.distance_transform_edt(~valid, return_indices=True)
    out = a[iy, ix]
    print('  padded %.1f%% of atlas background' % (100 * (~valid).mean()))
    return Image.fromarray(out)

diff_p = pad_atlas(diff)
norm_p = norm.copy()
# normal map: replace background by flat normal (128,128,255)
na = np.array(norm_p)
# same mask as the diffuse atlas
wa = np.array(diff)
bgm = (wa[..., 0] >= 250) & (wa[..., 1] >= 250) & (wa[..., 2] >= 250)
lab, _ = ndimage.label(bgm)
border = set(np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))) - {0}
bgm = ndimage.binary_dilation(np.isin(lab, list(border)), iterations=2)
_, (iy, ix) = ndimage.distance_transform_edt(bgm, return_indices=True)
na = na[iy, ix] if False else na
valid = ~bgm
_, (iy, ix) = ndimage.distance_transform_edt(~valid, return_indices=True)
norm_p = Image.fromarray(np.array(norm)[iy, ix])

# ---------------------------------------------------------------- GLB writer
def jpg(img, size, q):
    im = img.resize(size, Image.LANCZOS) if img.size != size else img
    b = io.BytesIO(); im.save(b, 'JPEG', quality=q, optimize=True, progressive=True, subsampling=0 if q >= 90 else 2)
    return b.getvalue()

def pad4(b, c=b'\x00'):
    return b + c * ((4 - len(b) % 4) % 4)

def write_glb(path, P, N, UV, T, diff_jpg, norm_jpg, name, extras):
    chunks = []; views = []
    def add(data, target=None):
        off = sum(len(pad4(c)) for c in chunks)
        chunks.append(data)
        v = {'buffer': 0, 'byteOffset': off, 'byteLength': len(data)}
        if target: v['target'] = target
        views.append(v); return len(views) - 1
    Pf = P.astype('<f4'); Nf = N.astype('<f4'); Uf = UV.astype('<f4')
    Tf = T.astype('<u4' if len(P) > 65535 else '<u2').reshape(-1)
    bP = add(Pf.tobytes(), 34962); bN = add(Nf.tobytes(), 34962); bU = add(Uf.tobytes(), 34962)
    bI = add(Tf.tobytes(), 34963)
    bD = add(diff_jpg); bNm = add(norm_jpg)
    g = {
      'asset': {'version': '2.0', 'generator': 'event-ministry build_earth_assets.py', 'extras': extras},
      'scene': 0, 'scenes': [{'nodes': [0]}],
      'nodes': [{'mesh': 0, 'name': name}],
      'meshes': [{'name': name, 'primitives': [{'attributes': {'POSITION': 0, 'NORMAL': 1, 'TEXCOORD_0': 2}, 'indices': 3, 'material': 0}]}],
      'materials': [{'name': 'NASA Earth',
                     'pbrMetallicRoughness': {'baseColorTexture': {'index': 0}, 'metallicFactor': 0.0, 'roughnessFactor': 0.9},
                     'normalTexture': {'index': 1}}],
      'textures': [{'sampler': 0, 'source': 0}, {'sampler': 0, 'source': 1}],
      'images': [{'bufferView': bD, 'mimeType': 'image/jpeg', 'name': 'earth_diff'},
                 {'bufferView': bNm, 'mimeType': 'image/jpeg', 'name': 'earth_norm'}],
      'samplers': [{'magFilter': 9729, 'minFilter': 9987, 'wrapS': 33071, 'wrapT': 33071}],
      'accessors': [
        {'bufferView': bP, 'componentType': 5126, 'count': len(P), 'type': 'VEC3', 'min': Pf.min(0).tolist(), 'max': Pf.max(0).tolist()},
        {'bufferView': bN, 'componentType': 5126, 'count': len(P), 'type': 'VEC3'},
        {'bufferView': bU, 'componentType': 5126, 'count': len(P), 'type': 'VEC2'},
        {'bufferView': bI, 'componentType': 5125 if len(P) > 65535 else 5123, 'count': int(Tf.size), 'type': 'SCALAR'}],
      'bufferViews': views,
      'buffers': [{'byteLength': sum(len(pad4(c)) for c in chunks)}]}
    js = pad4(json.dumps(g, separators=(',', ':')).encode(), b' ')
    binb = b''.join(pad4(c) for c in chunks)
    total = 12 + 8 + len(js) + 8 + len(binb)
    with open(path, 'wb') as f:
        f.write(struct.pack('<4sII', b'glTF', 2, total))
        f.write(struct.pack('<II', len(js), 0x4E4F534A)); f.write(js)
        f.write(struct.pack('<II', len(binb), 0x004E4942)); f.write(binb)
    print('  wrote %s  %.2f MB  (%d verts, %d tris)' % (path, total / 1e6, len(P), len(T)))

import os
os.makedirs(OUT, exist_ok=True)
extras = {'source': 'NASA 3D Resources - Earth (Earth_1_12756.glb)',
          'note': 'Re-oriented (N=+Y, lon0=+X), re-projected to unit sphere, subdivided, atlas seam-padded, JPEG compressed. Geography unchanged.'}

VARIANTS = {
  # name: (subdivision levels, diffuse px, diffuse quality, normal px, normal quality)
  'earth-high':   (2, (4096, 3072), 86, (2048, 1536), 90),
  'earth-mobile': (1, (2048, 1536), 82, (1024, 768),  88),
}
rot_pos = (Rm @ unit.T).T            # unit sphere, reoriented
for name, (lv, dsz, dq, nsz, nq) in VARIANTS.items():
    print(name)
    P, T, UV = subdivide(rot_pos, idx, uv, lv)
    N = P.copy()                      # perfect sphere: normal == position
    write_glb(f'{OUT}/{name}.glb', P, N, UV, T, jpg(diff_p, dsz, dq), jpg(norm_p, nsz, nq), name, extras)

# keep the padded full-res atlases for QA only
print('done')
