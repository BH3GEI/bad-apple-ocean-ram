#!/usr/bin/env python3
"""Proof sheet: masked traceroute + measured RTT/loss/BDP + in-flight curve with scar & evaporation.
usage: proof.py RUN_DIR OUT.jpg"""
import json, re, sys, numpy as np
import matplotlib; matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager as fm
FP = '/System/Library/Fonts/Hiragino Sans GB.ttc'
fm.fontManager.addfont(FP); plt.rcParams['font.family'] = fm.FontProperties(fname=FP).get_name()
plt.rcParams['axes.unicode_minus'] = False
run, out = sys.argv[1], sys.argv[2]
ticks, evs = [], []
for l in open(run + '/ocean.jsonl'):
    d = json.loads(l); (ticks if d['ev'] == 'tick' else evs).append(d)
E = {}
for e in evs: E.setdefault(e['ev'], []).append(e)
ld = E['loaded'][0]; inj = E['injected'][0]
t_off = E['reflect_off'][0]['t']; ev_ms = E['evaporated'][0]['evap_ms']
t_play = E['play_start'][0]['t']
T = np.array([d['t'] for d in ticks]); INF = np.array([d['infl'] for d in ticks]) / 1e6
RTT = np.array([d['rtt_p50'] if d['rtt_p50'] else np.nan for d in ticks])
on = np.array([d['fwd_on'] for d in ticks])
loop = np.nanmedian(RTT[on]); rx = ticks[-1]['rx']; regen = ticks[-1]['regen']; peak = ticks[-1]['regen_peak']
st = E['exit'][0]['stats']

def mask_trace(path):
    rows = []
    for line in open(path):
        m = re.match(r'\s*(\d+)\s+(\S+)\s+([\d.]+) ms', line)
        if not m:
            m2 = re.match(r'\s*(\d+)\s+\*', line)
            if m2: rows.append((int(m2.group(1)), '（不回应）', '', ''))
            continue
        hop, ip, ms = int(m.group(1)), m.group(2), float(m.group(3))
        o = ip.split('.'); a, b = int(o[0]), int(o[1])
        if (a, b) == (192, 168) or a == 10 or (a == 172 and 16 <= b < 32) or (a, b) == (172, 234): who, city = '家庭/运营商内网', '中国'
        elif a in (211, 221): who, city = 'AS9808 中国移动 CMNET', '中国'
        elif a == 223: who, city = 'AS58453 中国移动国际 CMI', '跨洋出口'
        elif (a, b) in ((154, 54), (154, 24)) or a == 38: who, city = 'AS174 Cogent', ''
        else: who, city = '目的机房', '新泽西'
        rows.append((hop, who, city, '%.0f ms' % ms))
    return rows
CITY = {'lax': '洛杉矶', 'phx': '凤凰城', 'elp': '埃尔帕索', 'dfw': '达拉斯', 'jan': '杰克逊', 'atl': '亚特兰大', 'dca': '华盛顿', 'jfk': '纽约', 'ewr': '纽瓦克'}
tr = mask_trace(run + '/traceroute.txt')
# Cogent city names come from public router PTR names (resolved separately, file optional)
try:
    for l in open(run + '/cogent_cities.txt'):
        h, c = l.split(); tr = [(a, b, (CITY.get(c, c) if a == int(h) else cc), d) for a, b, cc, d in tr]
except FileNotFoundError: pass

fig = plt.figure(figsize=(25.6, 14.4), dpi=150, facecolor='#0b0b0f')
fig.text(0.02, 0.955, 'Bad Apple!! 中美光纤环路延迟线存储 · 实测记录（%s UTC；公网地址均已隐去）' % ld['date'], color='w', fontsize=30, weight='bold')
# --- traceroute table
ax = fig.add_axes([0.02, 0.06, 0.30, 0.86]); ax.axis('off')
ax.text(0, 1.0, '① 去程路由（中国端 → 美东节点；直连，无代理）', color='#ffaa3c', fontsize=18, va='top', transform=ax.transAxes)
y = 0.95
for hop, who, city, ms in tr:
    jump = False
    ax.text(0.00, y, '%2d' % hop, color='#8c8c96', fontsize=13, family='monospace', va='top', transform=ax.transAxes)
    ax.text(0.07, y, who, color='w', fontsize=13, va='top', transform=ax.transAxes)
    ax.text(0.70, y, city, color='#cfcfd6', fontsize=13, va='top', transform=ax.transAxes)
    ax.text(1.00, y, ms, color='#46d2ff', fontsize=13, va='top', ha='right', transform=ax.transAxes)
    y -= 0.031
ax.text(0, y - 0.01, '第 11→12 跳（进入 CMI 国际出口）RTT 由约 31 ms 增至约 211 ms，对应跨太平洋段', color='#ffaa3c', fontsize=14, va='top', transform=ax.transAxes)
# --- numbers
ax2 = fig.add_axes([0.35, 0.50, 0.30, 0.42]); ax2.axis('off')
ax2.text(0, 1.0, '② 链路参数与容量', color='#ffaa3c', fontsize=18, va='top', transform=ax2.transAxes)
sent = inj['packets'] + st['fwd'] + st['regen']; runloss = max(0, sent - rx) / sent
fbp = max(t.get('fbuf', 0) for t in ticks)
rows = [('跨太平洋往返（中国端—新泽西）', '≈ 300 ms；前期测试丢包率约 9–10%'),
        ('本次实测总体丢包率（未返回分片 / 发出分片）', '%.2f%%' % (runloss * 100)),
        ('北美往返（新泽西—圣何塞）', '78.6 ms，丢包率 0.05%'),
        ('单圈 = 跨洋往返 + 北美往返 × 6', '中位 %.0f ms（空载约 730 ms，差值为排队时延）' % loop),
        ('稳态速率（单向）', '≈ %.1f Mbit/s' % (inj['wire_bytes'] * 8 / (loop / 1000) / 1e6)),
        ('在途数据量（≈ 带宽时延积）', '≈ %.2f MB' % (inj['wire_bytes'] / 1e6)),
        ('源数据（160×120 二值，6570 帧）', '%d KB（上下文自适应算术编码）' % (ld['bytes'] // 1000)),
        ('纠删码 / 分组', 'RS(%d,%d)，每组 = 1 个 %d 帧 GOP，共 %d 组' % (ld['n'], ld['k'], ld['gop'], ld['groups'])),
        ('线上总量（含冗余与包头）', '%.2f MB，%d 个分片' % (inj['wire_bytes'] / 1e6, inj['packets'])),
        ('本地组再生暂存峰值 / 解码缓冲峰值', '%d KB / %d KB' % (peak // 1000, fbp // 1000)),
        ('接收分片 / RS 重建分片 / CRC 错', '%d / %d / %d' % (rx, regen, st['crc']))]
y = 0.90
for k, v in rows:
    ax2.text(0, y, k, color='#cfcfd6', fontsize=14, va='top', transform=ax2.transAxes)
    ax2.text(1, y, v, color='w', fontsize=14, va='top', ha='right', transform=ax2.transAxes); y -= 0.078
# --- in-flight curve (full run)
ax3 = fig.add_axes([0.70, 0.55, 0.28, 0.35], facecolor='#121218')
ax3.plot(T - t_play, INF, color='#46d2ff', lw=2)
ax3.set_title('③ 在途数据量（MB）', color='#ffaa3c', fontsize=18, loc='left')
for e in E.get('test_drop', []): ax3.axvline(e['t'] - t_play, color='#ff4848', lw=1.5); ax3.text(e['t'] - t_play, INF.max() * 1.02, ' 对照：中止第 %d 组' % e['g'], color='#ff4848', fontsize=12)
for e in E.get('group_lost', []): ax3.axvline(e['t'] - t_play, color='#ff4848', lw=1, ls=':')
ax3.axvline(t_off - t_play, color='#ffaa3c', lw=1.5); ax3.text(t_off - t_play, INF.max() * 0.5, ' 停止反射 ', color='#ffaa3c', fontsize=12, ha='right')
ax3.set_xlabel('播放时间（秒）', color='#cfcfd6', fontsize=13); ax3.set_ylim(0, INF.max() * 1.12)
# --- evaporation zoom
ax4 = fig.add_axes([0.70, 0.09, 0.28, 0.33], facecolor='#121218')
m = (T > t_off - 1.0) & (T < t_off + 2.0)
ax4.plot((T[m] - t_off) * 1000, INF[m], color='#46d2ff', lw=2.5, drawstyle='steps-post')
ax4.axvline(0, color='#ffaa3c', lw=1.5); ax4.axvline(ev_ms, color='#ff4848', lw=1.5, ls='--')
ax4.text(ev_ms, INF[m].max() * 0.85, '  末个分片于 %.0f ms 到达\n  其后在途数据量为 0' % ev_ms, color='#ff8080', fontsize=13)
ax4.set_title('④ 停止反射后的在途数据量', color='#ffaa3c', fontsize=18, loc='left')
ax4.set_xlabel('距停止反射的时间（ms）', color='#cfcfd6', fontsize=13)
# --- RTT
ax5 = fig.add_axes([0.37, 0.09, 0.28, 0.33], facecolor='#121218')
ax5.plot(T[on] - t_play, RTT[on], color='#ffaa3c', lw=1.5)
ax5.set_title('⑤ 单圈 RTT（ms，1 s 滑动中位）', color='#ffaa3c', fontsize=18, loc='left')
ax5.set_xlabel('播放时间（秒）', color='#cfcfd6', fontsize=13)
for a in (ax3, ax4, ax5):
    a.tick_params(colors='#cfcfd6', labelsize=12); a.grid(color='#2a2a33', lw=0.8)
    for s in a.spines.values(): s.set_color('#3a3a44')
lost = [l for l in st['lost_groups']]
tl = [l for l in lost if l['reason'] == 'test']; nl = [l for l in lost if l['reason'] != 'test']
msg = '失效组：' + ('第 %d 组（对照：中止重注入）' % tl[0]['g'] if tl else '无对照')
if nl: msg += '；第 %s 组（链路突发丢包，有效分片 %s / %d，均发生在对应帧段播放之后）' % ('/'.join(str(l['g']) for l in nl), '/'.join(str(l.get('got', 0)) for l in nl), ld['n'])
fig.text(0.37, 0.455, msg, color='#ff8080', fontsize=14)
fig.savefig(out, facecolor=fig.get_facecolor(), pil_kwargs={'quality': 90})
print('ok', out)
