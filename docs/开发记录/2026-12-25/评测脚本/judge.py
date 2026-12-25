"""盲评：同一段对话的两种做法，三家模型各判一次，顺序随机。用法 judge.py 甲做法:乙做法 [更多对]"""
import asyncio,json,os,re,sys,random,collections,hashlib
from pathlib import Path
import httpx
from annie_adapters.net import cloud_proxy
H=Path(__file__).parent; K=os.environ['DASHSCOPE_API_KEY']; U='https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions'
OUT=H/('judged-neutral.json' if os.environ.get('NEUTRAL') else 'judged.json')
JUDGES=os.environ.get('JUDGES','qwen4-max,kimi-k3.1-pro,deepseek-v4-pro').split(',')
VOICE={'laughing':'（笑）','giggles':'（笑）','snorts':'（哼）','sighing':'（叹气）','gasp':'（吸气）','clears throat':'（清嗓子）','cough':'（咳）'}
clean=lambda t:re.sub(r'\[([A-Za-z \'-]+)\]',lambda m:VOICE.get(m[1].lower(),''),t).strip()
SYS=("你是对话评审。小安妮是固定在桌面上的半身实体机器人姑娘，有心情、有脾气，看得见人，被碰得到会知道；没有手，走不了，不吃不喝，分不出冷热。"
 "给你同一串现场里她的两段表现，甲和乙。括号里是现场发生的事，不是谁说的话。判断哪一段更像一个活生生的、有自己感情的人在当面说话。看四点："
 "一、接住对方这句话和情绪；二、反应合乎刚发生的事，不张冠李戴，不无缘无故冷淡或热情；三、说话自然，不复读，不像客服、不像 AI；四、有她自己的态度，又不编没发生过的事。"
 "只返回 JSON：{\"better\":\"甲\"或\"乙\"或\"平\",\"why\":\"不超过40字\",\"bad_a\":[甲的硬伤],\"bad_b\":[乙的硬伤]}。硬伤只从这些里选：张冠李戴、无故冷淡、编造、复读、客服腔、说教、答非所问。没有就给空列表。")
if os.environ.get('NEUTRAL'):   # 两边身份不同（聊天软件里的人 / 桌面机器人）时用：只比像不像真人
    SYS=("你是对话评审。给你两段聊天，甲和乙，对方说的话一样，回话的是同一个叫小安妮的姑娘的两种表现。不管她是网上聊天还是当面说话、是不是机器人、说一句还是几句，这些都不影响判断。"
     "只判断哪一段更像一个真实的、有自己性格和感情的人在跟人聊天。看四点：一、接住对方这句话和情绪；二、前后连贯，记得刚才说过什么；三、说话自然，不复读、不像客服、不像 AI；四、有她自己的态度。"
     "只返回 JSON：{\"better\":\"甲\"或\"乙\"或\"平\",\"why\":\"不超过40字\",\"bad_a\":[甲的硬伤],\"bad_b\":[乙的硬伤]}。硬伤只从这些里选：无故冷淡、编造、复读、客服腔、说教、答非所问、太长。没有就给空列表。")
if os.environ.get('WHO'): SYS+='她这次的性格设定是：'+os.environ['WHO']+'。合乎这个性格的说话方式不算硬伤。'; OUT=H/('judged-'+os.environ['STYLE']+'.json')
def text(label,name,seed):
    d=json.load(open(H/'out'/label/f'{name}-{seed}.json'))
    return '\n'.join((x['shown'] if x['shown'].startswith('（') else '对方：'+x['shown'])+('\n小安妮：'+clean(x['said']) if x['said'] else '') for x in d['rows'])
async def main():
    pairs=[p.split(':') for p in sys.argv[1:]]; gate=asyncio.Semaphore(14); usage=collections.Counter()
    async with httpx.AsyncClient(timeout=90,trust_env=False,proxy=cloud_proxy(),limits=httpx.Limits(max_connections=20)) as c:
        async def one(a,b,name,seed,j):
            flip=int(hashlib.md5(f'{a}{b}{name}{seed}{j}'.encode()).hexdigest(),16)%2
            x,y=(b,a) if flip else (a,b); user=f'【甲】\n{text(x,name,seed)}\n\n【乙】\n{text(y,name,seed)}'
            async with gate:
                for k in range(4):
                    try:
                        r=await c.post(U,headers={'Authorization':'Bearer '+K},json={'model':j,'temperature':0,'max_tokens':300,'enable_thinking':False,'response_format':{'type':'json_object'},'messages':[{'role':'system','content':SYS},{'role':'user','content':user}]})
                        if r.status_code!=200: raise RuntimeError(str(r.status_code)+r.text[:120].replace(K,'***'))
                        d=r.json(); usage[j]+=d['usage']['total_tokens']; v=json.loads(re.search(r'\{.*\}',d['choices'][0]['message']['content'],re.S)[0]); break
                    except Exception as e:
                        if k==3: return dict(a=a,b=b,name=name,seed=seed,judge=j,error=str(e)[:160])
                        await asyncio.sleep(2*(k+1))
            w={'甲':x,'乙':y}.get(v.get('better'),'平'); ba,bb=v.get('bad_a') or [],v.get('bad_b') or []
            return dict(a=a,b=b,name=name,seed=seed,judge=j,win=w,why=v.get('why',''),bad={x:ba,y:bb})
        jobs=[one(a,b,f.stem.rsplit('-',1)[0],int(f.stem.rsplit('-',1)[1]),j) for a,b in pairs for f in sorted((H/'out'/a).glob('*.json')) if (H/'out'/b/f.name).exists() for j in JUDGES]
        rows=await asyncio.gather(*jobs)
    err=[r for r in rows if 'error' in r]; rows=[r for r in rows if 'error' not in r]
    old=json.load(open(OUT)) if OUT.exists() else []
    json.dump([o for o in old if [o['a'],o['b']] not in pairs]+rows,open(OUT,'w'),ensure_ascii=False,indent=0)
    for a,b in pairs:
        rs=[r for r in rows if r['a']==a and r['b']==b]; w=collections.Counter(r['win'] for r in rs); n=w[a]+w[b]
        by={j:'%d:%d'%(sum(r['win']==a for r in rs if r['judge']==j),sum(r['win']==b for r in rs if r['judge']==j)) for j in JUDGES}
        # 按对话聚合：三个评委多数
        maj=collections.Counter()
        for key in {(r['name'],r['seed']) for r in rs}:
            m=collections.Counter(r['win'] for r in rs if (r['name'],r['seed'])==key); s=m[a]-m[b]; maj[a if s>0 else b if s<0 else '平']+=1
        print(f'{a} 对 {b}：{w[a]} 比 {w[b]}，平 {w["平"]}；{a} 胜率 {100*w[a]/max(1,n):.0f}%；按段多数 {maj[a]}:{maj[b]} 平{maj["平"]}；各评委 {by}')
        for l in (a,b): print('   ',l,'硬伤',collections.Counter(z for r in rs for z in r['bad'].get(l,[])).most_common(7))
        per={}
        for r in rs: per.setdefault(r['name'],collections.Counter())[r['win']]+=1
        print('    分段',{k:f'{v[a]}:{v[b]}' for k,v in per.items()})
    print('用量',dict(usage),'出错',len(err),err[:2])
asyncio.run(main())
