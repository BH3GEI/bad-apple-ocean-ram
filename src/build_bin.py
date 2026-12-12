# Build badapple.bin (format 2): 160x120 1-bit, whole frames, one independently decodable GOP per FEC group.
# A group that cannot be recovered costs exactly the GOP frames it carries (GOP = 60 frames = 2 s).
import numpy as np, ctypes, struct, math
W,H,GOP,NF = 160,120,60,6570
n,k = 60,20
lib=ctypes.CDLL('work/codec.dylib'); vp=ctypes.c_void_p; ci=ctypes.c_int
lib.enc_chunk.argtypes=[vp,ci,ci,ci,vp,ci]; lib.dec_chunk.argtypes=[ctypes.c_char_p,ci,ci,ci,ci,vp]
fr=np.load('work/ref160.npy')
groups=[]; Ls=[]
for gp in range((NF+GOP-1)//GOP):
    b=np.ascontiguousarray(fr[gp*GOP:(gp+1)*GOP]); out=np.zeros(b.size,np.uint8)
    m=lib.enc_chunk(b.ctypes.data,*b.shape,out.ctypes.data,out.size); s=out[:m].tobytes()
    o=np.zeros_like(b); lib.dec_chunk(s,len(s),*b.shape,o.ctypes.data); assert (o==b).all()
    body=struct.pack('<HBBH',1,0,gp,len(s))+s; L=math.ceil(len(body)/k)
    groups.append(body+b'\0'*(k*L-len(body))); Ls.append(L)
NG=len(groups)
hdr=b'OCRMBIN2'+struct.pack('<HHHHHBB',W,H,GOP,NF,NG,n,k)+struct.pack('<%dH'%NG,*Ls)
blob=hdr+b''.join(groups); open('work/badapple.bin','wb').write(blob)
print('groups',NG,'bin',len(blob),'payload',sum(len(g) for g in groups),'L min/max',min(Ls),max(Ls),'wire',sum((L+40)*n for L in Ls),'pkts',NG*n)
