import json, numpy as np
rng=np.random.default_rng(0)
import sys; d=json.load(open(sys.argv[1] if len(sys.argv)>1 else 'data/losstrace_pacific_20mbps_60s.json')); s=np.array(d['sent']); g=np.array(d['got'])
lb=np.clip(1-g/np.maximum(s,1),0,1)[:5900]           # per-10ms loss rate, 59 s
PAY=440080
for n,k in [(32,20),(32,16),(40,20),(48,24),(36,18)]:
    G=int(np.ceil(PAY/(k*1100*0.995))); wire=G*n*1140
    for T in [10,50,100,200]:
        nb=max(1,T//10); trials=200000
        st=rng.integers(0,len(lb)-nb,trials)
        # packets spread evenly over nb bins
        per=np.array_split(np.arange(n),nb); lost=np.zeros(trials,int)
        for j,p in enumerate(per): lost+=rng.binomial(len(p),lb[st+j])
        pd=(lost>n-k).mean()
        laps=219/0.30; exp_dead=G*(1-(1-pd)**laps)
        print(f'RS({n},{k}) G={G} wire={wire//1024}KB rate@0.3s={wire*8/0.3/1e6:.1f}Mbps spread={T}ms  P(dead/lap)={pd:.2e}  E[dead groups over film]={exp_dead:.2f}',flush=True)
