"""真实语音走实时模型：听写对不对、判停多久、首字多久。顺带量 TTS 开头静音。"""
import asyncio,json,os,sys,time,tomllib,difflib,re,statistics as st
from pathlib import Path
import numpy as np
import run as B
from annie_adapters.realtime import audio_append,session_update,QwenRealtimeSocket,realtime_url,DEFAULT_URL
from annie_adapters.tts import DEFAULT_URL as TTS_URL,QwenTtsSocket,command,task_id
CFG=tomllib.load(open(B.TREE/'config/providers.toml','rb')); VOICE=CFG['tts']['qwen_audio']['voice']; HOT=CFG['realtime']['hotwords']
SAY=['小安妮，你今天心情咋样啊？','哎，我跟你说个事儿，我们家猫昨天又把沙发给挠了。','你说老板是不是故意的，方案都改第八版了。','那个……我想问一下，你平时一个人在这儿无不无聊？','哈哈哈，你也太逗了吧。','我今天被裁员了，心里挺难受的。','帮我看看北京明天冷不冷。','你能不能用四川话夸我一句？','嗯，行吧，那我先去忙了。','你觉得周末去爬山好，还是在家睡一天好？']
async def synth(text,sr=16000,**style):
    s=await QwenTtsSocket(TTS_URL,B.KEY).open(); t=task_id(); pcm=bytearray(); t0=time.monotonic(); first=None
    try:
        await s.send(command('run-task',t,voice=VOICE,sample_rate=sr,language_hint='zh',**style))
        while True:
            m=await asyncio.wait_for(s.recv(),25)
            if isinstance(m,bytes):
                first=first or time.monotonic()-t0; pcm+=m; continue
            e=(m.get('header') or {}).get('event')
            if e=='task-started': t0=time.monotonic(); first=None; await s.send(command('continue-task',t,text=text)); await s.send(command('finish-task',t))
            elif e=='task-finished': return bytes(pcm),first
            elif e=='task-failed': raise RuntimeError(str(m.get('header'))[:200])
    finally: await s.close()
def lead(pcm,rate):   # 第一个 -50 dBFS 以上的 10 毫秒窗
    a=np.frombuffer(pcm,np.int16).astype(np.float32)/32768; w=rate//100; n=len(a)//w; r=np.sqrt((a[:n*w].reshape(n,w)**2).mean(1)+1e-12); k=np.flatnonzero(20*np.log10(r)>-50); return 10*int(k[0]) if len(k) else None
def trim(pcm):
    a=np.frombuffer(pcm,np.int16); l=np.flatnonzero(np.abs(a.astype(np.int32))>600); return a[max(0,l[0]-800):min(len(a),l[-1]+320)]
rng=np.random.default_rng(3); noise=lambda:rng.normal(0,24,320).astype(np.int16).tobytes()
async def talk(model,text,pcm):
    persona,_=B.session_instructions('annie',B.PROFILES,{},None,physical_actions=True,self_notes='')
    ins=B.R.visual_instructions(persona+B.tail(B.T0)+B.WAKE_ADDRESS_INSTRUCTIONS,'')
    s=QwenRealtimeSocket(realtime_url(DEFAULT_URL,model),B.KEY); await s.open(); await s.send(session_update(ins,20,my_day=True,weather=True,sleep=True,look=True,hotwords=HOT))
    while (e:=await asyncio.wait_for(s.recv(),15)).get('type')!='session.updated':
        if e.get('type')=='error': raise RuntimeError(str(e)[:200])
    frames=[noise() for _ in range(20)]+[pcm[i:i+320].tobytes() for i in range(0,len(pcm)-319,320)]; M={}; done=asyncio.Event()
    async def push():
        t=time.monotonic()
        for k in range(20*50):
            if done.is_set(): return
            await s.send(audio_append(frames[k] if k<len(frames) else noise()))
            if k==len(frames)-1: M['end']=time.monotonic()
            await asyncio.sleep(max(0,t+(k+1)*.02-time.monotonic()))
    p=asyncio.create_task(push()); said='';asr='';calls=[]
    try:
        while True:
            e=await asyncio.wait_for(s.recv(),25); k=e.get('type'); now=time.monotonic()
            if k=='input_audio_buffer.speech_stopped': M.setdefault('stop',now)
            elif k=='conversation.item.input_audio_transcription.completed': asr+=e.get('transcript','')
            elif k=='response.text.delta': M.setdefault('first',now); said+=e.get('delta','')
            elif k=='response.function_call_arguments.done': M.setdefault('first',now); calls.append(e.get('name'))
            elif k=='response.done' and (said or calls): break
    finally: done.set(); await asyncio.gather(p,return_exceptions=True); await s.close()
    n=lambda t:re.sub(r'\W','',t); acc=difflib.SequenceMatcher(None,n(text),n(asr)).ratio()
    return dict(model=model,text=text,asr=asr,acc=acc,stop=M.get('stop',0)-M['end'],first=M['first']-M['end'],said=said,calls=calls)
async def main():
    gate=asyncio.Semaphore(3)
    async def one(t):
        async with gate: return await synth(t)
    clips=await asyncio.gather(*(one(t) for t in SAY)); pcm=[trim(c[0]) for c in clips]
    for m in ('qwen-audio-3.1-realtime-plus','qwen-audio-3.1-realtime-flash'):
        g=asyncio.Semaphore(5)
        async def run1(t,p):
            async with g:
                for k in range(3):
                    try: return await talk(m,t,p)
                    except Exception as ex:
                        if k==2: return dict(text=t,err=str(ex)[:150])
                        await asyncio.sleep(2)
        rs=await asyncio.gather(*(run1(t,p) for t,p in zip(SAY,pcm))); ok=[r for r in rs if 'err' not in r]
        print(f"\n{m} 听写相似度 {st.mean(r['acc'] for r in ok):.3f} 判停中位 {st.median(r['stop'] for r in ok):.2f}s 说完到首字中位 {st.median(r['first'] for r in ok):.2f}s 失败 {len(rs)-len(ok)}")
        for r in rs: print('  ',r.get('err') or f"{r['first']:.2f}s 听成「{r['asr']}」→ {r['said'][:44]} {r['calls'] or ''}")
    out=[]; reply=['行啊，摸一下收一块钱。','哎哟，轻点轻点。','那你说，我听着呢。','哼，算你识相。','真的假的！太厉害了吧。','嗯……我想想啊。','你这人，怎么还倒打一耙呢。','李四，你来得正好。']
    async def tts(t):
        async with gate: c,f=await synth(t,24000); return lead(c,24000),f
    rs=await asyncio.gather(*(tts(t) for t in reply)); print('\nTTS',CFG['tts']['qwen_audio']['model'],'开头静音(毫秒)',[r[0] for r in rs],'中位',st.median(r[0] for r in rs),'首包中位',round(st.median(r[1] for r in rs),2),'秒')
    await B.http.aclose()
asyncio.run(main())
