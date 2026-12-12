#!/usr/bin/env python3
"""Compose the 4K (3840x2160) proof video from a recorded run (runs/NAME/).
Everything drawn comes from the run's own logs: the 30 Hz ticks emitted by ocean.py on the China-side
machine (CRC32 of the displayed frame + telemetry), the command/event log, and the tcpdump header stream.
The picture itself is re-decoded here from the same compressed file and shown only if its CRC32 matches.
All IPv4 addresses are masked before drawing.

usage: render.py RUN_DIR OUT.mp4 [--t0 S] [--t1 S] [--scale 1.0|0.5] [--frames-dir DIR]
"""
import argparse, base64, bisect, json, math, os, re, subprocess, sys
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from multiprocessing import Pool

ap = argparse.ArgumentParser()
ap.add_argument('run'); ap.add_argument('out')
ap.add_argument('--t0', type=float, default=None); ap.add_argument('--t1', type=float, default=None)
ap.add_argument('--scale', type=float, default=1.0)
ap.add_argument('--stills', default='', help='comma list of times: write JPG stills instead of video')
ap.add_argument('--audio', default='', help='original song (aligned to the first played frame; not sent through the loop)')
ap.add_argument('--crf', type=int, default=16)
ap.add_argument('--caption', default='', help='segment caption, e.g. 实录片段 1/3')
ap.add_argument('--bin', default='work/badapple.bin', help='same compressed file that was injected (reference decode for CRC matching)')
ap.add_argument('--lib', default='work/codec.dylib')
ap.add_argument('--procs', type=int, default=12)
A = ap.parse_args()

PF = '/System/Library/AssetsV2/com_apple_MobileAsset_Font7/3419f2a427639ad8c8e139149a287865a90fa17e.asset/AssetData/PingFang.ttc'
MONO = '/System/Library/Fonts/Menlo.ttc'
def font(sz, bold=False):
    # PingFang.ttc face index: SC Regular=? find by name once
    return ImageFont.truetype(PF, sz, index=FACE_B if bold else FACE_R)
def _faces():
    r = b = 0
    for i in range(40):
        try: f = ImageFont.truetype(PF, 20, index=i)
        except Exception: break
        n = ' '.join(f.getname())
        if n == 'PingFang SC Regular': r = i
        if n == 'PingFang SC Semibold': b = i
    return r, b
FACE_R, FACE_B = _faces()
MF = lambda sz: ImageFont.truetype(MONO, sz)

W, H = 3840, 2160
BG = (11, 11, 15); FG = (235, 235, 240); DIM = (140, 140, 150); ORANGE = (255, 170, 60); CYAN = (70, 210, 255); RED = (255, 72, 72); GREEN = (90, 220, 130)

# ---------------- load run ----------------
ticks, evs = [], []
for line in open(os.path.join(A.run, 'ocean.jsonl')):
    d = json.loads(line)
    (ticks if d['ev'] == 'tick' else evs).append(d)
TT = [d['t'] for d in ticks]
# ---- reference decode: the player reports only a CRC32 of each displayed frame; we decode the same
# compressed GOPs here and show the frame whose CRC matches (mismatches are counted and reported).
import ctypes, struct, zlib
_lib = ctypes.CDLL(A.lib); _lib.dec_chunk.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
_raw = open(A.bin, 'rb').read(); assert _raw[:8] == b'OCRMBIN2'
_W, _H, _GOP, _NF, _NG, _N, _K = struct.unpack('<HHHHHBB', _raw[8:20]); _LG = struct.unpack('<%dH' % _NG, _raw[20:20 + 2 * _NG])
REF = np.zeros((_NF, _H, _W), np.uint8); _off = 20 + 2 * _NG
for _g in range(_NG):
    _d = _raw[_off:_off + _K * _LG[_g]]; _off += _K * _LG[_g]
    _nc, _t, _gp, _ln = struct.unpack_from('<HBBH', _d, 0); _a0 = _gp * _GOP; _T = min(_NF, _a0 + _GOP) - _a0
    _o = np.zeros((_T, _H, _W), np.uint8); _lib.dec_chunk(_d[6:6 + _ln], _ln, _T, _H, _W, _o.ctypes.data); REF[_a0:_a0 + _T] = _o
REFCRC = [zlib.crc32(np.packbits(REF[i]).tobytes()) for i in range(_NF)]
ZCRC = zlib.crc32(np.packbits(np.zeros((_H, _W), np.uint8)).tobytes())
SHOWN = []; MISMATCH = 0; _last = -1
for d in ticks:
    c = d.get('img'); f = d['f']; idx = None
    if c is None or f < 0: SHOWN.append(None); continue
    if c == ZCRC and _last < 0: SHOWN.append(-1); continue
    for cand in range(min(f, _NF - 1), max(-1, min(f, _NF - 1) - 400), -1):
        if REFCRC[cand] == c: idx = cand; break
    if idx is None: MISMATCH += 1; idx = _last
    SHOWN.append(idx); _last = idx
print('reference decode ok; ticks with frame CRC not matching any reference frame:', MISMATCH, file=sys.stderr)
E = {}
for e in evs: E.setdefault(e['ev'], []).append(e)
loaded = E['loaded'][0]; NG = loaded['groups']; NN = loaded['n']; KK = loaded['k']
wall_off = evs[0]['wall'] - evs[0]['t']
t_rm = [e for e in E['cmd'] if e['cmd'].startswith('rm -f')][0]['t']
t_play = E['play_start'][0]['t'] if 'play_start' in E else 1e9
t_off = E['reflect_off'][0]['t'] if 'reflect_off' in E else 1e9
t_evap = E['evaporated'][0]['t'] if 'evaporated' in E else 1e9
t_drop = E['test_drop'][0]['t'] if 'test_drop' in E else 1e9
drop_g = E['test_drop'][0]['g'] if 'test_drop' in E else None
t_lost = [e['t'] for e in E.get('group_lost', [])]
T_FAIL = next((d['t'] for d in ticks if d.get('fail', -1) >= 0), 1e9)
T_FAIL_END = max([d['t'] for d in ticks if d.get('fail', -1) >= 0] or [1e9])
# last frame change after off -> freeze moment
t_freeze = 1e9
if t_off < 1e9:
    ev_ = E.get('evaporated', [{}])[0]
    t_freeze = ev_.get('last_rx') or t_off
PLAY_T0 = E['play_start'][0]['t'] if 'play_start' in E else None
START_F = E['play_start'][0]['frame'] if 'play_start' in E else 0
FAIL = {}
FBCUM = np.maximum.accumulate(np.array([d.get('fbuf', 0) for d in ticks]))
WIN_S = 1.8
for e in E.get('test_drop', []): FAIL[e['g']] = dict(frames=e['frames'], got=e.get('got', 0), why='对照实验：在该圈主动中止此组的重注入')
for e in E.get('group_lost', []): FAIL[e['g']] = dict(frames=e['frames'], got=e['got'], why='链路丢包导致')
EVAP_MS = E['evaporated'][0]['evap_ms'] if 'evaporated' in E else 0
RXS = [(d['t'], d['rx'], d.get('expired', 0)) for d in ticks]
def loss_rate(t):
    i = bisect.bisect_right(TT, t) - 1; j = bisect.bisect_right(TT, t - 2.0) - 1
    if i < 0 or j < 0 or not ticks[i]['fwd_on']: return None
    drx = RXS[i][1] - RXS[j][1]; dex = RXS[i][2] - RXS[j][2]
    return dex / (drx + dex) if drx + dex > 0 else None
rtt_all = [d['rtt_p50'] for d in ticks if d['rtt_p50'] and d['fwd_on']]
LOOP_MS = float(np.median(rtt_all)) if rtt_all else 780.0
wire = E['injected'][0]['wire_bytes']; film_bytes = loaded['bytes']

# tcpdump lines (masked)
TD = []
tdp = os.path.join(A.run, 'tcpdump.txt')
if os.path.exists(tdp):
    for line in open(tdp, errors='replace'):
        m = re.match(r'(\d+\.\d+) IP (\S+) > (\S+): UDP, length (\d+)', line)
        if not m: continue
        TD.append((float(m.group(1)) - wall_off, m.group(2), m.group(3), int(m.group(4))))
TDT = [x[0] for x in TD]
def mask_ep(ep):
    ip, _, port = ep.rpartition('.')
    if ip.startswith('192.168.') or ip.startswith('10.'): return '本机.' + port
    return '美东反射点.' + port
IPRE = re.compile(r'\b\d{1,3}(?:\.\d{1,3}){3}\b')
def mask_text(s): return IPRE.sub('●.●.●.●', s)

# ---------------- helpers ----------------
def tick_at(t):
    i = bisect.bisect_right(TT, t) - 1
    return ticks[i] if i >= 0 else None
def tick_idx(t): return bisect.bisect_right(TT, t) - 1

def text(dr, xy, s, f, fill=FG, anchor='la'):
    dr.text(xy, s, font=f, fill=fill, anchor=anchor)

F_T = font(64, True); F_CHIP = font(46, True); F_L = font(40); F_LB = font(44, True); F_BIG = font(96, True)
F_S = font(34); F_XS = font(30); M_S = MF(28); F_V = font(58, True); F_VS = font(40, True)

VX, VY, VW, VH = 60, 230, 2400, 1800          # video area
PX = 2520; PW = W - PX - 50                    # right panel

def film_image(idx, fade=0.0):
    bits = REF[idx] if idx is not None and idx >= 0 else np.zeros((120, 160), np.uint8)
    g = ((1 - bits) * 255).astype(np.uint8)
    im = Image.fromarray(g, 'L').resize((VW, VH), Image.BILINEAR).filter(ImageFilter.GaussianBlur(9))
    a = np.asarray(im).astype(np.float32)
    a = np.clip((a - 128) * 5.0 + 128, 0, 255)            # smooth contour, crisp anti-aliased edge (display filter only)
    if fade > 0: a = a * (1 - fade) + 40 * fade
    return Image.fromarray(a.astype(np.uint8), 'L').convert('RGB')

def hatch(im, dr, x0, y0, x1, y1):
    w, h = x1 - x0, y1 - y0
    t = Image.new('RGB', (w, h), (60, 10, 14)); td = ImageDraw.Draw(t)
    for k in range(-h, w, 46): td.line([(k, h), (k + h, 0)], fill=(170, 30, 40), width=10)
    im.paste(t, (x0, y0)); dr.rectangle([x0, y0, x1, y1], outline=RED, width=8)

def chart(dr, x, y, w, h, series, t, span, vmax, color, label, unit_fmt, vmin=0.0):
    dr.rectangle([x, y, x + w, y + h], fill=(18, 18, 24), outline=(50, 50, 60), width=2)
    text(dr, (x + 16, y + 10), label, F_S, DIM)
    pts = [(tt, v) for tt, v in series if t - span <= tt <= t and v is not None]
    if len(pts) > 1:
        xy = [(x + w * (1 - (t - tt) / span), y + h - 12 - (h - 70) * (min(max(v, vmin), vmax) - vmin) / (vmax - vmin)) for tt, v in pts]
        dr.line(xy, fill=color, width=5)
    if pts: text(dr, (x + w - 16, y + 10), unit_fmt(pts[-1][1]), F_LB, color, 'ra')

SER_INF = [(d['t'], d['infl'] / 1e6) for d in ticks]
SER_RTT = [(d['t'], d['rtt_p50']) for d in ticks]

STAGES = ['① 链路注入与本地源清除', '② 跨洋环路在途循环', '③ 超出纠删容限对照', '④ 反射终止，在途数据归零']
def stage_of(t):
    if t >= t_off: return 3
    if T_FAIL <= t <= T_FAIL_END + 1.0: return 2
    if t >= t_play: return 1
    if t >= t_rm: return 0
    return -1

def draw_frame(t):
    im = Image.new('RGB', (W, H), BG); dr = ImageDraw.Draw(im)
    d = tick_at(t); st = stage_of(t)
    # ---- stage chips
    x = 60
    for i, s in enumerate(STAGES):
        on = i <= st or (i == 2 and t > T_FAIL); cur = i == st
        tw = dr.textlength(s, font=F_CHIP) + 60
        dr.rounded_rectangle([x, 50, x + tw, 160], 22, fill=(ORANGE if cur else (45, 45, 55) if on else (22, 22, 28)),
                             outline=(ORANGE if on else (60, 60, 70)), width=3)
        text(dr, (x + 30, 105), s, F_CHIP, (20, 20, 20) if cur else (FG if on else (95, 95, 105)), 'lm')
        x += tw + 26
    # ---- video area
    if d is not None and d.get('img') is not None and d['f'] >= 0:
        fade = 0.0
        if t > t_freeze: fade = min(1.0, (t - t_freeze) / 0.8) * 0.82
        im.paste(film_image(SHOWN[tick_idx(t)], fade), (VX, VY))
        fl = d.get('fail', -1)
        if fl >= 0 and t < t_freeze:
            dr.rectangle([VX, VY, VX + VW, VY + VH], fill=(34, 34, 40))
            info = FAIL.get(fl, {})
            text(dr, (VX + VW // 2, VY + VH // 2 - 110), '第 %d–%d 帧：解码失败' % tuple(info.get('frames', [0, 0])), font(76, True), FG, 'mm')
            text(dr, (VX + VW // 2, VY + VH // 2 + 10), '第 %d 组本圈有效分片 %d / %d，少于 %d，超出 RS(%d,%d) 纠删容限' % (fl, info.get('got', 0), NN, KK, NN, KK), F_V, (230, 190, 120), 'mm')
            text(dr, (VX + VW // 2, VY + VH // 2 + 110), info.get('why', ''), F_VS, DIM, 'mm')
        if t >= t_freeze:
            dr.rounded_rectangle([VX + VW // 2 - 900, VY + VH // 2 - 150, VX + VW // 2 + 900, VY + VH // 2 + 150], 24, fill=(0, 0, 0))
            text(dr, (VX + VW // 2, VY + VH // 2 - 50), 'UDP 反射已停止，在途数据归零（约 1 圈 RTT）', font(66, True), FG, 'mm')
            text(dr, (VX + VW // 2, VY + VH // 2 + 60), '停止后 %.0f ms 收到最后一个分片；此后无数据可供解码' % EVAP_MS, F_VS, ORANGE, 'mm')
        # frame counter
        f = d['f']
        text(dr, (VX + 24, VY + VH - 24), '帧 %d / 6570' % min(f, 6569), F_LB, (255, 120, 40), 'ld')
    else:
        dr.rectangle([VX, VY, VX + VW, VY + VH], fill=(24, 24, 30))
        msg = '链路注入中…' if t < t_rm else '等待首圈回传…'
        text(dr, (VX + VW // 2, VY + VH // 2), msg, font(72, True), DIM, 'mm')
    dr.rectangle([VX, VY, VX + VW, VY + VH], outline=(60, 60, 70), width=3)
    # ---- right panel: key numbers
    y = 230
    def kv(label, val, color=FG, sub=None):
        nonlocal y
        text(dr, (PX, y), label, F_L, DIM)
        text(dr, (PX + PW, y - 18), val, F_V, color, 'ra')
        if sub: text(dr, (PX + PW, y + 50), sub, F_XS, DIM, 'ra'); y += 40
        y += 92
    kv('本地源文件', ('%d KB' % (film_bytes // 1000)) if t < t_rm else '0 B（已移除）', GREEN if t >= t_rm else FG)
    infl = d['infl'] if d else 0
    kv('在途数据量', '%.2f MB' % (infl / 1e6), CYAN)
    rt = d['rtt_p50'] if d else None
    kv('单圈 RTT（中位）', ('%d ms' % rt) if rt else '—', FG)
    lap = d['lap'] if d else 0
    kv('累计循环圈数', '%d' % lap, FG)
    km = lap * LOOP_MS / 1000 * 204000
    kv('等效光纤传播距离', '%.2f × 10⁶ km' % (km / 1e6), FG, '圈数 × 单圈 RTT × 2.04×10⁵ km/s；RTT 含排队与处理时延，为上界')
    rl = d['regen_live'] if d else 0; rp = d['regen_peak'] if d else 0
    kv('本地组再生暂存（当前 / 峰值）', '%d / %d KB' % (rl // 1000, rp // 1000), FG, '各组仅在经过本机时暂存至多 20 个分片，重建后清零')
    fb = d.get('fbuf', 0) if d else 0
    kv('本地解码缓冲（当前 / 峰值）', '%d / %d KB' % (fb // 1000, (int(FBCUM[tick_idx(t)]) if d else 0) // 1000), FG, '已解码、待播放的帧，至多 %.1f s' % WIN_S)
    lr = loss_rate(t)
    kv('链路丢包率 · RS 重建分片 · CRC 错', '%s · %d · %d' % (('%.1f%%' % (lr * 100)) if lr is not None else '—', d['regen'] if d else 0, d['crc'] if d else 0), FG)
    # charts
    y += 10
    chart(dr, PX, y, PW, 170, SER_INF, t, 12.0, max(1.8, wire / 1e6 * 1.3), CYAN, '在途数据量（MB，近 12 s）', lambda v: '%.2f MB' % v)
    y += 182
    chart(dr, PX, y, PW, 140, SER_RTT, t, 12.0, 2000, ORANGE, '单圈 RTT（ms，近 12 s）', lambda v: '%d ms' % v, vmin=0)
    y += 155
    # memory map
    text(dr, (PX, y), '分片状态：%d 组 × %d 分片（亮：2 s 内经过本机；红：组失效）' % (NG, NN), F_XS, DIM); y += 46
    cw = PW // NN; chh = 2
    if d:
        k = tick_idx(t)
        while k > 0 and ticks[k].get('alive') is None: k -= 1
        def _al(k):
            while k > 0 and ticks[k].get('alive') is None: k -= 1
            return np.unpackbits(np.frombuffer(base64.b64decode(ticks[k]['alive']), np.uint8))[:NG * NN].reshape(NG, NN) if ticks[k].get('alive') else np.zeros((NG, NN), np.uint8)
        alive = _al(k) | _al(max(0, k - 30))  # each bitmap = seen within 1 s; OR of two 1 s apart = within 2 s
        dead = set(d['dead'])
        for g in range(NG):
            for i in range(NN):
                c = RED if g in dead else (CYAN if alive[g, i] else (38, 38, 46))
                dr.rectangle([PX + i * cw, y + g * (chh + 1), PX + i * cw + cw - 2, y + g * (chh + 1) + chh], fill=c)
    y += NG * (chh + 1) + 16
    # terminal
    TY0 = y; dr.rectangle([PX, TY0, PX + PW, VY + VH], fill=(6, 6, 8), outline=(50, 50, 60), width=2)
    lines = []
    for e in evs:
        if e['t'] > t: break
        if e['ev'] == 'cmd':
            lines.append(('$ ' + e['cmd'], GREEN))
            for l in e['out'].rstrip('\n').split('\n'):
                if l: lines.append((mask_text(l)[:64], FG))
        elif e['ev'] == 'injected':
            lines.append(('# 注入 %d 个分片（%.2f MB），用时 %.2f s；发送缓冲已清零' % (e['packets'], e['wire_bytes'] / 1e6, e['secs']), ORANGE))
        elif e['ev'] == 'test_drop':
            lines.append(('# 对照：中止第 %d 组重注入（第 %d–%d 帧）' % (e['g'], e['frames'][0], e['frames'][1]), RED))
        elif e['ev'] == 'group_lost':
            played = PLAY_T0 is not None and e['t'] > PLAY_T0 + (e['frames'][1] + 1 - START_F) / 30
            lines.append(('# 第 %d 组本圈有效分片 %d/%d < %d，组失效（第 %d–%d 帧%s）' % (e['g'], e['got'], e['n'], KK, e['frames'][0], e['frames'][1], '，该段此前已播放' if played else ''), RED))
        elif e['ev'] == 'reflect_off':
            lines.append(('# 停止本机 UDP 反射', ORANGE))
        elif e['ev'] == 'evaporated':
            lines.append(('# 停止后 %.0f ms 收到最后一个分片，在途数据量 0 B' % e['evap_ms'], ORANGE))
        elif e['ev'] == 'rss':
            lines.append(('# 进程 RSS %.1f MB（Python 运行时），视频数据 0 B' % (e['rss_now_kb'] / 1024), DIM))
    k = bisect.bisect_right(TDT, t)
    tdl = TD[max(0, k - 5):k]
    maxl = (VY + VH - TY0 - 30) // 36
    tdl = tdl[-max(0, min(len(tdl), maxl - 9)):] if maxl > 9 else []
    room = maxl - (len(tdl) + 1 if tdl else 0)
    body = lines[-room:] if room > 0 else []
    yy = TY0 + 16
    for s, c in body:
        text(dr, (PX + 16, yy), s, F_XS if any(ord(ch) > 127 for ch in s) else M_S, c); yy += 36
    if tdl:
        text(dr, (PX + 16, yy), 'tcpdump（地址已打码）', F_XS, DIM); yy += 36
        for tt, src, dst, ln in tdl:
            text(dr, (PX + 16, yy), '%.3f %s > %s %dB' % ((tt + wall_off) % 100, mask_ep(src), mask_ep(dst), ln), F_XS, (150, 200, 150)); yy += 36
    if A.caption: text(dr, (W - 60, 105), A.caption + '（实验时间 %.1f s）' % t, F_XS, DIM, 'rm')
    # bottom line
    text(dr, (60, 2085), '环路：家宽（中国移动）→ CMI 国际出口 → 跨太平洋海缆 → 洛杉矶 → 达拉斯 → 亚特兰大 → 华盛顿 → 新泽西，于新泽西—圣何塞间往返 6 次后原路返回   ·   分片头含 UTC 日期 %s、BH3GEI_LY 签名与 CRC32' % loaded['date'],
         F_S, DIM)
    if A.scale != 1.0: im = im.resize((int(W * A.scale), int(H * A.scale)), Image.LANCZOS)
    return im

def render_bytes(t): return draw_frame(t).tobytes()

if __name__ == '__main__':
    t0 = A.t0 if A.t0 is not None else -0.5
    t1 = A.t1 if A.t1 is not None else (min(t_evap, (TT[-1] if TT else 0)) + 1.0)
    if A.stills:
        for s in A.stills.split(','):
            draw_frame(float(s)).save(A.out.replace('%', s), quality=92)
        sys.exit(0)
    times = [t0 + i / 30 for i in range(int((t1 - t0) * 30))]
    ow, oh = int(W * A.scale), int(H * A.scale)
    # audio: film time = (t - t_play)/... aligned to the first played frame; cut at freeze
    f_start = E['play_start'][0]['frame'] if 'play_start' in E else 0
    a_off = f_start / 30 - (t_play - t0)       # source-audio seconds at video time 0
    cmd = ['ffmpeg', '-y', '-loglevel', 'error', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{ow}x{oh}', '-r', '30', '-i', '-']
    afil = None
    if A.audio and t_play < 1e9:
        delay = max(0.0, -a_off); ss = max(0.0, a_off)
        dur_end = (min(t_freeze, t1) - t0)
        cmd += ['-ss', '%.3f' % ss, '-i', A.audio]
        afil = f"[1:a]adelay={int(delay*1000)}|{int(delay*1000)},atrim=0:{dur_end:.3f},afade=t=out:st={max(0,dur_end-0.3):.3f}:d=0.3,apad,loudnorm=I=-14:TP=-1.5:LRA=11[a]"
    cmd += ['-vf', 'scale=out_color_matrix=bt709:out_range=tv,format=yuv420p', '-c:v', 'libx264', '-preset', 'medium', '-crf', str(A.crf),
            '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709', '-color_range', 'tv']
    if afil: cmd += ['-filter_complex', afil, '-map', '0:v', '-map', '[a]', '-c:a', 'aac', '-b:a', '192k', '-shortest']
    cmd += ['-movflags', '+faststart', A.out]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    with Pool(A.procs) as pool:
        for i, b in enumerate(pool.imap(render_bytes, times, chunksize=4)):
            p.stdin.write(b)
            if i % 150 == 0: print('frame', i, '/', len(times), flush=True)
    p.stdin.close(); p.wait()
    print('done', A.out)
