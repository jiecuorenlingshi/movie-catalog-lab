'use strict';

// The visual interaction is independently implemented after observing Folia.
Object.assign(paths, {
  heart:'<path d="M20.8 4.6a5.5 5.5 0 0 0-7.8 0L12 5.7l-1.1-1.1a5.5 5.5 0 0 0-7.8 7.8L12 21l8.8-8.6a5.5 5.5 0 0 0 0-7.8Z"/>',
  play:'<path d="m9 5 11 7-11 7z" fill="currentColor" stroke="none"/>',
  compass:'<circle cx="12" cy="12" r="9"/><path d="m16 8-2 6-6 2 2-6z"/>',
  minus:'<path d="M5 12h14"/>',
  center:'<circle cx="12" cy="12" r="7"/><path d="M12 2v5m0 10v5M2 12h5m10 0h5"/>'
});
const cinemaUI = {likes:new Set(), pendingLikes:new Set(), movies:new Map(), favorites:[],
  flowIndex:0, flowIds:'', flowItems:[], flow:null, camera:null, exploreTicket:0, trail:[], space:null, loading:false,
  entering:false, transitions:new Set(), transitionCleanup:null,spaceLayout:readSpaceLayout()};
const reducedMotion=matchMedia('(prefers-reduced-motion: reduce)');
function readSpaceLayout(){
  try{return CinemaMotion.spaceLayout(localStorage.getItem('cinema.spaceLayout'));}
  catch{return 'uniform';}
}
function spaceLayoutControls(){
  return `<div class="space-layout" role="group" aria-label="漫游排列方式"><button data-space-layout="uniform" aria-pressed="${cinemaUI.spaceLayout==='uniform'}" title="卡片大小一致，中心轻微放大">等大排列</button><button data-space-layout="layered" aria-pressed="${cinemaUI.spaceLayout==='layered'}" title="中心较大，远处卡片逐级缩小">层次排列</button></div>`;
}
function setSpaceLayout(value){
  const layout=CinemaMotion.spaceLayout(value);if(layout===cinemaUI.spaceLayout)return;
  cinemaUI.spaceLayout=layout;
  try{localStorage.setItem('cinema.spaceLayout',layout);}catch{}
  $$('[data-space-layout]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.spaceLayout===layout)));
  cinemaUI.camera?.setLayout(layout);
}
function suspendCinemaMotion(nextView) {
  if(nextView!=='discover')cinemaUI.flow?.pause();
  if(nextView!=='similar'){cinemaUI.camera?.pause();cancelSpaceTransition();}
}
function rememberMovie(m) { cinemaUI.movies.set(m.id,m); return m; }
function likeButton(m) {
  rememberMovie(m);
  const liked=cinemaUI.likes.has(m.id);
  return `<button class="round-action like-action ${liked?'is-liked':''}" data-like="${m.id}" aria-pressed="${liked}" aria-label="${liked?'取消喜欢':'喜欢'}《${esc(m.title)}》" title="${liked?'取消喜欢':'喜欢'}">${icon('heart')}</button>`;
}
function watchButton(m) {
  rememberMovie(m);
  const entry=m.watch?.direct?.[0];
  return entry ? `<a class="round-action watch-action" href="${esc(entry.url)}" target="_blank" rel="noopener noreferrer" aria-label="在${esc(entry.platform)}观看《${esc(m.title)}》（新窗口）" title="前往${esc(entry.platform)} · 观看权限以平台为准">${icon('play')}</a>` : `<button class="round-action" data-watch="${m.id}" aria-label="查找《${esc(m.title)}》的观看入口" title="查找片源">${icon('search')}</button>`;
}
function syncLikes() {
  $('#favoriteCount').textContent=cinemaUI.likes.size || '';
  $$('[data-like]').forEach(b=>{
    const id=Number(b.dataset.like), liked=cinemaUI.likes.has(id), m=cinemaUI.movies.get(id);
    b.classList.toggle('is-liked',liked); b.setAttribute('aria-pressed',String(liked));
    b.setAttribute('aria-label',`${liked?'取消喜欢':'喜欢'}《${m?.title || '这部电影'}》`);
    b.title=liked?'取消喜欢':'喜欢'; b.disabled=cinemaUI.pendingLikes.has(id);
  });
}
async function toggleLike(id) {
  if(cinemaUI.pendingLikes.has(id))return;
  const liked=!cinemaUI.likes.has(id);
  cinemaUI.pendingLikes.add(id);syncLikes();
  try {
    const result=await api('favorite',{movie:id,liked});
    cinemaUI.likes=new Set(result.ids);cinemaUI.favorites=result.items;
    toast(liked?'已加入我喜欢的电影。':'已取消喜欢。');
    if(state.view==='favorites')renderFavorites();
  } catch(error) {toast(error.message);}
  finally {cinemaUI.pendingLikes.delete(id);syncLikes();}
}
async function loadFavorites() {
  const data=await api('favorites');
  cinemaUI.likes=new Set(data.ids);cinemaUI.favorites=data.items;syncLikes();renderFavorites();
}
function renderFavorites() {
  const query=$('#favoritesFilter').value.trim().toLowerCase(), order=$('#favoritesOrder').value;
  let items=cinemaUI.favorites.filter(m=>`${m.title} ${m.original_title}`.toLowerCase().includes(query));
  if(order==='title')items.sort((a,b)=>a.title.localeCompare(b.title,'zh-CN'));
  if(order==='year')items.sort((a,b)=>Number(b.year)-Number(a.year));
  $('#favoritesSummary').textContent=`${cinemaUI.favorites.length} 部珍藏 · 选择一部，让相似的故事从它周围展开。`;
  $('#favoritesGrid').innerHTML=items.map(m=>{
    rememberMovie(m);
    return `<article class="saved-card" data-favorite-id="${m.id}"><button class="saved-cover" data-explore="${m.id}" aria-label="从《${esc(m.title)}》开始漫游">${poster(m)}<span class="saved-explore">${icon('compass')}从这部出发</span></button><div class="saved-body"><h2>${esc(m.title)}</h2><p>${m.year} · ${esc(m.genres.slice(0,2).join(' / '))}</p><div class="saved-bottom"><button class="text-link" data-movie="${m.id}">电影详情</button><div class="card-tools">${watchButton(m)}${likeButton(m)}</div></div></div></article>`;
  }).join('') || empty(cinemaUI.favorites.length?'没有找到这部电影':'把心动的电影，留在这里。',cinemaUI.favorites.length?'试试其他片名。':'在海报上点一下心形按钮，就能从这里继续探索。');
}
function decorateMovieActions(m) {
  const form=$('.rating-form',$('#movieContent'));
  form.insertAdjacentHTML('beforebegin',`<div class="detail-watch"><div class="card-tools">${watchButton(m)}${likeButton(m)}</div><button class="text-link" data-watch="${m.id}">${m.watch?.direct?.length?'观看平台与其他入口':'查找观看入口'} ↗</button></div>`);
}
function showWatch(id) {
  const m=cinemaUI.movies.get(id);if(!m)return;
  const direct=m.watch?.direct||[],search=m.watch?.search||[];
  $('#watchContent').innerHTML=`<p class="eyebrow">WHERE THE STORY PLAYS</p><h2>${esc(m.title)}</h2><p class="original-title">${esc(m.original_title)}</p><div class="watch-links">${direct.map(e=>`<a href="${esc(e.url)}" target="_blank" rel="noopener noreferrer">${icon('play')}<span>前往${esc(e.platform)}<small>影片观看页 · 核对于 ${esc(e.checked_at)}</small></span>↗</a>`).join('')}</div><p class="fine-print">${esc(m.watch?.note||'暂未收录观看页')}</p><p class="watch-search-label">按片名和年份查找</p><div class="watch-links search-links">${search.map(e=>`<a href="${esc(e.url)}" target="_blank" rel="noopener noreferrer">${icon('search')}<span>${esc(e.platform)}搜索<small>搜索结果，不代表已有正片</small></span>↗</a>`).join('')}</div>`;
  modal('watchDialog');
}

function renderCoverflow(items) {
  cinemaUI.flow?.destroy();cinemaUI.flow=null;
  const ids=items.map(m=>m.id).join(',');
  if(ids!==cinemaUI.flowIds||!Number.isFinite(cinemaUI.flowIndex)){cinemaUI.flowIndex=0;cinemaUI.flowIds=ids;}
  cinemaUI.flowItems=items;items.forEach(rememberMovie);
  if(!items.length){$('#discoveryContent').innerHTML=empty('这一场，暂时没有候选。','换一个电影类型试试。');return;}
  $('#discoveryContent').innerHTML=`<div class="coverflow" id="coverflow" role="region" aria-roledescription="轮播" aria-label="推荐电影海报" tabindex="0"><div id="flowCards" class="flow-cards"></div><div class="flow-navigation"><button class="round-action" id="flowPrev" aria-label="上一部电影">${icon('arrowLeft')}</button><span id="flowPosition" aria-live="polite"></span><button class="round-action" id="flowNext" aria-label="下一部电影">${icon('arrowRight')}</button></div></div><div id="flowCaption" class="flow-caption" aria-live="polite"></div>`;
  $('#flowCards').innerHTML=items.map((m,i)=>`<article class="flow-card" data-flow-card="${i}"><button class="flow-cover" data-flow-select="${i}" aria-label="选中《${esc(m.title)}》">${poster(m,i<4)}<span class="flow-enter">${icon('compass')}进入电影漫游</span></button><div class="flow-body"><h2>${esc(m.title)}</h2><p>${m.year} · ${esc(m.genres.slice(0,2).join(' / '))}</p><div class="flow-bottom"><span><small>个人预测</small> ${number(m.prediction,1)} <em>/ 5</em></span><div class="card-tools">${watchButton(m)}${likeButton(m)}</div></div></div></article>`).join('');
  cinemaUI.flow=createCoverflow($('#coverflow'),items);
}
function publishCoverflow() {
  const items=cinemaUI.flowItems,current=cinemaUI.flowIndex,m=items[current];if(!m)return;
  $('#flowPosition').textContent=`${String(current+1).padStart(2,'0')} / ${String(items.length).padStart(2,'0')}`;
  $('#flowCaption').innerHTML=`<p class="eyebrow">A FILM THAT FINDS YOU</p><h2>${esc(m.title)}</h2><p>${esc(m.english_title)} <span>·</span> ${m.year}</p><div><button class="primary" data-explore="${m.id}">${icon('compass')}从这部出发</button><button class="text-link" data-movie="${m.id}">为什么合拍 ${icon('arrowRight')}</button></div><small>左右切换电影 · 点击中央海报，进入自由漫游</small>`;
  if(state.view==='discover')ambient(m);
}

function createCoverflow(flow,items) {
  const {wrap,distance,coverPose,clamp}=CinemaMotion,abort=new AbortController(),signal=abort.signal;
  const cards=$$('[data-flow-card]',flow).map((el,i)=>({el,i,cover:$('.flow-cover',el),tools:$('.card-tools',el),visible:null,current:null}));
  const tracker=CinemaMotion.velocityTracker();
  let position=cinemaUI.flowIndex,width=280,raf=0,animation=null,drag=null,wheelTimer=0,suppressUntil=0;
  const active=()=>flow.isConnected&&state.view==='discover'&&!document.hidden;
  function measure(){
    // Hidden cards/sections report zero. Never use that as the drag divisor.
    if(!flow.clientWidth)return;
    const visible=cards.find(card=>!card.el.hidden);
    const measured=visible?.el.offsetWidth;
    if(measured>0)width=measured;
  }
  function paint() {
    if(!Number.isFinite(position))position=Number.isFinite(cinemaUI.flowIndex)?cinemaUI.flowIndex:0;
    const nearest=wrap(Math.round(position),items.length);
    for(const card of cards){
      const d=distance(card.i,position,items.length),visible=Math.abs(d)<4;
      if(visible!==card.visible){card.el.hidden=!visible;card.el.inert=!visible;card.visible=visible;}
      if(!visible)continue;
      const pose=coverPose(d,width),current=card.i===nearest;
      card.el.style.transform=`translate3d(calc(-50% + ${pose.x.toFixed(2)}px), -50%, 0) scale(${pose.scale.toFixed(4)})`;
      card.el.style.opacity=pose.opacity.toFixed(4);
      const z=String(10-Math.round(Math.abs(d)));if(card.el.style.zIndex!==z)card.el.style.zIndex=z;
      if(current!==card.current){
        card.el.classList.toggle('is-current',current);card.current=current;card.tools.inert=!current;
        card.cover.setAttribute('aria-label',`${current?'从':'选中'}《${items[card.i].title}》${current?'开始漫游':''}`);
      }
    }
  }
  function queuePaint(){if(!raf)raf=requestAnimationFrame(()=>{raf=0;if(active())paint();});}
  function stop(){cancelAnimationFrame(raf);raf=0;animation=null;clearTimeout(wheelTimer);flow.classList.remove('is-moving');}
  function commit(){
    position=Number.isFinite(position)?Math.round(position):0;cinemaUI.flowIndex=wrap(position,items.length);
    // Keep numbers bounded after many revolutions; wrapped positions are identical.
    position=cinemaUI.flowIndex;paint();publishCoverflow();flow.classList.remove('is-moving','is-dragging');
  }
  function settle(target,velocity=0){
    stop();target=Math.round(target);
    if(reducedMotion.matches||Math.abs(target-position)<.002){position=target;commit();return;}
    animation={from:position,to:target,start:performance.now(),duration:clamp(190+Math.abs(target-position)*90-Math.abs(velocity)*4000,160,320)};
    flow.classList.add('is-moving');
    const tick=now=>{
      raf=0;if(!animation||!active())return;
      const t=clamp((now-animation.start)/animation.duration,0,1),ease=1-(1-t)**3;
      position=animation.from+(animation.to-animation.from)*ease;paint();
      if(t<1)raf=requestAnimationFrame(tick);else{animation=null;commit();}
    };raf=requestAnimationFrame(tick);
  }
  function shift(delta){settle((animation?.to??Math.round(position))+delta);}
  function select(index){
    if(!animation&&!drag&&index===wrap(Math.round(position),items.length))startExplore(items[index].id);
    else settle(position+distance(index,position,items.length));
  }
  flow.addEventListener('pointerdown',e=>{
    if(items.length<2||e.button!==0||!e.isPrimary||e.target.closest('.round-action'))return;
    stop();measure();suppressUntil=0;
    drag={id:e.pointerId,x:e.clientX,y:e.clientY,position,target:e.target,moved:false};
    tracker.reset(position,0,e.timeStamp);
  },{signal});
  flow.addEventListener('pointermove',e=>{
    if(!drag||e.pointerId!==drag.id)return;
    const dx=e.clientX-drag.x,dy=e.clientY-drag.y;
    if(!drag.moved){
      if(Math.abs(dy)>8&&Math.abs(dy)>Math.abs(dx)){drag=null;return;}
      if(Math.abs(dx)<5)return;
      drag.moved=true;drag.target.setPointerCapture(e.pointerId);flow.classList.add('is-dragging','is-moving');
    }
    position=drag.position-dx/(width*1.03);tracker.push(position,0,e.timeStamp);queuePaint();
  },{signal});
  function end(e){
    if(!drag||e.pointerId!==drag.id)return;
    const moved=drag.moved;drag=null;flow.classList.remove('is-dragging');
    if(moved){
      suppressUntil=performance.now()+400;
      const v=e.type==='pointerup'?tracker.get(e.timeStamp).x:0;
      settle(position+clamp(v*130,-.8,.8),v);
    }
  }
  for(const event of ['pointerup','pointercancel','lostpointercapture'])flow.addEventListener(event,end,{signal});
  flow.addEventListener('click',e=>{if(e.detail&&performance.now()<suppressUntil){e.preventDefault();e.stopImmediatePropagation();}},{capture:true,signal});
  flow.addEventListener('dragstart',e=>e.preventDefault(),{signal});
  flow.addEventListener('wheel',e=>{
    if(items.length<2||e.ctrlKey||e.metaKey||drag)return;
    const delta=CinemaMotion.wheelPixels(e,flow.clientHeight);
    if(!delta.x||Math.abs(delta.y)>Math.abs(delta.x))return; // Vertical scrolling stays page scrolling.
    e.preventDefault();stop();measure();position+=delta.x/(width*1.03);flow.classList.add('is-moving');queuePaint();
    wheelTimer=setTimeout(()=>settle(position),120);
  },{passive:false,signal});
  flow.addEventListener('keydown',e=>{
    if(e.target!==flow)return;
    if(e.key==='ArrowLeft'||e.key==='ArrowRight'){e.preventDefault();shift(e.key==='ArrowLeft'?-1:1);}
    if(e.key==='Enter')select(wrap(Math.round(position),items.length));
  },{signal});
  function pause(){stop();drag=null;commit();}
  function resume(){if(active()){measure();paint();publishCoverflow();}}
  window.addEventListener('blur',pause,{signal});
  document.addEventListener('visibilitychange',()=>{if(document.hidden)pause();else resume();},{signal});
  const resize=new ResizeObserver(()=>{if(active()){measure();queuePaint();}});resize.observe(flow);
  $('#flowPrev').onclick=()=>shift(-1);$('#flowNext').onclick=()=>shift(1);
  $('#flowPrev').disabled=$('#flowNext').disabled=items.length<2;
  measure();paint();publishCoverflow();
  return {select,pause,resume,destroy(){stop();resize.disconnect();abort.abort();}};
}

function startExplore(id) {
  state.seed=id;
  if(state.view==='similar')exploreMovie(id,true);else view('similar');
}
// Both arrangements use the same ranked films and the same camera interactions.
function cancelSpaceTransition(){
  for(const animation of cinemaUI.transitions)animation.cancel();
  cinemaUI.transitions.clear();cinemaUI.transitionCleanup?.();cinemaUI.transitionCleanup=null;
  cinemaUI.entering=false;
}
function spaceAnimate(element,frames,options){
  if(reducedMotion.matches)return Promise.resolve();
  const animation=element.animate(frames,{easing:'cubic-bezier(.22,.8,.22,1)',...options});
  cinemaUI.transitions.add(animation);
  return animation.finished.catch(()=>{}).finally(()=>cinemaUI.transitions.delete(animation));
}
function floatingSpaceCard(id){
  if(reducedMotion.matches)return null;
  const source=$(`[data-space-movie="${id}"]`);if(!source)return null;
  const rect=source.getBoundingClientRect(),clone=source.cloneNode(true),baseWidth=source.offsetWidth;
  clone.classList.add('space-transfer');clone.inert=true;clone.setAttribute('aria-hidden','true');
  clone.removeAttribute('data-space-movie');clone.style.cssText=`width:${baseWidth}px;height:${source.offsetHeight}px;transform-origin:0 0;transform:translate3d(${rect.left}px,${rect.top}px,0) scale(${rect.width/baseWidth});`;
  document.body.append(clone);
  return {clone,rect,baseWidth};
}
async function exploreMovie(id,reset=false,back=false) {
  cancelSpaceTransition();
  cinemaUI.camera?.pause();
  const ticket=++cinemaUI.exploreTicket,user=state.user;
  cinemaUI.loading=true;
  if(!cinemaUI.space||!$('#spaceViewport')) {
    $('#similarContent').innerHTML='<div class="space-loading">正在展开电影空间…</div>';
  }else $('#spaceViewport').setAttribute('aria-busy','true');
  try {
    const data=await api(`similar?id=${id}&user=${user}`);
    if(ticket!==cinemaUI.exploreTicket||user!==state.user||state.view!=='similar')return;
    cinemaUI.entering=true;
    cinemaUI.camera?.pause();
    const previousZoom=!reset?cinemaUI.space?.z:null;
    const transfer=!reset?floatingSpaceCard(id):null;
    cinemaUI.transitionCleanup=()=>transfer?.clone.remove();
    const oldWorld=$('#spaceWorld');
    if(oldWorld)await spaceAnimate(oldWorld,[{opacity:1},{opacity:0}],{duration:130});
    if(ticket!==cinemaUI.exploreTicket||state.view!=='similar')return;
    cinemaUI.camera?.destroy();cinemaUI.camera=null;
    if(reset)cinemaUI.trail=[];
    if(!back&&cinemaUI.trail.at(-1)?.id!==id)cinemaUI.trail.push(data.seed);
    cinemaUI.trail=cinemaUI.trail.slice(-24);state.seed=data.seed.id;
    history.replaceState(null,'',`#view=similar&movie=${data.seed.id}`);
    $('#spaceTitle').textContent=data.seed.title;
    $('#similarContent').innerHTML=`<div id="spaceViewport" class="space-viewport" tabindex="0" role="region" data-seed-movie="${data.seed.id}" aria-label="电影卡片空间，拖动或滚动平移，Ctrl 加滚轮或双指捏合缩放；点击海报移到中心，再点展开相似影片；Home 回到漫游起点"><div id="spaceWorld" class="space-world"></div></div><div class="space-status" role="status" aria-live="polite"></div><div class="space-controls"><button class="round-action" id="spaceBack" aria-label="返回上一部" title="返回上一部" ${cinemaUI.trail.length<2?'disabled':''}>${icon('arrowLeft')}</button><span class="control-divider"></span><button class="round-action" id="spaceZoomOut" aria-label="缩小画面">${icon('minus')}</button><span id="spaceZoom">100%</span><button class="round-action" id="spaceZoomIn" aria-label="放大画面">${icon('plus')}</button><span class="control-divider"></span><button class="round-action" id="spaceRecenter" aria-label="回到漫游起点" title="回到漫游起点">${icon('center')}</button></div><p class="space-help"><span class="desktop-gesture-help">拖动 / 滚动平移 <i>·</i> Ctrl＋滚轮缩放</span><span class="touch-gesture-help">单指拖动 <i>·</i> 双指捏合缩放</span><i>·</i> 点一下居中，再点展开</p><div class="space-trail" aria-label="探索足迹"></div>`;
    $('#similarContent').insertAdjacentHTML('beforeend',spaceLayoutControls());
    const films=[data.seed,...data.items.filter(m=>m.id!==data.seed.id)];
    $('#spaceWorld').innerHTML=films.map((m,i)=>{
      rememberMovie(m);const {x,y}=CinemaMotion.spaceSlot(i,cinemaUI.spaceLayout);
      return `<article class="space-card ${i===0?'is-seed':''}" data-space-movie="${m.id}" data-seed="${i===0}" data-x="${x}" data-y="${y}" style="--x:${x}px;--y:${y}px"><button class="space-cover" data-space-explore="${m.id}" aria-label="将《${esc(m.title)}》移到中心">${poster(m,true)}<span class="space-card-hint">${icon('compass')}<span>点击移到中心</span></span></button><div class="space-card-body"><h2>${esc(m.title)}</h2><p>${esc(m.english_title)}</p><small>${m.year} · ${esc(m.genres.slice(0,2).join(' / '))}</small><div class="space-card-bottom"><span>${i===0?'这次漫游的起点':`相似度 ${number(m.similarity,3)}`}<small>${i?'共同评分 '+m.common_users+' 人 · ':''}<button class="space-detail" data-movie="${m.id}">电影详情 ↗</button></small></span><div class="card-tools">${watchButton(m)}${likeButton(m)}</div></div></div></article>`;
    }).join('');
    $('.space-status').textContent=data.items.length?`${data.items.length} 部相似影片 · 根据共同评分建立联系`:'当前没有达到共同评分阈值的相似影片，可以换一部继续探索。';
    $('.space-trail').innerHTML=cinemaUI.trail.slice(-5).map((m,i,arr)=>`<button data-trail="${m.id}" ${i===arr.length-1?'aria-current="step"':''}>${esc(m.title)}</button>${i<arr.length-1?'<span> / </span>':''}`).join('');
    cinemaUI.space={x:0,y:0,z:previousZoom||initialSpaceZoom()};
    cinemaUI.camera=createSpaceCamera($('#spaceViewport'));ambient(data.seed);syncLikes();
    $('#spaceViewport').dataset.transition='entering';
    const animations=[];
    for(const card of $$('.space-card',$('#spaceWorld'))){
      const isSeed=card.dataset.seed==='true',finalTransform=card.style.transform;
      if(isSeed&&transfer){
        const rect=card.getBoundingClientRect();
        animations.push(spaceAnimate(card,[{opacity:0},{opacity:0}],{duration:420}));
        animations.push(spaceAnimate(transfer.clone,[
          {transform:transfer.clone.style.transform},
          {transform:`translate3d(${rect.left}px,${rect.top}px,0) scale(${rect.width/transfer.baseWidth})`}
        ],{duration:420,fill:'forwards'}));
      }else{
        const x=Number(card.dataset.x),y=Number(card.dataset.y);
        const scale=CinemaMotion.spacePose(cinemaUI.space,{x,y},cinemaUI.spaceLayout).scale;
        animations.push(spaceAnimate(card,[
          {opacity:0,transform:`translate3d(calc(-50% + ${x*.9}px),calc(-50% + ${y*.9}px),0) scale(${scale*.95})`},
          {opacity:isSeed?1:.88,transform:finalTransform}
        ],{duration:420,delay:isSeed?0:Math.min(65,Math.hypot(x,y)*.04),fill:'backwards'}));
      }
    }
    await Promise.all(animations);
    if(ticket===cinemaUI.exploreTicket){cancelSpaceTransition();}
  } catch(error) {
    toast(error.message);
    if(!$('#spaceViewport'))$('#similarContent').innerHTML=empty('暂时没有展开',error.message);
  } finally {if(ticket===cinemaUI.exploreTicket){cancelSpaceTransition();cinemaUI.loading=false;$('#spaceViewport')?.removeAttribute('aria-busy');$('#spaceViewport')?.removeAttribute('data-transition');}}
}
function initialSpaceZoom() {return Math.min(1,Math.max(.4,(($('#spaceViewport')?.clientHeight||650)-190)/(535*1.08)),window.innerWidth<600?.78:1);}
function createSpaceCamera(vp) {
  const s=cinemaUI.space,world=$('#spaceWorld'),label=$('#spaceZoom'),points=new Map();
  const abort=new AbortController(),signal=abort.signal,{clamp,zoomAt,coast,focusPose,spacePose,spaceSlot,centeredOn}=CinemaMotion,tracker=CinemaMotion.velocityTracker();
  const cards=$$('.space-card',world).map(el=>({el,id:Number(el.dataset.spaceMovie),x:Number(el.dataset.x),y:Number(el.dataset.y),scale:'',distance:0,cover:$('.space-cover',el),hint:$('.space-card-hint span',el)}));
  let raf=0,motion=null,last=null,pinch=null,moved=false,hadPinch=false,suppressUntil=0,rect=vp.getBoundingClientRect(),labelValue='';
  let focused=null,focusTimer=0,focusKey='',centerReadyAt=0,fitZoom=initialSpaceZoom();
  let layout=cinemaUI.spaceLayout,layoutMotion=null;
  vp.dataset.layout=layout;
  const live=()=>vp.isConnected&&state.view==='similar'&&!document.hidden;
  function takeControl(){
    if(!cinemaUI.entering)return true;
    // Once the new set is mounted, a gesture can immediately finish its reveal.
    // Do not rebuild/remove the viewport underneath an active pointer gesture.
    if(vp.dataset.transition!=='entering')return false;
    cancelSpaceTransition();cinemaUI.loading=false;
    vp.removeAttribute('aria-busy');vp.removeAttribute('data-transition');return true;
  }
  function isCentered(id){
    const card=cards.find(card=>card.id===id);
    return !!card&&!motion&&performance.now()>=centerReadyAt&&focusPose(s,card).distance<12;
  }
  function publishFocus(card){
    const centered=isCentered(card.id),key=`${card.id}:${centered}`;
    if(key===focusKey)return;
    focusKey=key;
    if(focused!==card){
      if(focused){
        focused.el.classList.remove('is-focused');focused.cover.removeAttribute('aria-current');
        focused.hint.textContent='点击移到中心';
        focused.cover.setAttribute('aria-label',`将《${cinemaUI.movies.get(focused.id).title}》移到中心`);
      }
      focused=card;card.el.classList.add('is-focused');card.cover.setAttribute('aria-current','true');
      const movie=cinemaUI.movies.get(card.id);
      vp.dataset.focusMovie=card.id;$('#spaceTitle').textContent=movie.title;
      clearTimeout(focusTimer);
      focusTimer=setTimeout(()=>{if(live()&&focused===card)ambient(movie);},70);
    }
    card.hint.textContent=centered?'再点一下，展开相似影片':'点击移到中心';
    card.cover.setAttribute('aria-label',centered?`以《${cinemaUI.movies.get(card.id).title}》为起点，展开相似影片`:`将《${cinemaUI.movies.get(card.id).title}》移到中心`);
    $('.space-heading .eyebrow').textContent=centered?'再点一下 · 展开相似影片':'镜头中的电影';
  }
  function paint(){
    world.style.transform=`translate3d(${s.x.toFixed(3)}px, ${s.y.toFixed(3)}px, 0) scale(${s.z.toFixed(5)})`;
    const value=`${Math.round(s.z*100)}%`;
    if(value!==labelValue){label.textContent=value;labelValue=value;}
    let nearest=null;
    for(const card of cards){
      const pose=spacePose(s,card,layout);card.distance=pose.distance;
      const scale=(layoutMotion?card.fromScale+(pose.scale-card.fromScale)*layoutMotion.progress:pose.scale).toFixed(4);
      const transform=`translate3d(calc(-50% + ${card.x.toFixed(3)}px),calc(-50% + ${card.y.toFixed(3)}px),0) scale(${scale})`;
      if(transform!==card.transform){
        card.el.style.transform=transform;card.transform=transform;card.scale=scale;
      }
      if(!nearest||pose.distance<nearest.distance)nearest=card;
    }
    // A small hysteresis avoids alternating backgrounds between equally close cards.
    if(layoutMotion)nearest=layoutMotion.anchor;
    else if(focused&&nearest!==focused&&focused.distance-nearest.distance<12)nearest=focused;
    if(nearest)publishFocus(nearest);
  }
  function tick(now){
    raf=0;if(!live())return;
    if(layoutMotion){
      const t=clamp((now-layoutMotion.start)/380,0,1),ease=1-(1-t)**3;
      layoutMotion.progress=ease;
      for(const card of cards){
        card.x=card.from.x+(card.to.x-card.from.x)*ease;
        card.y=card.from.y+(card.to.y-card.from.y)*ease;
      }
      for(const key of ['x','y'])s[key]=layoutMotion.from[key]+(layoutMotion.to[key]-layoutMotion.from[key])*ease;
      if(t===1)finishLayout();
    }else if(motion?.kind==='coast'){
      const elapsed=now-motion.last;motion.last=now;
      if(elapsed>120){motion=null;}else{
        const step=coast(motion.vx,motion.vy,Math.min(48,elapsed));s.x+=step.dx;s.y+=step.dy;
        motion.vx=step.vx;motion.vy=step.vy;
        if(Math.hypot(step.vx,step.vy)<.015||now-motion.start>850)motion=null;
      }
    }else if(motion?.kind==='tween'){
      const t=clamp((now-motion.start)/motion.duration,0,1),ease=1-(1-t)**3;
      for(const key of ['x','y','z'])s[key]=motion.from[key]+(motion.to[key]-motion.from[key])*ease;
      if(t===1)motion=null;
    }
    paint();
    if(motion||layoutMotion)raf=requestAnimationFrame(tick);else{vp.classList.remove('is-coasting');vp.dataset.motion='idle';}
  }
  function queue(){if(!raf)raf=requestAnimationFrame(tick);}
  function finishLayout(){
    if(!layoutMotion)return;
    Object.assign(s,layoutMotion.to);
    for(const card of cards){card.x=card.to.x;card.y=card.to.y;card.el.dataset.x=card.x;card.el.dataset.y=card.y;}
    layoutMotion=null;vp.removeAttribute('data-layout-transition');
  }
  function stop(finish=true){
    motion=null;cancelAnimationFrame(raf);raf=0;
    if(finish&&layoutMotion){finishLayout();paint();}
    vp.classList.remove('is-coasting');vp.dataset.motion='idle';
  }
  function setLayout(next){
    if(!takeControl())return;
    stop(false);points.clear();last=pinch=null;vp.classList.remove('is-dragging');
    const anchor=focused||cards[0];if(!anchor)return;
    cards.forEach((card,i)=>{card.from={x:card.x,y:card.y};card.to=spaceSlot(i,next);card.fromScale=Number(card.scale)||1;});
    layout=next;vp.dataset.layout=next;
    layoutMotion={anchor,start:performance.now(),progress:0,from:{x:s.x,y:s.y},to:{x:s.x+(anchor.x-anchor.to.x)*s.z,y:s.y+(anchor.y-anchor.to.y)*s.z}};
    if(reducedMotion.matches){finishLayout();paint();return;}
    vp.dataset.layoutTransition='moving';vp.dataset.motion='arranging';queue();
  }
  function tween(to,duration=240){
    stop();if(reducedMotion.matches){Object.assign(s,to);queue();return;}
    vp.dataset.motion='moving';motion={kind:'tween',from:{...s},to,start:performance.now(),duration};queue();
  }
  function focus(id){
    const card=cards.find(card=>card.id===id);if(!card||cinemaUI.entering)return;
    if(layoutMotion)stop();
    const duration=clamp(260+focusPose(s,card).distance*.22,320,480);
    centerReadyAt=reducedMotion.matches?0:performance.now()+duration;
    tween(centeredOn(s,card),duration);vp.dataset.motion=reducedMotion.matches?'idle':'centering';
  }
  function center(){if(takeControl())tween({x:0,y:0,z:initialSpaceZoom()},360);}
  function zoom(factor,point={x:0,y:0},animated=false){
    if(!takeControl())return;
    if(layoutMotion)stop();
    const target=zoomAt(s,factor,point);
    if(animated)tween(target,190);else{stop();Object.assign(s,target);queue();}
  }
  function local(p){return {x:p.x-rect.left-rect.width/2,y:p.y-rect.top-rect.height/2};}
  function pinchState(){const [a,b]=[...points.values()];return {x:(a.x+b.x)/2,y:(a.y+b.y)/2,d:Math.hypot(a.x-b.x,a.y-b.y)};}
  function pause(){
    stop();clearTimeout(focusTimer);points.clear();last=pinch=null;vp.classList.remove('is-dragging');
    if(live()&&focused)ambient(cinemaUI.movies.get(focused.id));
  }
  vp.addEventListener('dragstart',e=>e.preventDefault(),{signal});
  vp.addEventListener('focusin',e=>{
    const cover=e.target.closest('[data-space-explore]');
    if(cover?.matches(':focus-visible')&&!isCentered(Number(cover.dataset.spaceExplore)))focus(Number(cover.dataset.spaceExplore));
  },{signal});
  vp.addEventListener('pointerdown',e=>{
    if(e.button!==0||!takeControl())return;
    if(e.target.closest('.card-tools,[data-movie]')||points.size>=2)return;
    stop();
    suppressUntil=0;rect=vp.getBoundingClientRect();points.set(e.pointerId,{x:e.clientX,y:e.clientY});
    if(points.size===1){last={x:e.clientX,y:e.clientY};moved=false;hadPinch=false;tracker.reset(e.clientX,e.clientY,e.timeStamp);}
    if(points.size===2){pinch=pinchState();moved=hadPinch=true;vp.classList.add('is-dragging');}
    // Keep clicks on the original button, but keep dragging when leaving the viewport.
    e.target.setPointerCapture(e.pointerId);
  },{signal});
  vp.addEventListener('pointermove',e=>{
    if(!points.has(e.pointerId))return;
    points.set(e.pointerId,{x:e.clientX,y:e.clientY});
    if(points.size===2){
      const next=pinchState();
      if(pinch?.d>0)Object.assign(s,zoomAt(s,next.d/pinch.d,local(pinch),local(next)));
      pinch=next;queue();return;
    }
    const dx=e.clientX-last.x,dy=e.clientY-last.y;
    tracker.push(e.clientX,e.clientY,e.timeStamp);
    if(!moved&&Math.hypot(dx,dy)<5)return;
    moved=true;vp.classList.add('is-dragging');s.x+=dx;s.y+=dy;last={x:e.clientX,y:e.clientY};queue();
  },{signal});
  function end(e){
    if(!points.has(e.pointerId))return;
    points.delete(e.pointerId);pinch=null;
    if(points.size){last=[...points.values()][0];tracker.reset(last.x,last.y,e.timeStamp);return;}
    vp.classList.remove('is-dragging');
    if(moved)suppressUntil=performance.now()+400;
    if(moved&&!hadPinch&&e.type==='pointerup'&&!reducedMotion.matches){
      const velocity=tracker.get(e.timeStamp),speed=Math.hypot(velocity.x,velocity.y),ratio=speed>1.6?1.6/speed:1;
      if(speed>.08){motion={kind:'coast',vx:velocity.x*ratio,vy:velocity.y*ratio,start:performance.now(),last:performance.now()};vp.classList.add('is-coasting');queue();}
    }
  }
  for(const event of ['pointerup','pointercancel','lostpointercapture'])vp.addEventListener(event,end,{signal});
  vp.addEventListener('click',e=>{if(e.detail&&performance.now()<suppressUntil){e.preventDefault();e.stopImmediatePropagation();}},{capture:true,signal});
  vp.addEventListener('wheel',e=>{
    e.preventDefault();if(!takeControl())return;
    const delta=CinemaMotion.wheelPixels(e,rect.height);
    if(e.ctrlKey||e.metaKey)zoom(Math.exp(-delta.y*.004),local({x:e.clientX,y:e.clientY}));
    else{stop();s.x-=delta.x;s.y-=delta.y;queue();} // Trackpads supply their own momentum.
  },{passive:false,signal});
  vp.addEventListener('dblclick',e=>{if(!e.target.closest('.space-card'))center();},{signal});
  vp.addEventListener('keydown',e=>{
    if(e.target!==vp||!takeControl())return;
    if(layoutMotion)stop();
    const offsets={ArrowLeft:[120,0],ArrowRight:[-120,0],ArrowUp:[0,120],ArrowDown:[0,-120]};
    if(offsets[e.key]){e.preventDefault();const [x,y]=offsets[e.key];tween({...s,x:s.x+x,y:s.y+y},150);}
    if(e.key==='Home'){e.preventDefault();center();}
    if(['+','-','='].includes(e.key)){e.preventDefault();zoom(e.key==='-'?1/1.2:1.2,{x:0,y:0},true);}
    if(e.key==='Escape')pause();
  },{signal});
  window.addEventListener('blur',pause,{signal});
  document.addEventListener('visibilitychange',()=>{if(document.hidden)pause();},{signal});
  const resize=new ResizeObserver(()=>{
    if(!live())return;
    if(layoutMotion)finishLayout();
    rect=vp.getBoundingClientRect();
    const nextFit=initialSpaceZoom();
    // Follow the responsive fit until the user chooses their own zoom level.
    if(Math.abs(s.z-fitZoom)<.005&&!points.size&&!motion&&!layoutMotion)Object.assign(s,zoomAt(s,nextFit/s.z,{x:0,y:0}));
    fitZoom=nextFit;queue();
  });resize.observe(vp);
  $('#spaceRecenter').onclick=center;
  $('#spaceZoomIn').onclick=()=>zoom(1.2,{x:0,y:0},true);$('#spaceZoomOut').onclick=()=>zoom(1/1.2,{x:0,y:0},true);
  $('#spaceBack').onclick=()=>{if(cinemaUI.loading||cinemaUI.trail.length<2)return;cinemaUI.trail.pop();exploreMovie(cinemaUI.trail.at(-1).id,false,true);};
  paint();
  return {pause,focus,isCentered,setLayout,destroy(){pause();resize.disconnect();abort.abort();}};
}

function handleCinemaClick(event) {
  const layout=event.target.closest('[data-space-layout]');if(layout){setSpaceLayout(layout.dataset.spaceLayout);return true;}
  const like=event.target.closest('[data-like]');if(like){toggleLike(Number(like.dataset.like));return true;}
  const watch=event.target.closest('[data-watch]');if(watch){showWatch(Number(watch.dataset.watch));return true;}
  const select=event.target.closest('[data-flow-select]');
  if(select){cinemaUI.flow?.select(Number(select.dataset.flowSelect));return true;}
  const explore=event.target.closest('[data-explore]');if(explore){startExplore(Number(explore.dataset.explore));return true;}
  const space=event.target.closest('[data-space-explore]');
  if(space){
    if(cinemaUI.loading)return true;
    const id=Number(space.dataset.spaceExplore);
    if(cinemaUI.camera?.isCentered(id))exploreMovie(id);else cinemaUI.camera?.focus(id);
    return true;
  }
  const trail=event.target.closest('[data-trail]');if(trail){exploreMovie(Number(trail.dataset.trail));return true;}
  return false;
}
$('#favoritesFilter').oninput=renderFavorites;$('#favoritesOrder').onchange=renderFavorites;
// CSS 100vw includes the vertical scrollbar on Windows; use its actual content width.
new ResizeObserver(()=>document.documentElement.style.setProperty('--viewport-width',`${document.documentElement.clientWidth}px`)).observe(document.documentElement);
