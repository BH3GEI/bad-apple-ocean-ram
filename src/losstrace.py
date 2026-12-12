#!/usr/bin/env python3
# Paced echo trace: per-10ms-bin sent/received counts (by send time) for burst analysis.
import socket, sys, time, struct, select, json
HOST, PORT, MB, DUR = sys.argv[1], int(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4])
SZ = 1140; gap = SZ * 8 / (MB * 1e6)
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 << 20)
s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 8 << 20); s.connect((HOST, PORT)); s.setblocking(False)
nb = int(DUR * 100) + 1; sent = [0] * nb; got = [0] * nb; rtt = [0.0] * nb
t0 = time.perf_counter(); nxt = t0; seq = 0
while True:
    now = time.perf_counter(); el = now - t0
    if el < DUR:
        while nxt <= now:
            try: s.send(b"OCRM" + struct.pack("<Id", seq, now) + b"\0" * (SZ - 16)); sent[int((nxt - t0) * 100)] += 1; seq += 1
            except BlockingIOError: pass
            nxt += gap
    elif el > DUR + 1.5: break
    select.select([s], [], [], 0.001)
    while True:
        try: d = s.recv(2048)
        except BlockingIOError: break
        q, ts = struct.unpack("<Id", d[4:16]); b = int((ts - t0) * 100)
        if 0 <= b < nb: got[b] += 1; rtt[b] += time.perf_counter() - ts
print(json.dumps(dict(host=HOST, mbps=MB, sent=sent, got=got, rtt=[round(r * 1e3 / g, 1) if g else None for r, g in zip(rtt, got)])))
