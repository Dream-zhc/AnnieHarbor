// 3D 演播台悬浮左抽屉：实时对话与语音交互（精简毛玻璃形态，关闭抽屉时仍向舞台透传实时字幕）。
import {useCallback,useEffect,useMemo,useRef,useState} from 'react';
import {
  api,
  eventBelongsToSession,
  robotPath,
  type Health,
  type PersonaProfile,
  type RealtimeEvent,
  type RealtimeEvents,
  type Session,
} from './api';
import {MicrophoneControls,RoomSpeakerPanel} from './audio-panels';
import {splitReplyBubbles} from './reply-bubbles';
import {asksBack} from './face-turns';
import {DEMEANORS,type Demeanor} from './face-rig';
import {
  IDLE_LABELS,
  maaiText,
  type IdleMood,
  type MaaiStatus,
  type PerceptionSnapshot,
  type SimPerceptionEvent,
} from './face-perception';
import {decisionText,socialText} from './face-preview';
import {boxText,type CoordMeter} from './face-coord';
import type {CoExpressionReadout} from './face-coexpression';
import {SpringSegmented,VernierSlider} from './face-studio-controls';

type RoomRoute={robot_id:string;room_id:string;mic_url:string;urls:Record<string,string>};
type Turn={
  id:number;turn_id:string;user_text:string;turn_source?:'user'|'external';
  assistant_generated_text?:string|null;assistant_spoken_text?:string|null;
  status:string;cancelled?:boolean;updated_ms?:number;
};
type History={turns:Turn[];robot_id:string;chat_id:string;persona_id:string};

const QUICK_PROMPTS=[
  '笑一个，跟我打个招呼吧',
  '请你点下头，再看左边',
  '你今天心情怎么样呀？',
  '讲一个两句话的冷笑话',
];

const SIM_ENV_BUTTONS:{id:SimPerceptionEvent;label:string}[]=[
  {id:'wave',label:'挥手打招呼'},{id:'touch_head',label:'轻摸头'},{id:'radar_close',label:'有人凑近'},
  {id:'gas',label:'闻到气味'},{id:'sound',label:'听到动静'},{id:'user_speaking',label:'模拟倾听'},
  {id:'sleep',label:'叫她去睡'},{id:'doze',label:'没人理她'},{id:'wake',label:'喊小安妮'},
  {id:'hush',label:'叫她闭嘴'},{id:'clear',label:'清空感知'},
];
const SIM_SOCIAL_BUTTONS:{id:SimPerceptionEvent;label:string}[]=[
  {id:'friend',label:'熟人来了'},{id:'look',label:'对方看过来'},{id:'object',label:'举起东西'},
  {id:'laugh',label:'对方大笑'},{id:'good_news',label:'说好消息'},{id:'sad_news',label:'说难过的事'},
  {id:'praise',label:'夸她'},{id:'scold',label:'怼她'},{id:'thinking',label:'让她想想'},
  {id:'asked',label:'问完等你'},{id:'touch_nose',label:'碰鼻子'},{id:'pat_shoulder',label:'拍肩膀'},
  {id:'press',label:'用力按'},
];

export type ChatBridgeState={
  session:Session|null;
  personaId:string|null;
  askingTurn:string|null;
  listeningSeq:number|null;
  d3Ready:boolean;
  cloudEmotion:string|null;
  statusRevision:number;
  liveUserCaption:string;
  liveBotCaption:string;
};

export type FaceStudioChatProps={
  robotId:string;
  route:RoomRoute|null;
  health:Health|null;
  draftText:string;
  onDraftChange:(text:string)=>void;
  onInterrupt:()=>void;
  onBridgeChange:(state:ChatBridgeState)=>void;
  canInterrupt?:boolean;
  visible:boolean;
};

export function FaceStudioChatPanel({
  robotId,route,health,draftText,onDraftChange,onInterrupt,onBridgeChange,canInterrupt=false,visible,
}:FaceStudioChatProps){
  const [session,setSession]=useState<Session|null>(null);
  const [profiles,setProfiles]=useState<PersonaProfile[]>([]);
  const [savedStyle,setSavedStyle]=useState('annie');
  const [history,setHistory]=useState<History|null>(null);
  const [liveTurn,setLiveTurn]=useState<{turnId:string;userText:string;source:'user'|'external'}|null>(null);
  const [liveText,setLiveText]=useState('');
  const [partialAsr,setPartialAsr]=useState('');
  const [asrStage,setAsrStage]=useState<'idle'|'speech'|'finalizing'>('idle');
  const [listeningSeq,setListeningSeq]=useState<number|null>(null);
  const [askingTurn,setAskingTurn]=useState<string|null>(null);
  const [turnActions,setTurnActions]=useState<Record<string,string[]>>({});
  const [statusRevision,setStatusRevision]=useState(0);
  const [sending,setSending]=useState(false);
  const [chatError,setChatError]=useState('');
  const [micActive,setMicActive]=useState(false);
  const [auditionActive,setAuditionActive]=useState(false);
  const [playbackCmd,setPlaybackCmd]=useState<{seq:number;kind:'hold'|'resume';turnId:string}|undefined>(undefined);
  const scrollRef=useRef<HTMLDivElement>(null);
  const sessionRef=useRef<Session|null>(null);
  sessionRef.current=session;

  const selectedRobot=useMemo(()=>health?.robots.find(r=>r.robot_id===robotId)??null,[health,robotId]);
  const realtime=selectedRobot?.realtime;
  const speech=realtime?.speech_output;
  const d3Ready=Boolean(realtime?.decision?.d3?.ready);
  const cloudEmotion=speech?.mixed_last_run?.tag
    ??(speech?.speech_style?.emotion&&speech.speech_style.emotion!=='neutral'?speech.speech_style.emotion:null);

  useEffect(()=>{
    onBridgeChange({
      session,
      personaId:savedStyle,
      askingTurn,
      listeningSeq:asrStage==='speech'?listeningSeq:null,
      d3Ready,
      cloudEmotion,
      statusRevision,
      liveUserCaption:partialAsr||(liveTurn?.source!=='external'?liveTurn?.userText??'':''),
      liveBotCaption:liveText,
    });
  },[session,savedStyle,askingTurn,asrStage,listeningSeq,d3Ready,cloudEmotion,statusRevision,partialAsr,liveTurn,liveText,onBridgeChange]);

  useEffect(()=>{
    let active=true;
    void api<PersonaProfile[]>('/api/personas').then(list=>{if(active&&Array.isArray(list))setProfiles(list);}).catch(()=>{});
    return ()=>{active=false;};
  },[]);

  const refreshHistory=useCallback(async(rid:string,sess:Session)=>{
    try{
      const data=await api<History>(
        `${robotPath(rid)}/conversations/${encodeURIComponent(sess.chat_id)}?persona_id=${encodeURIComponent(sess.persona_id)}&limit=40`,
      );
      setHistory(data);
    }catch{/* ignore transient */}
  },[]);

  useEffect(()=>{
    if(!robotId)return;
    let active=true;
    setHistory(null);setLiveTurn(null);setLiveText('');setPartialAsr('');setTurnActions({});setChatError('');
    const loadSession=async()=>{
      try{
        const [sess,socialState]=await Promise.all([
          api<Session>(robotPath(robotId)+'/session'),
          api<Record<string,{value:unknown}>>(robotPath(robotId)+'/social-state').catch(()=>({} as Record<string,{value:unknown}>)),
        ]);
        if(!active)return;
        setSession(sess);
        const styleVal=socialState?.persona_style?.value;
        if(typeof styleVal==='string'&&styleVal)setSavedStyle(styleVal);
        await refreshHistory(robotId,sess);
      }catch(err){
        if(active)setChatError(err instanceof Error?err.message:'读取会话失败');
      }
    };
    void loadSession();
    const timer=window.setInterval(()=>{if(sessionRef.current)void refreshHistory(robotId,sessionRef.current);},8000);
    return ()=>{active=false;window.clearInterval(timer);};
  },[robotId,refreshHistory]);

  useEffect(()=>{
    if(!robotId||!session)return;
    const source=new EventSource(`${robotPath(robotId)}/realtime/stream?after=0`);
    source.onmessage=event=>{
      let batch:RealtimeEvents;
      try{batch=JSON.parse(event.data);}catch{return;}
      let needsRefresh=false;
      for(const ev of batch.events as RealtimeEvent[]){
        if(!eventBelongsToSession(ev,session))continue;
        if(ev.kind==='asr.speech_started'||ev.kind==='speech.started'){
          setAsrStage('speech');setPartialAsr('');setStatusRevision(n=>n+1);
        }else if(ev.kind==='asr.delta'||ev.kind==='transcript.delta'){
          const text=ev.text??ev.delta??'';
          if(text){setPartialAsr(text);setAsrStage('speech');setListeningSeq(ev.seq);}
        }else if(ev.kind==='asr.completed'||ev.kind==='transcript.completed'){
          setAsrStage('finalizing');
          if(ev.text)setPartialAsr(ev.text);
        }else if(ev.kind==='turn.started'&&ev.turn_id){
          setLiveTurn({turnId:ev.turn_id,userText:ev.user_text??'',source:ev.turn_source==='external'?'external':'user'});
          setLiveText('');setPartialAsr('');setAsrStage('idle');setStatusRevision(n=>n+1);
        }else if(ev.kind==='assistant.delta'&&ev.delta){
          setLiveText(prev=>prev+ev.delta);
        }else if(ev.kind==='assistant.done'||ev.kind==='turn.completed'||ev.kind==='turn.cancelled'){
          if(ev.turn_id&&ev.text&&asksBack(ev.text))setAskingTurn(ev.turn_id);
          setLiveTurn(null);setLiveText('');setAsrStage('idle');setStatusRevision(n=>n+1);
          needsRefresh=true;
        }else if(ev.kind==='action.state'&&ev.turn_id&&ev.action_value){
          setTurnActions(prev=>{
            const cur=prev[ev.turn_id!]??[];
            if(cur.includes(ev.action_value!))return prev;
            return {...prev,[ev.turn_id!]:[...cur,ev.action_value!]};
          });
        }else if(ev.kind==='playback.hold'&&ev.turn_id){
          setPlaybackCmd({seq:ev.seq,kind:'hold',turnId:ev.turn_id});
        }else if(ev.kind==='playback.resume'&&ev.turn_id){
          setPlaybackCmd({seq:ev.seq,kind:'resume',turnId:ev.turn_id});
        }
      }
      if(needsRefresh)void refreshHistory(robotId,session);
    };
    return ()=>source.close();
  },[robotId,session,refreshHistory]);

  useEffect(()=>{
    if(visible&&scrollRef.current)scrollRef.current.scrollTop=scrollRef.current.scrollHeight;
  },[history?.turns.length,liveText,partialAsr,visible]);

  async function sendText(override?:string){
    const content=(override??draftText).trim();
    if(!robotId||!content||sending||!realtime?.ready)return;
    setSending(true);setChatError('');
    try{
      await api(robotPath(robotId)+'/realtime/text','POST',{text:content});
      if(override===undefined)onDraftChange('');
    }catch(err){
      setChatError(err instanceof Error?err.message:'发送失败');
    }finally{
      setSending(false);
    }
  }

  async function changePersonaStyle(styleId:string){
    if(!session||!robotId||!realtime?.ready||styleId===savedStyle)return;
    try{
      await api(robotPath(robotId)+'/social-state','PUT',{
        fields:{persona_style:styleId},source:'user_setting',generation:session.generation,
      });
      setSavedStyle(styleId);
    }catch(err){
      setChatError(err instanceof Error?err.message:'性格切换失败');
    }
  }

  const voiceMode=!realtime?.ready?'未连接':
    ['speaking','streaming','running'].includes(speech?.state??'')?'说话中':
    asrStage==='speech'||partialAsr?'倾听中':liveTurn||liveText?'思考中':'就绪';
  const isLocalSecure=typeof window!=='undefined'&&(window.isSecureContext||['localhost','127.0.0.1','::1'].includes(window.location.hostname));
  const hasTurns=Boolean(history?.turns.length||liveTurn||partialAsr);
  const isBusyChat=canInterrupt||Boolean(liveTurn||liveText||['speaking','streaming','running'].includes(speech?.state??''));

  return <div className="fs-chat-pane">
    <div className="fs-drawer-head">
      <div className="fs-drawer-title">
        <strong>实时对话</strong>
        <span className={'fs-status-dot-tag '+(realtime?.ready?'good':'warn')}><i/>{voiceMode}</span>
      </div>
      {profiles.length>0&&<select className="fs-inline-select" aria-label="切换性格"
        value={savedStyle} disabled={!session||!realtime?.ready}
        onChange={e=>void changePersonaStyle(e.target.value)}>
        {profiles.map(p=><option key={p.persona_id} value={p.persona_id}>{p.label}</option>)}
      </select>}
    </div>

    {chatError&&<div role="alert" className="fs-alert-inline">{chatError}</div>}

    <div className="fs-chat-stream" ref={scrollRef} aria-label="实时对话流">
      {!hasTurns&&<div className="fs-chat-welcome">
        <span className="fs-welcome-eyebrow">LIVE VOICE &amp; LIP SYNC</span>
        <p>开口或点选下方话题，舞台中的仿生数字人会实时对嘴型、做表情并驱动颈面舵机。</p>
        <div className="fs-welcome-prompts" aria-label="快捷演示话术">
          {QUICK_PROMPTS.map(p=><button key={p} type="button" className="fs-welcome-prompt"
            disabled={!realtime?.ready||sending}
            onClick={()=>void sendText(p)}>
            <span>{p}</span>
            <i aria-hidden="true">↗</i>
          </button>)}
        </div>
      </div>}
      {history?.turns.slice(-24).map(turn=>{
        const reply=turn.assistant_spoken_text||turn.assistant_generated_text;
        const acts=turnActions[turn.turn_id]??[];
        return <div key={turn.turn_id} className="fs-exchange">
          {turn.turn_source!=='external'&&turn.user_text&&<div className="fs-msg me">
            <div className="fs-bubble me">{turn.user_text}</div>
          </div>}
          {reply&&<div className="fs-msg bot">
            {acts.length>0&&<div className="fs-turn-acts">
              {acts.map(a=><span key={a} className="fs-act-tag">{a}</span>)}
            </div>}
            {splitReplyBubbles(reply).map((part,idx)=>
              <div key={idx} className="fs-bubble bot">{part}</div>)}
          </div>}
        </div>;
      })}
      {liveTurn&&<div className="fs-exchange live">
        {liveTurn.source!=='external'&&(liveTurn.userText||partialAsr)&&<div className="fs-msg me">
          <div className="fs-bubble me">{liveTurn.userText||partialAsr}</div>
        </div>}
        {liveText&&<div className="fs-msg bot">
          <div className="fs-bubble bot streaming">{liveText}<i className="fs-caret"/></div>
        </div>}
      </div>}
      {!liveTurn&&partialAsr&&<div className="fs-msg me">
        <div className="fs-bubble me partial">{partialAsr}</div>
      </div>}
    </div>

    <form className="fs-composer" onSubmit={e=>{e.preventDefault();void sendText();}}>
      <textarea rows={2} value={draftText} maxLength={2000} disabled={!robotId}
        onChange={e=>onDraftChange(e.target.value)}
        onKeyDown={e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.nativeEvent.isComposing){e.preventDefault();void sendText();}}}
        placeholder={realtime?.ready?'输入消息直接对话（Enter 发送）…':'实时模型未连接，可先体验右侧舵机与动作库'}/>
      <div className="fs-composer-bar">
        <button type="button" className={'fs-tactile-btn'+(isBusyChat?' is-danger':' is-ghost')}
          onClick={onInterrupt} disabled={!robotId}>
          ■ 打断
        </button>
        <button type="submit" className="fs-tactile-btn is-invert"
          disabled={!draftText.trim()||sending||!realtime?.ready}>
          {sending?'发送中…':'发送 ↗'}
        </button>
      </div>
    </form>

    <details className="fs-audio-drawer">
      <summary>
        <span>网页麦克风 / 试听</span>
        <span className={'fs-audio-badge '+(micActive||auditionActive?'on':'')}>
          {micActive||auditionActive?'运行中':'展开'}
        </span>
      </summary>
      <div className="fs-audio-body">
        {!isLocalSecure&&<p className="fs-lan-hint">
          局域网 HTTP 下文字对话与网页试听正常；浏览器麦克风仅在 localhost 或 HTTPS 开放。
        </p>}
        {micActive&&auditionActive&&<p role="alert" className="fs-alert-inline">
          同时开启浏览器麦与试听易产生回声，请使用耳机。
        </p>}
        <MicrophoneControls route={realtime?.ready&&route?route:undefined} onActive={setMicActive}/>
        <RoomSpeakerPanel url={route?.urls?.tts} voiceUrl={route?.urls?.voice} roomId={route?.room_id}
          command={playbackCmd} onActive={setAuditionActive}
          available={!!speech&&speech.state!=='not_configured'} voiceMode={voiceMode}/>
      </div>
    </details>
  </div>;
}

export type FaceStudioAliveProps={
  loaded:boolean;
  d3Ready:boolean;
  gain:number;
  onGainChange:(v:number)=>void;
  demeanor:Demeanor;
  onDemeanorChange:(d:Demeanor)=>void;
  follow:boolean;
  onFollowChange:(v:boolean)=>void;
  idlePatrol:boolean;
  onIdlePatrolChange:(v:boolean)=>void;
  perceptionOn:boolean;
  onPerceptionOnChange:(v:boolean)=>void;
  semanticOn:boolean;
  onSemanticOnChange:(v:boolean)=>void;
  maai:boolean;
  onMaaiChange:(v:boolean)=>void;
  semanticListening:boolean;
  onSemanticListeningChange:(v:boolean)=>void;
  maaiStatus?:MaaiStatus;
  listenerLabel:string;
  personAngle:number|null;
  onPersonAngleChange:(a:number|null)=>void;
  previewMood:IdleMood|null;
  onPreviewMoodChange:(m:IdleMood|null)=>void;
  alive?:PerceptionSnapshot;
  social?:CoExpressionReadout;
  coord?:ReturnType<CoordMeter['read']>;
  onSimulate:(btn:{id:SimPerceptionEvent;label:string})=>void;
  onPasser:()=>void;
  onLookCenter:()=>void;
};

/** 右抽屉第三标签：活人感调校与游标刻度精密滑块面板。 */
export function FaceStudioAlivePanel({
  loaded,d3Ready,gain,onGainChange,demeanor,onDemeanorChange,follow,onFollowChange,
  idlePatrol,onIdlePatrolChange,perceptionOn,onPerceptionOnChange,
  semanticOn,onSemanticOnChange,maai,onMaaiChange,semanticListening,onSemanticListeningChange,
  maaiStatus,listenerLabel,personAngle,onPersonAngleChange,previewMood,onPreviewMoodChange,
  alive,social,coord,onSimulate,onPasser,onLookCenter,
}:FaceStudioAliveProps){
  const simDisabled=!loaded||!perceptionOn;
  return <div className="fs-panel-scroll fs-alive-pane">
    <article className="fs-card">
      <div className="fs-card-head">
        <h3>神态与微表情精密调校</h3>
      </div>
      <SpringSegmented
        ariaLabel="神态风格"
        fullWidth
        value={demeanor}
        onChange={onDemeanorChange}
        options={DEMEANORS.map(d=>({id:d.id,label:d.label,title:d.title}))}
      />

      <div className="fs-vernier-stack">
        <VernierSlider
          label="表情幅度增益"
          value={gain}
          defaultValue={1.15}
          min={0.5}
          max={2.2}
          step={0.05}
          format={v=>`${v.toFixed(2)}×`}
          onChange={onGainChange}
        />

        <VernierSlider
          label="注视人物方位"
          value={personAngle??0}
          defaultValue={0}
          min={-22}
          max={22}
          step={1}
          isModified={personAngle!==null}
          disabled={simDisabled}
          format={v=>personAngle===null?'实时感知':v===0?'正前方':`${v<0?'左':'右'} ${Math.abs(v)}°`}
          onChange={v=>onPersonAngleChange(v)}
          onReset={()=>onPersonAngleChange(null)}
        />
      </div>

      <div className="fs-mini-row">
        {([-22,0,22,null] as const).map((ang,idx)=><button key={idx} type="button"
          className={'fs-mini-op'+(ang===personAngle&&ang!==null?' is-invert':'')}
          disabled={simDisabled} onClick={()=>onPersonAngleChange(ang)}>
          {['左侧','正面','右侧','离开'][idx]}
        </button>)}
      </div>

      <div className="fs-mood-row">
        <select className="fs-inline-select" aria-label="模拟待机状态"
          value={previewMood??''} disabled={simDisabled||!idlePatrol}
          onChange={e=>onPreviewMoodChange((e.target.value||null) as IdleMood|null)}>
          <option value="">待机：自动流转</option>
          {Object.entries(IDLE_LABELS).map(([id,label])=><option key={id} value={id}>{label}</option>)}
        </select>
        <button type="button" className="fs-mini-op" disabled={simDisabled} onClick={onPasser}>路人经过</button>
        <button type="button" className="fs-mini-op" disabled={simDisabled} onClick={onLookCenter}>回正 3s</button>
      </div>
    </article>

    <article className="fs-card">
      <div className="fs-card-head"><h3>实时感知链路</h3></div>
      <div className="fs-switch-grid">
        <label className="fs-switch"><input type="checkbox" checked={follow} onChange={e=>onFollowChange(e.target.checked)}/><span>跟随对话动作</span></label>
        <label className="fs-switch"><input type="checkbox" checked={idlePatrol} onChange={e=>onIdlePatrolChange(e.target.checked)}/><span>待机巡视</span></label>
        <label className="fs-switch"><input type="checkbox" checked={perceptionOn} onChange={e=>onPerceptionOnChange(e.target.checked)}/><span>感知活人感</span></label>
        <label className="fs-switch"><input type="checkbox" checked={semanticOn} onChange={e=>onSemanticOnChange(e.target.checked)}/><span>云端情绪联动</span></label>
        <label className="fs-switch"><input type="checkbox" checked={maai} disabled={!perceptionOn} onChange={e=>onMaaiChange(e.target.checked)}/>
          <span>MaAI 倾听 <small>{alive?.bcInferMs!=null?`${Math.round(alive.bcInferMs)}ms`:maaiText(maaiStatus)}</small></span>
        </label>
        <label className="fs-switch"><input type="checkbox" checked={semanticListening} disabled={!perceptionOn} onChange={e=>onSemanticListeningChange(e.target.checked)}/>
          <span>D3 倾听 <small>{listenerLabel||(d3Ready?'在线':'离线')}</small></span>
        </label>
      </div>
      <div className="fs-sense-grid">
        <span>视觉 <b>{alive?.visionLabel??'未见人'}</b></span>
        <span>听觉 <b>{alive?.hearingLabel??'安静'}</b></span>
        <span>触觉 <b>{alive?.touchLabel??'无触碰'}</b></span>
        <span>靠近 <b>{alive?.proximityLabel??'正常'}</b></span>
      </div>
      {social?.present&&<div className="fs-decision-bar">共情：{socialText(social)}</div>}
      {coord&&<div className="fs-coord-mini">
        <svg viewBox={`0 0 100 ${100*(coord.box?.ratio??0.5625)}`} aria-label="收到的人脸坐标框">
          {coord.box&&<rect x={100*(1-coord.box.x-coord.box.w/2)} y={100*coord.box.ratio*(coord.box.y-coord.box.h/2)}
            width={100*coord.box.w} height={100*coord.box.ratio*coord.box.h} rx="1.5"/>}
        </svg>
        <div>
          <strong>人脸坐标 · {coord.fps} Hz</strong>
          <small>{coord.box?boxText(coord.box):'暂未检测到人脸'}</small>
        </div>
      </div>}
      <div className="fs-decision-bar">判断层：<strong>{decisionText(alive?.decision??null)}</strong></div>
    </article>

    <article className="fs-card">
      <div className="fs-card-head"><h3>模拟传感与互动刺激</h3></div>
      <div className="fs-action-grid cols-3">
        {SIM_ENV_BUTTONS.map(btn=><button key={btn.id} type="button" className="fs-act-btn"
          disabled={simDisabled} onClick={()=>onSimulate(btn)}>
          <span>{btn.id==='user_speaking'&&alive?.simulated&&alive.userSpeaking?'停止倾听':btn.label}</span>
        </button>)}
      </div>
      <div className="fs-action-subgroup" style={{marginTop:10}}>
        <span className="fs-subgroup-title">对方举动与对话阶段</span>
        <div className="fs-action-grid cols-3">
          {SIM_SOCIAL_BUTTONS.map(btn=><button key={btn.id} type="button" className="fs-act-btn"
            disabled={simDisabled} onClick={()=>onSimulate(btn)}>
            <span>{btn.label}</span>
          </button>)}
        </div>
      </div>
    </article>
  </div>;
}
