// 3D 皮肤表面「发力锚点」聚合与防重叠排布算法（纯逻辑，供独立舵机监控页与单测共用）。
import {
  GROUP_COLORS,
  SURFACE_ANCHORS,
  servoLimitRatio,
  type ActuatorGroup,
  type ActuatorManifest,
  type ActuatorState,
  type AnchorSite,
  type ServoSpec,
} from './actuator-protocol.ts';
import type {ProjectedAnchor} from './face-scene.ts';

export type AnchorFilter='all'|'neck'|'clamped'|'none';

export type SiteAggregate={
  site:Exclude<AnchorSite,'custom'>;
  label:string;
  group:ActuatorGroup;
  color:string;
  rail:'left'|'right'|'bottom';
  order:number;
  servos:Array<{
    spec:ServoSpec;
    angle:number|null;
    ratio:number;
    nearLimit:boolean;
    clamped:boolean;
  }>;
  primaryValueText:string;
  clamped:boolean;
  nearLimit:boolean;
  moving:boolean;
  linkageGroups:string[];
};

export type CalloutLayout={
  site:Exclude<AnchorSite,'custom'>;
  dotX:number;
  dotY:number;
  elbowX:number;
  elbowY:number;
  cardX:number;
  cardY:number;
  align:'left'|'right'|'center';
};

const NECK_SITE_COLORS:Partial<Record<AnchorSite,string>>={
  neck_yaw:'#38bdf8',
  neck_pitch:'#a78bfa',
  neck_roll:'#f472b6',
};
const siteColor=(site:AnchorSite,group:ActuatorGroup)=>NECK_SITE_COLORS[site]??GROUP_COLORS[group];

/** 将 manifest.servos 按皮肤表面锚点 site 聚合（同一发力部位如多驱下巴自动合并为 1 个清爽锚点）。 */
export function aggregateSiteAnchors(
  manifest:ActuatorManifest|null,
  state:ActuatorState|null,
  fallbackTargetDeg?:{yawDeg:number;pitchDeg:number;rollDeg:number},
):SiteAggregate[]{
  if(!manifest){
    if(!fallbackTargetDeg)return [];
    const neckRows:Array<[Exclude<AnchorSite,'custom'>,number]>=[
      ['neck_pitch',fallbackTargetDeg.pitchDeg],
      ['neck_yaw',fallbackTargetDeg.yawDeg],
      ['neck_roll',fallbackTargetDeg.rollDeg],
    ];
    return neckRows.map(([site,deg])=>{
      const meta=SURFACE_ANCHORS[site];
      return {
        site,label:meta.label,group:'neck',color:siteColor(site,'neck'),rail:meta.rail,order:meta.order,
        servos:[],
        primaryValueText:`${deg>=0?'+':''}${deg.toFixed(1)}°`,
        clamped:false,nearLimit:false,moving:Math.abs(deg)>1.2,linkageGroups:[],
      };
    });
  }

  const clampedSet=new Set(state?.clamped??[]);
  const buckets=new Map<Exclude<AnchorSite,'custom'>,SiteAggregate>();

  manifest.servos.forEach((spec,idx)=>{
    if(spec.site==='custom')return;
    const meta=SURFACE_ANCHORS[spec.site];
    if(!meta)return;
    const rawAngle=state&&Number.isFinite(state.servoAngles[idx])?state.servoAngles[idx]:null;
    const lim=rawAngle!==null?servoLimitRatio(spec,rawAngle):{ratio:0.5,neutralRatio:0.5,nearLimit:false,clamped:false};
    const isClamped=clampedSet.has(spec.key)||lim.clamped;
    const moving=rawAngle!==null&&Math.abs(rawAngle-spec.neutral)>1.0;

    let bucket=buckets.get(spec.site);
    if(!bucket){
      bucket={
        site:spec.site,label:meta.label,group:meta.group,color:siteColor(spec.site,meta.group),
        rail:meta.rail,order:meta.order,servos:[],primaryValueText:'—',
        clamped:false,nearLimit:false,moving:false,linkageGroups:[],
      };
      buckets.set(spec.site,bucket);
    }
    bucket.servos.push({spec,angle:rawAngle,ratio:lim.ratio,nearLimit:lim.nearLimit,clamped:isClamped});
    if(isClamped)bucket.clamped=true;
    if(lim.nearLimit)bucket.nearLimit=true;
    if(moving)bucket.moving=true;
    if(spec.linkage_group&&!bucket.linkageGroups.includes(spec.linkage_group)){
      bucket.linkageGroups.push(spec.linkage_group);
    }
  });

  const list=[...buckets.values()];
  for(const item of list){
    const valid=item.servos.filter(s=>s.angle!==null);
    if(!valid.length){
      item.primaryValueText='待机';
    }else if(valid.length===1){
      const s=valid[0];
      item.primaryValueText=s.spec.unit==='deg'?`${s.angle!.toFixed(1)}°`:`${Math.round(s.angle!*100)}%`;
    }else{
      // Multi-servo site (e.g. linked jaw or dual eyes): display average offset from neutral
      const avgDelta=valid.reduce((acc,s)=>acc+Math.abs(s.angle!-s.spec.neutral),0)/valid.length;
      item.primaryValueText=`${valid.length}路 · Δ${avgDelta.toFixed(1)}°`;
    }
  }
  list.sort((a,b)=>(a.group==='neck'?0:1)-(b.group==='neck'?0:1)||a.order-b.order);
  return list;
}

/** 过滤锚点：全部 / 仅看颈部 / 仅看触限 / 隐藏。 */
export function filterSiteAnchors(items:readonly SiteAggregate[],filter:AnchorFilter):SiteAggregate[]{
  if(filter==='none')return [];
  if(filter==='neck')return items.filter(item=>item.group==='neck');
  if(filter==='clamped')return items.filter(item=>item.clamped||item.nearLimit);
  return [...items];
}

/** 侧边轨道防重叠分配：保证同侧锚点卡片保持最小竖直间距，避免在 3D 脸部上方堆叠遮挡。 */
export function layoutSurfaceCallouts(
  items:readonly SiteAggregate[],
  projected:Partial<Record<AnchorSite,ProjectedAnchor>>,
  width:number,
  height:number,
):CalloutLayout[]{
  if(width<=0||height<=0||!items.length)return [];
  const leftItems:Array<{item:SiteAggregate;p:ProjectedAnchor}>=[];
  const rightItems:Array<{item:SiteAggregate;p:ProjectedAnchor}>=[];
  const bottomItems:Array<{item:SiteAggregate;p:ProjectedAnchor}>=[];

  for(const item of items){
    const p=projected[item.site];
    if(!p||!p.visible)continue;
    if(item.rail==='bottom')bottomItems.push({item,p});
    else if(item.rail==='left')leftItems.push({item,p});
    else rightItems.push({item,p});
  }

  const layouts:CalloutLayout[]=[];
  const topPad=56;
  const bottomReserve=bottomItems.length?76:24;
  const usableH=Math.max(120,height-topPad-bottomReserve);

  const placeRail=(railItems:Array<{item:SiteAggregate;p:ProjectedAnchor}>,side:'left'|'right')=>{
    if(!railItems.length)return;
    railItems.sort((a,b)=>a.item.order-b.item.order||a.p.y-b.p.y);
    const minGap=Math.min(28,usableH/Math.max(1,railItems.length));
    const ys=railItems.map(entry=>Math.max(topPad,Math.min(topPad+usableH,entry.p.y)));
    // Forward pass: push down overlaps
    for(let i=1;i<ys.length;i++){
      if(ys[i]<ys[i-1]+minGap)ys[i]=ys[i-1]+minGap;
    }
    // Backward pass: keep inside bottom bound
    const maxY=topPad+usableH;
    if(ys[ys.length-1]>maxY){
      ys[ys.length-1]=maxY;
      for(let i=ys.length-2;i>=0;i--){
        if(ys[i]>ys[i+1]-minGap)ys[i]=ys[i+1]-minGap;
      }
    }
    const cardEdgeX=side==='left'?12:width-12;
    const elbowEdgeX=side==='left'?Math.min(width*0.28,154):Math.max(width*0.72,width-154);
    railItems.forEach((entry,i)=>{
      const y=Math.max(topPad,Math.min(maxY,ys[i]));
      layouts.push({
        site:entry.item.site,
        dotX:entry.p.x,
        dotY:entry.p.y,
        elbowX:elbowEdgeX,
        elbowY:y,
        cardX:cardEdgeX,
        cardY:y,
        align:side,
      });
    });
  };

  placeRail(leftItems,'left');
  placeRail(rightItems,'right');

  // Neck triad pinned cleanly along bottom arc in canonical order: Pitch · Yaw · Roll
  if(bottomItems.length){
    const neckVisualOrder:Record<string,number>={neck_pitch:0,neck_yaw:1,neck_roll:2};
    bottomItems.sort((a,b)=>(neckVisualOrder[a.item.site]??a.item.order)-(neckVisualOrder[b.item.site]??b.item.order));
    const count=bottomItems.length;
    const span=Math.min(width-40,count*136);
    const startX=(width-span)*0.5+span/(count*2);
    const step=span/count;
    const rowY=height-28;
    bottomItems.forEach((entry,i)=>{
      const cx=startX+i*step;
      layouts.push({
        site:entry.item.site,
        dotX:entry.p.x,
        dotY:entry.p.y,
        elbowX:cx,
        elbowY:rowY-18,
        cardX:cx,
        cardY:rowY,
        align:'center',
      });
    });
  }

  return layouts;
}
