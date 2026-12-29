import React,{Suspense,lazy} from 'react';
import {createRoot} from 'react-dom/client';
import "@fontsource-variable/orbitron";
import {Workbench} from './workbench';
import {ServerGuard} from './server-guard';
import './styles.css';

const ServoMonitorPage=lazy(()=>import('./servo-monitor'));
const FaceStudioPage=lazy(()=>import('./face-studio'));
const view=new URLSearchParams(window.location.search).get('view');

createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <ServerGuard>
      {view==='servo-monitor'
        ?<Suspense fallback={<div role="status" style={{padding:24,color:'#94a3b8'}}>加载舵机与 3D 锚点监控…</div>}>
          <ServoMonitorPage/>
        </Suspense>
        :view==='face-studio'
          ?<Suspense fallback={<div role="status" style={{padding:24,color:'#94a3b8'}}>加载 3D 数字人演播台…</div>}>
            <FaceStudioPage/>
          </Suspense>
          :<Workbench/>}
    </ServerGuard>
  </React.StrictMode>
);
