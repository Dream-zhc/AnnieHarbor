/** Pure view helpers for one-page demo preflight report & Realtime model chip. */
import type {PreflightReport,PreflightStatus,RealtimeModelFailover} from './api';

export const STATUS_LABEL:Record<PreflightStatus,string>={
  ok:'正常',
  warn:'提醒',
  fail:'异常',
  off:'关闭',
};

export const OVERALL_LABEL:Record<PreflightReport['overall'],string>={
  ready:'可直接上台',
  degraded:'可演示（有提醒）',
  blocked:'暂不建议上台',
};

export function shortModelLabel(model:string|undefined|null):string{
  if(!model)return '—';
  const match=model.match(/qwen-audio-([\d.]+)-realtime-(plus|flash)/i);
  if(match)return `${match[1]}-${match[2]}`;
  return model;
}

export function realtimeModelChip(realtime?:{
  ready?:boolean;
  state?:string;
  model?:string;
  primary_model?:string;
  model_degraded?:boolean;
  model_failover?:RealtimeModelFailover;
}|null):{label:string;tone:'ok'|'warn'|'off';title:string}|null{
  if(!realtime||realtime.state==='not_configured'||!realtime.model)return null;
  const short=shortModelLabel(realtime.model);
  if(realtime.model_degraded){
    const fo=realtime.model_failover;
    const probe=fo?.next_probe_in_s!=null?`；约 ${fo.next_probe_in_s}s 后空闲试回 ${fo.primary_model}`:'';
    return {
      label:`降级 · ${short}`,
      tone:'warn',
      title:`实时模型已从 ${realtime.primary_model??'主模型'} 自动降级为 ${realtime.model}（原因：${fo?.reason??'连接异常'}）${probe}`,
    };
  }
  return {
    label:realtime.ready?short:`未连 · ${short}`,
    tone:realtime.ready?'ok':'off',
    title:`当前实时模型：${realtime.model}（${realtime.ready?'已连接':'未就绪'}）`,
  };
}
