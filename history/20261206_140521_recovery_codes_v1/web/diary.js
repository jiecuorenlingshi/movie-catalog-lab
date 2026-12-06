'use strict';

const diary = {preview:null,page:0,request:0,match:null,choices:{},busy:false,removed:null};

function updateViewer() {
  $('#userInput').innerHTML=state.boot.users.map(u=>`<option value="${u.id}">${u.id===0?'我的观影档案':`用户 ${String(u.id).padStart(3,'0')}`} · ${u.ratings} 条评分</option>`).join('');
  $('#userInput').value=state.user;
  $('#openProfile').textContent=state.user===0?'我':String(state.user).padStart(2,'0');
  $('#openProfile').setAttribute('aria-label',state.user===0?'切换观影档案，当前为我的观影档案':`切换评分用户，当前为用户 ${state.user}`);
  if(state.boot.account) {
    $('#openProfile').textContent=state.boot.account.username.slice(0,2).toUpperCase();
    $('#openProfile').setAttribute('aria-label',`账号 ${state.boot.account.username}`);
  }
}

function openImport() {
  modal('importDialog');
  if(!diary.preview) $('#diaryFile').focus();
}

function importError(message='') {
  $('#importError').textContent=message;
  $('#importError').hidden=!message;
}

function invalidatePreview() {
  diary.request++;
  diary.preview=null; diary.choices={}; diary.match=null;
  $('#importPreview').hidden=true;
  importError();
}

async function previewDiary(event) {
  event.preventDefault();
  if(diary.busy) return;
  const ticket=++diary.request;
  diary.preview=null; diary.choices={}; $('#importPreview').hidden=true; importError();
  $('#previewImport').disabled=true; $('#previewImport').textContent='正在识别…';
  try {
    const file=$('#diaryFile').files[0];
    let content=$('#diaryText').value.trim(), filename;
    if(content) filename=content.startsWith('{')||content.startsWith('[')?'pasted.json':'pasted.csv';
    else if(file) {
      filename=file.name;
      if(!/\.(csv|json)$/i.test(filename)) throw new Error('请选择 CSV 或 JSON 文件。');
      if(file.size>5*1024*1024) throw new Error('文件超过 5 MB，请分批导入。');
      const bytes=await file.arrayBuffer();
      try {content=new TextDecoder('utf-8',{fatal:true}).decode(bytes);}
      catch(_) {content=new TextDecoder('gb18030',{fatal:true}).decode(bytes);}
    } else throw new Error('先选择文件，或在格式说明中粘贴内容。');
    const preview=await api('import/preview',{filename,content,scale:$('#importScale').value});
    if(ticket!==diary.request) return;
    diary.preview={...preview,filename:filename.startsWith('pasted.')?`粘贴的 ${filename.endsWith('.json')?'JSON':'CSV'} 内容`:filename}; diary.page=0;
    renderImport();
    $('#importPreview').scrollIntoView({block:'start',behavior:'smooth'});
  } catch(error) {if(ticket===diary.request)importError(error.message);}
  finally {
    $('#previewImport').disabled=false;
    $('#previewImport').innerHTML=`预览与匹配 ${icon('arrowRight')}`;
  }
}

function selectedMatch(row) {
  return Object.hasOwn(diary.choices,String(row.row)) ? diary.choices[row.row] : row.match;
}

function renderImport() {
  const p=diary.preview;
  if(!p)return;
  const matched=p.rows.filter(r=>selectedMatch(r)).length;
  const rated=p.rows.filter(r=>r.rating!==null).length;
  const pageSize=30, pages=Math.max(1,Math.ceil(p.rows.length/pageSize));
  diary.page=Math.min(diary.page,pages-1);
  const rows=p.rows.slice(diary.page*pageSize,(diary.page+1)*pageSize);
  $('#importPreview').hidden=false;
  $('#importPreview').innerHTML=`<p class="import-filename">正在预览：${esc(p.filename)}</p><div class="import-stats">${[[p.rows.length,'有效记录'],[matched,'已匹配影片'],[p.rows.length-matched,'待匹配'],[rated,'个人评分']].map(([n,l])=>`<div><strong>${n}</strong><span>${l}</span></div>`).join('')}</div>
    <p class="import-note">当前片库主要收录较早上映的电影。待匹配记录会保留；仅有片名、没有匹配或类型信息的记录暂不参与预测。${p.duplicates?`文件内合并了 ${p.duplicates} 条重复记录，优先保留较新标记。`:''}</p>
    ${p.errors.length?`<details class="import-issues"><summary>${p.errors.length} 条记录无法导入，展开查看原因</summary><ul>${p.errors.slice(0,100).map(e=>`<li>第 ${e.row} 条：${esc(e.error)}</li>`).join('')}</ul>${p.errors.length>100?'<p>仅显示前 100 个问题，请分批修正后重试。</p>':''}</details>`:''}
    <div class="import-rows">${rows.map(row=>{
      const match=selectedMatch(row);
      return `<div class="import-row"><div><strong>${esc(row.title)}</strong><small>${row.year||'年份未提供'} · ${({'watched':'看过','wish':'想看','watching':'在看'})[row.status]} · ${row.rating===null?'未评分':number(row.rating,Number.isInteger(row.rating)?0:1)+' 星'}</small>${row.original_title?`<small>${esc(row.original_title)}</small>`:''}${row.douban_id?`<small>豆瓣条目 ${esc(row.douban_id)}</small>`:''}</div><div class="import-match"><p class="${match?'':'unmatched'}">${match?`✓ ${esc(match.title)} (${esc(match.year)})`:esc(row.match_reason)}</p><button data-import-match="${row.row}" aria-label="为${esc(row.title)}选择匹配电影">${match?'更改匹配':'搜索匹配'}</button>${match?`<button data-import-clear="${row.row}">保留为未匹配</button>`:''}${!match&&row.suggestions.length?`<select data-import-suggestion="${row.row}" aria-label="${esc(row.title)}的同名候选"><option value="">选择同名候选…</option>${row.suggestions.map(m=>`<option value="${m.id}">${esc(m.title)} (${esc(m.year)})</option>`).join('')}</select>`:''}</div></div>`;
    }).join('')}</div>
    ${pages>1?`<div class="import-pagination"><button data-import-page="-1" ${diary.page===0?'disabled':''}>上一页</button><span>${diary.page+1} / ${pages}</span><button data-import-page="1" ${diary.page===pages-1?'disabled':''}>下一页</button></div>`:''}
    <div class="import-confirm"><p>将合并到“我的观影档案”。已有电影会更新，较旧标记不会覆盖较新记录。${p.errors.length?`本次跳过 ${p.errors.length} 条无效记录。`:''}看过或在看的影片会从推荐中排除。</p><button class="primary" id="commitImport" ${!p.rows.length||diary.busy?'disabled':''}>保存 ${p.rows.length} 条记录 ${icon('arrowRight')}</button></div>`;
}

async function commitDiary() {
  if(diary.busy||!diary.preview)return;
  diary.busy=true;importError();renderImport();
  $('#commitImport').textContent='正在保存…';
  $('#importForm').inert=true;
  try {
    const choices=Object.fromEntries(Object.entries(diary.choices).map(([row,movie])=>[row,movie?.id??null]));
    const result=await api('import/commit',{token:diary.preview.token,choices});
    invalidatePreview();$('#diaryFile').value='';$('#diaryText').value='';
    $('#importDialog').close();
    state.boot=await api('bootstrap');state.user=0;localStorage.setItem('cinema.viewer','0');
    state.detailRequest++; updateViewer();
    state.genre='';$('#genreInput').value='';
    await view('discover');
    toast(`导入完成：新增 ${result.added} 条，更新 ${result.updated} 条，${result.unchanged+result.older} 条保持原记录。`);
  } catch(error) {importError(error.message);}
  finally {diary.busy=false;$('#importForm').inert=false;if(diary.preview)renderImport();}
}

function startDiaryMatch(kind, id) {
  if(diary.busy)return;
  const record=kind==='preview'?diary.preview.rows.find(r=>r.row===Number(id)):state.history.find(r=>r.record_id===id);
  if(!record)return;
  diary.match={kind,id};
  openSearch('diary-match');
  $('#searchInput').value=record.original_title?.replace(/\s*\(\d{4}\)$/,'')||record.title;
  search();
}

function chooseDiaryMatch(id) {
  if(state.searchContext!=='diary-match'||!diary.match)return false;
  const context=diary.match;
  const element=$(`[data-search-movie="${id}"]`);
  const title=element?$('strong',element).textContent:'';
  const row=diary.preview?.rows.find(r=>r.row===Number(context.id));
  state.searchContext='general';diary.match=null;
  if(context.kind==='preview') {
    // Use the catalogue object returned by the server, not the imported file's IDs.
    api(`movie?id=${id}&user=0`).then(result=>{
      if(!diary.preview||!row)return;
      diary.choices[context.id]=result.movie;
      renderImport();modal('importDialog');
    }).catch(error=>{toast(error.message);modal('importDialog');});
  } else {
    api('personal/match',{record_id:context.id,movie:id}).then(async()=>{
      $('#searchDialog').close();await loadHistory();toast(`已匹配${title}，个人推荐已更新。`);
    }).catch(error=>toast(error.message));
  }
  return true;
}

function diaryCard(movie) {
  const matched=movie.id!==null;
  const rendered=matched?card(movie,'history'):`<article class="film-card unmatched-card" aria-label="未匹配的观影记录"><div class="poster-wrap">${fallback({...movie,id:0})}</div><h3>${esc(movie.title)}</h3><p class="card-subtitle">${movie.own_rating==null?'未评分':`${movie.own_rating} 星`} · ${esc(movie.status_label||'看过')}</p></article>`;
  return `<div class="diary-card">${rendered}${!matched?'<p class="diary-match-tag">未在当前片库匹配</p>':''}<div class="diary-actions"><button data-history-match="${movie.record_id}">${matched?'更改匹配':'匹配影片'}</button><button data-remove-record="${movie.record_id}" aria-label="移除${esc(movie.title)}的观影记录">移除</button></div><div data-remove-box="${movie.record_id}"></div></div>`;
}

function decoratePersonalDetail() {
  const e=state.detail?.explanation;
  if(!e?.personal)return;
  $('.detail-helper',$('#movieContent')).textContent='个人预测结合你的评分、已看影片与类型偏好，保存评分后立即更新。总体均分与评分人数来自 MovieLens。';
  $('.explanation-copy',$('#movieContent')).textContent=e.neighbor_count?`你的 ${e.neighbor_count} 部相关影片评分参与了预测。高低评分都会影响结果，未评分的已看影片仅提供较弱的类型线索。`:'相关电影评分较少，当前结合影片基础估计与可用的类型偏好推荐。';
  if(e.content_count) {
    const content=`<div class="content-evidence"><h3>类型偏好的补充线索</h3><p class="explanation-copy">已看但未评分的电影按弱兴趣处理，不会自动填入星级。类型修正总计 ${e.content_correction>=0?'+':''}${number(e.content_correction,4)}。</p>${e.content_contributions.map(t=>`<div class="contribution"><div>${esc(t.title)}<small>${t.rating===null?'已看，未评分':`你评 ${number(t.rating,Number.isInteger(t.rating)?0:1)} 星`} · 类型重合</small></div><span>${t.contribution>=0?'+':''}${number(t.contribution,4)}</span></div>`).join('')}${e.content_count>12?`<p class="fine-print">其余 ${e.content_count-12} 条类型线索合计 ${e.content_other>=0?'+':''}${number(e.content_other,4)}。</p>`:''}</div>`;
    $('.explanation',$('#movieContent')).insertAdjacentHTML('beforeend',content);
  }
}

document.addEventListener('click',event=>{
  if(event.target.closest('[data-open-import]'))openImport();
  if(event.target.closest('#commitImport'))commitDiary();
  const match=event.target.closest('[data-import-match]');
  if(match)startDiaryMatch('preview',Number(match.dataset.importMatch));
  const clear=event.target.closest('[data-import-clear]');
  if(clear&&!diary.busy){diary.choices[clear.dataset.importClear]=null;renderImport();}
  const page=event.target.closest('[data-import-page]');
  if(page){diary.page+=Number(page.dataset.importPage);renderImport();$('.import-rows').scrollIntoView({block:'start'});}
  const history=event.target.closest('[data-history-match]');
  if(history)startDiaryMatch('saved',history.dataset.historyMatch);
  const remove=event.target.closest('[data-remove-record]');
  if(remove){
    const id=remove.dataset.removeRecord;
    $$('[data-remove-box]').forEach(el=>el.innerHTML='');
    $(`[data-remove-box="${id}"]`).innerHTML=`<div class="diary-remove-confirm">从本机档案移除？<div><button data-confirm-remove="${id}">确认移除</button><button data-cancel-remove>取消</button></div></div>`;
  }
  if(event.target.closest('[data-cancel-remove]'))$$('[data-remove-box]').forEach(el=>el.innerHTML='');
  const confirm=event.target.closest('[data-confirm-remove]');
  if(confirm){confirm.disabled=true;api('personal/remove',{record_id:confirm.dataset.confirmRemove}).then(async()=>{await loadHistory();toast('已移除，个人推荐已更新。');}).catch(error=>{toast(error.message);confirm.disabled=false;});}
});

document.addEventListener('change',event=>{
  if(event.target.matches('[data-import-suggestion]')&&event.target.value) {
    const row=diary.preview.rows.find(r=>r.row===Number(event.target.dataset.importSuggestion));
    diary.choices[row.row]=row.suggestions.find(m=>m.id===Number(event.target.value));renderImport();
  }
});
$('#searchDialog').addEventListener('close',()=>{
  if(state.searchContext==='diary-match'&&diary.match?.kind==='preview'&&diary.preview){state.searchContext='general';diary.match=null;modal('importDialog');}
});
$('#diaryFile').addEventListener('change',()=>{$('#diaryText').value='';invalidatePreview();});
$('#diaryText').addEventListener('input',invalidatePreview);
$('#importScale').addEventListener('change',invalidatePreview);
$('#importForm').addEventListener('submit',previewDiary);
init();
