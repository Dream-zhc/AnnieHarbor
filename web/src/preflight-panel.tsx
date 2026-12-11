import {useCallback,useEffect,useState} from 'react';
import {api,type PreflightReport} from './api';
import {OVERALL_LABEL,STATUS_LABEL} from './preflight-state';
import './preflight-panel.css';

export function PreflightTrigger(){
  const [open,setOpen]=useState(false);
  const [loading,setLoading]=useState(false);
  const [error,setError]=useState('');
  const [report,setReport]=useState<PreflightReport|null>(null);

  const runCheck=useCallback(async()=>{
    setLoading(true);
    setError('');
    const controller=new AbortController();
    const timer=setTimeout(()=>controller.abort(),6000);
    try{
      const data=await api<PreflightReport>('/api/preflight','GET',undefined,controller.signal);
      setReport(data);
    }catch(err){
      setError(err instanceof Error?err.message:'体检请求失败');
    }finally{
      clearTimeout(timer);
      setLoading(false);
    }
  },[]);

  useEffect(()=>{
    if(open&&!report&&!loading)void runCheck();
  },[open,report,loading,runCheck]);

  useEffect(()=>{
    if(!open)return;
    const onKey=(e:KeyboardEvent)=>{if(e.key==='Escape')setOpen(false);};
    window.addEventListener('keydown',onKey);
    return()=>window.removeEventListener('keydown',onKey);
  },[open]);

  const badgeTone=report?report.overall:'idle';

  return <>
    <button
      type="button"
      className={`quiet-button preflight-btn tone-${badgeTone}`}
      onClick={()=>{setOpen(true);void runCheck();}}
      title="查看模型额度、d3、麦克风、扬声器、嘴型与视觉是否就绪"
    >
      <span className={`preflight-dot tone-${badgeTone}`} aria-hidden="true"/>
      演示体检
    </button>
    {open&&<div className="preflight-backdrop" role="presentation" onClick={()=>setOpen(false)}>
      <div
        className="preflight-modal"
        role="dialog"
        aria-modal="true"
        aria-label="展厅演示一页体检"
        onClick={e=>e.stopPropagation()}
      >
        <header className="preflight-head">
          <div>
            <h2>演示一页体检</h2>
            <p className="preflight-sub">检查模型、d3、Room 麦帧率、扬声器、嘴型与视觉实时状态</p>
          </div>
          <div className="preflight-actions">
            <button type="button" className="quiet-button" disabled={loading} onClick={()=>void runCheck()}>
              {loading?'体检中…':'重新体检'}
            </button>
            <button type="button" className="quiet-button" onClick={()=>setOpen(false)}>关闭</button>
          </div>
        </header>

        {error&&<div className="preflight-banner tone-blocked" role="alert">体检失败：{error}</div>}

        {report&&<>
          <div className={`preflight-banner tone-${report.overall}`} role="status">
            <span className={`preflight-pill tone-${report.overall}`}>{OVERALL_LABEL[report.overall]}</span>
            <strong className="preflight-summary">{report.summary}</strong>
            <span className="preflight-counts">
              正常 {report.counts.ok} · 提醒 {report.counts.warn} · 异常 {report.counts.fail} · 关闭 {report.counts.off}
            </span>
          </div>

          <section className="preflight-section" aria-label="全局服务">
            <h3>全局服务</h3>
            <ul className="preflight-list">
              {report.global_checks.map(item=><li key={item.key} className={`preflight-row status-${item.status}`}>
                <span className={`preflight-tag status-${item.status}`}>{STATUS_LABEL[item.status]}</span>
                <strong className="preflight-label">{item.label}</strong>
                <span className="preflight-text">{item.summary}</span>
              </li>)}
            </ul>
          </section>

          <section className="preflight-section" aria-label="机器人实例">
            <h3>机器人实例（{report.robots.length} 台）</h3>
            <div className="preflight-robots">
              {report.robots.map(robot=><article key={robot.robot_id} className="preflight-robot-card">
                <header className="preflight-robot-head">
                  <div>
                    <strong>{robot.robot_id}</strong>
                    <span className="preflight-room">{robot.room_id}</span>
                  </div>
                  <span className={`preflight-pill tone-${robot.overall}`}>{OVERALL_LABEL[robot.overall]}</span>
                </header>
                <ul className="preflight-list">
                  {robot.checks.map(item=><li key={item.key} className={`preflight-row status-${item.status}`}>
                    <span className={`preflight-tag status-${item.status}`}>{STATUS_LABEL[item.status]}</span>
                    <strong className="preflight-label">{item.label}</strong>
                    <span className="preflight-text">{item.summary}</span>
                  </li>)}
                </ul>
              </article>)}
            </div>
          </section>

          <details className="preflight-json">
            <summary>原始体检 JSON（{new Date(report.checked_at_ms).toLocaleTimeString('zh-CN',{hour12:false})}）</summary>
            <pre>{JSON.stringify(report,null,2)}</pre>
          </details>
        </>}
      </div>
    </div>}
  </>;
}
