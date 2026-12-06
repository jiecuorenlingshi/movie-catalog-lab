'use strict';

// Small, frame-rate-independent camera math shared by both browsing surfaces.
const CinemaMotion = (() => {
  const clamp=(value,min,max)=>Math.max(min,Math.min(max,value));
  const wrap=(value,length)=>((value%length)+length)%length;
  const distance=(index,position,length)=>wrap(index-position+length/2,length)-length/2;
  function coverPose(d,width) {
    const a=Math.abs(d),i=Math.min(3,Math.floor(a)),t=clamp(a-i,0,1);
    const mix=values=>values[i]+(values[i+1]-values[i])*t;
    return {x:Math.sign(d)*mix([0,1.03,1.93,2.68,3.4])*width,
      scale:mix([1,.75,.51,.34,.2]),opacity:a>=4?0:mix([1,.66,.35,.16,0])};
  }
  function wheelPixels(event,pageHeight) {
    const unit=event.deltaMode===1?16:event.deltaMode===2?pageHeight:1;
    let x=event.deltaX*unit,y=event.deltaY*unit;
    if(event.shiftKey&&!x){x=y;y=0;}
    return {x:clamp(x,-600,600),y:clamp(y,-600,600)};
  }
  function zoomAt(camera,factor,from,to=from) {
    const z=clamp(camera.z*factor,.3,1.8),ratio=z/camera.z;
    return {x:to.x-(from.x-camera.x)*ratio,y:to.y-(from.y-camera.y)*ratio,z};
  }
  function focusPose(camera,point,radius=260) {
    const x=camera.x+point.x*camera.z,y=camera.y+point.y*camera.z;
    const distance=Math.hypot(x,y),t=clamp(1-distance/radius,0,1);
    return {distance,scale:1+.08*t*t*(3-2*t)};
  }
  const spaceLayouts={
    uniform:[[0,0],[-340,0],[340,0],[0,-600],[0,600],[-340,-600],[340,-600],[-340,600],[340,600],[-680,0],[680,0],[-680,-600],[680,-600],[-680,600],[680,600],[-1020,0],[1020,0],[-1020,-600],[1020,-600],[-1020,600],[1020,600]],
    layered:[[0,0],[-345,0],[345,0],[-184,-510],[184,510],[-530,-485],[184,-510],[-184,510],[530,485],[-685,0],[685,0],[-1000,-465],[530,-485],[-530,485],[1000,465],[-1000,465],[1000,-465],[-345,-1070],[345,-1070],[-345,1070],[345,1070]]
  };
  function spaceLayout(value){return value==='layered'?'layered':'uniform';}
  function spaceSlot(index,layout='uniform'){
    const [x,y]=spaceLayouts[spaceLayout(layout)][index]||[340*(index%7-3),600*(Math.floor(index/7)+2)];
    return {x,y};
  }
  function spacePose(camera,point,layout='uniform'){
    const pose=focusPose(camera,point);
    if(spaceLayout(layout)==='layered'){
      // World-space distance keeps the perspective consistent while zooming.
      const depth=pose.distance/camera.z;
      pose.scale=.34+.74*Math.exp(-((depth/600)**1.5));
    }
    return pose;
  }
  function centeredOn(camera,point) {
    return {x:-point.x*camera.z,y:-point.y*camera.z,z:camera.z};
  }
  // Analytic exponential decay: the same travel at 60 Hz and 120 Hz.
  function coast(vx,vy,dt,tau=150) {
    const decay=Math.exp(-dt/tau);
    return {dx:vx*tau*(1-decay),dy:vy*tau*(1-decay),vx:vx*decay,vy:vy*decay};
  }
  function velocityTracker() {
    let samples=[],previousDelta=null;
    return {
      reset(x,y,t){samples=[{x,y,t}];previousDelta=null;},
      push(x,y,t){
        const last=samples.at(-1);if(!last){this.reset(x,y,t);return;}
        if(t<=last.t)return;
        const delta={x:x-last.x,y:y-last.y};
        // A reversal should immediately cancel momentum in the old direction.
        if(previousDelta&&delta.x*previousDelta.x+delta.y*previousDelta.y<0)samples=[last];
        samples.push({x,y,t});previousDelta=delta;
        while(samples.length>2&&samples[1].t<t-70)samples.shift();
      },
      get(now){
        const a=samples[0],b=samples.at(-1);
        if(!a||!b||b.t===a.t||now-b.t>80)return {x:0,y:0};
        return {x:(b.x-a.x)/(b.t-a.t),y:(b.y-a.y)/(b.t-a.t)};
      }
    };
  }
  return {clamp,wrap,distance,coverPose,wheelPixels,zoomAt,focusPose,spaceLayout,spaceSlot,spacePose,centeredOn,coast,velocityTracker};
})();
if(typeof module==='object'&&module.exports)module.exports=CinemaMotion;
