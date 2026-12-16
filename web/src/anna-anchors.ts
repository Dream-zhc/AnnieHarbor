import type {AnchorSite} from './actuator-protocol.ts';

// 两版安娜共用同一面部拓扑。只记录局部定位参考，运行时吸附到模型自身的蒙皮顶点。
// +X 为角色自己的左边。每帧只投影选中的点，跟随颈部骨骼与表情顶点的变形。
const landmarks:Partial<Record<AnchorSite,[number,number,number]>>={
  neck_yaw:[0,18.22,0.04],neck_pitch:[-0.28,18.29,0.03],neck_roll:[0.28,18.29,0.03],
  eye_l:[0.39,19.59,0.36],eye_r:[-0.39,19.59,0.36],
  eyelid_lu:[0.4,19.73,0.4],eyelid_ru:[-0.4,19.73,0.4],
  eyelid_ld:[0.4,19.46,0.4],eyelid_rd:[-0.4,19.46,0.4],
  brow_inner_l:[0.26,19.86,0.5],brow_inner_r:[-0.26,19.86,0.5],
  brow_outer_l:[0.57,19.85,0.4],brow_outer_r:[-0.57,19.85,0.4],
  cheek_l:[0.48,19.25,0.33],cheek_r:[-0.48,19.25,0.33],
  lip_ul:[0.1,19.08,0.47],lip_um:[0,19.09,0.48],lip_ur:[-0.1,19.08,0.47],
  mouth_corner_l:[0.18,19.03,0.44],mouth_corner_r:[-0.18,19.03,0.44],
  lip_ll:[0.095,18.98,0.46],lip_lm:[0,18.97,0.47],lip_lr:[-0.095,18.98,0.46],
  lip_pucker:[0,19.04,0.48],tongue:[0,19.02,0.39],
  jaw_open:[0,18.69,0.37],jaw_shift:[-0.24,18.82,0.29],
};

export function annaAnchorVertices(position:Float32Array){
  const vertices=new Map<AnchorSite,number>();
  for(const [site,[x,y,z]] of Object.entries(landmarks)){
    let best=Infinity,index=-1;
    for(let j=0;j<position.length;j+=3){
      const dy=position[j+1]-y;
      if(Math.abs(dy)>0.20)continue;
      const dx=position[j]-x,dz=position[j+2]-z;
      const distance=dx*dx+dy*dy+dz*dz;
      if(distance<best){best=distance;index=j/3;}
    }
    if(index>=0)vertices.set(site as AnchorSite,index);
  }
  return vertices;
}
