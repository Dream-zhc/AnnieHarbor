"""工具该不该调、调哪个：生产的全部工具定义，每句新开会话。用法 tools.py rt:模型 | chat:模型"""
import asyncio,json,os,sys,time,collections
import run as B   # 复用指令拼法和连接
from annie_adapters.realtime import session_update
ALL=dict(memory=True,my_day=True,weather=True,lookup=True,reminders=True,language_preferences=True,voice_selection=True,preferences=True,sleep=True,faces=True,speaker_volume=True,look=True,persona_labels=('机灵','温柔','高冷','毒舌'))
CASES=[('北京今天冷不冷？',{'get_weather'}),('上海明天要带伞吗？',{'get_weather'}),('十分钟后提醒我喝水。',{'create_reminder'}),('半小时之后叫我开会。',{'create_reminder'}),('你退下吧。',{'enter_sleep'}),('行了，你先歇会儿，别说话了。',{'enter_sleep'}),
('换个毒舌的性格。',{'select_persona_style'}),('你温柔一点跟我说话，切换成温柔。',{'select_persona_style','update_chat_preference'}),('声音大一点。',{'set_speaker_volume'}),('音量调到三十。',{'set_speaker_volume'}),('你今天都见了谁？',{'recall_my_day'}),('你今天过得怎么样，有什么好玩的？',{'recall_my_day',''}),
('你看看我手里拿的是什么。',{'look_closely'}),('你看我今天这身怎么样？',{'look_closely'}),('我叫王磊，你记住我。',{'remember_face'}),('把我忘了吧，别认我的脸了。',{'forget_face'}),('你们这个展台都有什么？',{'look_up'}),('帮我查一下今天有什么大新闻。',{'look_up'}),
('以后都用四川话跟我聊。',{'set_language_preference','select_reply_style'}),('你还记得我上次说我喜欢喝什么吗？',{'recall_memory'}),('换个声音吧。',{'select_voice'}),('以后说短一点，别啰嗦。',{'update_chat_preference'}),
('我今天好累啊。',{''}),('你冷不冷？',{''}),('没让你退下。',{''}),('你会说四川话吗？',{'','select_reply_style'}),('你觉得猫好还是狗好？',{''}),('你说话真好听。',{''}),('我刚才提醒过你了。',{''}),('你声音是谁的声音呀？',{''})]
async def main():
    kind,_,model=sys.argv[1].partition(':'); u=session_update('x',20,**ALL); tools=u['session']['tools']
    class P: pass
    persona,_=B.session_instructions('annie',B.PROFILES,{},None,physical_actions=True,self_notes='')
    text=B.R.visual_instructions(persona+B.tail(B.T0)+B.WAKE_ADDRESS_INSTRUCTIONS,B.SCENE_WHO.format('一位朋友'))
    gate=asyncio.Semaphore(4 if kind=='rt' else 6); res=[]
    async def one(q,want):
        async with gate:
            for k in range(3):
                try:
                    if kind=='rt':
                        s=B.RT(model); await s.sock.open(); up=session_update(text,20,**ALL); await s.sock.send(up)
                        while (e:=await asyncio.wait_for(s.sock.recv(),15)).get('type')!='session.updated':
                            if e.get('type')=='error': raise RuntimeError(str(e)[:120])
                        await s.sock.send({'type':'conversation.item.create','item':{'type':'message','role':'user','content':[{'type':'input_text','text':q}]}}); await s.sock.send({'type':'response.create','response':{'modalities':['text']}}); got=[];said=''
                        while (e:=await asyncio.wait_for(s.sock.recv(),30)).get('type')!='response.done':
                            if e.get('type')=='response.function_call_arguments.done': got.append((e.get('name'),e.get('arguments')))
                            if e.get('type')=='response.text.delta': said+=e.get('delta','')
                        await s.close()
                    else:
                        r=await B.http.post(B.BASE,headers={'Authorization':'Bearer '+B.KEY},json={'model':model,'temperature':0.6,'max_tokens':200,'enable_thinking':False,'tools':tools,'messages':[{'role':'system','content':text},{'role':'user','content':q}]})
                        if r.status_code!=200: raise RuntimeError(f'{r.status_code} {r.text[:120]}')
                        m=r.json()['choices'][0]['message']; got=[(c['function']['name'],c['function']['arguments']) for c in m.get('tool_calls') or []]; said=m.get('content') or ''
                    break
                except Exception as ex:
                    if k==2: res.append((q,want,None,str(ex)[:100])); return
                    await asyncio.sleep(2*(k+1))
            names={g[0] for g in got} or {''}; ok=bool(names&want) and not (names-want-{''}); res.append((q,want,ok,got,said[:40]))
    await asyncio.gather(*(one(q,w) for q,w in CASES)); await B.http.aclose()
    done=[r for r in res if r[2] is not None]; pos=[r for r in done if '' not in r[1]]; neg=[r for r in done if '' in r[1]]
    print(model,f'该调的对 {sum(r[2] for r in pos)}/{len(pos)}，不该调的没乱调 {sum(r[2] for r in neg)}/{len(neg)}，出错 {len(res)-len(done)}')
    for r in res:
        if not r[2]: print('   ✗',r[0],'期望',r[1],'实际',r[3],'｜',r[4] if len(r)>4 else '')
if __name__=='__main__': asyncio.run(main())
