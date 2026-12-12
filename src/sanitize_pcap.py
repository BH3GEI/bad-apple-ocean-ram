#!/usr/bin/env python3
"""Sanitize a headers-only pcap (snaplen 82): every IPv4 address -> RFC 5737 documentation addresses,
MACs -> locally administered placeholders, IP checksum recomputed, UDP checksum zeroed.
Home side -> 192.0.2.1, US hub -> 198.51.100.1. Verifies no captured byte beyond the 40-byte OCRM header."""
import struct, sys
src, dst = sys.argv[1], sys.argv[2]
b = open(src, 'rb').read(); gh, body = b[:24], b[24:]
assert struct.unpack('<I', gh[:4])[0] == 0xa1b2c3d4
out = [gh]; p = 0; n = 0; mp = {}
def ck(h):
    s = sum(struct.unpack('!10H', h)); s = (s >> 16) + (s & 0xffff); s += s >> 16; return (~s) & 0xffff
while p < len(body):
    ts, tu, incl, orig = struct.unpack('<IIII', body[p:p + 16]); pk = bytearray(body[p + 16:p + 16 + incl]); p += 16 + incl
    assert incl <= 82
    pk[0:6] = bytes.fromhex('020000000002'); pk[6:12] = bytes.fromhex('020000000001')
    ip = pk[14:34]; s_ip, d_ip = bytes(ip[12:16]), bytes(ip[16:20])
    for a in (s_ip, d_ip):
        if a not in mp: mp[a] = bytes([192, 0, 2, 1]) if a[0] in (10, 192, 172) else bytes([198, 51, 100, 1])
    ip[12:16] = mp[s_ip]; ip[16:20] = mp[d_ip]; ip[10:12] = b'\0\0'; ip[10:12] = struct.pack('!H', ck(bytes(ip)))
    pk[14:34] = ip; pk[40:42] = b'\0\0'                 # UDP checksum -> 0 (optional in IPv4)
    assert pk[42:46] == b'OCRM'
    out.append(struct.pack('<IIII', ts, tu, len(pk), orig) + bytes(pk)); n += 1
open(dst, 'wb').write(b''.join(out)); print('packets', n, 'addr map', {'.'.join(map(str, k)) if False else 'x': '.'.join(map(str, v)) for k, v in mp.items()})
