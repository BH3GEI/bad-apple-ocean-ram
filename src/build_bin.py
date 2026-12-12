# Build badapple.bin: 160x120 1-bit, 2x2 tiles, GOP=90, context-coded chunks packed into FEC groups (data rows only).
import numpy as np, ctypes, struct, sys
from PIL import Image
W,H,TX,TY,GOP,NF = 160,120,2,2,90,6570
n,k,L = 60,20,1100
lib=ctypes.CDLL('work/codec.dylib'); vp=ctypes.c_void_p; ci=ctypes.c_int
lib.enc_chunk.argtypes=[vp,ci,ci,ci,vp,ci]; lib.dec_chunk.argtypes=[ctypes.c_char_p,ci,ci,ci,ci,vp]
g=np.load('work/gray320.npy')
fr=(np.stack([np.array(Image.fromarray(x).resize((W,H),Image.BILINEAR)) for x in g])<128).astype(np.uint8)
np.save('work/ref160.npy',fr)   # reference only for verification on the Mac; never copied to the China-side machine
tw,th=W//TX,H//TY; chunks=[]
for t in range(TX*TY):
    ty,tx=divmod(t,TX)
    for gp in range((NF+GOP-1)//GOP):
        b=np.ascontiguousarray(fr[gp*GOP:(gp+1)*GOP,ty*th:(ty+1)*th,tx*tw:(tx+1)*tw]); out=np.zeros(b.size,np.uint8)
        m=lib.enc_chunk(b.ctypes.data,*b.shape,out.ctypes.data,out.size); s=out[:m].tobytes()
        o=np.zeros_like(b); lib.dec_chunk(s,len(s),*b.shape,o.ctypes.data); assert (o==b).all()
        chunks.append((t,gp,s))
cap=k*L; bins=[[]]
for c in chunks:                       # sequential tile-major packing: a lost group = one quadrant for a stretch of time
    b=bins[-1]
    if b and 2+4*(len(b)+1)+sum(len(x[2]) for x in b)+len(c[2])>cap: bins.append([]); b=bins[-1]
    b.append(c)
groups=[]
for b in bins:
    hdr=struct.pack('<H',len(b))+b''.join(struct.pack('<BBH',t,gp,len(x)) for t,gp,x in b)
    body=hdr+b''.join(x for *_,x in b); groups.append(body+b'\0'*(cap-len(body)))
hdr=b'OCRMBIN1'+struct.pack('<HHHHHHHBBH',W,H,TX,TY,GOP,NF,len(groups),n,k,L)
blob=hdr+b''.join(groups)
open('work/badapple.bin','wb').write(blob)
pay=sum(len(s) for *_,s in chunks)
print('chunks',len(chunks),'payload',pay,'groups',len(groups),'bin',len(blob),'wire',len(groups)*n*(L+40))
for i,gr in enumerate(groups):
    nc=struct.unpack('<H',gr[:2])[0]; ent=[struct.unpack('<BBH',gr[2+4*j:6+4*j]) for j in range(nc)]
    print(i,'tiles',sorted(set(e[0] for e in ent)),'gops',[(e[0],e[1]) for e in ent][0],'..',[(e[0],e[1]) for e in ent][-1],'free',cap-2-4*nc-sum(e[2] for e in ent))
