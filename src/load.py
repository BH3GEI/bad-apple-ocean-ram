import numpy as np, sys
from PIL import Image
from concurrent.futures import ProcessPoolExecutor
D=sys.argv[1].rstrip('/')+'/'   # directory of s_0000.png … s_6569.png (silhouette frames, 664x498)
def ld(i):
    im=Image.open(D+f's_{i:04d}.png').convert('L')
    a=np.array(im)
    ring=np.concatenate([a[44:48,:104].ravel(),a[:48,100:104].ravel()])
    a[:44,:100]=255 if np.median(ring)>=128 else 0  # cover source watermark box with surrounding colour
    return np.array(Image.fromarray(a).resize((320,240),Image.BILINEAR))
if __name__=='__main__':
    with ProcessPoolExecutor(12) as ex: fr=list(ex.map(ld,range(6570),chunksize=50))
    np.save('work/gray320.npy',np.stack(fr)); print('ok')
