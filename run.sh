#!/bin/bash
# run.sh NAME [ocean.py args...] — one recorded experiment over ONE ssh session.
# Environment:
#   HOME_SSH  ssh alias of the China-side machine (macOS, python3 + numpy, cc)
#   HUB_IP    public IPv4 of the US-east hub reflector
#   IFACE     capture interface on the China-side machine (default en0)
# tcpdump needs passwordless sudo on the China-side machine (sudo -n).
# Everything (program, codec, compressed film, capture) goes through one ssh session: some sshd
# configurations penalise sources that open many connections in a short time.
set -u
cd "$(dirname "$0")"; NAME=$1; shift; D=runs/$NAME; mkdir -p $D
HOST=${HOME_SSH:?set HOME_SSH}; HUB=${HUB_IP:?set HUB_IP}; IFACE=${IFACE:-en0}
R=/tmp/ocean_run_$NAME.sh
{
echo 'set -u; mkdir -p /tmp/ocean_prog /tmp/ocean_ram; cd /tmp/ocean_prog'
echo "if [ -f td.pid ]; then echo stale-tcpdump \$(cat td.pid); sudo -n kill \$(cat td.pid) 2>/dev/null; rm -f td.pid; fi; rm -f td.txt sample.pcap" 
echo 'cat > ocean.py <<"PYEOF"'; cat src/ocean.py; echo 'PYEOF'
echo 'cat > codec.c <<"CEOF"'; cat src/codec.c; echo 'CEOF'
echo 'cc -O2 -shared -fPIC -o codec.dylib codec.c || exit 1'
echo 'base64 -d > /tmp/ocean_ram/badapple.bin <<"BEOF"'; base64 -i work/badapple.bin; echo 'BEOF'
echo 'echo "##TRACE"'; echo "/usr/sbin/traceroute -n -q 1 -w 2 -m 30 $HUB 2>&1"
# headers-only capture (snaplen 82: Ethernet+IPv4+UDP+40-byte OCRM header; no video payload); text sampled 1/50
echo "( sudo -n /usr/sbin/tcpdump -i $IFACE -n -tt -q -l -s 82 udp port 47123 2>/dev/null & echo \$! > td.pid; wait ) | awk 'NR%50==1{print; fflush()}' > td.txt &"
echo "sudo -n /usr/sbin/tcpdump -i $IFACE -n -s 82 -c 400 -w sample.pcap udp port 47123 2>/dev/null & PCP=\$!"
echo 'sleep 2; echo "##OCEAN"'
echo "python3 /tmp/ocean_prog/ocean.py --host $HUB $*"
echo 'echo "##END"; sleep 1'
echo "sudo -n kill \$(cat td.pid) 2>/dev/null; sleep 1; rm -f td.pid"
echo 'echo "##TD"; cat td.txt; echo "##PCAP"; base64 -i sample.pcap 2>/dev/null; echo "##LS"; ls -la /tmp/ocean_ram; rm -f td.txt sample.pcap'
} > $R
ssh -o BatchMode=yes -o ConnectTimeout=20 -o ServerAliveInterval=10 -o ControlMaster=no -o ControlPath=none $HOST 'bash -s' < $R > $D/all.txt 2> $D/ssh.err
rm -f $R
awk -v D=$D '/^##TRACE$/{f="traceroute.txt";next} /^##OCEAN$/{f="ocean.jsonl";next} /^##END$/{f="";next} /^##TD$/{f="tcpdump.txt";next} /^##PCAP$/{f="pcap.b64";next} /^##LS$/{f="ls_after.txt";next} f{print > (D"/"f)}' $D/all.txt
base64 -d -i $D/pcap.b64 > $D/sample_raw.pcap 2>/dev/null; rm -f $D/pcap.b64
python3 src/sanitize_pcap.py $D/sample_raw.pcap $D/sample_sanitized.pcap
grep -v '"ev":"tick"' $D/ocean.jsonl | cut -c1-260; tail -3 $D/ssh.err; wc -l $D/tcpdump.txt; cat $D/ls_after.txt
