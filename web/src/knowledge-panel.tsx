import {useCallback,useEffect,useState} from 'react';
import {api,robotPath} from './api';
import {
  deliveryLabel,
  lookupSummaryBadge,
  type KnowledgeCard,
  type KnowledgeCardsSnapshot,
  type RobotLookupSnapshot,
} from './knowledge-state';
import './knowledge-panel.css';

export function KnowledgePanel({robotId}:{robotId:string}){
  const [open,setOpen]=useState(false);
  const [lookupSnap,setLookupSnap]=useState<RobotLookupSnapshot|null>(null);
  const [cardsSnap,setCardsSnap]=useState<KnowledgeCardsSnapshot|null>(null);
  const [query,setQuery]=useState('');
  const [adding,setAdding]=useState(false);
  const [title,setTitle]=useState('');
  const [category,setCategory]=useState('展品');
  const [keywords,setKeywords]=useState('');
  const [facts,setFacts]=useState('');
  const [followUp,setFollowUp]=useState('');
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState<string|null>(null);

  const loadLookups=useCallback(async()=>{
    if(!robotId)return;
    try{
      const data=await api<RobotLookupSnapshot>(`${robotPath(robotId)}/lookups`);
      setLookupSnap(data);
    }catch{
      setLookupSnap(null);
    }
  },[robotId]);

  const loadCards=useCallback(async(searchText?:string)=>{
    try{
      const q=(searchText??query).trim();
      const path=q?`/api/knowledge-cards?q=${encodeURIComponent(q)}`:'/api/knowledge-cards';
      const data=await api<KnowledgeCardsSnapshot>(path);
      setCardsSnap(data);
      setError(null);
    }catch(err){
      setError(err instanceof Error?err.message:String(err));
    }
  },[query]);

  useEffect(()=>{
    void loadLookups();
    const ms=open?3000:12000;
    const timer=window.setInterval(()=>void loadLookups(),ms);
    return ()=>window.clearInterval(timer);
  },[loadLookups,open]);

  useEffect(()=>{
    if(open)void loadCards();
  },[open,loadCards]);

  async function onCreate(event:React.FormEvent){
    event.preventDefault();
    if(!title.trim()||!facts.trim())return;
    setBusy(true);
    setError(null);
    try{
      await api<KnowledgeCard>('/api/knowledge-cards','POST',{
        title:title.trim(),
        category:category.trim()||'展品',
        keywords:keywords.trim(),
        facts:facts.trim(),
        follow_up:followUp.trim(),
        enabled:true,
      });
      setTitle('');setKeywords('');setFacts('');setFollowUp('');setAdding(false);
      await Promise.all([loadCards(),loadLookups()]);
    }catch(err){
      setError(err instanceof Error?err.message:String(err));
    }finally{
      setBusy(false);
    }
  }

  async function onToggle(card:KnowledgeCard){
    setBusy(true);
    try{
      await api<KnowledgeCard>(`/api/knowledge-cards/${encodeURIComponent(card.card_id)}`,'PATCH',{enabled:!card.enabled});
      await Promise.all([loadCards(),loadLookups()]);
    }catch(err){
      setError(err instanceof Error?err.message:String(err));
    }finally{
      setBusy(false);
    }
  }

  async function onDelete(cardId:string){
    setBusy(true);
    try{
      await api(`/api/knowledge-cards/${encodeURIComponent(cardId)}`,'DELETE');
      await Promise.all([loadCards(),loadLookups()]);
    }catch(err){
      setError(err instanceof Error?err.message:String(err));
    }finally{
      setBusy(false);
    }
  }

  const badge=lookupSummaryBadge(lookupSnap);
  const recent=lookupSnap?.recent??[];

  return (
    <details className="hud-section inspector-panel knowledge-panel" open={open}
      onToggle={e=>setOpen((e.currentTarget as HTMLDetailsElement).open)}>
      <summary className="speech-exp-summary">
        <span className="speech-summary-title">知识卡与查证</span>
        <span className={`speech-summary-badge kp-badge-${badge.tone}`}>{badge.text}</span>
      </summary>
      <div className="kp-body">
        {error&&<div className="kp-error" role="alert">{error}</div>}
        <div className="kp-section">
          <div className="kp-section-head">
            <span>最近查证（{lookupSnap?.web_search_enabled?`${lookupSnap.search_model||'qwen-flash'} · ${lookupSnap.fast_window_ms||1200}ms快窗`:'仅本地卡'}）</span>
            <button type="button" className="kp-mini-btn" onClick={()=>void loadLookups()}>刷新</button>
          </div>
          {recent.length===0?
            <div className="kp-empty">暂无查证记录；问展台资料或实时新闻时会自动触发。</div>:
            <ul className="kp-lookup-list">
              {recent.slice(0,5).map(item=>{
                const tag=deliveryLabel(item);
                return <li key={item.task_id} className="kp-lookup-item">
                  <div className="kp-lookup-top">
                    <span className="kp-lookup-q" title={item.query}>{item.query}</span>
                    <span className={`kp-tag kp-tag-${tag.tone}`}>{tag.label}{item.elapsed_ms!=null?` · ${item.elapsed_ms}ms`:''}</span>
                  </div>
                  {item.fact&&<p className="kp-lookup-fact">{item.fact}</p>}
                  {item.sources?.length>0&&<div className="kp-sources">来源：{item.sources.map(s=>s.title).join(' / ')}</div>}
                </li>;
              })}
            </ul>
          }
        </div>

        <div className="kp-section">
          <div className="kp-section-head">
            <span>展厅知识卡（{cardsSnap?.cards.length??lookupSnap?.cards_total??0}）</span>
            <button type="button" className="kp-mini-btn" onClick={()=>setAdding(v=>!v)}>
              {adding?'取消':'+ 新增'}
            </button>
          </div>
          <div className="kp-search-row">
            <input value={query} onChange={e=>setQuery(e.target.value)}
              onKeyDown={e=>{if(e.key==='Enter'){e.preventDefault();void loadCards(query);}}}
              placeholder="输入观众问法试搜本地知识卡…" aria-label="试搜展厅知识卡"/>
            <button type="button" className="kp-mini-btn" onClick={()=>void loadCards(query)}>试搜</button>
          </div>
          {cardsSnap?.search&&(
            <div className="kp-search-result">
              {cardsSnap.search.hits.length===0?
                <span>本地未命中（将转联网查证）</span>:
                cardsSnap.search.hits.map(hit=>
                  <div key={hit.card.card_id} className="kp-hit">
                    <strong>{hit.card.title}</strong>
                    <span className="kp-hit-meta">{hit.strong?'高置信直答':'弱匹配'} · 分 {hit.score}</span>
                  </div>
                )}
            </div>
          )}
          {adding&&(
            <form className="kp-form" onSubmit={onCreate}>
              <div className="kp-form-row">
                <input required maxLength={60} value={title} onChange={e=>setTitle(e.target.value)} placeholder="标题（如：新展品介绍）"/>
                <input maxLength={24} value={category} onChange={e=>setCategory(e.target.value)} placeholder="分类"/>
              </div>
              <input value={keywords} onChange={e=>setKeywords(e.target.value)} placeholder="触发关键词（逗号分隔）"/>
              <textarea required maxLength={400} rows={2} value={facts} onChange={e=>setFacts(e.target.value)} placeholder="准确简短事实（口语化，<=400字）"/>
              <input maxLength={80} value={followUp} onChange={e=>setFollowUp(e.target.value)} placeholder="可选：答完后顺嘴主动询问的方向"/>
              <button type="submit" className="kp-submit-btn" disabled={busy}>保存知识卡</button>
            </form>
          )}
          <ul className="kp-card-list">
            {(cardsSnap?.cards??[]).map(card=>
              <li key={card.card_id} className={`kp-card ${card.enabled?'':'kp-card-off'}`}>
                <div className="kp-card-head">
                  <span className="kp-card-title"><em>[{card.category}]</em> {card.title}</span>
                  <span className="kp-card-ops">
                    <button type="button" className="kp-mini-btn" disabled={busy} onClick={()=>void onToggle(card)}>{card.enabled?'停用':'启用'}</button>
                    <button type="button" className="kp-mini-btn kp-del" disabled={busy} onClick={()=>void onDelete(card.card_id)}>删</button>
                  </span>
                </div>
                <p className="kp-card-facts">{card.facts}</p>
                {card.follow_up&&<div className="kp-card-follow">主动追问：{card.follow_up}</div>}
              </li>
            )}
          </ul>
        </div>
      </div>
    </details>
  );
}
