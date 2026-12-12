#!/usr/bin/env python3
"""Compose the 4K (3840x2160) proof video from a recorded run (runs/NAME/).
Everything drawn comes from the run's own logs: the 30 Hz "screen" ticks emitted by ocean.py on
the China-side machine (decoded frame + telemetry), the command/event log, and the tcpdump header stream.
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
ap.add_argument('--audio', default='', help='original song (m4a/wav); muxed in post, aligned to the frames actually played')
ap.add_argument('--crf', type=int, default=16)
ap.add_argument('--procs', type=int, default=12)
A = ap.parse_args()

PF = os.environ.get('PINGFANG_TTC', '/System/Library/Fonts/PingFang.ttc')   # macOS PingFang SC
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
# last frame change after off -> freeze moment
t_freeze = 1e9
if t_off < 1e9:
    for d in ticks:
        if d['t'] > t_off and d['miss'] == 15: t_freeze = d['t']; break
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

def text(dr, xy, s, f, fill=FG, anchor='la'):
    dr.text(xy, s, font=f, fill=fill, anchor=anchor)

F_T = font(64, True); F_CHIP = font(46, True); F_L = font(40); F_LB = font(44, True); F_BIG = font(96, True)
F_S = font(34); F_XS = font(30); M_S = MF(28); F_V = font(58, True); F_VS = font(40, True)

VX, VY, VW, VH = 60, 230, 2400, 1800          # video area
PX = 2520; PW = W - PX - 50                    # right panel

def film_image(d, fade=0.0):
    bits = np.unpackbits(np.frombuffer(base64.b64decode(d['img']), np.uint8))[:160 * 120].reshape(120, 160)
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

STAGES = ['① 本地文件已删除', '② 整部片子在中美光缆里来回飞', '③ 丢一包，永远少一块', '④ 关掉回射，一圈后全部蒸发']
def stage_of(t):
    if t >= t_off: return 3
    if t >= min([t_drop] + t_lost): return 2
    if t >= t_play: return 1
    if t >= t_rm: return 0
    return -1

def draw_frame(t):
    im = Image.new('RGB', (W, H), BG); dr = ImageDraw.Draw(im)
    d = tick_at(t); st = stage_of(t)
    # ---- stage chips
    x = 60
    for i, s in enumerate(STAGES):
        on = i <= st; cur = i == st
        tw = dr.textlength(s, font=F_CHIP) + 60
        dr.rounded_rectangle([x, 50, x + tw, 160], 22, fill=(ORANGE if cur else (45, 45, 55) if on else (22, 22, 28)),
                             outline=(ORANGE if on else (60, 60, 70)), width=3)
        text(dr, (x + 30, 105), s, F_CHIP, (20, 20, 20) if cur else (FG if on else (95, 95, 105)), 'lm')
        x += tw + 26
    # ---- video area
    if d is not None and d.get('img') and d['f'] >= 0:
        fade = 0.0
        if t > t_freeze: fade = min(1.0, (t - t_freeze) / 0.8) * 0.82
        im.paste(film_image(d, fade), (VX, VY))
        dead_t = d.get('dead_tiles', 0)
        for tile in range(4):
            if dead_t >> tile & 1 and t < t_freeze:
                ty, tx = divmod(tile, 2)
                x0, y0 = VX + tx * VW // 2, VY + ty * VH // 2
                hatch(im, dr, x0, y0, x0 + VW // 2, y0 + VH // 2)
                cx, cy = x0 + VW // 4, y0 + VH // 4
                dr.rounded_rectangle([cx - 400, cy - 120, cx + 400, cy + 120], 24, fill=(20, 0, 0))
                text(dr, (cx, cy - 45), '这一块的包已在海里丢失', F_V, (255, 220, 220), 'mm')
                text(dr, (cx, cy + 50), '本地没有原片 · 永远补不回来', F_VS, (255, 160, 160), 'mm')
        if t >= t_freeze:
            dr.rounded_rectangle([VX + VW // 2 - 820, VY + VH // 2 - 170, VX + VW // 2 + 820, VY + VH // 2 + 170], 30, fill=(0, 0, 0))
            text(dr, (VX + VW // 2, VY + VH // 2 - 60), '光纤里已经没有任何数据', font(80, True), FG, 'mm')
            text(dr, (VX + VW // 2, VY + VH // 2 + 70), '画面无法继续 · 片子蒸发了', font(56), ORANGE, 'mm')
        # frame counter
        f = d['f']
        text(dr, (VX + 24, VY + VH - 24), '帧 %d / 6570' % min(f, 6569), F_LB, (255, 120, 40), 'ld')
    else:
        dr.rectangle([VX, VY, VX + VW, VY + VH], fill=(24, 24, 30))
        msg = '正在把整部片子注入光纤…' if t < t_rm else '等待第一圈数据从美国弹回来…'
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
    kv('本地片源文件', ('%d KB' % (film_bytes // 1000)) if t < t_rm else '0 字节（已 rm）', GREEN if t >= t_rm else FG)
    infl = d['infl'] if d else 0
    kv('此刻在光纤里飞的数据', '%.2f MB' % (infl / 1e6), CYAN)
    rt = d['rtt_p50'] if d else None
    kv('一圈用时（实测）', ('%d 毫秒' % rt) if rt else '—', FG)
    lap = d['lap'] if d else 0
    kv('已经绕了', '%d 圈' % lap, FG)
    km = lap * LOOP_MS / 1000 * 204000
    kv('光纤等效里程', '≈ %.1f 万公里' % (km / 1e4), FG, '按 实测一圈用时 × 20.4 万 km/s 折算（含设备排队，为上限）')
    rl = d['regen_live'] if d else 0
    kv('本机再生窗口（纠删暂存）', '%d KB' % (rl // 1000), FG, '每组只在飞过本机的几十毫秒内暂存，用完清零')
    # charts
    y += 10
    chart(dr, PX, y, PW, 190, SER_INF, t, 12.0, max(1.8, wire / 1e6 * 1.3), CYAN, '在途数据量（最近 12 秒）', lambda v: '%.2f MB' % v)
    y += 205
    chart(dr, PX, y, PW, 160, SER_RTT, t, 12.0, 900, ORANGE, '一圈用时（毫秒）', lambda v: '%d ms' % v, vmin=600)
    y += 175
    # memory map
    text(dr, (PX, y), '数据包地图：%d 组 × %d 包（亮 = 1 秒内从本机飞过）' % (NG, NN), F_S, DIM); y += 52
    cw = PW // NN; chh = 8
    if d:
        alive = np.unpackbits(np.frombuffer(base64.b64decode(d['alive']), np.uint8))[:NG * NN].reshape(NG, NN)
        dead = set(d['dead'])
        for g in range(NG):
            for i in range(NN):
                c = RED if g in dead else (CYAN if alive[g, i] else (38, 38, 46))
                dr.rectangle([PX + i * cw, y + g * (chh + 3), PX + i * cw + cw - 3, y + g * (chh + 3) + chh], fill=c)
    y += NG * (chh + 3) + 20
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
            lines.append(('# 注入 %d 包 %.2f MB，用时 %.2f s；发送缓冲已清零' % (e['packets'], e['wire_bytes'] / 1e6, e['secs']), ORANGE))
        elif e['ev'] == 'test_drop':
            lines.append(('# 测试：主动漏射第 %d 组（不再回射）' % e['g'], RED))
        elif e['ev'] == 'group_lost':
            lines.append(('# 海里丢包：第 %d 组本圈只回来 %d/%d 包' % (e['g'], e['got'], e['n']), RED))
        elif e['ev'] == 'reflect_off':
            lines.append(('# 关闭本机回射：不再转发任何包', ORANGE))
        elif e['ev'] == 'evaporated':
            lines.append(('# 关闭后 %.0f ms 收到最后一个包，在途 = 0' % e['evap_ms'], ORANGE))
        elif e['ev'] == 'rss':
            lines.append(('# 进程常驻内存 %.1f MB（Python 运行时），片源字节 0' % (e['rss_now_kb'] / 1024), DIM))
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
    # bottom line
    text(dr, (60, 2085), '环路：家宽（中国移动）→ CMI 国际出口 → 跨太平洋海缆 → 洛杉矶 → 达拉斯 → 亚特兰大 → 华盛顿 → 新泽西，再在新泽西—圣何塞之间往返 6 趟 → 原路回中国   ·   每包带 %s UTC 日期 + BH3GEI_LY 签名 + CRC' % loaded['date'],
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
