// 3D 演播台右栏：实时动作轨迹与五大动作库面板。
// 整合：模型专属骨骼/形态动作、12 组活人感表情库（轻/中/强）、20 条 Reachy 精选头动池 + 本地 JSON + GNM 10s、29 项通用指令、39 项机器人后端动作脚本。
import {useEffect,useLayoutEffect,useMemo,useRef,useState} from 'react';
import {gsap} from 'gsap';
import {api,robotPath} from './api';
import {GROUPS,LEVEL_LABELS,type GroupId,type Level} from './face-director';
import {ACTION_CLIPS,CONTROL_MODE_LABELS,FACE_COMMANDS,type ControlMode} from './face-rig';
import {CURATED_MOTIONS,MOTION_POOL_LABELS,type MotionPoolKey} from './face-motion-pool';
import {GNM_SAMPLE_CLIP} from './face-gnm-clip';
import type {ModelMorphAction} from './face-mmd-rig';
import {SpringSegmented} from './face-studio-controls';

type BackendAction={id:string;name:string;duration_ms:number;enabled:boolean;category:string};
type BackendRequest={robot_id:string;room_id:string;turn_id:string;call_id:string;kind:string;
  value:string;status:string;error:string|null;updated_ms:number};
type BackendActionState={status:string;enabled:boolean;allowlist:string[];actions:BackendAction[];requests:BackendRequest[]};

export type LiveActionEvent={
  id:string;
  label:string;
  from:string;
  at:number;
  kind:'manual'|'cloud'|'pool'|'repertoire'|'model'|'sim';
};

type LibraryFilter='all'|'model'|'repertoire'|'pool'|'general'|'scripts';

const BACKEND_STATUS_LABELS:Record<string,string>={
  awaiting_audio_anchor:'等待音频',awaiting_text_anchor:'等待目标词',reserved:'已预约',
  queued:'已排队',published_unknown:'已下发·待回执',device_started:'设备执行中',
  device_finished:'设备完成',device_dropped:'设备丢弃',send_unknown:'结果未确认',
  cancelled_before_send:'已取消',expired_no_pcm:'无音频过期',expired_no_text_anchor:'目标词超时',
  rejected_late:'迟到丢弃',
};

const GENERAL_GROUPS:{title:string;ids:readonly string[]}[]=[
  {title:'眉眼与眨眼',ids:['blink','double_blink','wink_left','wink_right','frown','brow_raise','cross_eyes']},
  {title:'情绪与神态',ids:['smile','laugh','surprise','smirk','skeptical','pout','sad','shy','proud','think','yawn','sniff','listen']},
  {title:'头颈与视线',ids:['nod','shake','tilt_left','tilt_right','look_left','look_center','look_right','look_up','look_down']},
];
const COMMAND_BY_ID=new Map(FACE_COMMANDS.map(c=>[c.id,c]));
const GROUP_LIST=Object.entries(GROUPS) as Array<[GroupId,(typeof GROUPS)[GroupId]]>;
const LEVELS:readonly Level[]=['light','mid','strong'];

const MODEL_GROUP_LABELS:Record<ModelMorphAction['group'],string>={
  body:'全身骨骼动作',eyes:'模型眉眼',mouth:'模型嘴颊',fx:'模型特效',
};

export type FaceStudioActionsProps={
  robotId:string;
  loaded:boolean;
  busy:boolean;
  mode:ControlMode;
  activeClips:string[];
  poolLabel:string|null;
  previewKind:string|null;
  previewLabel:string|null;
  modelActions:readonly ModelMorphAction[];
  activeModelIds:readonly string[];
  recentEvents:readonly LiveActionEvent[];
  importedMotion:{label:string;duration:number}|null;
  motionError:string;
  onTriggerCommand:(id:string,from?:string)=>void;
  onTriggerRepertoire:(group:GroupId,level:Level)=>void;
  onTriggerModelAction:(action:ModelMorphAction)=>void;
  onClearModelActions:()=>void;
  onPlayPool:(id:string|null)=>void;
  onToggleShowcase:()=>void;
  onToggleGnm:()=>void;
  onImportMotion:(file:File)=>void;
  onReplayImported:()=>void;
  onFillChat:(text:string)=>void;
};

export function FaceStudioActionsPanel({
  robotId,loaded,busy,mode,activeClips,poolLabel,previewKind,previewLabel,
  modelActions,activeModelIds,recentEvents,importedMotion,motionError,
  onTriggerCommand,onTriggerRepertoire,onTriggerModelAction,onClearModelActions,
  onPlayPool,onToggleShowcase,onToggleGnm,onImportMotion,onReplayImported,onFillChat,
}:FaceStudioActionsProps){
  const [filter,setFilter]=useState<LibraryFilter>('all');
  const [query,setQuery]=useState('');
  const [level,setLevel]=useState<Level>('mid');
  const [backend,setBackend]=useState<BackendActionState|null>(null);
  const [pulseId,setPulseId]=useState<string|null>(null);
  const pulseTimer=useRef<number|null>(null);
  const motionInputRef=useRef<HTMLInputElement>(null);
  const libBodyRef=useRef<HTMLDivElement>(null);

  useLayoutEffect(()=>{
    if(!libBodyRef.current)return;
    if(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches)return;
    const cards=libBodyRef.current.querySelectorAll('.fs-card');
    if(cards.length){
      gsap.fromTo(cards,{autoAlpha:0,y:8},{autoAlpha:1,y:0,duration:0.24,stagger:0.035,ease:'power2.out',clearProps:'transform,opacity'});
    }
  },[filter]);

  const flashPulse=(id:string)=>{
    setPulseId(id);
    if(pulseTimer.current)window.clearTimeout(pulseTimer.current);
    pulseTimer.current=window.setTimeout(()=>setPulseId(null),420);
  };
  useEffect(()=>()=>{if(pulseTimer.current)window.clearTimeout(pulseTimer.current);},[]);

  useEffect(()=>{
    if(!robotId)return;
    let alive=true;
    const load=()=>void api<BackendActionState>(robotPath(robotId)+'/actions')
      .then(data=>{if(alive)setBackend(data);})
      .catch(()=>{});
    load();
    const timer=window.setInterval(load,4000);
    return ()=>{alive=false;window.clearInterval(timer);};
  },[robotId]);

  const activeModelSet=useMemo(()=>new Set(activeModelIds),[activeModelIds]);
  const q=query.trim().toLowerCase();
  const match=(...parts:string[])=>!q||parts.some(p=>p.toLowerCase().includes(q));

  const filteredModelActions=useMemo(
    ()=>modelActions.filter(a=>match(a.label,a.id,MODEL_GROUP_LABELS[a.group])),
    [modelActions,q],
  );
  const filteredGroups=useMemo(
    ()=>GROUP_LIST.filter(([id,def])=>match(def.label,id,def.mood)),
    [q],
  );
  const filteredPool=useMemo(
    ()=>CURATED_MOTIONS.filter(item=>match(item.label,item.id,MOTION_POOL_LABELS[item.pool])),
    [q],
  );
  const filteredScripts=useMemo(
    ()=>(backend?.actions??[]).filter(item=>match(item.name,item.id,item.category)),
    [backend,q],
  );

  const show=(key:Exclude<LibraryFilter,'all'>)=>filter==='all'||filter===key;
  const playingShowcase=previewKind==='showcase';
  const playingGnm=previewKind==='performance';

  return <div className="fs-panel-scroll fs-actions-panel">
    {/* 实时动作轨迹 */}
    <article className="fs-card fs-live-motion-card">
      <div className="fs-card-head">
        <h3>实时动作轨迹</h3>
        <span className={'fs-mode-badge mode-'+mode}>{CONTROL_MODE_LABELS[mode]}</span>
      </div>
      <div className="fs-live-now">
        {previewLabel
          ?<span className="fs-live-chip accent">演示中：{previewLabel}</span>
          :poolLabel
            ?<span className="fs-live-chip sky">头动池：{poolLabel}</span>
            :activeClips.length>0
              ?activeClips.slice(0,3).map(c=><span key={c} className="fs-live-chip good">{c}</span>)
              :<span className="fs-live-chip">待机微动 · 等待指令或对话触发</span>}
      </div>
      {recentEvents.length>0&&<div className="fs-event-feed">
        {recentEvents.slice(0,4).map(ev=><div key={ev.id} className={'fs-event-row kind-'+ev.kind}>
          <span className="fs-event-dot"/>
          <strong className="fs-event-label">{ev.label}</strong>
          <span className="fs-event-from">{ev.from}</span>
          <time>{new Date(ev.at).toLocaleTimeString('zh-CN',{hour12:false})}</time>
        </div>)}
      </div>}
      {backend&&backend.requests.length>0&&<details className="fs-sub-details">
        <summary>真机动作回执（SQLite · {backend.requests.length}）</summary>
        <div className="fs-backend-reqs">
          {backend.requests.slice(0,8).map(req=><div key={req.robot_id+':'+req.call_id} className="fs-req-row">
            <strong>{req.value}</strong>
            <span>{BACKEND_STATUS_LABELS[req.status]??req.status}</span>
          </div>)}
        </div>
      </details>}
    </article>

    {/* 搜索与分类过滤 */}
    <div className="fs-lib-filter-bar">
      <input type="search" className="fs-search-input" value={query} onChange={e=>setQuery(e.target.value)}
        placeholder="搜索动作、表情、脚本名…" aria-label="搜索动作库"/>
      <div className="fs-filter-chips" role="tablist" aria-label="动作库分类">
        {([
          ['all','全部'],
          ['model',`模型 (${modelActions.length})`],
          ['repertoire','活人 (12)'],
          ['pool',`头动 (${CURATED_MOTIONS.length})`],
          ['general',`通用 (${FACE_COMMANDS.length})`],
          ['scripts',`脚本 (${backend?.actions.length??39})`],
        ] as const).map(([id,label])=><button key={id} type="button" role="tab"
          aria-selected={filter===id}
          className={'fs-chip-tab'+(filter===id?' active':'')}
          onClick={()=>setFilter(id)}>{label}</button>)}
      </div>
    </div>

    <div ref={libBodyRef} className="fs-lib-sections">
    {/* 1. 模型专属骨骼与形态动作 */}
    {show('model')&&filteredModelActions.length>0&&<article className="fs-card">
      <div className="fs-card-head">
        <h3>模型专属动作</h3>
        {activeModelSet.size>0&&<button type="button" className="fs-link-btn" onClick={onClearModelActions}>
          清空叠加 ({activeModelSet.size})
        </button>}
      </div>
      {(['body','eyes','mouth','fx'] as const).map(grp=>{
        const list=filteredModelActions.filter(a=>a.group===grp);
        if(!list.length)return null;
        return <div key={grp} className="fs-action-subgroup">
          <span className="fs-subgroup-title">{MODEL_GROUP_LABELS[grp]} · {list.length}</span>
          <div className="fs-action-grid">
            {list.map(action=>{
              const active=activeModelSet.has(action.id);
              return <button key={action.id} type="button" disabled={!loaded}
                aria-pressed={action.toggle?active:undefined}
                className={'fs-act-btn'+(active?' is-active':'')+(pulseId===action.id?' is-pulse':'')}
                onClick={()=>{flashPulse(action.id);onTriggerModelAction(action);}}>
                <span>{action.label}</span>
                {action.toggle&&<small className={'fs-loop-dot'+(active?' is-playing':'')}>{active?'● 播放':'循环'}</small>}
              </button>;
            })}
          </div>
        </div>;
      })}
    </article>}

    {/* 2. 活人感表情组（12 组 × 轻/中/强） */}
    {show('repertoire')&&filteredGroups.length>0&&<article className="fs-card">
      <div className="fs-card-head">
        <h3>活人感表情库（12 组）</h3>
        <SpringSegmented
          ariaLabel="表情幅度档位"
          compact
          value={level}
          onChange={setLevel}
          options={LEVELS.map(lv=>({id:lv,label:LEVEL_LABELS[lv]}))}
        />
      </div>
      <div className="fs-action-grid cols-3">
        {filteredGroups.map(([id,def])=><button key={id} type="button" disabled={!loaded}
          className={'fs-act-btn'+(pulseId==='rep:'+id?' is-pulse':'')}
          title={`试演「${def.label}」· ${LEVEL_LABELS[level]}档（每次随机微调变体与节奏）`}
          onClick={()=>{flashPulse('rep:'+id);onTriggerRepertoire(id,level);}}>
          <span>{def.label}</span>
          <small>{LEVEL_LABELS[level]}</small>
        </button>)}
      </div>
    </article>}

    {/* 3. Reachy 头动池 + GNM + 表情连播 */}
    {show('pool')&&<article className="fs-card">
      <div className="fs-card-head">
        <h3>头动与表演捕捉</h3>
        <span className="fs-sub-tag">Reachy · GNM · 本地导入</span>
      </div>
      <div className="fs-demo-strip">
        <button type="button" disabled={!loaded||(busy&&!playingShowcase)}
          className={'fs-tactile-btn'+(playingShowcase?' is-accent':'')}
          onClick={onToggleShowcase}>{playingShowcase?'停止表情连播':'表情连播'}</button>
        <button type="button" disabled={!loaded||(busy&&!playingGnm)}
          className={'fs-tactile-btn'+(playingGnm?' is-accent':'')}
          title={GNM_SAMPLE_CLIP.label}
          onClick={onToggleGnm}>{playingGnm?'停止 GNM':'GNM 10s 面捕'}</button>
        <button type="button" disabled={!loaded||busy} className="fs-tactile-btn"
          onClick={()=>onPlayPool(null)}>随机头动</button>
        <button type="button" disabled={!loaded||busy} className="fs-tactile-btn"
          onClick={()=>motionInputRef.current?.click()}>导入 JSON</button>
        <input type="file" accept=".json" hidden ref={motionInputRef} aria-label="导入 Reachy JSON 头动"
          onChange={e=>{const f=e.currentTarget.files?.[0];e.currentTarget.value='';if(f)onImportMotion(f);}}/>
      </div>
      {importedMotion&&<button type="button" className="fs-tactile-btn fs-full-btn" disabled={!loaded||busy}
        onClick={onReplayImported}>重播导入动作：{importedMotion.label}（{importedMotion.duration.toFixed(1)}s）</button>}
      {motionError&&<p role="alert" className="fs-alert-inline">{motionError}</p>}

      {(Object.keys(MOTION_POOL_LABELS) as MotionPoolKey[]).map(pool=>{
        const items=filteredPool.filter(item=>item.pool===pool);
        if(!items.length)return null;
        return <div key={pool} className="fs-action-subgroup">
          <span className="fs-subgroup-title">{MOTION_POOL_LABELS[pool]}</span>
          <div className="fs-action-grid">
            {items.map(item=><button key={item.id} type="button" disabled={!loaded||busy}
              className={'fs-act-btn'+(pulseId==='pool:'+item.id?' is-pulse':'')}
              onClick={()=>{flashPulse('pool:'+item.id);onPlayPool(item.id);}}>
              <span>{item.label}</span>
              <small>{item.duration.toFixed(1)}s</small>
            </button>)}
          </div>
        </div>;
      })}
    </article>}

    {/* 4. 通用面部与头颈指令（29 项） */}
    {show('general')&&<article className="fs-card">
      <div className="fs-card-head">
        <h3>通用面部与头颈指令</h3>
        <span className="fs-sub-tag">{FACE_COMMANDS.length} 项</span>
      </div>
      {GENERAL_GROUPS.map(group=>{
        const items=group.ids.map(id=>COMMAND_BY_ID.get(id)).filter((c):c is {id:string;label:string}=>!!c&&match(c.label,c.id));
        if(!items.length)return null;
        return <div key={group.title} className="fs-action-subgroup">
          <span className="fs-subgroup-title">{group.title}</span>
          <div className="fs-action-grid cols-3">
            {items.map(cmd=><button key={cmd.id} type="button" disabled={!loaded}
              className={'fs-act-btn'+(pulseId==='cmd:'+cmd.id?' is-pulse':'')}
              onClick={()=>{flashPulse('cmd:'+cmd.id);onTriggerCommand(cmd.id,'动作库');}}>
              <span>{cmd.label}</span>
            </button>)}
          </div>
        </div>;
      })}
    </article>}

    {/* 5. 机器人后端动作脚本目录（config/action_scripts.json） */}
    {show('scripts')&&<article className="fs-card">
      <div className="fs-card-head">
        <h3>机器人动作脚本目录</h3>
        <span className="fs-sub-tag">
          {backend?`${backend.enabled?'已启用发送':'仅预览'} · 放行 ${backend.allowlist.length}/${backend.actions.length}`:'读取中…'}
        </span>
      </div>
      <div className="fs-script-list">
        {filteredScripts.map(script=>{
          const allowed=backend?.allowlist.includes(script.id)??false;
          const mappedClip=ACTION_CLIPS[script.id];
          return <div key={script.id} className="fs-script-row">
            <div className="fs-script-info">
              <strong>{script.name}</strong>
              <small>{script.id} · {script.duration_ms}ms · {allowed?'本机放行':'未放行'}</small>
            </div>
            <div className="fs-script-ops">
              {mappedClip&&<button type="button" className="fs-mini-op" disabled={!loaded}
                onClick={()=>{flashPulse('scr:'+script.id);onTriggerCommand(mappedClip,'脚本试看 '+script.name);}}>
                3D 试看
              </button>}
              <button type="button" className="fs-mini-op accent"
                onClick={()=>onFillChat(`请你做一下「${script.name}」的动作`)}>
                发对话
              </button>
            </div>
          </div>;
        })}
        {!filteredScripts.length&&<p className="fs-empty-hint">无匹配动作脚本</p>}
      </div>
    </article>}
    </div>
  </div>;
}
