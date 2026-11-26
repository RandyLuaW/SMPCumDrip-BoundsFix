# -*- coding: utf-8 -*-
"""
nifprobe.py — minimal Skyrim SE (NIF 20.2.0.7 / userver2 = 100) reader.

Field order follows NifSkope's public `nif.xml`. Key points:
  * NiObjectNET(SSE, uv2>=83)：BSLightingShaderProperty 首字段是 Skyrim Shader Type，然后 Name/ExtraData/Controller
  * NiAVObject = NiObjectNET + Flags/Translation/Rotation/Scale/CollisionObject
  * BSTriShape = NiAVObject + BoundingSphere/Skin/ShaderProp/AlphaProp/VertexDesc/NumTri/NumVert/DataSize/...
  * NiSkinData / NiSkinInstance / NiSkinPartition / NiExtraData 系**不含** Name 以外的 AVObject 段
  * SSE 头部带每块尺寸表 → 可精确定位任意块；每块解析必须"消耗字节 == 块尺寸"才算可信

输出（每个 mesh）：存储的 Bounding Sphere vs 按顶点实算的包围盒中心+最大半径、
Shader Flags 1/2（Double_Sided/ZBuffer_Write/No_Fade）、AlphaProperty、骨骼名、NiSkinData 每骨包围球。

用法: python nif_probe.py <a.nif> [<b.nif> ...]
"""
import struct, sys

def rd(d, off, fmt):
    return struct.unpack_from(fmt, d, off)


class Nif(object):
    def __init__(self, path):
        with open(path, 'rb') as f:
            self.d = f.read()
        self.path = path
        self.ok = True
        self.parse_header()

    def parse_header(self):
        d = self.d
        j = d.index(b'\n')
        self.header_string = d[:j].decode('latin1')
        i = j + 1
        self.version, = rd(d, i, '<I'); i += 4
        self.endian = d[i]; i += 1
        self.user_version, = rd(d, i, '<I'); i += 4
        self.num_blocks, = rd(d, i, '<I'); i += 4
        self.user_version2 = None
        if self.version == 0x14020007:
            self.user_version2, = rd(d, i, '<I'); i += 4
            for _ in range(3):
                ln = d[i]; i += 1 + ln
        nbt, = rd(d, i, '<H'); i += 2
        self.block_types = []
        for _ in range(nbt):
            ln, = rd(d, i, '<I'); i += 4
            self.block_types.append(d[i:i + ln].decode('latin1')); i += ln

        variants = []
        for w, fmt in ((2, '<%dH'), (4, '<%dI')):
            try:
                p = i
                idx = list(rd(d, p, fmt % self.num_blocks)); p += w * self.num_blocks
                sizes = list(rd(d, p, '<%dI' % self.num_blocks)); p += 4 * self.num_blocks
                nstr, = rd(d, p, '<I'); p += 4
                maxlen, = rd(d, p, '<I'); p += 4
                strs = []
                for _ in range(nstr):
                    ln, = rd(d, p, '<I'); p += 4
                    strs.append(d[p:p + ln].decode('latin1')); p += ln
                ng, = rd(d, p, '<I'); p += 4 + 4 * ng
                variants.append(dict(w=w, idx=idx, sizes=sizes, nstr=nstr, maxlen=maxlen,
                                     strings=strs, data_start=p,
                                     ti_off=i, sz_off=i + w * self.num_blocks))
            except Exception:
                continue
        best = None
        for v in variants:
            if not all(0 <= x < len(self.block_types) for x in v['idx']):
                continue
            tail = len(d) - (v['data_start'] + sum(v['sizes']))
            if 0 <= tail <= 64 and (best is None or tail < best[0]):
                best = (tail, v)
        if best is None:
            self.ok = False
            self.header_error = '块表定位失败（两种索引宽度都不自洽）'
            return
        v = best[1]
        self.type_index, self.block_sizes, self.strings = v['idx'], v['sizes'], v['strings']
        self.block_width, self.data_start, self.tail = v['w'], v['data_start'], best[0]
        self.typeindex_off, self.size_array_off = v['ti_off'], v['sz_off']
        self.block_start = []
        p = self.data_start
        for s in self.block_sizes:
            self.block_start.append(p); p += s
        self.types = [self.block_types[t] for t in self.type_index]

    def s(self, idx):
        return self.strings[idx] if (idx is not None and 0 <= idx < len(self.strings)) else ''

    def block(self, b):
        return self.block_start[b], self.block_sizes[b]


# ---------------- 块解析 ----------------
def type_of(n, ref):
    return n.types[ref] if 0 <= ref < n.num_blocks else None


def parse_objectnet(n, b):
    """NiObjectNET：BSLightingShaderProperty 首字段是 Skyrim Shader Type（uv2>=83）。"""
    d = n.d; off, sz = n.block(b); start = off
    shader_type = None
    if n.types[b] == 'BSLightingShaderProperty' and (n.user_version2 or 0) >= 83:
        shader_type, = rd(d, off, '<I'); off += 4
    name, = rd(d, off, '<i'); off += 4
    ndata, = rd(d, off, '<I'); off += 4
    if ndata > 64 or off + 4 * ndata + 4 > start + sz:
        raise ValueError('NiObjectNET 越界: block#%d(%s) ndata=%d size=%d' % (b, n.types[b], ndata, sz))
    refs = list(rd(d, off, '<%dI' % ndata)) if ndata else []
    off += 4 * ndata
    ctrl, = rd(d, off, '<I'); off += 4
    return dict(name=n.s(name), name_idx=name, n_extra=ndata, extra=refs, controller=ctrl,
                shader_type=shader_type, begin=start, end=off, size=sz)


def parse_name_only(n, b):
    """NiExtraData 系（NiStringExtraData / BSBehaviorGraphExtraData）：只有 Name，没有 ExtraData/Controller。"""
    d = n.d; off, sz = n.block(b)
    name, = rd(d, off, '<i')
    return dict(name=n.s(name), name_idx=name, begin=off, size=sz, end=off + 4)


def parse_avobject(n, b):
    o = parse_objectnet(n, b)
    d = n.d; off = o['end']
    flags, = rd(d, off, '<I'); off += 4
    trans = rd(d, off, '<3f'); off += 12
    rot = rd(d, off, '<9f'); off += 36
    scale, = rd(d, off, '<f'); off += 4
    coll, = rd(d, off, '<I'); off += 4
    o.update(flags=flags, translation=trans, rotation=rot, scale=scale, collision=coll, end=off)
    return o


def stride_from_arg(arg):
    s = 12 if (arg & 16) else 6      # 位置：全精度 3×float / 半精度 3×half（nif.xml 未列半精度，实测补）
    if arg & 16:
        s += 4                       # Bitangent X(float) 或 Unknown Int
    if arg & 32:
        s += 4
    if arg & 128:
        s += 4
        if arg & 256:
            s += 4
    if arg & 512:
        s += 4
    if arg & 1024:
        s += 12
    if arg & 4096:
        s += 4
    return s


def parse_trishape(n, b):
    d = n.d
    o = parse_avobject(n, b)
    off = o['end']
    bc = rd(d, off, '<3f'); off += 12
    radius, = rd(d, off, '<f'); off += 4
    skin, = rd(d, off, '<I'); off += 4
    shader, = rd(d, off, '<I'); off += 4
    alpha, = rd(d, off, '<I'); off += 4
    desc, = rd(d, off, '<Q'); off += 8
    arg, = rd(d, o['end'] + 13, '<H')
    num_tri, = rd(d, off, '<H'); off += 2
    num_vert, = rd(d, off, '<H'); off += 2
    data_size, = rd(d, off, '<I'); off += 4
    stride = stride_from_arg(arg)
    verts = []
    if data_size > 0 and num_vert:
        v_start = off
        if arg & 16:
            for k in range(num_vert):
                verts.append(rd(d, v_start + k * stride, '<3f'))
        else:
            for k in range(num_vert):
                verts.append(struct.unpack_from('<3e', d, v_start + k * stride))
        off += num_vert * stride + 6 * num_tri
    pds, = rd(d, off, '<I'); off += 4
    if pds > 0:
        off += 12 * num_vert + 6 * num_tri
    o.update(dict(bound_center=bc, bound_radius=radius, skin=skin, shader=shader, alpha=alpha,
                  vertex_desc=desc, vertex_arg=arg, num_tri=num_tri, num_vert=num_vert,
                  data_size=data_size, stride=stride, consumed=off - o['begin'], verts=verts))
    return o


def parse_alpha(n, b):
    o = parse_objectnet(n, b)
    d = n.d; off = o['end']
    fl, = rd(d, off, '<H'); th = d[off + 2]
    o.update(a_flags=fl, threshold=th, blend=bool(fl & 1), alpha_test=bool(fl >> 9 & 1),
             test_mode=(fl >> 10) & 7, no_sorter=bool(fl >> 13 & 1), consumed=off + 3 - o['begin'])
    return o


def parse_shader(n, b):
    o = parse_objectnet(n, b)
    d = n.d; off = o['end']
    f1, f2 = rd(d, off, '<2I'); off += 8
    uvoff = rd(d, off, '<2f'); off += 8
    uvsc = rd(d, off, '<2f'); off += 8
    texset, = rd(d, off, '<I'); off += 4
    o.update(shader_flags1=f1, shader_flags2=f2, uv_offset=uvoff, uv_scale=uvsc,
             texture_set=texset, tex_type=type_of(n, texset))
    return o


def parse_skin_instance(n, b):
    """NiSkinInstance 系：继承 NiObject（无 Name/AVObject 段）。"""
    d = n.d; off, sz = n.block(b)
    o = dict(begin=off, size=sz, type=n.types[b])
    data_ref, = rd(d, off, '<I'); off += 4
    part_ref, = rd(d, off, '<I'); off += 4
    skel, = rd(d, off, '<I'); off += 4
    nb, = rd(d, off, '<I'); off += 4
    bones = list(rd(d, off, '<%dI' % nb)) if nb else []
    off += 4 * nb
    o.update(skin_data=data_ref, skin_partition=part_ref, skeleton=skel, bones=bones)
    if n.types[b] == 'BSDismemberSkinInstance':
        npart, = rd(d, off, '<i'); off += 4
        parts = []
        for _ in range(max(0, npart)):
            pf, = rd(d, off, '<H'); pt, = rd(d, off + 2, '<i'); off += 6
            parts.append((hex(pf), pt))
        o.update(parts=parts)
    o['consumed'] = off - o['begin']
    return o


def parse_skinpartition(n, b):
    """NiSkinPartition (SSE)：顶点缓冲在块内，DataSize/VertexSize = 顶点数；每分区一个 SkinPartition 结构。
    自证：全部消耗字节必须 == 块尺寸。"""
    d = n.d; off, sz = n.block(b)
    o = off
    npart, = rd(d, o, '<I'); o += 4
    dsize, = rd(d, o, '<I'); o += 4
    vsize, = rd(d, o, '<I'); o += 4
    desc_off = o
    desc, = rd(d, o, '<Q'); o += 8
    arg, = rd(d, desc_off + 5, '<H')
    nvbuf = (dsize // vsize) if vsize else 0
    v_off = o
    o += nvbuf * vsize
    parts = []
    for _ in range(npart):
        p = {}
        p['num_vertices'], = rd(d, o, '<H'); o += 2
        p['num_triangles'], = rd(d, o, '<H'); o += 2
        p['num_bones'], = rd(d, o, '<H'); o += 2
        p['num_strips'], = rd(d, o, '<H'); o += 2
        p['num_weights'], = rd(d, o, '<H'); o += 2
        p['bones'] = list(rd(d, o, '<%dH' % p['num_bones'])) if p['num_bones'] else []
        o += 2 * p['num_bones']
        has_vmap = d[o]; o += 1
        if has_vmap:
            p['vmap'] = list(rd(d, o, '<%dH' % p['num_vertices'])); o += 2 * p['num_vertices']
        has_w = d[o]; o += 1
        if has_w:
            o += 4 * p['num_vertices'] * p['num_weights']
        o += 2 * p['num_strips']                     # Strip Lengths
        has_faces = d[o]; o += 1
        if has_faces and p['num_strips'] == 0:
            o += 6 * p['num_triangles']
        has_bi = d[o]; o += 1
        if has_bi:
            o += p['num_vertices'] * p['num_weights']
        o += 2                                        # Unknown Short (uv2>34)
        p_desc, = rd(d, o, '<Q'); o += 8
        o += 6 * p['num_triangles']                   # Triangles Copy
        p['vertex_desc'] = p_desc
        parts.append(p)
    # 取顶点
    verts = []
    if nvbuf and vsize:
        for k in range(nvbuf):
            if arg & 16:
                verts.append(rd(d, v_off + k * vsize, '<3f'))
            else:
                verts.append(struct.unpack_from('<3e', d, v_off + k * vsize))
    return dict(num_part=npart, data_size=dsize, vertex_size=vsize, vertex_arg=arg,
                n_buf_verts=nvbuf, parts=parts, verts=verts, consumed=o - off, size=sz)


def bounds_of(verts):
    xs = [v[0] for v in verts]; ys = [v[1] for v in verts]; zs = [v[2] for v in verts]
    bc = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, (min(zs) + max(zs)) / 2)
    md = max(((v[0] - bc[0]) ** 2 + (v[1] - bc[1]) ** 2 + (v[2] - bc[2]) ** 2) ** .5 for v in verts)
    return bc, md, (min(xs), max(xs), min(ys), max(ys), min(zs), max(zs))


def parse_skindata(n, b):
    d = n.d; off, sz = n.block(b)
    o = off
    rot = rd(d, o, '<9f'); o += 36
    trans = rd(d, o, '<3f'); o += 12
    scl, = rd(d, o, '<f'); o += 4
    nb, = rd(d, o, '<I'); o += 4
    hasw = d[o]; o += 1
    bones = []
    for _ in range(nb):
        tr = rd(d, o, '<9f'); o2 = o + 36
        t3 = rd(d, o2, '<3f'); o2 += 12
        s2, = rd(d, o2, '<f'); o2 += 4
        boff = rd(d, o2, '<3f'); o2 += 12
        brad, = rd(d, o2, '<f'); o2 += 4
        nv, = rd(d, o2, '<H'); o2 += 2
        if hasw:
            o2 += 6 * nv
        bones.append(dict(bound_offset=boff, bound_radius=brad, num_vert=nv))
        o = o2
    return dict(num_bones=nb, has_weights=hasw, bones=bones, consumed=o - off, size=sz,
                skin_translation=trans, skin_scale=scl)


# ---------------- 报告 ----------------
def report(path):
    print('#' * 100)
    print('文件:', path)
    n = Nif(path)
    if not n.ok:
        print('  !!', n.header_error); return
    print('  header: %s | ver=0x%08X uv=%d uv2=%s 块数=%d 索引宽度=%dB 尾部余量=%dB'
          % (n.header_string, n.version, n.user_version, n.user_version2, n.num_blocks,
             n.block_width, n.tail))
    print('  根块: #0 %s name=%r  额外数据=%d' % (n.types[0], parse_avobject(n, 0)['name'],
                                                parse_avobject(n, 0)['n_extra']))
    import collections
    print('  块类型统计:', dict(collections.Counter(n.types)))

    for b, t in enumerate(n.types):          # 额外数据（物理/行为图标记）
        if t == 'NiStringExtraData':
            o = parse_name_only(n, b)
            sd, = rd(n.d, o['end'], '<i')
            print('  NiStringExtraData #%d name=%r 值=%r (自洽=%s)'
                  % (b, o['name'], n.s(sd), o['end'] + 4 - o['begin'] == o['size']))
        if t == 'BSBehaviorGraphExtraData':
            o = parse_name_only(n, b)
            bg, = rd(n.d, o['end'], '<i')
            cb = n.d[o['end'] + 4]
            print('  BSBehaviorGraphExtraData #%d name=%r 行为图=%r ControlsBaseSkeleton=%d (自洽=%s)'
                  % (b, o['name'], n.s(bg), cb, o['end'] + 5 - o['begin'] == o['size']))

    shapes = [b for b, t in enumerate(n.types) if t in ('BSTriShape', 'NiTriShape')]
    print('  --- BSTriShape %d 个 ---' % len(shapes))
    for b in shapes:
        s = parse_trishape(n, b)
        print('  [块 %d] name=%r 尺寸=%d 消耗=%d %s' %
              (b, s['name'], s['size'], s['consumed'], 'OK' if s['consumed'] == s['size'] else '**PARSE-FAIL**'))
        print('      verts=%d tris=%d data_size=%d stride=%d 数据反推步长=%s'
              % (s['num_vert'], s['num_tri'], s['data_size'], s['stride'],
                 ((s['data_size'] - 6 * s['num_tri']) / s['num_vert'] if s['num_vert'] else 'NA')))
        print('      VertexDesc=0x%016X ARG=0x%04X  Flags(AVObject)=0x%08X'
              % (s['vertex_desc'], s['vertex_arg'], s['flags']))
        print('      存储 Bounding Sphere: center=(%.3f,%.3f,%.3f) radius=%.3f'
              % (tuple(s['bound_center']) + (s['bound_radius'],)))
        if s['verts']:
            xs = [v[0] for v in s['verts']]; ys = [v[1] for v in s['verts']]; zs = [v[2] for v in s['verts']]
            bc = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, (min(zs) + max(zs)) / 2)
            md = max(((v[0] - bc[0]) ** 2 + (v[1] - bc[1]) ** 2 + (v[2] - bc[2]) ** 2) ** .5 for v in s['verts'])
            same = abs(md - s['bound_radius']) < 1.0 and all(abs(a - c) < 1.0 for a, c in zip(bc, s['bound_center']))
            print('      按顶点实算: 包围盒中心=(%.3f,%.3f,%.3f) 最大半径=%.3f  => 与存储值 %s'
                  % (bc + (md, '一致' if same else '**不一致**')))
            print('      坐标范围 x[%.1f,%.1f] y[%.1f,%.1f] z[%.1f,%.1f]'
                  % (min(xs), max(xs), min(ys), max(ys), min(zs), max(zs)))
        if type_of(n, s['shader']) == 'BSLightingShaderProperty':
            sh = parse_shader(n, s['shader'])
            f1, f2 = sh['shader_flags1'], sh['shader_flags2']
            print('      Shader[%d] Flags1=0x%08X Flags2=0x%08X -> DoubleSided=%s ZBufferWrite=%s NoFade=%s VColor=%s | 贴图集=%s'
                  % (s['shader'], f1, f2, bool(f2 >> 4 & 1), bool(f2 & 1), bool(f2 >> 3 & 1),
                     bool(f2 >> 5 & 1), sh['tex_type']))
        if type_of(n, s['alpha']) == 'NiAlphaProperty':
            a = parse_alpha(n, s['alpha'])
            print('      Alpha[%d] flags=0x%04X 混合=%s alpha测试=%s 测试模式=%d 无排序器=%s 阈值=%d'
                  % (s['alpha'], a['a_flags'], a['blend'], a['alpha_test'], a['test_mode'],
                     a['no_sorter'], a['threshold']))
        if type_of(n, s['skin']) in ('NiSkinInstance', 'BSDismemberSkinInstance'):
            si = parse_skin_instance(n, s['skin'])
            print('      Skin[%d] %s bones=%d 自洽=%s 分区数=%s' %
                  (s['skin'], si['type'], len(si['bones']), si['consumed'] == si['size'],
                   len(si.get('parts', []))))
            if si.get('parts'):
                print('      Dismember 分区(PartFlags, BodyPart): %s' % si['parts'])
            if type_of(n, si['skin_partition']) == 'NiSkinPartition':
                sp = parse_skinpartition(n, si['skin_partition'])
                print('      NiSkinPartition[%d] 分区=%d 顶点缓冲=%d 步长=%d ARG=0x%04X 自洽=%s(%d/%d)'
                      % (si['skin_partition'], sp['num_part'], sp['n_buf_verts'], sp['vertex_size'],
                         sp['vertex_arg'], sp['consumed'] == sp['size'], sp['consumed'], sp['size']))
                for i, p in enumerate(sp['parts']):
                    vm = p.get('vmap')
                    print('        分区%d: 顶点=%d 三角=%d 骨骼=%d 权重/顶点=%d 顶点映射=%s'
                          % (i, p['num_vertices'], p['num_triangles'], p['num_bones'],
                             p['num_weights'], ('%d..%d' % (min(vm), max(vm))) if vm else '无'))
                if sp['verts'] and sp['consumed'] == sp['size']:
                    bc, md, rng = bounds_of(sp['verts'])
                    half = ((rng[1] - rng[0]) / 2, (rng[3] - rng[2]) / 2, (rng[5] - rng[4]) / 2)
                    encl = (half[0] ** 2 + half[1] ** 2 + half[2] ** 2) ** .5
                    same = abs(md - s['bound_radius']) < 1.0 and all(
                        abs(a - c) < 1.0 for a, c in zip(bc, s['bound_center']))
                    print('        存储 Bounding Sphere = center=(%.3f,%.3f,%.3f) r=%.3f'
                          % (tuple(s['bound_center']) + (s['bound_radius'],)))
                    print('        顶点实算            = center=(%.3f,%.3f,%.3f) r=%.3f  => %s'
                          % (bc + (md, '一致(包围体正常)' if same else '**不一致（会被剔除误判）**')))
                    print('        顶点范围 x[%.1f,%.1f] y[%.1f,%.1f] z[%.1f,%.1f]' % rng)
                    print('        推荐包围球(用AABB中心+外接半径, 宁大不小) = center=(%.3f,%.3f,%.3f) r=%.3f'
                          % (bc + (encl,)))
                    print('        超出存储球的顶点比例 = %.1f%%'
                          % (100.0 * sum(1 for v in sp['verts']
                                        if ((v[0] - s['bound_center'][0]) ** 2 + (v[1] - s['bound_center'][1]) ** 2 +
                                            (v[2] - s['bound_center'][2]) ** 2) ** .5 > s['bound_radius'])
                             / len(sp['verts'])))
            names = []
            for bb in si['bones'][:40]:
                if type_of(n, bb) in ('NiNode', 'NiBone'):
                    names.append(parse_avobject(n, bb)['name'])
            print('      骨骼名: %s' % ', '.join(names))
            if type_of(n, si['skin_data']) == 'NiSkinData':
                sd = parse_skindata(n, si['skin_data'])
                print('      NiSkinData bones=%d 自洽=%s' % (sd['num_bones'], sd['consumed'] == sd['size']))
                bad = [(i, x) for i, x in enumerate(sd['bones']) if x['bound_radius'] <= 0]
                print('      骨骼包围球 radius<=0 的个数: %d/%d' % (len(bad), len(sd['bones'])))
                if sd['num_bones'] <= 4:          # 少骨骼时逐条列出，便于判断蒙皮包围体是否也过期
                    for i, x in enumerate(sd['bones']):
                        nm = parse_avobject(n, si['bones'][i])['name'] if i < len(si['bones']) else '?'
                        print('        bone[%d] %-32r offset=(%.2f,%.2f,%.2f) r=%.3f 顶点数=%d'
                              % (i, nm, x['bound_offset'][0], x['bound_offset'][1], x['bound_offset'][2],
                                 x['bound_radius'], x['num_vert']))


if __name__ == '__main__':
    for p in sys.argv[1:]:
        try:
            report(p)
        except Exception as e:
            import traceback
            print('!!! 失败:', p, e); traceback.print_exc()
