import json, numpy as np
rng=np.random.default_rng(0)
lb=[]
import sys
for f in sys.argv[1:] or ['data/losstrace_pacific_20mbps_60s.json']:
    d=json.load(open(f)); s=np.array(d['sent']); g=np.array(d['got']); lb.append(np.clip(1-g/np.maximum(s,1),0,1)[:5900])
lb=np.concatenate(lb)
PAY=440080
for R in [0.62,0.77]:
  for n,k in [(48,20),(52,20),(56,20),(60,20)]:
    G=int(np.ceil(PAY/(k*1100*0.995))); wire=G*n*1140
    for T in [30]:
        nb=max(1,T//10); trials=1000000
        st=rng.integers(0,len(lb)-nb,trials); per=np.array_split(np.arange(n),nb); lost=np.zeros(trials,int)
        for j,p in enumerate(per): lost+=rng.binomial(len(p),lb[st+j])
        pd=(lost>n-k).mean(); laps=219/R
        print(f'R={R}s RS({n},{k}) G={G} wire={wire/1e6:.2f}MB rate={wire*8/R/1e6:.1f}Mbps P(dead/lap)={pd:.1e} E[dead]={G*(1-(1-pd)**laps):.3f}',flush=True)
