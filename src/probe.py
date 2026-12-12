#!/usr/bin/env python3
# Paced UDP echo probe: for each rate, send for DUR s, measure echo loss & RTT.
import socket, sys, time, struct, select, json
HOST, PORT = sys.argv[1], int(sys.argv[2])
rates = [float(x) for x in sys.argv[3].split(",")]   # Mbps
DUR = float(sys.argv[4]) if len(sys.argv) > 4 else 4.0
SZ = 1200
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 << 20); s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4 << 20)
s.setblocking(False)
res = []
for rid, mb in enumerate(rates):
    pps = mb * 1e6 / 8 / SZ; gap = 1 / pps
    sent = 0; got = {}; t0 = time.perf_counter(); nxt = t0
    end = t0 + DUR
    while True:
        now = time.perf_counter()
        if now < end:
            while nxt <= now:
                p = b"OCRM" + struct.pack("<IId", rid, sent, time.perf_counter()); p += b"\0" * (SZ - len(p))
                try: s.sendto(p, (HOST, PORT)); sent += 1
                except BlockingIOError: pass
                nxt += gap
        elif now > end + 1.5: break
        r, _, _ = select.select([s], [], [], 0.0005)
        while r:
            try: d = s.recv(2048)
            except BlockingIOError: break
            q, i, ts = struct.unpack("<IId", d[4:20])
            if q == rid: got[i] = time.perf_counter() - ts
    rt = sorted(got.values())
    row = dict(mbps=mb, sent=sent, recv=len(got), loss=round(1 - len(got) / max(sent, 1), 4),
               rtt_min=round(rt[0]*1e3, 1) if rt else None, rtt_p50=round(rt[len(rt)//2]*1e3, 1) if rt else None,
               rtt_p95=round(rt[int(len(rt)*.95)]*1e3, 1) if rt else None)
    print(json.dumps(row), flush=True); res.append(row); time.sleep(1.0)
