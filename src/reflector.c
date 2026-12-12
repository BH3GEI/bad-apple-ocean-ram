// Zero-storage UDP reflector (C version, for ~10^5 datagrams/s).
//   reflector echo PORT                     : send every OCRM datagram straight back to its sender
//                                             (one sender at a time; re-bound after 3 s of silence)
//   reflector hub  PORT PARTNER_IP PPORT    : byte 7 = remaining North-America bounces;
//                                             >0 -> decrement and send to partner, 0 -> send to home
//                                             (home = current non-partner sender; re-bound after 3 s of silence)
// One datagram buffer, reused; nothing is written to disk or kept after it is sent.
// Exits after 4 h without traffic or 8 h total.
#include <arpa/inet.h>
#include <netinet/in.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

int main(int argc, char **argv) {
    if (argc < 3) { fprintf(stderr, "usage\n"); return 2; }
    int hub = !strcmp(argv[1], "hub");
    int port = atoi(argv[2]);
    struct sockaddr_in partner = {0}, home = {0}, from;
    int have_home = 0; time_t home_seen = 0;  // home is re-bound if it has been silent > 3 s (new run = new NAT port)
    if (hub) {
        if (argc < 5) return 2;
        partner.sin_family = AF_INET; partner.sin_port = htons(atoi(argv[4]));
        inet_pton(AF_INET, argv[3], &partner.sin_addr);
    }
    int s = socket(AF_INET, SOCK_DGRAM, 0);
    int bs = 8 << 20; setsockopt(s, SOL_SOCKET, SO_RCVBUF, &bs, sizeof bs); setsockopt(s, SOL_SOCKET, SO_SNDBUF, &bs, sizeof bs);
    struct sockaddr_in me = {0}; me.sin_family = AF_INET; me.sin_port = htons(port); me.sin_addr.s_addr = INADDR_ANY;
    if (bind(s, (struct sockaddr *)&me, sizeof me) < 0) { perror("bind"); return 1; }
    unsigned char buf[2048]; long n = 0;
    time_t t0 = time(0), last = t0;
    for (;;) {
        fd_set fs; FD_ZERO(&fs); FD_SET(s, &fs); struct timeval tv = {1, 0};
        int r = select(s + 1, &fs, 0, 0, &tv); time_t now = time(0);
        if (r <= 0) { if (now - last > 4 * 3600 || now - t0 > 8 * 3600) break; continue; }
        for (int burst = 0; burst < 256; burst++) {
            socklen_t fl = sizeof from;
            ssize_t len = recvfrom(s, buf, sizeof buf, MSG_DONTWAIT, (struct sockaddr *)&from, &fl);
            if (len < 0) break;
            if (len < 8 || memcmp(buf, "OCRM", 4)) continue;
            if (!hub) {
                int same = have_home && from.sin_addr.s_addr == home.sin_addr.s_addr && from.sin_port == home.sin_port;
                if (!same) { if (have_home && now - home_seen <= 3) continue; home = from; have_home = 1; }
                home_seen = now;
                sendto(s, buf, len, 0, (struct sockaddr *)&home, sizeof home);
            } else {
                int from_partner = from.sin_addr.s_addr == partner.sin_addr.s_addr;
                if (!from_partner) {
                    int same = have_home && from.sin_addr.s_addr == home.sin_addr.s_addr && from.sin_port == home.sin_port;
                    if (!same) { if (have_home && now - home_seen <= 3) continue; home = from; have_home = 1; }
                    home_seen = now;
                }
                if (buf[7] > 0) { buf[7]--; sendto(s, buf, len, 0, (struct sockaddr *)&partner, sizeof partner); }
                else sendto(s, buf, len, 0, (struct sockaddr *)&home, sizeof home);
            }
            n++; last = now;
        }
    }
    memset(buf, 0, sizeof buf);
    printf("reflector exit, forwarded %ld\n", n);
    return 0;
}
