#!/usr/bin/env python3
"""Bad Apple!! trans-Pacific fibre delay-line memory (China end).

1. Reads /tmp/ocean_ram/badapple.bin, builds 21 FEC groups x 32 packets, injects them
   towards the zero-storage UDP reflector in the US, then zeroes and frees every buffer
   and runs `rm -f` on the file.
2. From then on the film exists only as packets in flight. Every packet that comes back
   is forwarded again immediately. Per group and per lap, once >= k of n packets have
   arrived, the missing ones are rebuilt with Reed-Solomon (3R-style regeneration) and the
   group buffer is zeroed. A group that loses more than n-k packets in one lap is gone for
   good (permanent scar).
3. Playback decodes only frames due in the next ~1.3 RTT from groups as they fly past.
4. --off-at: stop re-emitting; all bytes in flight are gone after one RTT.

stdout: JSON lines (events + 30 Hz ticks with the 160x120 display frame) = the "screen".
Python 3.9 compatible.
"""
import argparse, base64, ctypes, json, os, select, socket, struct, subprocess, sys, time, zlib
import numpy as np

ap = argparse.ArgumentParser()
ap.add_argument('--host', required=True, help='IPv4 of the US hub reflector')
ap.add_argument('--port', type=int, default=47123)
ap.add_argument('--bin', default='/tmp/ocean_ram/badapple.bin')
ap.add_argument('--lib', default='/tmp/ocean_prog/codec.dylib')
ap.add_argument('--inject-mbps', type=float, default=18.0)
ap.add_argument('--play-after', type=float, default=1.7, help='seconds after injection start before playback starts')
ap.add_argument('--drop-group', type=int, default=-1)
ap.add_argument('--drop-at', type=float, default=-1, help='play-time seconds of the deliberate drop')
ap.add_argument('--off-at', type=float, default=-1, help='play-time seconds to stop re-emitting (-1 = film end + 2 s)')
ap.add_argument('--start-frame', type=int, default=0)
ap.add_argument('--bounces', type=int, default=6, help='North-America round trips per lap (set in byte 7)')
ap.add_argument('--win', type=float, default=0.95, help='decode-ahead window, s')
a = ap.parse_args()

OUT = sys.stdout
def emit(obj):
    OUT.write(json.dumps(obj, separators=(',', ':')) + '\n'); OUT.flush()
T0 = time.time(); M0 = time.perf_counter()
def now(): return time.perf_counter() - M0
def wall(): return T0 + now()
def ev(kind, **kw):
    kw.update(ev=kind, t=round(now(), 4), wall=round(wall(), 3)); emit(kw)

lib = ctypes.CDLL(a.lib); vp = ctypes.c_void_p; ci = ctypes.c_int
lib.dec_chunk.argtypes = [ctypes.c_char_p, ci, ci, ci, ci, vp]
lib.rs_fill.argtypes = [vp, vp, ci, ci, ci]

def run(cmd):
    r = subprocess.run(cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    ev('cmd', cmd=cmd, out=r.stdout.decode('utf-8', 'replace'))
def rss_kb():
    return int(subprocess.run(['ps', '-o', 'rss=', '-p', str(os.getpid())], stdout=subprocess.PIPE).stdout.strip() or 0)

MAGIC = b'OCRM'; SIGN = b'BH3GEI_LY'
DATE = time.strftime('%Y%m%d', time.gmtime()).encode()
HDR = struct.Struct('<4sBBBBII8s9s3sI')   # magic ver group idx flags lap tsend_us date sign pad crc
HL = HDR.size

# ---------------- load + inject ----------------
run('ls -la /tmp/ocean_ram')
rss0 = rss_kb()
fsize = os.path.getsize(a.bin)
raw = bytearray(fsize)
with open(a.bin, 'rb') as f: f.readinto(raw)
W, H, TX, TY, GOP, NF, NG, N, K, L = struct.unpack('<HHHHHHHBBH', bytes(raw[8:26]))
TW, TH = W // TX, H // TY; NT = TX * TY
off = 26
send_buf = np.zeros((NG, N, L), np.uint8)
present = np.zeros(N, np.uint8); present[:K] = 1
for g in range(NG):
    send_buf[g, :K] = np.frombuffer(raw, np.uint8, K * L, off + g * K * L).reshape(K, L)
    lib.rs_fill(send_buf[g].ctypes.data, present.ctypes.data, N, K, L)
ev('loaded', file=a.bin, bytes=fsize, groups=NG, n=N, k=K, L=L, W=W, H=H, gop=GOP, frames=NF, date=DATE.decode())

sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 << 20)
sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 8 << 20)
sock.connect((a.host, a.port)); sock.setblocking(False)

def us(): return int(now() * 1e6) & 0xFFFFFFFF
def mkpkt(g, i, lap, payload):
    h = HDR.pack(MAGIC, 1, g, i, 0, lap, us(), DATE, SIGN, b'\0\0\0', 0)
    c = zlib.crc32(payload, zlib.crc32(h[:-4]))
    return h[:7] + bytes([a.bounces]) + h[8:-4] + struct.pack('<I', c) + payload

# in-flight bookkeeping
inflight = {}       # (g, i, lap) -> (t_send, size)
infl_bytes = 0
sent_pkts = sent_bytes = 0
def send(g, i, lap, payload):
    global infl_bytes, sent_pkts, sent_bytes
    p = mkpkt(g, i, lap, payload)
    try: sock.send(p)
    except (BlockingIOError, OSError): return False
    inflight[(g, i, lap)] = (now(), len(p)); infl_bytes += len(p); sent_pkts += 1; sent_bytes += len(p)
    return True

t_inj = now(); gap = (HL + L) * 8 / (a.inject_mbps * 1e6); nxt = now(); order = [(g, i) for g in range(NG) for i in range(N)]
j = 0
while j < len(order):
    if now() >= nxt:
        g, i = order[j]
        if send(g, i, 1, send_buf[g, i].tobytes()): j += 1; nxt += gap
    else:
        time.sleep(max(0, min(0.0005, nxt - now())))
t_inj_end = now()
wire_bytes = sent_bytes
# zero + free every local copy of the film
send_buf.fill(0); raw[:] = b'\0' * len(raw)
zero_ok = (not send_buf.any()) and (not any(raw))
nbuf = send_buf.nbytes + len(raw)
del send_buf, raw
ev('injected', packets=len(order), wire_bytes=wire_bytes, secs=round(t_inj_end - t_inj, 4), mbps=a.inject_mbps,
   zeroed_bytes=nbuf, zero_ok=zero_ok)
run('rm -f /tmp/ocean_ram/badapple.bin')
run('ls -la /tmp/ocean_ram')
ev('rss', rss_before_load_kb=rss0, rss_now_kb=rss_kb(), film_bytes_held=0)

# ---------------- circulation ----------------
class Grp:
    __slots__ = ('lap', 'buf', 'pres', 'arr', 'cnt', 't_first', 't_k', 'done', 'dead', 'laps_ok')
    def __init__(s):
        s.lap = 0; s.buf = None; s.pres = None; s.arr = None; s.cnt = 0; s.t_first = 0; s.t_k = 0; s.done = True; s.dead = False; s.laps_ok = 0
grp = [Grp() for _ in range(NG)]
gmeta = {}          # g -> list of (tile, gop)   (index only, no picture data)
framebuf = {}       # frame -> {tile: packed bits}   (only frames due within the decode window)
regen_live = regen_peak = 0
st = dict(rx=0, fwd=0, regen=0, late=0, crc=0, drop_test=0, lost_groups=[], rtts=[], lap_loss=[])
forwarding = True
play_t0 = None; off_t = None; last_rx_t = None; last_fwd_rx = None
lap_rx = lap_exp = 0
rtt_hist = []
WIN = a.win

def play_frame():
    return -1 if play_t0 is None else a.start_frame + int((now() - play_t0) * 30)

def decode_group(g, buf):
    data = buf[:K].tobytes()
    nc = struct.unpack_from('<H', data, 0)[0]; p = 2 + 4 * nc; ents = []
    f0 = play_frame(); f0 = max(f0, a.start_frame) if play_t0 is not None else a.start_frame
    f1 = f0 + int(WIN * 30) + 1
    for j in range(nc):
        t, gp, ln = struct.unpack_from('<BBH', data, 2 + 4 * j); ents.append((t, gp))
        a0, a1 = gp * GOP, min(NF, (gp + 1) * GOP)
        if a1 > f0 and a0 < f1 and (play_t0 is not None or a.play_after >= 0):
            T = a1 - a0; out = np.zeros((T, TH, TW), np.uint8)
            lib.dec_chunk(data[p:p + ln], ln, T, TH, TW, out.ctypes.data)
            for fr in range(max(a0, f0), min(a1, f1)):
                framebuf.setdefault(fr, {})[t] = np.packbits(out[fr - a0])
            out.fill(0)
        p += ln
    gmeta[g] = ents
    del data

def finalize(g, s):
    global regen_live
    if s.cnt >= K:
        missing = [i for i in range(N) if not s.arr[i]]
        lib.rs_fill(s.buf.ctypes.data, s.pres.ctypes.data, N, K, L)
        if missing:
            if forwarding:
                for i in missing: send(g, i, s.lap + 1, s.buf[i].tobytes())
                st['regen'] += len(missing)
        decode_group(g, s.buf)
        s.laps_ok += 1
    else:
        s.dead = True; st['lost_groups'].append(dict(g=g, lap=s.lap, got=s.cnt, t=round(now(), 3), reason='sea'))
        ev('group_lost', g=g, lap=s.lap, got=s.cnt, n=N, k=K)
    regen_live -= int(s.pres.sum()) * L
    s.buf.fill(0); s.buf = None; s.pres = None; s.arr = None; s.done = True

def on_packet(d, t):
    global infl_bytes, regen_live, regen_peak, lap_rx, last_rx_t
    if len(d) != HL + L: return
    mg, ver, g, i, fl, lap, ts, date, sign, _, crc = HDR.unpack_from(d, 0)
    if mg != MAGIC or sign != SIGN or g >= NG or i >= N: return
    if fl != 0 or zlib.crc32(d[HL:], zlib.crc32(d[:HL - 4])) != crc: st['crc'] += 1; return
    k = (g, i, lap); v = inflight.pop(k, None)
    if v: infl_bytes -= v[1]; rtt_hist.append((t, (t - v[0]) * 1e3))
    st['rx'] += 1; last_rx_t = t; lap_rx += 1
    s = grp[g]
    if s.dead: return
    if not forwarding: return
    if lap > s.lap:
        if s.buf is not None and not s.done: finalize(g, s)
        if s.dead: return
        s.lap = lap; s.buf = np.zeros((N, L), np.uint8); s.pres = np.zeros(N, np.uint8); s.arr = np.zeros(N, np.uint8); s.cnt = 0; s.t_first = t; s.t_k = 0; s.done = False
    if lap < s.lap or s.done: st['late'] += 1; return
    if a.drop_group == g and play_t0 is not None and a.drop_at >= 0 and (now() - play_t0) >= a.drop_at and not getattr(on_packet, 'dropped', False):
        on_packet.dropped = True
        s.dead = True; regen_live -= int(s.pres.sum()) * L; s.buf.fill(0); s.buf = None; s.done = True
        st['drop_test'] += 1; st['lost_groups'].append(dict(g=g, lap=lap, t=round(t, 3), reason='test'))
        ev('test_drop', g=g, lap=lap, chunks=gmeta.get(g, []))
        return
    if s.arr[i]: return
    s.arr[i] = 1; s.cnt += 1
    if s.cnt <= K:   # only k rows are ever needed to rebuild the group; later arrivals are forwarded, not kept
        s.buf[i] = np.frombuffer(d, np.uint8, L, HL); s.pres[i] = 1
        regen_live += L; regen_peak = max(regen_peak, regen_live)
    send(g, i, lap + 1, d[HL:]); st['fwd'] += 1
    if s.cnt == K: s.t_k = t
    if s.cnt == N: finalize(g, s)

def timers(t):
    global infl_bytes
    for g, s in enumerate(grp):
        if s.buf is None or s.done: continue
        if s.cnt >= K and t - s.t_k > 0.025: finalize(g, s)
        elif s.cnt < K and t - s.t_first > 0.30: finalize(g, s)
    # expire in-flight entries older than 1.5 s (lost at sea), every 100 ms
    if inflight and t - timers.last > 0.1:
        timers.last = t
        old = [k for k, v in inflight.items() if t - v[0] > 1.5]
        for k in old: infl_bytes -= inflight.pop(k)[1]

timers.last = 0.0
# packet map: last time each (g,i) was seen
seen = np.zeros((NG, N), np.float64)
T_TICK0 = now(); tick_n = 0; t_start_play = t_inj + a.play_after
N_PLAY = int(np.ceil((t_start_play - T_TICK0) * 30))
end_frame = NF
off_at = a.off_at
last_disp = np.zeros((TH * TY, TW * TX), np.uint8); shown_tiles = {}
evap_done = False; t_off = None
while True:
    t = now()
    r, _, _ = select.select([sock], [], [], 0.002)
    if r:
        for _ in range(400):
            try: d = sock.recv(2048)
            except (BlockingIOError, OSError): break
            t = now(); on_packet(d, t)
            if len(d) == HL + L:
                g, i = d[5], d[6]
                if g < NG and i < N: seen[g, i] = t
    t = now()
    timers(t)
    if play_t0 is None and tick_n >= N_PLAY:
        play_t0 = T_TICK0 + N_PLAY / 30; ev('play_start', frame=a.start_frame, tick=N_PLAY)
    if forwarding and play_t0 is not None:
        pt = t - play_t0
        lim = off_at if off_at >= 0 else (end_frame - a.start_frame) / 30 + 2.0
        if pt >= lim:
            forwarding = False; t_off = t
            for s in grp:
                if s.buf is not None: s.buf.fill(0); s.buf = None
            regen_live = 0
            ev('reflect_off', play_t=round(pt, 3), inflight_bytes=infl_bytes)
    if t >= T_TICK0 + tick_n / 30:
        f = a.start_frame + (tick_n - N_PLAY) if tick_n >= N_PLAY else -1
        tick_n += 1
        disp = None; miss = 0; dead_tiles = 0
        if f >= 0:
            fb = framebuf.get(f)
            frm = np.zeros((TH * TY, TW * TX), np.uint8)
            for tile in range(NT):
                ty, tx = divmod(tile, TX)
                gp = min(f, NF - 1) // GOP
                dead = any(grp[g].dead and (tile, gp) in gmeta.get(g, []) for g in gmeta)
                if fb and tile in fb:
                    bits = np.unpackbits(fb[tile])[:TH * TW].reshape(TH, TW)
                    frm[ty * TH:(ty + 1) * TH, tx * TW:(tx + 1) * TW] = bits; shown_tiles[tile] = f
                else:
                    frm[ty * TH:(ty + 1) * TH, tx * TW:(tx + 1) * TW] = last_disp[ty * TH:(ty + 1) * TH, tx * TW:(tx + 1) * TW]
                    miss |= 1 << tile
                    if dead: dead_tiles |= 1 << tile
            if f < NF: last_disp = frm
            disp = base64.b64encode(np.packbits(last_disp).tobytes()).decode()
            for old in [x for x in framebuf if x < f]: del framebuf[old]
        rt = [v for (tt, v) in rtt_hist if t - tt < 1.0]
        del rtt_hist[:max(0, len(rtt_hist) - 4000)]
        alive = (t - seen) < 1.0
        laps = [s.laps_ok for s in grp]
        emit(dict(ev='tick', n=tick_n - 1, t=round(t, 4), wall=round(wall(), 3), f=f, img=disp, miss=miss, dead_tiles=dead_tiles,
                  infl=infl_bytes, infl_pk=len(inflight), rx=st['rx'], fwd=st['fwd'], regen=st['regen'], late=st['late'],
                  crc=st['crc'], sent=sent_pkts, sent_b=sent_bytes,
                  rtt_p50=round(float(np.median(rt)), 1) if rt else None, rtt_min=round(min(rt), 1) if rt else None,
                  rtt_max=round(max(rt), 1) if rt else None,
                  lap=int(np.median(laps)), regen_live=regen_live, regen_peak=regen_peak,
                  fbuf=sum(len(v) for v in framebuf.values()) * (TW * TH // 8),
                  alive=base64.b64encode(np.packbits(alive.ravel())).decode(),
                  dead=[g for g, s in enumerate(grp) if s.dead], fwd_on=forwarding))
    if not forwarding and t_off is not None and t - t_off > 2.0 and not evap_done:
        evap_done = True
        ev('evaporated', t_off=round(t_off, 4), last_rx=round(last_rx_t or 0, 4),
           evap_ms=round(((last_rx_t or t_off) - t_off) * 1e3, 1), inflight_bytes=infl_bytes)
        for s in grp:
            if s.buf is not None: s.buf.fill(0)
        framebuf.clear(); last_disp.fill(0)
        ev('rss', rss_now_kb=rss_kb(), film_bytes_held=0)
        break
sock.close()
ev('exit', stats={k2: v for k2, v in st.items() if k2 not in ('rtts', 'lap_loss')})
