#!/bin/bash
# run.sh NAME [ocean.py args...]
# Records one experiment into runs/NAME/. Environment:
#   HOME_SSH  ssh alias of the China-side machine (macOS, python3 + numpy, cc)
#   HUB_IP    public IPv4 of the US-east hub reflector (reflector_hub.py)
#   IFACE     capture interface on the China-side machine (default en0)
# tcpdump needs sudo on the China-side machine (run `sudo -v` there first, or configure NOPASSWD for tcpdump).
set -u
cd "$(dirname "$0")"; NAME=$1; shift; D=runs/$NAME; mkdir -p $D; IFACE=${IFACE:-en0}
S="ssh -o BatchMode=yes -o ConnectTimeout=15"
scp -q src/ocean.py src/codec.c $HOME_SSH:/tmp/ocean_prog/ 2>/dev/null || { $S $HOME_SSH 'mkdir -p /tmp/ocean_prog'; scp -q src/ocean.py src/codec.c $HOME_SSH:/tmp/ocean_prog/; }
$S $HOME_SSH 'cd /tmp/ocean_prog && cc -O2 -shared -fPIC -o codec.dylib codec.c && mkdir -p /tmp/ocean_ram'
$S $HOME_SSH "/usr/sbin/traceroute -n -q 1 -w 2 -m 30 $HUB_IP 2>&1" > $D/traceroute.txt
scp -q work/badapple.bin $HOME_SSH:/tmp/ocean_ram/badapple.bin
# headers only (snaplen 82 = Ethernet + IPv4 + UDP + 40-byte OCRM header): no film payload is ever written to disk
$S $HOME_SSH "cd /tmp/ocean_prog; sudo -n /usr/sbin/tcpdump -i $IFACE -n -tt -q -l -s 82 -c 3000000 udp port 47123 > td.txt 2>/dev/null < /dev/null & echo \$! > td.pid"
$S $HOME_SSH "sudo -n /usr/sbin/tcpdump -i $IFACE -n -s 82 -c 400 -w /tmp/ocean_prog/sample.pcap udp port 47123 2>/dev/null" &
sleep 2
$S $HOME_SSH "python3 /tmp/ocean_prog/ocean.py --host $HUB_IP $*" > $D/ocean.jsonl 2> $D/ocean.err
sleep 1
$S $HOME_SSH 'cd /tmp/ocean_prog; sudo -n kill $(cat td.pid); sleep 1; rm -f td.pid; ls -la /tmp/ocean_ram'
scp -q $HOME_SSH:/tmp/ocean_prog/td.txt $D/tcpdump.txt; scp -q $HOME_SSH:/tmp/ocean_prog/sample.pcap $D/sample_raw.pcap
$S $HOME_SSH 'rm -f /tmp/ocean_prog/td.txt /tmp/ocean_prog/sample.pcap'
python3 src/sanitize_pcap.py $D/sample_raw.pcap $D/sample_sanitized.pcap
