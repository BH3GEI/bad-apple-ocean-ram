#!/usr/bin/env python3
"""Zero-storage UDP reflector: echo each datagram straight back to its sender.
No disk writes, no buffering beyond the single datagram being echoed.
Only echoes datagrams starting with MAGIC, only to the first peer seen (not an open reflector).
Exits after IDLE seconds without traffic or MAXLIFE seconds total."""
import socket, sys, time, select
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 47123
MAGIC = b"OCRM"
IDLE, MAXLIFE = 3600.0, 3 * 3600.0
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4 << 20)
s.bind(("0.0.0.0", PORT))
peer_ip = None; n = 0; t0 = last = time.time()
while True:
    r, _, _ = select.select([s], [], [], 1.0)
    now = time.time()
    if not r:
        if now - last > IDLE or now - t0 > MAXLIFE: break
        continue
    d, a = s.recvfrom(2048)
    if not d.startswith(MAGIC): continue
    if peer_ip is None: peer_ip = a[0]
    if a[0] != peer_ip: continue
    s.sendto(d, a); n += 1; last = now
    del d
print("reflector exit, echoed", n, flush=True)
