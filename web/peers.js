'use strict';

let peerTicket = 0;
async function loadPeers() {
  const ticket = ++peerTicket;
  const root = $('#peerResults');
  const viewer = state.user;
  root.textContent = '正在匹配观影口味…';
  let data;
  try {
    data = await api('peers?user=' + viewer);
  } catch (error) {
    if (ticket === peerTicket) root.innerHTML = empty('加载失败', error.message);
    return;
  }
  if (ticket !== peerTicket || viewer !== state.user || state.view !== 'peers') return;
  if (!data.total) {
    const remaining = data.minimum - data.rated;
    root.innerHTML = empty(remaining > 0 ? '再评 ' + remaining + ' 部就可以开始匹配' : '暂时没有匹配的影迷',
      '已评分 ' + data.rated + ' 部。需要与同一位 MovieLens 影迷共同评价至少 ' + data.minimum + ' 部电影，且评分相似度为正。');
    return;
  }
  const peers = data.peers.map((peer, index) => `
    <details class="peer-row" ${index === 0 ? 'open' : ''}>
      <summary>影迷 #${peer.id} · 共同评分 ${peer.common} 部 <span>相似度 ${number(peer.similarity,3)}</span></summary>
      <div class="peer-pair"><span>共同看过</span><span>你</span><span>对方</span></div>
      ${peer.examples.map(f => `<button class="peer-pair" data-movie="${f.id}"><span>${esc(f.title)}</span><span>${f.mine}</span><span>${f.theirs}</span></button>`).join('')}
    </details>`).join('');
  const picks = data.items.map(f => `
    <article class="peer-film">
      <button data-movie="${f.id}"><div class="poster-wrap">${poster(f)}</div><h3>${esc(f.title)}</h3></button>
      <p>${f.raters} 人评过 · ${f.likes} 人给了四星及以上</p>
      <details><summary>预测 ${number(f.prediction,2)} 星</summary>
        <p>基础分 ${number(f.baseline,2)}，邻居合计 ${f.adjustment >= 0 ? '+' : ''}${number(f.adjustment,3)}。</p>
        ${f.source ? `<p>贡献最大的是影迷 #${f.source}，加了 ${number(f.contribution,3)} 分。</p>` : ''}
      </details>
    </article>`).join('');
  root.innerHTML = `<div class="peer-layout"><aside><h2>相似用户</h2>
    <p>从 MovieLens 匹配到 ${data.total} 位影迷，展示前 ${data.peers.length} 位。</p>${peers}</aside>
    <div><h2>他们评过的电影</h2><p>Bias-UserKNN 根据相似用户的评分预测星级，已排除你看过的电影。</p>
      <div class="peer-picks">${picks || '暂无符合条件的电影'}</div></div></div>`;
}

$('#peerRate').onclick = () => openSearch('rating');
