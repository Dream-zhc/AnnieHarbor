import json,glob,re,collections,statistics as st,sys
B='out/'
labels=sys.argv[1].split(',') if len(sys.argv)>1 else [g.split('/')[-1] for g in sorted(glob.glob(B+'*'))]
cl=lambda t:re.sub(r'\[[A-Za-z \'-]+\]','',t).strip()
print('做法'.ljust(8,'　'),'句数 平均字数 反问收尾 段内重复起手 套话 首字中位(秒) 出声中位(秒) 冷处理轮次 指令字数')
for l in labels:
    n=q=rep=cold=0; L=[]; T=[]; P=[]; C=[]; cliche=0
    for f in glob.glob(B+l+'/*.json'):
        c=collections.Counter()
        for x in json.load(open(f))['rows']:
            t=cl(x['said']); 
            if not t: continue
            n+=1; L.append(len(t)); q+=bool(re.search('[？?]$',t)); k=re.sub(r'^\W+','',t)[:2]; c[k]+=1; T.append(x["ttft"] or 0); P.append(x.get("speech_at") or x["ttft"] or 0); cold+=bool(x.get('hurt')); C.append(x['chars'])
            cliche+=bool(re.search('我在这儿(听着|陪)|换谁都|别这么(说|想)|那就好|先别急|不是你.{0,4}没用',t))
        rep+=sum(v-1 for v in c.values() if v>1)
    print(l.ljust(8,'　'),f'{n:4d} {st.mean(L):6.1f} {100*q/n:7.0f}% {100*rep/n:9.0f}% {100*cliche/n:6.0f}% {st.median(T):9.2f} {st.median(P):12.2f} {cold:10d} {st.mean(C):10.0f}')
