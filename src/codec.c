// Context-adaptive binary range coder for 1-bit video chunks (T frames of H x W).
// Each chunk is independently decodable. Contexts: 6 causal neighbours in the current
// frame + 5 pixels of the previous frame (all-white before the first frame of a chunk).
#include <stdint.h>
#include <string.h>
#ifndef NB
#define NB 11
#endif
#ifndef LIM
#define LIM 22
#endif
#define PB 12
#define SH 4
typedef struct { uint32_t low_hi; uint64_t low; uint32_t range; uint8_t cache; uint64_t csize; uint8_t *out; int pos, cap; } Enc;
static void sh_low(Enc *e){
  if ((uint32_t)e->low < 0xFF000000u || (e->low >> 32)) {
    uint8_t c = e->cache;
    do { if (e->pos < e->cap) e->out[e->pos] = (uint8_t)(c + (uint8_t)(e->low >> 32)); e->pos++; c = 0xFF; } while (--e->csize);
    e->cache = (uint8_t)(e->low >> 24);
  }
  e->csize++; e->low = (e->low & 0x00FFFFFFu) << 8;
}
static uint8_t CN[1<<NB];
static inline void upd(uint16_t *p, int i, int b){ int n = CN[i]; int r = n < LIM ? n + 2 : LIM + 2; if (n < LIM) CN[i]++;
  int q = *p; if (!b) q += ((1<<16) - q) / r; else q -= q / r; if (q < 32) q = 32; if (q > 65535-32) q = 65535-32; *p = q; }
static void ebit(Enc *e, uint16_t *P, int i, int b){ uint16_t *p = &P[i];
  uint32_t bound = (e->range >> 16) * *p;
  if (!b) { e->range = bound; } else { e->low += bound; e->range -= bound; } upd(p,i,b);
  while (e->range < (1u<<24)) { e->range <<= 8; sh_low(e); }
}
typedef struct { uint32_t range, code; const uint8_t *in; int pos, len; } Dec;
static uint8_t rb(Dec *d){ return d->pos < d->len ? d->in[d->pos++] : 0; }
static int dbit(Dec *d, uint16_t *P, int i){ uint16_t *p = &P[i];
  uint32_t bound = (d->range >> 16) * *p; int b;
  if (d->code < bound) { d->range = bound; b = 0; } else { d->code -= bound; d->range -= bound; b = 1; } upd(p,i,b);
  while (d->range < (1u<<24)) { d->range <<= 8; d->code = (d->code << 8) | rb(d); }
  return b;
}
static inline int px(const uint8_t *f, int H, int W, int y, int x){ return (y<0||x<0||y>=H||x>=W) ? 0 : f[y*W+x]; }
static inline int ctx(const uint8_t *c, const uint8_t *p, int H, int W, int y, int x){
  int k = px(c,H,W,y,x-1) | px(c,H,W,y,x-2)<<1 | px(c,H,W,y-1,x-1)<<2 | px(c,H,W,y-1,x)<<3 | px(c,H,W,y-1,x+1)<<4 | px(c,H,W,y-2,x)<<5;
  if (p) { k |= px(p,H,W,y,x)<<6 | px(p,H,W,y-1,x)<<7 | px(p,H,W,y+1,x)<<8 | px(p,H,W,y,x-1)<<9 | px(p,H,W,y,x+1)<<10;
#if NB >= 15
    k |= px(p,H,W,y-1,x-1)<<11 | px(p,H,W,y-1,x+1)<<12 | px(p,H,W,y+1,x-1)<<13 | px(p,H,W,y+1,x+1)<<14;
#endif
  }
  return k;
}
int enc_chunk(const uint8_t *bits, int T, int H, int W, uint8_t *out, int cap){
  static uint16_t P[1<<NB]; for (int i=0;i<(1<<NB);i++){ P[i]=1<<15; CN[i]=0; }
  Enc e = {0, 0, 0xFFFFFFFFu, 0, 1, out, 0, cap};
  for (int t=0;t<T;t++){ const uint8_t *c = bits + (size_t)t*H*W, *p = t ? c - H*W : 0;
    for (int y=0;y<H;y++) for (int x=0;x<W;x++) ebit(&e, P, ctx(c,p,H,W,y,x), c[y*W+x]); }
  for (int i=0;i<5;i++) sh_low(&e);
  return e.pos <= cap ? e.pos : -1;
}
int dec_chunk(const uint8_t *in, int len, int T, int H, int W, uint8_t *bits){
  static uint16_t P[1<<NB]; for (int i=0;i<(1<<NB);i++){ P[i]=1<<15; CN[i]=0; }
  Dec d = {0xFFFFFFFFu, 0, in, 0, len};
  for (int i=0;i<5;i++) d.code = (d.code<<8) | rb(&d);
  for (int t=0;t<T;t++){ uint8_t *c = bits + (size_t)t*H*W; const uint8_t *p = t ? c - H*W : 0;
    for (int y=0;y<H;y++) for (int x=0;x<W;x++) c[y*W+x] = dbit(&d, P, ctx(c,p,H,W,y,x)); }
  return 0;
}

// ---- Systematic Cauchy Reed-Solomon erasure code over GF(256) ----
// rows 0..k-1 = data packets, rows k..n-1 = parity. Any k of n rows rebuild all n.
static uint8_t GEXP[512], GLOG[256]; static int ginit = 0;
static void gf_init(void){ if (ginit) return; int x = 1; for (int i=0;i<255;i++){ GEXP[i]=x; GLOG[x]=i; x <<= 1; if (x & 0x100) x ^= 0x11d; }
  for (int i=255;i<512;i++) GEXP[i]=GEXP[i-255]; ginit = 1; }
static inline uint8_t gmul(uint8_t a, uint8_t b){ return (a && b) ? GEXP[GLOG[a]+GLOG[b]] : 0; }
static inline uint8_t ginv(uint8_t a){ return GEXP[255-GLOG[a]]; }
// Cauchy: parity row r (>=k), data col j: 1/(x_r + y_j) with x_r = r, y_j = j (distinct since r>=k>j)
static uint8_t G(int r, int j, int k){ if (r < k) return r == j; return ginv((uint8_t)(r ^ j)); }
static void mul_add_row(uint8_t *dst, const uint8_t *src, uint8_t c, int L){ if (!c) return; int lc = GLOG[c];
  for (int i=0;i<L;i++){ uint8_t s = src[i]; if (s) dst[i] ^= GEXP[GLOG[s]+lc]; } }
// pkts: n rows of L bytes; present: n flags. Fills every missing row. Returns 0 ok, -1 if < k present.
int rs_fill(uint8_t *pkts, const uint8_t *present, int n, int k, int L){
  gf_init(); int rows[256], m = 0; for (int r=0;r<n && m<k;r++) if (present[r]) rows[m++] = r;
  if (m < k) return -1;
  uint8_t A[64][64], I[64][64]; static uint8_t data[64*2048];
  for (int a=0;a<k;a++) for (int j=0;j<k;j++){ A[a][j] = G(rows[a], j, k); I[a][j] = a == j; }
  for (int c=0;c<k;c++){ int p = c; while (!A[p][c]) p++;
    if (p != c) for (int j=0;j<k;j++){ uint8_t t=A[p][j];A[p][j]=A[c][j];A[c][j]=t; t=I[p][j];I[p][j]=I[c][j];I[c][j]=t; }
    uint8_t iv = ginv(A[c][c]); for (int j=0;j<k;j++){ A[c][j]=gmul(A[c][j],iv); I[c][j]=gmul(I[c][j],iv); }
    for (int r=0;r<k;r++) if (r != c && A[r][c]){ uint8_t f = A[r][c]; for (int j=0;j<k;j++){ A[r][j]^=gmul(f,A[c][j]); I[r][j]^=gmul(f,I[c][j]); } } }
  memset(data, 0, (size_t)k*L);
  for (int j=0;j<k;j++) for (int a=0;a<k;a++) mul_add_row(data + (size_t)j*L, pkts + (size_t)rows[a]*L, I[j][a], L);
  for (int r=0;r<n;r++) if (!present[r]){ uint8_t *d = pkts + (size_t)r*L; memset(d, 0, L);
    for (int j=0;j<k;j++) mul_add_row(d, data + (size_t)j*L, G(r, j, k), L); }
  memset(data, 0, (size_t)k*L);
  return 0;
}
