import {useEffect,useMemo,useRef,useState} from 'react';
import {gsap} from 'gsap';
import {useGSAP} from '@gsap/react';
import {api,robotPath,type RealtimeEvent} from './api';
import {
  actionStatusText,
  buildDisplayMessages,
  channelBadges,
  decisionMatchSummary,
  faceSummaryChips,
  formatPct,
  gateReasonText,
  mergeRealtimeEmotionEvents,
  sourceLabel,
  speechStatusText,
  type FaceEmotionRecord,
  type FaceEmotionSnapshot,
} from './face-emotion-state';
import './face-emotion-panel.css';

const TEST_EXPRESSIONS=[
  {value:'',label:'读取当前真实画面'},
  {value:'微笑',label:'测试：微笑 / 开心'},
  {value:'惊讶',label:'测试：惊讶'},
  {value:'好奇',label:'测试：好奇张望'},
  {value:'疲惫',label:'测试：疲惫打哈欠'},
  {value:'难过',label:'测试：失落低落'},
  {value:'疑惑',label:'测试：疑惑皱眉'},
  {value:'专注',label:'测试：专注看屏幕'},
];

function formatClock(ms?:number|null){
  if(!ms)return '—';
  const d=new Date(ms);
  const pad=(n:number)=>String(n).padStart(2,'0');
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

function prefersReducedMotion(){
  return typeof window!=='undefined'
    &&typeof window.matchMedia==='function'
    &&window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

/** Smooth sequential typewriter for live cycles (感知 -> 思考 -> 输出 -> 语气), honoring reduced-motion. */
function useTypewriterQuad(
  cycleId:string|null,
  perception:string,
  thinking:string,
  output:string,
  tone:string,
  animate:boolean,
  isStreaming:boolean,
  streamingField?:string|null,
){
  const reduced=prefersReducedMotion();
  const initialCycleRef=useRef<string|null|undefined>(undefined);
  const [shown,setShown]=useState(()=>({cycleId,p:perception.length,t:thinking.length,o:output.length,n:tone.length}));
  const shownRef=useRef(shown);
  shownRef.current=shown;
  const targetRef=useRef({perception,thinking,output,tone});
  targetRef.current={perception,thinking,output,tone};

  useEffect(()=>{
    if(!cycleId){
      const empty={cycleId:null,p:0,t:0,o:0,n:0};
      shownRef.current=empty;
      setShown(empty);
      return;
    }
    const isFirstMount=initialCycleRef.current===undefined;
    if(isFirstMount)initialCycleRef.current=cycleId;
    if(!animate||reduced||(isFirstMount&&!isStreaming)){
      const full={cycleId,p:perception.length,t:thinking.length,o:output.length,n:tone.length};
      shownRef.current=full;
      setShown(full);
      return;
    }
    if(shownRef.current.cycleId!==cycleId){
      const reset={cycleId,p:0,t:0,o:0,n:0};
      shownRef.current=reset;
      setShown(reset);
    }
  },[cycleId,animate,reduced,isStreaming]);

  useEffect(()=>{
    if(!cycleId||!animate||reduced)return;
    let raf=0;
    let last=performance.now();
    const needsMore=()=>{
      const cur=shownRef.current;
      const {perception:pT,thinking:tT,output:oT,tone:nT}=targetRef.current;
      return cur.cycleId===cycleId&&(cur.p<pT.length||cur.t<tT.length||cur.o<oT.length||cur.n<nT.length);
    };
    const step=(now:number)=>{
      if(!needsMore())return;
      if(now-last>=20){
        last=now;
        const cur=shownRef.current;
        const {perception:pT,thinking:tT,output:oT,tone:nT}=targetRef.current;
        let {p,t,o,n}=cur;
        const pRem=pT.length-p;
        const tRem=tT.length-t;
        const oRem=oT.length-o;
        const nRem=nT.length-n;
        if(pRem>0){
          p=Math.min(pT.length,p+(pRem>24?3:pRem>12?2:1));
        }else if(tRem>0){
          t=Math.min(tT.length,t+(tRem>24?3:tRem>12?2:1));
        }else if(oRem>0){
          o=Math.min(oT.length,o+(oRem>24?3:oRem>12?2:1));
        }else if(nRem>0){
          n=Math.min(nT.length,n+(nRem>24?3:nRem>12?2:1));
        }
        const next={cycleId,p,t,o,n};
        shownRef.current=next;
        setShown(next);
      }
      if(needsMore())raf=window.requestAnimationFrame(step);
    };
    if(needsMore())raf=window.requestAnimationFrame(step);
    return ()=>{if(raf)window.cancelAnimationFrame(raf);};
  },[cycleId,animate,reduced,perception.length,thinking.length,output.length,tone.length]);

  if(!animate||reduced||!cycleId||shown.cycleId!==cycleId){
    return {
      perceptionText:perception,
      thinkingText:thinking,
      outputText:output,
      toneText:tone,
      cursor:(isStreaming?(streamingField==='thinking'?'thinking':streamingField==='output'?'output':streamingField==='tone'?'tone':'perception'):null) as 'perception'|'thinking'|'output'|'tone'|null,
    };
  }
  const pText=perception.slice(0,Math.min(shown.p,perception.length));
  const tText=thinking.slice(0,Math.min(shown.t,thinking.length));
  const oText=output.slice(0,Math.min(shown.o,output.length));
  const nText=tone.slice(0,Math.min(shown.n,tone.length));
  let cursor:'perception'|'thinking'|'output'|'tone'|null=null;
  if(pText.length<perception.length)cursor='perception';
  else if(tText.length<thinking.length)cursor='thinking';
  else if(oText.length<output.length)cursor='output';
  else if(nText.length<tone.length)cursor='tone';
  else if(isStreaming){
    if(streamingField==='tone'||(output.length>0&&!tone.length))cursor='tone';
    else if(streamingField==='output'||(thinking.length>0&&!output.length))cursor='output';
    else if(streamingField==='thinking'||(perception.length>0&&!thinking.length))cursor='thinking';
    else cursor='perception';
  }
  return {perceptionText:pText,thinkingText:tText,outputText:oText,toneText:nText,cursor};
}

export function FaceEmotionPanel({
  robotId,
  events,
  onClose,
}:{
  robotId:string;
  events:RealtimeEvent[];
  onClose:()=>void;
}){
  const panelRef=useRef<HTMLDivElement>(null);
  useGSAP(()=>{
    const media=gsap.matchMedia();
    media.add('(prefers-reduced-motion: no-preference)',()=>{
      gsap.fromTo('.face-emotion-dialog',
        {scale:0.96,y:10,opacity:0},
        {scale:1,y:0,opacity:1,duration:0.2,ease:'power2.out',clearProps:'all'}
      );
    });
    return ()=>media.revert();
  },{scope:panelRef});

  const [snapshot,setSnapshot]=useState<FaceEmotionSnapshot|null>(null);
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const [testExpr,setTestExpr]=useState('');
  const [forceOutput,setForceOutput]=useState(false);
  const [selectedCycleId,setSelectedCycleId]=useState<string|null>(null);
  const [detailOpen,setDetailOpen]=useState(false);
  const [zoomPhoto,setZoomPhoto]=useState(false);
  const [imgFailed,setImgFailed]=useState(false);
  const [copied,setCopied]=useState(false);

  useEffect(()=>{
    const onKey=(e:KeyboardEvent)=>{
      if(e.key==='Escape'){
        if(zoomPhoto)setZoomPhoto(false);
        else onClose();
      }
    };
    window.addEventListener('keydown',onKey);
    return ()=>window.removeEventListener('keydown',onKey);
  },[onClose,zoomPhoto]);

  useEffect(()=>{
    let active=true;
    setSnapshot(null);
    setError('');
    setSelectedCycleId(null);
    setZoomPhoto(false);
    const load=()=>void api<FaceEmotionSnapshot>(robotPath(robotId)+'/face-emotion')
      .then(result=>{if(active&&result.robot_id===robotId){setSnapshot(result);setError('');}})
      .catch(reason=>{if(active)setError(reason instanceof Error?reason.message:String(reason));});
    load();
    const timer=window.setInterval(load,2500);
    return ()=>{active=false;window.clearInterval(timer);};
  },[robotId]);

  const merged=useMemo(
    ()=>mergeRealtimeEmotionEvents(snapshot,events,robotId),
    [snapshot,events,robotId],
  );

  const activeRecord:FaceEmotionRecord|null=useMemo(()=>{
    if(!merged)return null;
    if(selectedCycleId){
      const found=merged.history.find(item=>item.cycle_id===selectedCycleId);
      if(found)return found;
    }
    return merged.latest;
  },[merged,selectedCycleId]);

  const frameUrl=useMemo(()=>{
    if(activeRecord?.frame_url){
      const ver=activeRecord.frame_ts_ms;
      return ver?`${activeRecord.frame_url}?t=${ver}`:activeRecord.frame_url;
    }
    if(!activeRecord&&merged?.latest_frame_url){
      return `${merged.latest_frame_url}?t=${Date.now()}`;
    }
    return null;
  },[activeRecord?.frame_url,activeRecord?.frame_ts_ms,activeRecord?.cycle_id,merged?.latest_frame_url]);

  useEffect(()=>{
    setImgFailed(false);
  },[frameUrl]);

  const displayMessages=useMemo(()=>{
    if(!merged)return [];
    if(selectedCycleId&&activeRecord&&activeRecord.cycle_id!==merged.latest?.cycle_id){
      return buildDisplayMessages(activeRecord,merged.robot_id,merged.room_id);
    }
    return merged.display_messages?.length
      ?merged.display_messages
      :buildDisplayMessages(activeRecord,merged.robot_id,merged.room_id);
  },[merged,activeRecord,selectedCycleId]);

  const faceChips=useMemo(()=>faceSummaryChips(activeRecord),[activeRecord]);
  const decisionMatch=useMemo(()=>decisionMatchSummary(activeRecord),[activeRecord]);
  const isViewingLatest=!selectedCycleId||activeRecord?.cycle_id===merged?.latest?.cycle_id;
  const isStreaming=activeRecord?.stage==='streaming';
  const typed=useTypewriterQuad(
    activeRecord?.person_present?activeRecord.cycle_id:null,
    activeRecord?.perception_text??'',
    activeRecord?.thinking_text??'',
    activeRecord?.output_text??'',
    activeRecord?.reply_tone??'',
    isViewingLatest&&Boolean(activeRecord?.person_present),
    Boolean(isStreaming),
    activeRecord?.streaming_field??null,
  );
  const routing=merged?.camera_routing??null;

  async function runAnalyze(){
    if(busy||!robotId)return;
    setBusy(true);
    setError('');
    try{
      const body:{expression?:string;force_output:boolean}={force_output:forceOutput};
      if(testExpr)body.expression=testExpr;
      const res=await api<{record:FaceEmotionRecord|null;snapshot:FaceEmotionSnapshot}>(
        robotPath(robotId)+'/face-emotion/analyze',
        'POST',
        body,
      );
      if(res.snapshot?.robot_id===robotId){
        setSnapshot(res.snapshot);
        setSelectedCycleId(null);
      }
    }catch(reason){
      setError(reason instanceof Error?reason.message:String(reason));
    }finally{
      setBusy(false);
    }
  }

  async function copyWireJson(){
    try{
      await navigator.clipboard.writeText(JSON.stringify(displayMessages,null,2));
      setCopied(true);
      window.setTimeout(()=>setCopied(false),1800);
    }catch{
      setError('浏览器未允许复制剪贴板，请直接展开手动复制。');
    }
  }

  const modelsText=merged?.models?.decision_judge!=='d3'&&merged?.models?.vlm_fallback_model
    ?[
      `看图兜底 ${merged.models.vlm_fallback_model}（d3离线）`,
      merged.models.decision_model?`文本决策 ${merged.models.decision_model}`:null,
    ].filter(Boolean).join(' + ')
    :[
      merged?.models?.decision_model?`决策 ${merged.models.decision_model}`:null,
      merged?.models?.llm_model?`解读 ${merged.models.llm_model}`:null,
    ].filter(Boolean).join(' + ')||'本地规则兜底（未配置云端模型）';

  const cameraState=merged?.camera
    ?(merged.camera.status==='connected'?'摄像头在线':`摄像头 ${merged.camera.status}`)
    :'视觉描述模式';

  const routingSummary=routing
    ?(routing.mode==='one_to_one'
      ?'一对一 · 各自独立'
      :routing.is_active
        ?'自动切流 · 当前激活'
        :`自动切流 · 待命（当前：${routing.active_robot_id||'其他'}）`)
    :cameraState;

  const renderPhotoBox=(record:FaceEmotionRecord|null)=>(
    <div className="fe-photo-card" aria-label="本轮实拍画面">
      {frameUrl&&!imgFailed?(
        <button
          type="button"
          className="fe-photo-trigger"
          onClick={()=>setZoomPhoto(true)}
          title="点击放大查看这一帧实拍画面"
        >
          <img
            src={frameUrl}
            alt={record?.person_present?'本轮人脸情绪识别实拍画面':'本轮无人检测实拍画面'}
            className="fe-photo-img"
            onError={()=>setImgFailed(true)}
          />
          <span className="fe-photo-badge">
            {record?.person_present?'📷 送检实拍帧':'📷 无人实拍帧'}
            {typeof record?.frame_age_ms==='number'?` · ${record.frame_age_ms} ms前`:''}
          </span>
          <span className="fe-photo-zoom-hint">点击放大</span>
        </button>
      ):(
        <div className="fe-photo-empty">
          <span>{record?.source==='manual_test'?'🧪 模拟文字测试（无实拍帧）':'📷 暂无实拍画面帧'}</span>
          <small>{record?.source==='manual_test'?'切换到「读取当前真实画面」可抓取实拍照片':'等待 LiveKit 摄像头画面接入'}</small>
        </div>
      )}
    </div>
  );

  const renderDecisionBox=()=>(
    <div className={`fe-decision-box tone-${decisionMatch.status}`} aria-label="决策模型匹配结果">
      <div className="fe-decision-head">
        <span className="fe-decision-label">🎯 决策模型匹配</span>
        <span className="fe-decision-model">
          {decisionMatch.model}
          {decisionMatch.usedImage?' · 带图':''}
          {decisionMatch.latencyMs!=null?` · ${Math.round(decisionMatch.latencyMs)} ms`:''}
        </span>
      </div>
      <div className="fe-decision-main">
        <strong>{decisionMatch.text}</strong>
        {decisionMatch.confidenceText&&<span className="fe-decision-conf">置信度 {decisionMatch.confidenceText}</span>}
      </div>
      {decisionMatch.top.length>0&&(
        <div className="fe-prob-bars" aria-label="候选情绪概率分布">
          {decisionMatch.top.slice(0,3).map(item=>(
            <div key={item.id} className="fe-prob-row">
              <span className="fe-prob-name">{item.emoji} {item.label}</span>
              <span className="fe-prob-track"><i style={{width:`${Math.min(100,Math.max(2,Math.round(item.prob*100)))}%`}}/></span>
              <span className="fe-prob-val">{formatPct(item.prob)}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );

  const dec=activeRecord?.decision_detail;
  const face=activeRecord?.face_info;
  const llm=activeRecord?.llm_detail;

  return <div className="modal-backdrop" ref={panelRef} role="presentation"
    onMouseDown={e=>{if(e.target===e.currentTarget)onClose();}}>
    <section className="dialog face-emotion-dialog" role="dialog" aria-modal="true"
      aria-labelledby="face-emotion-title">
      <div className="face-emotion-header">
        <div>
          <h2 id="face-emotion-title">
            <span>👁 感知微表情 · 大脑情绪与输出</span>
            <span className="memory-robot-badge">{robotId}</span>
            {merged?.room_id&&<span className="fe-room-chip">{merged.room_id}</span>}
          </h2>
          <p>展示本轮送检实拍帧、人脸信息、决策模型匹配情绪与大脑思考输出（大白话），并同步推送数据大屏。</p>
        </div>
        <button type="button" className="dialog-close-btn" onClick={onClose} aria-label="关闭弹窗">×</button>
      </div>

      <div className="face-emotion-body">
        {error&&<p role="alert" className="danger-text fe-alert">{error}</p>}

        <div className="fe-status-strip">
          <div className="fe-status-item">
            <span>服务状态</span>
            <strong>
              {!merged?'读取中'
                :!merged.enabled?'已关闭'
                  :routing&&!routing.is_active?'自动切流待命'
                    :isStreaming?'实时感知与思考中…'
                      :merged.person_present?'画面检测到访客':'画面无人 · 静候中'}
            </strong>
          </div>
          <div className="fe-status-item">
            <span>视频流路由</span>
            <strong title={routing?`流键 ${routing.stream_key} · 共享组 ${routing.shared_robots.join(', ')}`:undefined}>
              {routingSummary}
            </strong>
          </div>
          <div className="fe-status-item">
            <span>大脑模型</span>
            <strong>{modelsText}</strong>
          </div>
          <div className="fe-status-item">
            <span>真机动作</span>
            <strong>{merged?.actions_enabled?'已放行':'仅规划（未开 ANNIE_ACTIONS_ENABLED）'}</strong>
          </div>
        </div>

        {routing&&routing.mode==='auto_active'&&!routing.is_active&&(
          <div className="fe-routing-banner" role="status">
            <span>📡 共享摄像头流已去重：当前绿点激活在 <strong>{routing.active_robot_id}</strong>，本机（{robotId}）后台待命不重复请求；演示切到本机绿点上线后自动接管，也可随时点右侧手动抓一帧测试。</span>
          </div>
        )}

        <div className="fe-trigger-bar" aria-label="即时感知与测试触发">
          <label className="fe-trigger-select">
            <span>触发方式</span>
            <select value={testExpr} onChange={e=>setTestExpr(e.target.value)} disabled={busy}>
              {TEST_EXPRESSIONS.map(item=><option key={item.value} value={item.value}>{item.label}</option>)}
            </select>
          </label>
          <label className="fe-trigger-check">
            <input type="checkbox" checked={forceOutput} onChange={e=>setForceOutput(e.target.checked)} disabled={busy}/>
            <span>忽略冷却直接输出</span>
          </label>
          <button type="button" className="primary-button fe-trigger-btn"
            disabled={busy||!merged?.enabled} onClick={()=>void runAnalyze()}>
            {busy?'大脑感知中…':testExpr?'执行模拟感知':'立即感知画面'}
          </button>
        </div>

        {activeRecord?(
          <>
            {!activeRecord.person_present?(
              <section className="fe-empty-person-card" aria-label="无人画面状态">
                {renderPhotoBox(activeRecord)}
                <div className="fe-empty-person-info">
                  <div className="fe-card-head">
                    <div className="fe-card-title">
                      <span className="fe-stage-tag stage-idle">画面检测 · 无人</span>
                      <strong>👀 画面无人</strong>
                    </div>
                    <span className="fe-source-tag">{sourceLabel(activeRecord.source)}</span>
                  </div>
                  <p className="fe-plain-text">{activeRecord.perception_text}</p>
                  <p className="fe-muted">无人画面不触发表情动作、不出声，也不编造情绪。</p>
                  {renderDecisionBox()}
                  <div className="fe-meta-row">
                    <span>时间：{formatClock(activeRecord.ts_ms)}</span>
                    {typeof activeRecord.latency_ms==='number'&&<span>耗时：{Math.round(activeRecord.latency_ms)} ms</span>}
                    <button
                      type="button"
                      className="fe-detail-toggle"
                      aria-expanded={detailOpen}
                      onClick={()=>setDetailOpen(v=>!v)}
                    >
                      {detailOpen?'收起详情 ▴':'查看识别与决策详情 ▾'}
                    </button>
                  </div>
                </div>
              </section>
            ):(
              <div className="fe-dual-grid">
                <article className="fe-card fe-card-perceive" aria-label="大脑识别文本">
                  <header className="fe-card-head">
                    <div className="fe-card-title">
                      <span className="fe-stage-tag stage-perceive">阶段一 · 感知识别与人脸</span>
                      <strong>{activeRecord.emoji} {activeRecord.emotion_label}</strong>
                    </div>
                    <span className={'fe-source-tag '+(activeRecord.source==='manual_test'?'is-test':'')}>
                      {sourceLabel(activeRecord.source)}
                    </span>
                  </header>

                  {renderPhotoBox(activeRecord)}

                  <p className="fe-plain-text fe-stream-text">
                    {typed.perceptionText||(isStreaming?'正在组织大白话感知…':'')}
                    {typed.cursor==='perception'&&<span className="fe-type-cursor" aria-hidden="true"/>}
                  </p>

                  {faceChips.length>0&&(
                    <div className="fe-face-chips" aria-label="人脸信息">
                      {faceChips.map((chip,idx)=>(
                        <span key={idx} className={`fe-face-chip tone-${chip.tone||'default'}`}>
                          <em>{chip.label}</em>{chip.value}
                        </span>
                      ))}
                    </div>
                  )}

                  {renderDecisionBox()}

                  <div className="fe-meta-row">
                    <span>强度：{activeRecord.intensity_label}</span>
                    {typeof activeRecord.confidence==='number'&&<span>置信度：{formatPct(activeRecord.confidence)}</span>}
                    <span>画面：{activeRecord.has_image?'含实时摄像头帧':'视觉文字观测'}</span>
                    <span>时间：{formatClock(activeRecord.ts_ms)}</span>
                  </div>
                </article>

                <article className="fe-card fe-card-output" aria-label="大脑思考与输出文本">
                  <header className="fe-card-head">
                    <div className="fe-card-title">
                      <span className="fe-stage-tag stage-output">阶段二 · 思考与输出</span>
                      <strong>{activeRecord.output_mode_label}</strong>
                    </div>
                    <div className="fe-channel-list">
                      {channelBadges(activeRecord.channels).map(badge=>(
                        <span key={badge.key} className={`fe-channel-badge tone-${badge.tone}`}>
                          {badge.icon} {badge.label}
                        </span>
                      ))}
                    </div>
                  </header>

                  <div className="fe-block">
                    <span className="fe-block-label">
                      大脑怎么想
                      {typed.cursor==='thinking'&&<span className="fe-streaming-pill">实时思考中</span>}
                    </span>
                    <p className="fe-thinking-text fe-stream-text">
                      {typed.thinkingText||(isStreaming?'等待感知完成后开始思考…':'')}
                      {typed.cursor==='thinking'&&<span className="fe-type-cursor" aria-hidden="true"/>}
                    </p>
                  </div>

                  <div className="fe-block">
                    <span className="fe-block-label">
                      大脑输出方案
                      {typed.cursor==='output'&&<span className="fe-streaming-pill">生成方案中</span>}
                    </span>
                    <p className="fe-plain-text fe-stream-text">
                      {typed.outputText||(isStreaming?'思考后输出具体回应方案…':'')}
                      {typed.cursor==='output'&&<span className="fe-type-cursor" aria-hidden="true"/>}
                    </p>
                  </div>

                  {(typed.toneText||isStreaming)&&(
                    <div className="fe-tone-box" aria-label="等会说话语气建议">
                      <div className="fe-tone-head">
                        <span className="fe-block-label">
                          🎙 等会说话语气
                          {typed.cursor==='tone'&&<span className="fe-streaming-pill">生成语气中</span>}
                        </span>
                        <span className={'fe-inject-badge '+(activeRecord.dialogue_injected?'is-live':'is-off')}>
                          {activeRecord.dialogue_injected
                            ?'✓ 已实时注入真实对话'
                            :merged?.dialogue_inject_enabled===false
                              ?'仅旁路展示（未开对话注入）'
                              :'待实时对话连接后生效'}
                        </span>
                      </div>
                      <p className="fe-tone-text fe-stream-text">
                        {typed.toneText||(isStreaming?'正在决定等会开口的语气与节奏…':'')}
                        {typed.cursor==='tone'&&<span className="fe-type-cursor" aria-hidden="true"/>}
                      </p>
                    </div>
                  )}

                  <div className="fe-exec-grid">
                    {activeRecord.action_script&&(
                      <div className="fe-exec-item">
                        <span>🎭 动作脚本</span>
                        <strong>{activeRecord.action_name||activeRecord.action_script}</strong>
                        <small>{actionStatusText(activeRecord.action_status)}</small>
                      </div>
                    )}
                    {activeRecord.sound_cue&&(
                      <div className="fe-exec-item">
                        <span>🔊 声音提示</span>
                        <strong>“{activeRecord.sound_cue}”</strong>
                        <small>{speechStatusText(activeRecord.speech_status)}</small>
                      </div>
                    )}
                    {(activeRecord.speech_text||activeRecord.speech_intent||
                      (activeRecord.speech_status&&activeRecord.speech_status!=='none'))&&(
                      <div className="fe-exec-item fe-exec-speech">
                        <span>💬 实际言语 / 语音</span>
                        <strong>{activeRecord.speech_text?`“${activeRecord.speech_text}”`:(activeRecord.speech_intent||'等待主脑生成…')}</strong>
                        <small>
                          {speechStatusText(activeRecord.speech_status)}
                          {activeRecord.speech_reason?`（${activeRecord.speech_reason}）`:''}
                        </small>
                      </div>
                    )}
                  </div>

                  <div className="fe-meta-row">
                    {activeRecord.model&&<span>模型：{activeRecord.model}</span>}
                    {typeof activeRecord.latency_ms==='number'&&<span>总耗时：{Math.round(activeRecord.latency_ms)} ms</span>}
                    {activeRecord.gate_reason&&<span>门控：{gateReasonText(activeRecord.gate_reason)}</span>}
                    <button
                      type="button"
                      className="fe-detail-toggle"
                      aria-expanded={detailOpen}
                      onClick={()=>setDetailOpen(v=>!v)}
                    >
                      {detailOpen?'收起详情 ▴':'查看识别与决策详情 ▾'}
                    </button>
                  </div>
                </article>
              </div>
            )}

            {detailOpen&&(
              <section className="fe-detail-drawer" aria-label="识别与决策完整详情">
                <div className="fe-detail-grid">
                  <div className="fe-detail-col">
                    <h4>👤 人脸与画面观测详情</h4>
                    <dl className="fe-detail-dl">
                      <dt>视觉来源</dt><dd>{sourceLabel(face?.visual_source||activeRecord.source)}</dd>
                      <dt>在场人数</dt><dd>{face?.people_count??activeRecord.people_count} 人</dd>
                      <dt>主目标</dt>
                      <dd>
                        {face?.subject
                          ?`${face.subject}（${face.subject_known?'已注册人脸':'未注册'}${typeof face.identity_confidence==='number'?` · 相似度 ${formatPct(face.identity_confidence)}`:''}）`
                          :'无人'}
                      </dd>
                      <dt>机器人注视</dt><dd>{face?.is_gaze_target?'正看着该访客':'未锁定注视'}</dd>
                      <dt>位置 / 手持</dt><dd>{[face?.position,face?.holding?`拿着 ${face.holding}`:null].filter(Boolean).join(' · ')||'—'}</dd>
                      <dt>视觉动作</dt><dd>{face?.action_detail||face?.action||'—'}</dd>
                      <dt>视觉原始表情</dt><dd>{face?.raw_expression||activeRecord.raw_expression||'视觉端未标注'}</dd>
                    </dl>
                    {face?.faces&&face.faces.length>0&&(
                      <div className="fe-face-list">
                        <span className="fe-block-label">画面人物列表（{face.faces.length}）</span>
                        {face.faces.map((person,i)=>(
                          <div key={i} className="fe-face-row">
                            <strong>{person.label}{person.gaze?' · 注视目标':''}</strong>
                            <span>
                              {person.known?'已认出':'陌生人'}
                              {typeof person.identity_confidence==='number'?` ${formatPct(person.identity_confidence)}`:''}
                              {person.position?` · ${person.position}`:''}
                              {person.raw_expression?` · 表情:${person.raw_expression}`:''}
                              {person.bbox?` · 框(${person.bbox.x1},${person.bbox.y1},${person.bbox.x2},${person.bbox.y2})`:''}
                            </span>
                          </div>
                        ))}
                      </div>
                    )}
                    {face?.scene_summary&&(
                      <div className="fe-scene-quote">
                        <span className="fe-block-label">画面观测原文</span>
                        <p>{face.scene_summary}</p>
                      </div>
                    )}
                  </div>

                  <div className="fe-detail-col">
                    <h4>🎯 决策模型 & 主模型流转详情</h4>
                    <dl className="fe-detail-dl">
                      <dt>决策模型</dt>
                      <dd>
                        {dec?.model||dec?.judge||'未启用'}
                        {dec?.used_image?'（带摄像头帧）':'（仅文字）'}
                        {typeof dec?.latency_ms==='number'?` · ${Math.round(dec.latency_ms)} ms`:''}
                      </dd>
                      {dec?.error&&<><dt>决策异常</dt><dd className="fe-warn-text">{dec.error}</dd></>}
                      <dt>是否有人 (has_person)</dt>
                      <dd>
                        {dec?.has_person?.choice
                          ?`${dec.has_person.choice==='yes'?'有人 (yes)':'无人 (no)'} · 置信 ${formatPct(dec.has_person.confidence)}`
                          :'—'}
                      </dd>
                      <dt>匹配情绪 (emotion)</dt>
                      <dd>
                        {dec?.emotion?.choice
                          ?`${dec.emotion.emoji||''} ${dec.emotion.label||dec.emotion.choice} (${dec.emotion.choice}) · 置信 ${formatPct(dec.emotion.confidence)}`
                          :'—'}
                      </dd>
                      <dt>强度判定 (intensity)</dt>
                      <dd>
                        {dec?.intensity?.choice
                          ?`${dec.intensity.label} (${dec.intensity.choice}) · 置信 ${formatPct(dec.intensity.confidence)}`
                          :'—'}
                      </dd>
                      <dt>建议输出 (output_mode)</dt>
                      <dd>
                        {dec?.output_mode?.choice
                          ?`${dec.output_mode.label} (${dec.output_mode.choice}) · 置信 ${formatPct(dec.output_mode.confidence)}`
                          :'—'}
                      </dd>
                      <dt>建议动作 (action)</dt>
                      <dd>
                        {dec?.action_script?.choice
                          ?`${dec.action_script.name||dec.action_script.choice} (${dec.action_script.choice}) · 置信 ${formatPct(dec.action_script.confidence)}`
                          :'—'}
                      </dd>
                      <dt>主模型解读</dt>
                      <dd>
                        {llm?.model
                          ?`${llm.model}${llm.streamed?'（流式）':''}${llm.used_fallback?`（降级：${llm.error||'fallback'}）`:''}${typeof llm.ttft_ms==='number'?` · 首字 ${Math.round(llm.ttft_ms)} ms`:''}${typeof llm.latency_ms==='number'?` · 总计 ${Math.round(llm.latency_ms)} ms`:''}`
                          :'本地规则兜底'}
                      </dd>
                      <dt>最终门控</dt>
                      <dd>
                        {activeRecord.output_mode_label}
                        {activeRecord.gate_reason?`（${gateReasonText(activeRecord.gate_reason)}）`:'（直通放行）'}
                      </dd>
                      <dt>真实对话注入</dt>
                      <dd>
                        {activeRecord.dialogue_injected
                          ?'已实时注入 Realtime 会话指令（下一轮真实对话生效）'
                          :merged?.dialogue_inject_enabled===false
                            ?'配置已关闭（仅旁路展示）'
                            :'未注入（无人或 Realtime 未在线）'}
                      </dd>
                    </dl>
                    {merged?.dialogue_hint_preview&&(
                      <div className="fe-scene-quote">
                        <span className="fe-block-label">当前注入真实对话的实时指令</span>
                        <p>{merged.dialogue_hint_preview}</p>
                      </div>
                    )}
                    {dec?.raw_answers&&(
                      <details className="fe-raw-answers">
                        <summary>查看决策模型原始返回 JSON</summary>
                        <pre className="fe-wire-json">{JSON.stringify(dec.raw_answers,null,2)}</pre>
                      </details>
                    )}
                  </div>
                </div>
              </section>
            )}
          </>
        ):(
          <div className="fe-empty-state">
            {frameUrl&&!imgFailed&&renderPhotoBox(null)}
            <p>还没有感知记录。</p>
            <small>当摄像头 / 视觉流更新时会自动检测；也可以点击「立即感知画面」立刻抓一帧查看。</small>
          </div>
        )}

        <section className="fe-history-section" aria-label="实时识别与输出流水">
          <div className="fe-section-head">
            <h3>实时识别与输出流水（最近 {merged?.history.length??0} 条 · 点击查看对应帧与详情）</h3>
            {selectedCycleId&&<button type="button" className="quiet-button" onClick={()=>setSelectedCycleId(null)}>回到最新</button>}
          </div>
          {!merged?.history.length?(
            <p className="fe-muted">暂无历史记录</p>
          ):(
            <div className="fe-history-list">
              {merged.history.map(item=>{
                const decRow=decisionMatchSummary(item);
                return (
                  <button
                    key={item.cycle_id}
                    type="button"
                    className={'fe-history-row '+(activeRecord?.cycle_id===item.cycle_id?'is-selected':'')}
                    onClick={()=>setSelectedCycleId(item.cycle_id)}
                  >
                    <div className="fe-history-top">
                      <span className="fe-history-emotion">{item.emoji} {item.emotion_label}</span>
                      <span className="fe-history-mode">{item.person_present?item.output_mode_label:'无人'}</span>
                      {item.frame_url&&<span className="fe-mini-tag">📷 实拍</span>}
                      {decRow.status==='matched'&&(
                        <span className="fe-mini-tag is-dec">
                          🎯 {decRow.text.split(' (')[0]}{decRow.confidenceText?` ${decRow.confidenceText}`:''}
                        </span>
                      )}
                      {decRow.status==='no_person'&&(
                        <span className="fe-mini-tag">
                          🎯 无人{decRow.confidenceText?` ${decRow.confidenceText}`:''}
                        </span>
                      )}
                      <span className={'fe-source-tag '+(item.source==='manual_test'?'is-test':'')}>
                        {sourceLabel(item.source)}
                      </span>
                      <time className="fe-history-time">{formatClock(item.ts_ms)}</time>
                    </div>
                    <div className="fe-history-lines">
                      <span><strong>识别：</strong>{item.perception_text}</span>
                      {item.person_present&&(
                        <span><strong>输出：</strong>{item.speech_text?`「${item.speech_text}」 · `:''}{item.output_text}</span>
                      )}
                      {item.person_present&&item.reply_tone&&(
                        <span><strong>语气：</strong>{item.reply_tone}</span>
                      )}
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </section>

        <details className="fe-wire-details">
          <summary>
            <span>📡 前端数据大屏实时消息格式（reb_display · display.event）</span>
            <small>{displayMessages.length} 条示例报文</small>
          </summary>
          <div className="fe-wire-body">
            <div className="fe-wire-head">
              <span>推送通道：<code>{merged?.display_channel||`ws://<room-host>:8090/robot/${merged?.room_id||'roomv2'}/reb_display`}</code></span>
              <button type="button" className="quiet-button" disabled={!displayMessages.length} onClick={()=>void copyWireJson()}>
                {copied?'已复制 ✓':'复制实时 JSON'}
              </button>
            </div>
            <p className="fe-wire-note">
              大屏前端订阅 <code>reb_display</code> 后按 <code>data.event</code> 分发：<code>emotion.delta</code>（主模型逐字流式增量，按 <code>field</code> 区分 <code>perception</code>/<code>thinking</code>/<code>output</code>，可直接渲染打字机效果）、<code>emotion.perceived</code>（阶段一识别大白话、人脸位姿与决策模型匹配详情）与 <code>emotion.output</code>（阶段二大脑思考与声音/动作/言语输出），同一轮用 <code>cycle_id</code> 对齐；访客真实姓名已匿名处理。
            </p>
            <pre className="fe-wire-json">
              {displayMessages.length?JSON.stringify(displayMessages,null,2):'// 触发一次感知后此处将展示实时推送的 display.event JSON 报文'}
            </pre>
          </div>
        </details>
      </div>

      <div className="face-emotion-footer">
        <button type="button" className="secondary-button" onClick={onClose}>关闭</button>
      </div>
    </section>

    {zoomPhoto&&frameUrl&&(
      <div className="fe-lightbox" role="dialog" aria-modal="true" aria-label="实拍画面大图"
        onMouseDown={e=>{if(e.target===e.currentTarget)setZoomPhoto(false);}}>
        <div className="fe-lightbox-inner">
          <button type="button" className="dialog-close-btn fe-lightbox-close"
            onClick={()=>setZoomPhoto(false)} aria-label="关闭大图">×</button>
          <img src={frameUrl} alt="实拍画面放大预览" className="fe-lightbox-img"/>
          <div className="fe-lightbox-caption">
            <span>{activeRecord?.emoji} {activeRecord?.emotion_label} · {formatClock(activeRecord?.ts_ms)}</span>
            {decisionMatch.status!=='none'&&<span>🎯 {decisionMatch.model}：{decisionMatch.text} {decisionMatch.confidenceText??''}</span>}
          </div>
        </div>
      </div>
    )}
  </div>;
}
