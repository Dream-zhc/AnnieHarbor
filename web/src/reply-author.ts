import type {RealtimeEvent} from './api';

/** 一句回复背后的事：谁写的、首字多久、开口前心里想了什么。 */
export type ReplyNote={model?:string;firstTextMs?:number;mood?:string;thought?:string};

/** 只有这些事件会改变上面的说明；诊断抽屉关着时也要留下。 */
export const NOTE_KINDS=new Set(['llm.request_started','reply.author','thought','turn.done']);

/** reply.author 是真正说出口的那一位，盖过 llm.request_started 里当时打算用的模型。 */
export function replyNotes(events:RealtimeEvent[]){
  const notes=new Map<string,ReplyNote>(),spoke=new Set<string>();
  for(const item of events){
    if(!item.turn_id||!NOTE_KINDS.has(item.kind))continue;
    const note=notes.get(item.turn_id)??{};
    if(item.kind==='reply.author'&&item.model){note.model=item.model;spoke.add(item.turn_id);}
    if(item.kind==='llm.request_started'&&item.model&&!spoke.has(item.turn_id))note.model=item.model;
    if(item.kind==='thought'&&item.mood&&!item.early){note.mood=item.mood;note.thought=item.text||undefined;}
    if(item.kind==='turn.done'&&typeof item.first_text_ms==='number')note.firstTextMs=item.first_text_ms;
    notes.set(item.turn_id,note);
  }
  return notes;
}

/** 给人看的名字。smart 是先想后说的那个模型。 */
export function authorLabel(model:string,smart?:string|null){
  if(model.includes('realtime'))return 'Realtime';
  const name=model==='qwen4-max'?'Qwen4-Max':model.startsWith('deepseek-')?'DeepSeek Flash':model;
  return smart&&model===smart?`${name}（想过再说）`:name;
}
