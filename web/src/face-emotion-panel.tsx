import {useEffect,useMemo,useRef,useState} from 'react';
import {gsap} from 'gsap';
import {useGSAP} from '@gsap/react';
import {api,robotPath,type RealtimeEvent} from './api';
import {
  actionStatusText,
  buildDisplayMessages,
  channelBadges,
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
  const [copied,setCopied]=useState(false);

  useEffect(()=>{
    const onKey=(e:KeyboardEvent)=>{if(e.key==='Escape')onClose();};
    window.addEventListener('keydown',onKey);
    return ()=>window.removeEventListener('keydown',onKey);
  },[onClose]);

  useEffect(()=>{
    let active=true;
    setSnapshot(null);
    setError('');
    setSelectedCycleId(null);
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

  const displayMessages=useMemo(()=>{
    if(!merged)return [];
    if(selectedCycleId&&activeRecord&&activeRecord.cycle_id!==merged.latest?.cycle_id){
      return buildDisplayMessages(activeRecord,merged.robot_id,merged.room_id);
    }
    return merged.display_messages?.length
      ?merged.display_messages
      :buildDisplayMessages(activeRecord,merged.robot_id,merged.room_id);
  },[merged,activeRecord,selectedCycleId]);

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

  const modelsText=[
    merged?.models?.decision_model?`决策 ${merged.models.decision_model}`:null,
    merged?.models?.llm_model?`解读 ${merged.models.llm_model}`:null,
  ].filter(Boolean).join(' + ')||'本地规则兜底（未配置云端模型）';

  const cameraState=merged?.camera
    ?(merged.camera.status==='connected'?'摄像头在线':`摄像头 ${merged.camera.status}`)
    :'视觉描述模式';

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
          <p>实时展示「识别到的人脸情绪（大白话）」与「大脑思考后选择的声音 / 动作 / 言语输出」，并同步推送数据大屏。</p>
        </div>
        <button type="button" className="dialog-close-btn" onClick={onClose} aria-label="关闭弹窗">×</button>
      </div>

      <div className="face-emotion-body">
        {error&&<p role="alert" className="danger-text fe-alert">{error}</p>}

        <div className="fe-status-strip">
          <div className="fe-status-item">
            <span>服务状态</span>
            <strong>{!merged?'读取中':!merged.enabled?'已关闭':merged.person_present?'检测到访客':'等待访客入镜'}</strong>
          </div>
          <div className="fe-status-item">
            <span>视觉输入</span>
            <strong>{cameraState}</strong>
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
          <div className="fe-dual-grid">
            <article className="fe-card fe-card-perceive" aria-label="大脑识别文本">
              <header className="fe-card-head">
                <div className="fe-card-title">
                  <span className="fe-stage-tag stage-perceive">阶段一 · 感知识别</span>
                  <strong>{activeRecord.emoji} {activeRecord.emotion_label}</strong>
                </div>
                <span className={'fe-source-tag '+(activeRecord.source==='manual_test'?'is-test':'')}>
                  {sourceLabel(activeRecord.source)}
                </span>
              </header>
              <p className="fe-plain-text">{activeRecord.perception_text}</p>
              <div className="fe-meta-row">
                <span>强度：{activeRecord.intensity_label}</span>
                {typeof activeRecord.confidence==='number'&&<span>置信度：{Math.round(activeRecord.confidence*100)}%</span>}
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
                <span className="fe-block-label">大脑怎么想</span>
                <p className="fe-thinking-text">{activeRecord.thinking_text}</p>
              </div>

              <div className="fe-block">
                <span className="fe-block-label">大脑输出方案</span>
                <p className="fe-plain-text">{activeRecord.output_text}</p>
              </div>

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
                {typeof activeRecord.latency_ms==='number'&&<span>耗时：{Math.round(activeRecord.latency_ms)} ms</span>}
                {activeRecord.gate_reason&&<span>门控：{activeRecord.gate_reason}</span>}
              </div>
            </article>
          </div>
        ):(
          <div className="fe-empty-state">
            <p>还没有感知到画面中的人脸情绪。</p>
            <small>当摄像头 / 视觉流出现访客时会自动识别并推送；你也可以在上方选择测试表情立即体验大脑感知与输出。</small>
          </div>
        )}

        <section className="fe-history-section" aria-label="实时识别与输出流水">
          <div className="fe-section-head">
            <h3>实时识别与输出流水（最近 {merged?.history.length??0} 条）</h3>
            {selectedCycleId&&<button type="button" className="quiet-button" onClick={()=>setSelectedCycleId(null)}>回到最新</button>}
          </div>
          {!merged?.history.length?(
            <p className="fe-muted">暂无历史记录</p>
          ):(
            <div className="fe-history-list">
              {merged.history.map(item=>(
                <button
                  key={item.cycle_id}
                  type="button"
                  className={'fe-history-row '+(activeRecord?.cycle_id===item.cycle_id?'is-selected':'')}
                  onClick={()=>setSelectedCycleId(item.cycle_id)}
                >
                  <div className="fe-history-top">
                    <span className="fe-history-emotion">{item.emoji} {item.emotion_label}</span>
                    <span className="fe-history-mode">{item.output_mode_label}</span>
                    <span className={'fe-source-tag '+(item.source==='manual_test'?'is-test':'')}>
                      {sourceLabel(item.source)}
                    </span>
                    <time className="fe-history-time">{formatClock(item.ts_ms)}</time>
                  </div>
                  <div className="fe-history-lines">
                    <span><strong>识别：</strong>{item.perception_text}</span>
                    <span><strong>输出：</strong>{item.speech_text?`「${item.speech_text}」 · `:''}{item.output_text}</span>
                  </div>
                </button>
              ))}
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
              大屏前端订阅 <code>reb_display</code> 后按 <code>data.event</code> 分发：<code>emotion.perceived</code>（阶段一识别大白话）与 <code>emotion.output</code>（阶段二大脑思考与声音/动作/言语输出），同一轮用 <code>cycle_id</code> 对齐；访客真实姓名已匿名处理。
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
  </div>;
}
