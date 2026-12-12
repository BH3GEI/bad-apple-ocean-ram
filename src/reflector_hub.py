#!/usr/bin/env python3
"""Zero-storage UDP hub reflector (US east).
Byte 7 of each OCRM datagram = remaining North-America bounces.
  hops > 0 -> decrement, send straight to the partner reflector (US west)
  hops == 0 -> send straight back to home (the first non-partner sender).
Each datagram is forwarded the moment it arrives; nothing is kept or written to disk.
Not an open relay: only MAGIC datagrams, only from home or partner."""
import socket, sys, time, select
PORT, PARTNER, PPORT = int(sys.argv[1]), sys.argv[2], int(sys.argv[3])
MAGIC = b"OCRM"; IDLE, MAXLIFE = 3600.0, 3 * 3600.0
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 << 20); s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 8 << 20)
s.bind(("0.0.0.0", PORT))
home = None; n = 0; t0 = last = time.time(); pa = (PARTNER, PPORT)
while True:
    r, _, _ = select.select([s], [], [], 1.0)
    now = time.time()
    if not r:
        if now - last > IDLE or now - t0 > MAXLIFE: break
        continue
    d, a = s.recvfrom(2048)
    if len(d) < 8 or not d.startswith(MAGIC): continue
    if a[0] != PARTNER:
        if home is None: home = a
        if a != home: continue
    h = d[7]
    if h > 0: s.sendto(d[:7] + bytes([h - 1]) + d[8:], pa)
    else: s.sendto(d, home)
    n += 1; last = now; del d
print("hub exit, forwarded", n, flush=True)
