'use strict';
let accountMode='login';
function viewerKey(){return `cinema.viewer.${state.boot?.account?.account_id || 'legacy'}`;}
function showAccountGate(boot){
  document.body.classList.remove('auth-pending');
  $('#loading').hidden=true;
  document.body.classList.add('signed-out');
  $('#accountGate').hidden=false;
  accountMode=boot.setup_required?'setup':'login';
  $('#accountForm').hidden=boot.setup_required&&!boot.setup_allowed;
  $('#authSwitch').hidden=boot.setup_required;
  $('#authNote').textContent=boot.setup_required ? (boot.setup_allowed?'首次使用，请创建管理员。旧观影记录将在登录后由你认领。':'请先在服务器电脑打开本机地址，创建管理员。') : '登录后，继续你的片单。每个人拥有独立的评分、收藏与观影档案。';
  $('#transportNote').hidden=location.protocol==='https:';
  renderAccountMode();
}
function renderAccountMode(){
  $('#authTitle').textContent=({setup:'开启你们的放映室',login:'欢迎回来',register:'留下你的电影口味'})[accountMode];
  $('#authSubmit').textContent=({setup:'创建管理员',login:'登录',register:'注册并进入'})[accountMode];
  $('#authSwitch').textContent=accountMode==='login'?'还没有账号？注册':'已有账号，去登录';
  $('#authPassword').autocomplete=accountMode==='login'?'current-password':'new-password';
  $('#authError').textContent='';
}
function configureAccount(){
  document.body.classList.remove('auth-pending');
  if(!state.boot.account)return;
  const admin=state.boot.account.role==='admin';
  document.body.classList.remove('signed-out');
  $('#accountGate').hidden=true;
  $('#accountName').textContent=state.boot.account.username;
  $('#accountRole').textContent=admin?'管理员 · 独立观影档案':'成员 · 独立观影档案';
  $('#manageAccounts').hidden=!admin;
  $('#profileForm').hidden=!admin;
  $$('.nav-pill [data-view="lab"]').forEach(el=>el.hidden=!admin);
}
$('#authSwitch').onclick=()=>{accountMode=accountMode==='login'?'register':'login';renderAccountMode();};
$('#accountForm').onsubmit=async event=>{
  event.preventDefault(); $('#authSubmit').disabled=true; $('#authError').textContent='';
  try{
    await api(`auth/${accountMode}`,{username:$('#authUsername').value.trim(),password:$('#authPassword').value});
    $('#authPassword').value=''; location.replace(location.pathname);
  }catch(error){$('#authError').textContent=error.message;}
  finally{$('#authSubmit').disabled=false;}
};
$('#logoutAccount').onclick=async()=>{
  try{await api('auth/logout',{});location.replace(location.pathname);}catch(error){toast(error.message);}
};
async function showAccounts(){
  try{
    const data=await api('admin/accounts');
    $('#accountList').innerHTML=data.accounts.map(a=>`<div class="account-row"><div><strong>${esc(a.username)}</strong><small>${a.role==='admin'?'管理员':a.active?'成员 · 已启用':'成员 · 已停用'}</small></div>${a.role==='admin'?'':`<button class="subtle-button" data-account-active="${a.active?'off':'on'}" data-account-id="${esc(a.account_id)}">${a.active?'停用':'启用'}</button>`}</div>`).join('');
    $('#legacyInfo').textContent=data.legacy.claimed?'旧档案已认领，原始数据仍保留。':`旧版保留了 ${data.legacy.records} 条观影记录、${data.legacy.favorites} 部喜欢的电影。认领后复制到当前管理员档案。`;
    $('#claimLegacy').hidden=data.legacy.claimed||!data.local;
    if(!data.local&&!data.legacy.claimed)$('#legacyInfo').textContent+=' 请在服务器本机认领。';
    modal('accountsDialog');
  }catch(error){toast(error.message);}
}
$('#manageAccounts').onclick=showAccounts;
$('#claimLegacy').onclick=async()=>{
  $('#claimLegacy').disabled=true;
  try{await api('admin/claim',{});location.reload();}catch(error){toast(error.message);$('#claimLegacy').disabled=false;}
};
$('#accountList').onclick=async event=>{
  const button=event.target.closest('[data-account-active]');if(!button)return;
  button.disabled=true;
  try{await api('admin/active',{account_id:button.dataset.accountId,active:button.dataset.accountActive==='on'});await showAccounts();}
  catch(error){toast(error.message);button.disabled=false;}
};
