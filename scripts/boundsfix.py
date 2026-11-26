#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""boundsfix.py — audit / patch / restore NiAVObject bounding volumes of Skyrim SE skinned meshes.

Why: HDT-SMP (and any animated) skinned meshes are culled with the *stored* bounding sphere, which
stays at the bind-pose position. Physics moves the geometry every frame, so the sphere the engine
tests is no longer where the triangles are. When the camera gets close, or the object is pushed
towards the edge of the screen, the sphere leaves the frustum while the mesh is still visible and
the whole mesh is dropped for a frame: it "disappears".

Patch: set each skinned shape's `BSTriShape.Bounding Sphere` centre to the shape's own geometry
centre and its radius to `--radius` (default 512), and do the same to every per-bone
`NiSkinData.BoneData` bounding radius of that shape. File size, block count and every offset stay
unchanged, so nothing else in the mesh moves.

Subcommands
    audit    read-only table: stored radius vs. distance of the farthest vertex, centre offset
    apply    patch in place (default dry-run unless --apply), <file>.orig.bak kept next to each file
    restore  copy <file>.orig.bak back over <file> and verify md5

Examples
    python boundsfix.py audit   --root "D:\\Mods\\SMP Cum Drip\\meshes\\SMPCumDrip" --recurse
    python boundsfix.py apply   --root <same> --recurse --radius 512 --apply
    python boundsfix.py restore --root <same> --recurse --apply

Safety
    * apply refuses to write when an existing `.orig.bak` differs from the current file
      (that means the backup belongs to another version and is not a valid rollback anchor)
    * apply is idempotent: files already at the target radius are skipped
    * every write is re-parsed and checked: radius, all bone radii, file length, and the set of
      changed bytes must stay inside the expected ranges
"""
import argparse
import glob
import hashlib
import os
import shutil
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nifprobe import (Nif, parse_avobject, parse_skin_instance, parse_skinpartition,
                      parse_trishape, type_of)

SKIN_TYPES = ('NiSkinInstance', 'BSDismemberSkinInstance')


# ---------------------------------------------------------------- helpers
def md5(path):
    h = hashlib.md5()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def bone_radius_offsets(n, block_index):
    """Absolute file offsets of every NiSkinData bone's `Bounding Sphere Radius`.

    Walks the block and asserts `consumed == block size`, so a layout mismatch is an error, never a
    silently wrong offset.
    """
    data = n.d
    off, size = n.block(block_index)
    o = off + 36 + 12 + 4                      # NiSkinData.Skin Transform (rot/trans/scale)
    num_bones, = struct.unpack_from('<I', data, o)
    o += 4
    has_weights = data[o]
    o += 1
    offsets = []
    for _ in range(num_bones):
        o += 36 + 12 + 4                       # bone bind transform
        o += 12                                # Bounding Sphere Offset — left alone
        offsets.append(o)                      # Bounding Sphere Radius — this is what we enlarge
        o += 4
        num_verts, = struct.unpack_from('<H', data, o)
        o += 2
        if has_weights:
            o += 6 * num_verts
    if o != off + size:
        raise ValueError('NiSkinData block #%d is not self-consistent (consumed %d, size %d)'
                         % (block_index, o - off, size))
    return offsets


def skinned_shapes(n, only=None):
    """[(block index, trishape dict, skin_instance dict)] for every skinned BSTriShape."""
    out = []
    for i, t in enumerate(n.types):
        if t != 'BSTriShape':
            continue
        shape = parse_trishape(n, i)
        if only and shape['name'] != only:
            continue
        if type_of(n, shape['skin']) not in SKIN_TYPES:
            continue
        skin = parse_skin_instance(n, shape['skin'])
        if type_of(n, skin['skin_partition']) != 'NiSkinPartition':
            continue
        out.append((i, shape, skin))
    return out


def shape_vertices(n, skin):
    part = parse_skinpartition(n, skin['skin_partition'])
    if part.get('consumed') != part.get('size'):
        raise ValueError('NiSkinPartition is not self-consistent')
    return part.get('verts') or []


def geometry_center(vertex_lists):
    xs = [v[0] for vl in vertex_lists for v in vl]
    ys = [v[1] for vl in vertex_lists for v in vl]
    zs = [v[2] for vl in vertex_lists for v in vl]
    return ((min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0, (min(zs) + max(zs)) / 2.0)


def collect(root, recurse):
    pattern = os.path.join(root, '**' if recurse else '', '*.nif')
    return sorted(glob.glob(pattern, recursive=recurse))


# ---------------------------------------------------------------- commands
def cmd_audit(args):
    files = collect(args.root, args.recurse)
    print('%d nif(s) under %s' % (len(files), args.root))
    head = ('%-34s %-22s %6s %5s %10s %10s %8s %10s' %
            ('file', 'shape', 'verts', 'bones', 'storedR', 'maxDist', 'ratio', 'ctrDelta'))
    print(head)
    print('-' * len(head))
    suspects = 0
    for path in files:
        rel = os.path.relpath(path, args.root).replace('\\', '/')
        try:
            n = Nif(path)
            shapes = skinned_shapes(n, args.shape)
        except Exception as exc:
            print('%-34s !! %s' % (rel, exc))
            continue
        for i, shape, skin in shapes:
            cx, cy, cz, radius = struct.unpack_from('<4f', n.d, parse_avobject(n, i)['end'])
            centre = (cx, cy, cz)
            verts = shape_vertices(n, skin)
            if not verts:
                continue
            farthest = max(((v[0] - centre[0]) ** 2 + (v[1] - centre[1]) ** 2 +
                            (v[2] - centre[2]) ** 2) ** 0.5 for v in verts)
            gx, gy, gz = geometry_center([verts])
            delta = ((gx - centre[0]) ** 2 + (gy - centre[1]) ** 2 + (gz - centre[2]) ** 2) ** 0.5
            ratio = farthest / radius if radius else float('inf')
            flag = ''
            if args.strict and ratio > args.max_ratio:
                flag = '  <-- sphere too small'
                suspects += 1
            print('%-34s %-22s %6d %5d %10.3f %10.3f %8.5f %10.5f%s' %
                  (rel, shape['name'][:22], len(verts), len(bone_radius_offsets(n, skin['skin_data'])),
                   radius, farthest, ratio, delta, flag))
    if args.strict:
        print('\n%d shape(s) whose stored sphere does not cover the geometry.' % suspects)


def cmd_apply(args):
    files = collect(args.root, args.recurse)
    print('%d nif(s) under %s (radius %.1f, apply=%s)' % (len(files), args.root, args.radius, args.apply))
    hdr = ('%-34s %-22s %5s %9s %7s %10s  %s' %
           ('file', 'shape', 'bones', 'oldR', 'diffB', 'size', 'self-check'))
    print(hdr)
    print('-' * len(hdr))
    ok = skipped = 0
    failed = []
    total_bytes = 0
    for path in files:
        rel = os.path.relpath(path, args.root).replace('\\', '/')
        try:
            n = Nif(path)
            shapes = skinned_shapes(n, args.shape)
        except Exception as exc:
            print('%-34s !! %s' % (rel, exc))
            failed.append(rel)
            continue
        if not shapes:
            continue
        done = all(abs(struct.unpack_from('<f', n.d, parse_avobject(n, i)['end'] + 12)[0] - args.radius) < 1e-3
                   for i, _s, _k in shapes)
        if done:
            print('%-34s %-22s %5s %9s %7s %10d  skip (already %.0f)' %
                  (rel, shapes[0][1]['name'][:22], '', '', '', os.path.getsize(path), args.radius))
            skipped += 1
            continue
        old_radius = struct.unpack_from('<f', n.d, parse_avobject(n, shapes[0][0])['end'] + 12)[0]
        bone_offsets = [bone_radius_offsets(n, skin['skin_data']) for _i, _s, skin in shapes]
        centre = geometry_center([shape_vertices(n, skin) for _i, _s, skin in shapes])
        if not args.apply:
            print('%-34s %-22s %5d %9.3f %7s %10d  dry-run' %
                  (rel, shapes[0][1]['name'][:22], len(bone_offsets[0]), old_radius, '', os.path.getsize(path)))
            continue
        backup = path + '.orig.bak'
        if os.path.exists(backup):
            if open(backup, 'rb').read() != open(path, 'rb').read():
                print('%-34s !! existing backup differs from the file, refusing to write' % rel)
                failed.append(rel)
                continue
        else:
            shutil.copy2(path, backup)
        before = open(path, 'rb').read()
        data = bytearray(before)
        expected = set()
        for (i, _shape, _skin), offsets in zip(shapes, bone_offsets):
            sphere_at = parse_avobject(n, i)['end']
            struct.pack_into('<4f', data, sphere_at, centre[0], centre[1], centre[2], args.radius)
            expected |= set(range(sphere_at, sphere_at + 16))
            for offset in offsets:
                struct.pack_into('<f', data, offset, args.radius)
                expected |= set(range(offset, offset + 4))
        open(path, 'wb').write(bytes(data))
        after = open(path, 'rb').read()
        changed = [k for k in range(len(after)) if before[k] != after[k]]
        outside = [k for k in changed if k not in expected]
        # re-parse and confirm
        m = Nif(path)
        radii = []
        bone_ok = True
        for i, _shape, skin in skinned_shapes(m, args.shape):
            radii.append(struct.unpack_from('<f', m.d, parse_avobject(m, i)['end'] + 12)[0])
            for offset in bone_radius_offsets(m, skin['skin_data']):
                if abs(struct.unpack_from('<f', m.d, offset)[0] - args.radius) > 1e-3:
                    bone_ok = False
        good = (len(after) == len(before) and not outside and bone_ok and
                all(abs(r - args.radius) < 1e-3 for r in radii))
        total_bytes += len(changed)
        if good:
            ok += 1
        else:
            failed.append(rel)
        print('%-34s %-22s %5d %9.3f %7d %10d  r=%s bones=%s outside=%d %s' %
              (rel, shapes[0][1]['name'][:22], len(bone_offsets[0]), old_radius, len(changed),
               len(after), ','.join('%.0f' % r for r in radii), 'ok' if bone_ok else 'BAD',
               len(outside), 'OK' if good else 'FAIL'))
    print('\nsummary: ok=%d skipped=%d failed=%d changed bytes=%d' % (ok, skipped, len(failed), total_bytes))
    if failed:
        print('failed:', failed[:20])
        return 1
    if not args.apply:
        print('(dry-run: nothing written, add --apply)')
    return 0


def cmd_restore(args):
    files = collect(args.root, args.recurse)
    restored = 0
    missing = []
    for path in files:
        backup = path + '.orig.bak'
        if not os.path.exists(backup):
            missing.append(os.path.relpath(path, args.root))
            continue
        rel = os.path.relpath(path, args.root).replace('\\', '/')
        if not args.apply:
            print('would restore %-34s  %d B  %s' % (rel, os.path.getsize(backup), md5(backup)[:12]))
            continue
        shutil.copy2(backup, path)
        ok = md5(path) == md5(backup)
        restored += 1
        print('%-34s %s' % (rel, 'OK' if ok else 'FAIL'))
    print('restore: %d file(s)%s' % (restored if args.apply else len(files) - len(missing),
                                     '' if args.apply else ' (dry-run, add --apply)'))
    if missing:
        print('no .orig.bak for %d file(s), e.g. %s' % (len(missing), missing[:5]))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description='Audit / patch / restore Skyrim SE bounding volumes.')
    sub = parser.add_subparsers(dest='cmd', required=True)

    def common(p):
        p.add_argument('--root', required=True, help='folder that holds the .nif files')
        p.add_argument('--recurse', action='store_true', help='walk sub-folders too')
        p.add_argument('--shape', default=None, help='only this BSTriShape name')

    p_audit = sub.add_parser('audit', help='read-only table of stored vs. real bounds')
    common(p_audit)
    p_audit.add_argument('--strict', action='store_true', help='flag shapes whose sphere is too small')
    p_audit.add_argument('--max-ratio', type=float, default=1.001,
                         help='flag when farthest_vertex / stored_radius exceeds this (default 1.001)')
    p_audit.set_defaults(func=cmd_audit)

    p_apply = sub.add_parser('apply', help='patch the bounding volumes')
    common(p_apply)
    p_apply.add_argument('--radius', type=float, default=512.0, help='radius to write (default 512)')
    p_apply.add_argument('--apply', action='store_true', help='really write (default: dry-run)')
    p_apply.set_defaults(func=cmd_apply)

    p_restore = sub.add_parser('restore', help='put *.orig.bak back')
    common(p_restore)
    p_restore.add_argument('--apply', action='store_true', help='really write (default: dry-run)')
    p_restore.set_defaults(func=cmd_restore)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == '__main__':
    sys.exit(main())
