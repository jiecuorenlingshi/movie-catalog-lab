'use strict';

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const number = (value, digits = 2) => value == null ? '—' : Number(value).toFixed(digits);
const paths = {
  search:'<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 4.5 4.5"/>',
  arrowRight:'<path d="M4 12h15m-6-6 6 6-6 6"/>', arrowLeft:'<path d="M20 12H5m6-6-6 6 6 6"/>',
  chevronDown:'<path d="m6 9 6 6 6-6"/>', close:'<path d="m6 6 12 12M6 18 18 6"/>',
  star:'<path d="m12 3 2.8 5.7 6.3.9-4.55 4.43 1.07 6.27L12 17.34l-5.62 2.96 1.07-6.27L2.9 9.6l6.3-.9z"/>',
  sliders:'<path d="M4 7h6m5 0h5M4 17h11m4 0h1M10 4v6m5 4v6"/>',
  plus:'<path d="M12 5v14M5 12h14"/>', refresh:'<path d="M20 6v5h-5M4 18v-5h5M6.3 6.3A8 8 0 0 1 20 11M4 13a8 8 0 0 0 13.7 4.7"/>',
  info:'<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7v.01"/>',
  link:'<path d="m10 13 4-4m-6 6-1 1a3.5 3.5 0 0 1-5-5l4-4a3.5 3.5 0 0 1 5 0m2 2 1-1a3.5 3.5 0 0 1 5 5l-4 4a3.5 3.5 0 0 1-5 0"/>',
  download:'<path d="M12 3v12m-4-4 4 4 4-4M5 16v4h14v-4"/>'
};
const icon = name => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[name] || paths.arrowRight}</svg>`;
const paintIcons = (root = document) => $$('[data-icon]', root).forEach(el => { el.innerHTML = icon(el.dataset.icon); });

const state = {user:1, view:'discover', mode:'personal', beta:.3, genre:'', k:20, boot:null, recommendations:null,
  history:[], historyLimit:36, seed:483, detail:null, searchContext:'general', homeRequest:0, detailRequest:0, searchRequest:0,
  chartMetric:'ndcg@10', experiments:null, trainingTimer:null};
let toastTimer, searchTimer;
let csrfToken = null;

async function api(path, body) {
  if(body && !csrfToken) await api('bootstrap');
  const response = await fetch(`/api/${path}`, body ? {method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrfToken},body:JSON.stringify(body)} : {});
  const payload = await response.json();
  if (!response.ok) {
    if(response.status===401 && state.boot?.account && !path.startsWith('auth/')) location.reload();
    const error = new Error(payload.error || '操作暂时没有完成，请重试');
    error.payload = payload;
    error.totpRequired = Boolean(payload.totp_required);
    throw error;
  }
  if(path==='bootstrap') csrfToken=payload.csrf_token;
  return payload;
}
function toast(message) {
  $('#toast').textContent = message;
  $('#toast').showPopover();
  $('#toast').classList.add('visible');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {$('#toast').classList.remove('visible');$('#toast').hidePopover();}, 4400);
}
function modal(id) {
  suspendCinemaMotion(null);
  $$('dialog[open]').forEach(d => d.close());
  $(`#${id}`).showModal();
}
function status(stale) { $('#staleNotice').hidden = state.user === 0 || !stale; }
function fallback(movie, extra = '') {
  return `<div class="poster text-poster ${extra}" style="--hue:${(movie.id * 37) % 360}" role="img" aria-label="${esc(movie.title)}，文字封面"><span class="poster-year">${esc(movie.year || 'CINEMA')}</span><strong>${esc(movie.title)}</strong></div>`;
}
function poster(movie, eager = false) {
  return movie.poster ? `<img class="poster" src="${esc(movie.poster)}" alt="${esc(movie.title)}海报" loading="${eager ? 'eager' : 'lazy'}" decoding="async" data-movie-image="${movie.id}" data-title="${esc(movie.title)}" data-year="${esc(movie.year)}">` : fallback(movie);
}
function card(movie, kind = 'prediction') {
  const score = kind === 'history' ? movie.own_rating : movie.prediction;
  const subtitle = kind === 'history' ? (movie.own_rating == null ? (movie.status_label || '看过') + ' · 未评分' : `我的评分 ${movie.own_rating} 星`) : `${movie.year} · ${movie.genres.slice(0,2).join(' / ')}`;
  const badge = score == null ? '' : `<span class="poster-score" title="${kind === 'history' ? '我的评分' : '个人预测'}">${icon('star')}${number(score, kind === 'history' && Number.isInteger(score) ? 0 : 1)}</span>`;
  return `<article class="film-card"><button class="film-open" data-movie="${movie.id}" aria-label="查看${esc(movie.title)}详情"><div class="poster-wrap">${poster(movie)}${badge}<div class="poster-overlay"><span>${icon('arrowRight')}</span></div></div><h3 title="${esc(movie.title)}">${esc(movie.title)}</h3><p class="card-subtitle">${esc(subtitle)}</p>${kind === 'similar' ? `<p class="similar-metric">相似度 ${number(movie.similarity,3)} · ${movie.common_users} 人共同评分</p>` : ''}</button><div class="card-tools">${watchButton(movie)}${likeButton(movie)}</div></article>`;
}
function empty(title, text) { return `<div class="empty-state"><h2>${esc(title)}</h2><p>${esc(text)}</p></div>`; }

function ambient(movie) {
  if(state.ambientId===movie?.id)return;
  state.ambientId = movie?.id;
  const layers=$$('.ambient-frame'),tone=movie?.ambient_tone;
  $('#ambientImage').dataset.movie=movie?.id || '';
  if(Array.isArray(tone)&&tone.length===3)document.documentElement.style.setProperty('--tone-a',tone.join(','));
  else document.documentElement.style.setProperty('--tone-a','82,89,92');
  if(!movie?.ambient){layers.forEach(layer=>layer.classList.remove('is-visible'));return;}
  // Decode a tiny preblurred asset, then crossfade composited layers. No live blur.
  const img = new Image();
  img.onload = () => {
    if (state.ambientId !== movie.id) return;
    const next=layers.find(layer=>!layer.classList.contains('is-visible'))||layers[0];
    next.style.backgroundImage=`url("${movie.ambient}")`;
    layers.forEach(layer=>layer.classList.toggle('is-visible',layer===next));
  };
  img.src = movie.ambient;
}

function drawTaste(data) {
  const labels = ['长尾','中等','热门'];
  const row = (label, values) => `<div class="taste-bar-row"><span>${label}</span><div class="stacked-bar" role="img" aria-label="${values.map((v,i)=>`${labels[i]} ${Math.round(v*100)}%`).join('，')}">${values.map((v,i)=>`<span class="bin-${i}" style="width:${v*100}%" title="${labels[i]} ${Math.round(v*100)}%"></span>`).join('')}</div></div>`;
  $('#tasteChart').innerHTML = row('历史偏好',data.profile) + row('这份片单',data.distribution) + `<div class="chart-legend">${labels.map((l,i)=>`<span><i class="bin-${i}"></i>${l}</span>`).join('')}</div>`;
}

async function loadDiscover() {
  const ticket = ++state.homeRequest;
  $('#discover').classList.add('section-busy');
  const params = new URLSearchParams({user:state.user,mode:state.mode,beta:state.beta,k:state.k,genre:state.genre});
  try {
    const data = await api(`recommendations?${params}`);
    if(ticket !== state.homeRequest || state.view!=='discover') return;
    state.recommendations = data;
    $('#personalWelcome').textContent = data.personal ? data.personal.note : '带上你在豆瓣看过的电影，让下一场放映更懂你。';
    status(data.stale);
    $('#currentMode').textContent = (data.fallback_reason ? '热门推荐 · '+data.fallback_reason : {ease:'EASE · 高分电影关联',personal:'个人热门校准',taste:'仅口味匹配',penalty:'统一热门惩罚'}[state.mode]) + (state.genre ? ` · ${state.genre}` : '');
    renderCoverflow(data.items);
    $('#filmRail').innerHTML = data.items.map(m=>card(m)).join('');
    $('#listCount').textContent = `${data.items.length} 部候选`;
    drawTaste(data);
  } catch(error) { toast(error.message); }
  finally { if(ticket === state.homeRequest) $('#discover').classList.remove('section-busy'); }
}

async function view(name) {
  if(!['discover','similar','peers','favorites','history','lab'].includes(name)) return;
  state.view = name;
  if(name!=='discover'){++state.homeRequest;$('#discover').classList.remove('section-busy');}
  if(name!=='similar'){++cinemaUI.exploreTicket;cinemaUI.loading=false;}
  suspendCinemaMotion(name);
  document.body.dataset.view = name;
  $$('.view').forEach(v=>v.hidden=v.id!==name);
  $$('.nav-pill [data-view]').forEach(button=>{
    const active = button.dataset.view===name;
    button.classList.toggle('active',active);
    if(active) button.setAttribute('aria-current','page'); else button.removeAttribute('aria-current');
  });
  if(name!=='similar') history.replaceState(null,'',name==='favorites'?'#view=favorites':location.pathname);
  document.title = `${{discover:'为你放映',similar:'电影漫游',peers:'相似用户',favorites:'我喜欢的电影',history:'观影档案',lab:'推荐实验室'}[name]}`;
  window.scrollTo({top:0,behavior:'instant'});
  if(name==='discover')cinemaUI.flow?.resume();
  try {
    if(name==='discover') await loadDiscover();
    if(name==='similar') await loadSimilar();
    if(name==='peers') await loadPeers();
    if(name==='favorites') await loadFavorites();
    if(name==='history') await loadHistory();
    if(name==='lab') await loadLab();
  } catch(error) { toast(error.message); }
}

async function showMovie(id) {
  const ticket = ++state.detailRequest, user = state.user;
  state.detail = null;
  $('#movieContent').innerHTML = '<div class="busy-inline">正在读取这部电影的推荐依据…</div>';
  modal('movieDialog');
  try {
    const result = await api(`movie?id=${id}&user=${user}&mode=${state.view==='peers'?'peers':state.mode}&genre=${encodeURIComponent(state.genre)}`);
    if(ticket!==state.detailRequest || !$('#movieDialog').open || user!==state.user) return;
    state.detail = {...result,user};
    renderMovie();
  } catch(error) {
    $('#movieContent').innerHTML = empty('暂时无法打开影片',error.message);
  }
}

function movieTagLabels(movie) {
  if (!Array.isArray(movie.tags)) return esc(movie.genres.join(' · '));
  const categories = {genre:'类型', theme:'主题', style:'风格', mood:'氛围'};
  const unique = new Map();
  for (const tag of movie.tags) {
    const key = JSON.stringify([tag.category, tag.label]);
    if (!unique.has(key)) unique.set(key, {...tag, sources:[]});
    unique.get(key).sources.push(tag.source === 'catalog-genres' ? '片库原始类型' : tag.source);
  }
  if (!unique.size) return '暂无标签';
  return [...unique.values()].map(tag => {
    const category = Object.hasOwn(categories, tag.category) ? categories[tag.category] : tag.category;
    const title = esc([category, ...tag.sources].join(' · '));
    return `<span class="film-tag" title="${title}">${esc(tag.label)}</span>`;
  }).join(' ');
}

function renderMovie() {
  const {movie:m,explanation:e,own_rating:rating,stale} = state.detail;
  status(stale);
  const terms = e.contributions;
  const contributionSum = terms.reduce((sum,t)=>sum+t.contribution,0);
  const r=m.rank_explanation;
  const rankNote=!r?'':r.algorithm==='Popularity'?'<p>本次按评分人数排序。</p>':
    `<section class="movie-synopsis"><h3>EASE 排序依据</h3><p>${r.contributions.map(t=>esc(t.title)+' +'+number(t.weight,4)).join(' · ') || '没有正向贡献'}。其余贡献合计 ${number(r.remainder,4)}。排序分 ${number(r.ranking_score,4)}，与预测星级分开计算。</p></section>`;
  $('#movieContent').innerHTML = `<div class="movie-detail"><div class="detail-art">${poster(m,true)}</div><div class="detail-body"><h2>${esc(m.title)}</h2><p class="original-title">${esc(m.original_title)}</p><p class="film-meta">${movieTagLabels(m)}<span class="meta-dot">/</span>${esc(m.popularity)}</p>${rankNote}<section class="movie-synopsis"><h3>剧情简介</h3><p>${esc(m.synopsis || '暂无剧情简介。')}</p>${m.synopsis_source ? `<a class="source-link" href="${esc(m.synopsis_source)}" target="_blank" rel="noreferrer">简介来源 ↗</a>` : ''}</section><div class="detail-scores"><div><small>${state.view==='peers'?'原评分模型预测':'个人预测'}</small><strong>${number(e.display_rating)}</strong><em>/ 5</em></div><div><small>总体均分</small><strong>${number(m.average)}</strong><em>/ 5</em></div><div><small>评分人数</small><strong>${m.rating_count}</strong></div></div><p class="detail-helper">${state.view==='peers'?'本页显示原评分模型预测，相似用户页显示 Bias-UserKNN 预测。':'个人预测是模型的评分估计。'}总体均分与人数来自当前模型的训练记录。</p><form class="rating-form" id="ratingForm"><div class="rating-title"><span>我的评分</span><span id="ratingLabel">${rating ? `已评 ${rating} 星` : '尚未评分'}</span></div><input type="hidden" id="selectedRating" value="${rating || ''}"><div class="rating-stars" role="group" aria-label="选择一至五星">${[1,2,3,4,5].map(i=>`<button type="button" class="rating-star ${i<=(rating||0)?'chosen':''}" data-rating="${i}" aria-label="${i} 星" aria-pressed="${rating===i}">${icon('star')}</button>`).join('')}</div><div class="rating-actions"><button class="primary" id="saveRating" type="submit">${rating ? '更新评分' : '记录评分'}</button><button class="subtle-button" type="button" data-find-similar="${m.id}">${icon('link')}寻找相似影片</button></div></form><details class="explanation"><summary>这次推荐的依据</summary><p class="explanation-copy">${e.fallback ? '满足条件的相似评分不足，本次回退到用户与电影的基础估计。' : `你评过的 ${e.neighbor_count} 部相关电影参与了预测。下方列出每部电影在当前模型中的实际贡献。`}</p>${terms.map(t=>`<div class="contribution"><div>${esc(t.title)}<small>你评 ${t.rating} 星 · 相似度 ${number(t.similarity,3)} · ${t.common_users} 人共同评分</small></div><span>${t.contribution>=0?'+':''}${number(t.contribution,4)}</span></div>`).join('')}<p class="fine-print">基础估计 ${number(e.baseline,4)} ${contributionSum>=0?'+':'−'} 历史贡献 ${number(Math.abs(contributionSum),4)} ${e.personal ? `${e.content_correction>=0?'+':'−'} 类型线索 ${number(Math.abs(e.content_correction),4)} ` : ''}= 原始预测 ${number(e.raw_prediction,4)}。页面显示范围限制在 1—5 星。相似关系不代表因果关系。</p></details>${m.poster_source ? `<a class="source-link" href="${esc(m.poster_source)}" target="_blank" rel="noreferrer">海报来源 ↗</a>` : ''}</div></div>`;
  decoratePersonalDetail();
  decorateMovieActions(m);
}

async function saveRating(event) {
  event.preventDefault();
  const context = state.detail;
  const rating = Number($('#selectedRating').value);
  if(!rating) return toast('先选一个你想给的星级。');
  const button = $('#saveRating'); button.disabled=true; button.textContent='正在记录…';
  try {
    const result = await api('rating',{user:context.user,movie:context.movie.id,rating});
    context.own_rating=rating; context.stale=result.stale; status(result.stale);
    if(context.user===0) Object.assign(context,await api(`movie?id=${context.movie.id}&user=0&mode=${state.view==='peers'?'peers':state.mode}`));
    if(state.detail===context) renderMovie();
    toast(context.user===0 ? '评分已保存，个人推荐已更新。' : '评分已保存。更新模型后，这条评分会参与新的口味预测。');
    if(state.view==='peers') await loadPeers();
    if(state.view==='history') await loadHistory();
    if(state.view==='discover') await loadDiscover();
  } catch(error) { toast(error.message); }
  finally { if(button.isConnected) {button.disabled=false;button.textContent='保存评分';} }
}

async function loadSimilar() { await exploreMovie(state.seed, true); }

async function loadHistory() {
  const user=state.user;
  const data = await api(`history?user=${state.user}`);
  if(user!==state.user)return;
  state.history = data.items; state.historyLimit=36;
  $('#historySummary').textContent = data.personal ? `我的观影档案 · ${data.personal.total} 条记录 · ${data.personal.rated} 条评分 · ${data.personal.unmatched} 部待匹配` : `用户 ${String(state.user).padStart(3,'0')} · ${data.items.length} 条评分记录 · 点击海报可查看或修改评分`;
  renderHistory();
}
function renderHistory() {
  const query = $('#historyFilter').value.trim().toLowerCase(), order=$('#historyOrder').value;
  let items = state.history.filter(m=>`${m.title} ${m.original_title}`.toLowerCase().includes(query));
  if(order==='highest') items.sort((a,b)=>(b.own_rating??-1)-(a.own_rating??-1)||String(b.timestamp).localeCompare(String(a.timestamp)));
  if(order==='title') items.sort((a,b)=>a.title.localeCompare(b.title,'zh-CN'));
  $('#historyGrid').innerHTML = items.slice(0,state.historyLimit).map(m=>state.user===0?diaryCard(m):card(m,'history')).join('') || empty(state.user===0?'你的第一份观影档案，等待开场。':'没有找到这部电影',state.user===0?'导入豆瓣记录，或在电影详情中留下自己的评分。':'换个片名试试，或添加一条新的评分。');
  $('#moreHistory').hidden = state.historyLimit>=items.length;
}

function openSearch(context='general') {
  state.searchContext=context;
  $('#searchInput').value='';
  modal('searchDialog');
  $('#searchInput').focus();
  search();
}
async function search() {
  const ticket=++state.searchRequest,query=$('#searchInput').value.trim();
  $('#searchMeta').textContent='正在查找…';
  try {
    const data=await api(`catalog?q=${encodeURIComponent(query)}&limit=60`);
    if(ticket!==state.searchRequest) return;
    $('#searchMeta').textContent=query ? `找到 ${data.total} 部影片${data.total>60?' · 显示前 60 部':''}` : '按评分人数排序';
    $('#searchResults').innerHTML=data.items.map(m=>`<button class="search-item" data-search-movie="${m.id}">${poster(m)}<div><strong>${esc(m.title)}</strong><small>${esc(m.original_title)}</small></div><span>${number(m.average,1)}</span></button>`).join('') || empty('未找到匹配的电影','试试英文片名或其他译名。MovieLens 100K 主要收录 1998 年以前的影片。');
  } catch(error) { $('#searchMeta').textContent=error.message; $('#searchResults').innerHTML=''; }
}

const metricLabels={'ndcg@10':'NDCG@10 · 越高越好','recall@10':'Recall@10 · 越高越好','calibration_distance@10':'热门偏好偏离 · 越低越好','tail_share@10':'长尾占比','catalog_coverage@10':'电影覆盖率','rmse':'评分 RMSE · 越低越好'};
function metricChart() {
  const rows=state.experiments.comparison, metric=state.chartMetric;
  const max=Math.max(...rows.map(r=>r[metric]||0),.00001);
  $('#metricChart').innerHTML=rows.map(r=>`<div class="metric-row ${r.method==='E'?'emphasis':''}"><span>${r.method} · ${esc(r.name.replace('评分偏置校准 ItemKNN','口味评分校准'))}</span><div class="metric-track"><div class="metric-fill" style="width:${(r[metric]||0)/max*100}%"></div></div><strong>${number(r[metric],4)}</strong></div>`).join('');
}

async function loadLab() {
  const data=await api('experiments'); state.experiments=data; status(data.stale);
  const c=data.comparison.find(r=>r.method==='C'), e=data.comparison.find(r=>r.method==='E');
  const deviation=(c['calibration_distance@10']-e['calibration_distance@10'])/c['calibration_distance@10']*100;
  const accuracy=(e['ndcg@10']/c['ndcg@10']-1)*100;
  const exports={'comparison.csv':'六组算法对比','validation_trials.csv':'调参记录','ablation.csv':'消融实验','sparsity.csv':'稀疏性实验','stability.csv':'稳定性实验','structure_benchmark.csv':'数据结构对比','database_benchmark.json':'数据库索引实验','paired_bootstrap.json':'配对置信区间','explanation_audit.json':'解释核验','test_results.json':'完整测试结果'};
  $('#labContent').innerHTML=`<div class="lab-summary">${[['评分用户',data.summary.users.toLocaleString()],['电影目录',data.summary.movies.toLocaleString()],['真实评分',data.summary.ratings.toLocaleString()],['测试参与用户',e.evaluated_users.toLocaleString()]].map(([l,v])=>`<div class="lab-stat"><small>${l}</small><strong>${v}</strong></div>`).join('')}</div><div class="lab-insight"><div><h3>热门校准结果</h3><p>相较于仅口味匹配，个人热门校准的热度分布偏离<strong>下降 ${number(deviation,1)}%</strong>，NDCG@10 <strong>${accuracy<0?'下降':'上升'} ${number(Math.abs(accuracy),1)}%</strong>。当前探索性实验中，热门推荐基线的 NDCG@10 仍然更高。</p></div><div><h3>数据划分</h3><p>训练、验证、测试按用户随机划分为 70% / 15% / 15%。参数只在验证集选择，六组算法保留同一测试范围。以下成绩不属于首页使用的全量演示模型。</p></div></div><div class="chart-controls"><h2>算法之间的对照</h2><select id="metricSelect" aria-label="选择对比指标">${Object.entries(metricLabels).map(([v,l])=>`<option value="${v}" ${v===state.chartMetric?'selected':''}>${l}</option>`).join('')}</select></div><div id="metricChart" class="metric-chart" role="img" aria-label="算法对比柱形图"></div><div class="data-table-wrap"><table><thead><tr><th>算法</th><th>NDCG@10 ↑</th><th>Recall@10 ↑</th><th>热度偏离 ↓</th><th>覆盖率</th><th>RMSE ↓</th></tr></thead><tbody>${data.comparison.map(r=>`<tr class="${r.method==='E'?'highlight':''}"><td>${r.method} · ${esc(r.name)}</td>${['ndcg@10','recall@10','calibration_distance@10','catalog_coverage@10','rmse'].map(k=>`<td>${number(r[k],4)}</td>`).join('')}</tr>`).join('')}</tbody></table></div><p class="lab-note">初版使用一个随机种子和有限参数范围，属于开发过程中的探索性结果。未评分不等于不喜欢；这些实验不能证明消除了所有选择偏差。统一热门惩罚的验证参数 γ = ${data.parameters.gamma}，因此该组可能与仅口味匹配一致。</p><div class="section-heading"><h2>下载实验结果</h2><span class="heading-line"></span></div><div class="export-list">${Object.entries(exports).filter(([file])=>data.exports[file]).map(([file,label])=>`<a href="${data.exports[file]}" download="${file}">${icon('download')}${label}</a>`).join('')}</div><details class="version-details"><summary>模型版本与参数 · ${esc(data.version)}</summary><pre>${esc(JSON.stringify(data.parameters,null,2))}</pre></details><p class="training-status" id="trainingStatus"></p>`;
  metricChart();
  $('#labContent').insertAdjacentHTML('beforeend','<details class="version-details" id="extraExperiments"><summary>展开分组、稀疏性、数据结构与数据库实验</summary><div id="extraExperimentContent"></div></details>');
  updateTraining(data.training.state);
}

async function loadAnalysis() {
  const box=$('#extraExperimentContent');
  if(box.dataset.loaded) return;
  box.dataset.loaded='pending';box.innerHTML='<p class="lab-note">正在读取完整实验记录…</p>';
  try {
    const data=await api('analysis');
    const labels={case:'实验条件',level:'规模 / 比例',structure:'存储结构',density:'密度',build_ms:'构建 ms',memory_mib:'内存 MiB',lookup_median_us:'单点查询 μs',user_scan_median_us:'用户历史 μs',common_cosine_median_us:'电影余弦 μs',
      common_movies_median_us:'共同电影 μs',user_cosine_median_us:'用户余弦 μs',movie_top10_ms:'相似电影 Top-10 ms',
      user_top10_ms:'相似用户 Top-10 ms',overwrite_median_us:'改分 μs',insert_median_us:'新增 μs',common_users_median_us:'共同用户 μs',update_median_us:'更新 μs'};
    box.innerHTML=data.tables.map(t=>{
      const names={DenseRatings:'稠密矩阵',AdjacencyRatings:'双向邻接表',BitmapRatings:'位图索引',SortedRatings:'双向有序数组'};
      const columns=Object.keys(t.rows[0]||{});
      if(columns.includes('structure')) {
        for(const row of t.rows) {
          row.structure=names[row.structure]||row.structure;
          if(row.case==='density') {row.case='保留评分';row.level=Math.round(100*row.level)+'%';}
          if(row.case==='scale') row.case='用户数';
        }
      }
      return `<h3 class="analysis-heading">${esc(t.title)}</h3><div class="data-table-wrap"><table><thead><tr>${columns.map(k=>`<th>${esc(labels[k]||k)}</th>`).join('')}</tr></thead><tbody>${t.rows.map(r=>`<tr>${columns.map(k=>`<td>${typeof r[k]==='number' ? (Number.isInteger(r[k])?r[k]:number(r[k],4)) : esc(r[k])}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
    }).join('') + '<p class="lab-note">内存为结构本身的估算占用，不是整个进程；更新耗时不包含模型重训。结构实验每组重复 3 次。索引实验使用独立数据库副本。</p>' + Object.entries(data.extra).map(([name,value])=>`<details class="version-details"><summary>${esc(({'database_benchmark.json':'数据库索引实验','paired_bootstrap.json':'配对置信区间','explanation_audit.json':'推荐解释核验'})[name]||name)}</summary><pre>${esc(JSON.stringify(value,null,2))}</pre></details>`).join('') + `<details class="version-details"><summary>数据清洗与演示模型记录</summary><pre>${esc(JSON.stringify({database:data.database,serving_run:data.serving_run,cleaning:data.cleaning},null,2))}</pre></details>`;
    box.dataset.loaded='yes';
  } catch(error) {delete box.dataset.loaded;box.innerHTML=`<p class="lab-note">${esc(error.message)}。收起后展开可重试。</p>`;}
}

function updateTraining(statusValue) {
  const running=statusValue==='running';
  $('#retrain').disabled=running;
  $('#retrain').innerHTML=`${icon('refresh')}${running?'正在生成模型…':'生成新模型'}`;
  if($('#trainingStatus')) $('#trainingStatus').textContent=({running:'正在重新训练与运行对比实验。完成后页面会载入新版本，可继续浏览现有模型。',completed:'新模型已生成，页面已载入最新版本。',failed:'这次训练未完成。原模型仍可使用，详情见 artifacts/web_training.log。'})[statusValue]||'';
  if(running&&!state.trainingTimer) state.trainingTimer=setInterval(pollTraining,3500);
  if(!running&&state.trainingTimer){clearInterval(state.trainingTimer);state.trainingTimer=null;}
}
async function pollTraining() {
  try {
    const job=await api('training'); updateTraining(job.state);
    if(job.state==='completed') {
      const boot=await api('bootstrap'); state.boot=boot; status(boot.stale);
      toast('新模型已就绪，推荐结果已更新。');
      await view(state.view);
    }
  } catch(error) { clearInterval(state.trainingTimer);state.trainingTimer=null;toast(error.message); }
}

async function init() {
  $('#loading').hidden=false; $('#fatalError').hidden=true;
  try {
    state.boot=await api('bootstrap');
    $('#agentEntry').hidden=!state.boot.features?.includes('agent');
    if('account' in state.boot && !state.boot.account) { showAccountGate(state.boot); return; }
    configureAccount();
    if(!state.boot.personal) throw new Error('检测到旧版演示仍在运行。请在原启动窗口按 Ctrl+C 关闭，再双击“启动演示.cmd”载入导入功能。');
    if(!state.boot.features?.includes('spatial-explore')) throw new Error('新版页面需要重启演示服务：在原启动窗口按 Ctrl+C，再双击启动演示.cmd。');
    cinemaUI.likes = new Set(state.boot.favorite_ids || []);
    syncLikes();
    const rawSaved=localStorage.getItem(viewerKey()), saved=Number(rawSaved);
    state.user=rawSaved!==null&&state.boot.users.some(u=>u.id===saved)?saved:state.boot.account?0:state.boot.personal.total?0:1;
    state.mode=state.boot.default_mode || 'personal';
    $('#modeInput').value=state.mode;
    $('#modeInput').options[0].disabled=!state.boot.modes?.includes('ease');
    $('#modeInput').onchange();
    $('#relationMethod').hidden=!state.boot.modes?.includes('ease');
    $('#relationMethod').onchange=()=>exploreMovie(state.seed,true,true);
    state.beta=state.boot.default_beta;
    $('#betaInput').value=state.beta;
    $('#betaValue').textContent=number(state.beta);
    $('#genreInput').innerHTML='<option value="">不限类型</option>'+state.boot.genres.map(g=>`<option>${esc(g)}</option>`).join('');
    updateViewer();
    $('#loading').hidden=true;
    const route = new URLSearchParams(location.hash.slice(1));
    const seed = Number(route.get('movie'));
    if(route.get('view')==='similar' && Number.isInteger(seed) && seed>0 && seed<=state.boot.summary.movies) state.seed=seed;
    await view(route.get('view')==='similar' ? 'similar' : route.get('view')==='favorites' ? 'favorites' : 'discover');
    if(state.boot.training.state==='running') updateTraining('running');
  } catch(error) { $('#loading').hidden=true;$('#fatalError').hidden=false;$('#fatalMessage').textContent=error.message; }
}

document.addEventListener('click',event=>{
  if(handleCinemaClick(event)) return;
  const close=event.target.closest('[data-close]'); if(close) $(`#${close.dataset.close}`).close();
  const nav=event.target.closest('button[data-view]'); if(nav&&state.boot) view(nav.dataset.view);
  const movie=event.target.closest('[data-movie]'); if(movie) showMovie(Number(movie.dataset.movie));
  const searchResult=event.target.closest('[data-search-movie]');
  if(searchResult) {
    if(chooseDiaryMatch(Number(searchResult.dataset.searchMovie))) return;
    const id=Number(searchResult.dataset.searchMovie);$('#searchDialog').close();
    if(state.searchContext==='similar'){state.seed=id;view('similar');}else showMovie(id);
  }
  const similar=event.target.closest('[data-find-similar]');
  if(similar){state.seed=Number(similar.dataset.findSimilar);$('#movieDialog').close();view('similar');}
  const star=event.target.closest('[data-rating]');
  if(star){const rating=Number(star.dataset.rating);$('#selectedRating').value=rating;$('#ratingLabel').textContent=`${rating} 星`;
    $$('.rating-star').forEach(b=>{b.classList.toggle('chosen',Number(b.dataset.rating)<=rating);b.setAttribute('aria-pressed',String(Number(b.dataset.rating)===rating));});}
});
document.addEventListener('submit',event=>{if(event.target.id==='ratingForm') saveRating(event);});
document.addEventListener('change',event=>{if(event.target.id==='metricSelect'){state.chartMetric=event.target.value;metricChart();}});
document.addEventListener('toggle',event=>{if(event.target.id==='extraExperiments'&&event.target.open)loadAnalysis();},true);
document.addEventListener('error',event=>{
  const el=event.target;
  if(el instanceof HTMLImageElement&&el.dataset.movieImage) el.outerHTML=fallback({id:Number(el.dataset.movieImage),title:el.dataset.title,year:el.dataset.year});
},true);
$$('dialog').forEach(dialog=>dialog.addEventListener('click',event=>{
  if(event.target===dialog){const r=dialog.getBoundingClientRect();if(event.clientX<r.left||event.clientX>r.right||event.clientY<r.top||event.clientY>r.bottom)dialog.close();}
}));
document.addEventListener('keydown',event=>{if((event.ctrlKey||event.metaKey)&&event.key.toLowerCase()==='k'){event.preventDefault();openSearch();}});
$('#openSearch').onclick=()=>openSearch();
$('#changeSeed').onclick=()=>openSearch('similar');
$('#addRating').onclick=()=>openSearch('rating');
$('#openProfile').onclick=()=>{if(state.boot)modal('profileDialog');};
$('#about').onclick=()=>modal('aboutDialog');
$('#retry').onclick=init;
$('#railPrev').onclick=()=>$('#filmRail').scrollBy({left:-500,behavior:'smooth'});
$('#railNext').onclick=()=>$('#filmRail').scrollBy({left:500,behavior:'smooth'});
$('#openTune').onclick=()=>modal('tuneDialog');
$('#modeInput').onchange=()=>{
  $('#betaField').hidden=$('#modeInput').value!=='personal';
  $('#modeHelp').textContent=$('#modeInput').value==='ease'?'根据你打过四星及以上的电影排序。星级由独立模型预测。':$('#modeInput').value==='penalty'?`使用验证集选出的惩罚系数 γ = ${state.boot.default_gamma}。系数为零时，与仅口味匹配结果一致。`:'排序会变化，个人预测评分保持原来的计算方式。';
};
$('#betaInput').oninput=event=>$('#betaValue').textContent=number(event.target.value);
$('#tuneForm').onsubmit=event=>{
  event.preventDefault();state.mode=$('#modeInput').value;state.beta=Number($('#betaInput').value);state.genre=$('#genreInput').value;state.k=Number($('#recommendCount').value);
  $('#tuneDialog').close();loadDiscover();
};
$('#profileForm').onsubmit=async event=>{
  event.preventDefault();state.user=Number($('#userInput').value);localStorage.setItem(viewerKey(),state.user);
  updateViewer();
  $('#profileDialog').close();state.detailRequest++;
  await view(state.view);
};
const searchInput = $('#searchInput');
function queueSearch() {
  clearTimeout(searchTimer);
  state.searchRequest++;
  searchTimer = setTimeout(search, 180);
}
searchInput.addEventListener('compositionstart', () => { clearTimeout(searchTimer); state.searchRequest++; });
searchInput.addEventListener('compositionend', queueSearch);
searchInput.oninput = event => { if (!event.isComposing) queueSearch(); };
$('#historyFilter').oninput=()=>{state.historyLimit=36;renderHistory();};
$('#historyOrder').onchange=renderHistory;
$('#moreHistory').onclick=()=>{state.historyLimit+=36;renderHistory();};
$('#retrain').onclick=async()=>{
  $('#retrain').disabled=true;
  try{const job=await api('retrain',{});updateTraining(job.state);toast('已开始生成新模型，完成后会自动更新。');}
  catch(error){$('#retrain').disabled=false;toast(error.message);}
};
paintIcons();
